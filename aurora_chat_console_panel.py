"""Docked read-only console client; all observations use correlated receipts."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import uuid

from aurora_chat_console import parse_console_request, RESULT, TARGET
from aurora_chat_operator import encode_request
from aurora_execution_history import canonical
from aurora_panel_layout import FlowBar, FocusViewport, bind_label_wrap
from aurora_recovery_panel import RecoveryReceiptClient


def console_readback(receipt, action):
    """Retain known unavailable observations without invalidating the Chat owner."""
    rows=receipt.get('memory_command_results',[])
    matches=[r for r in rows if isinstance(r,dict) and r.get('command')=='CHAT_WORKSPACE'] if isinstance(rows,list) else []
    if receipt.get('terminal') is not True or len(matches)!=1:
        raise ValueError('Outcome unknown. Check request status; nothing is resent.')
    row=matches[0];value=row.get('readback')
    if row.get('schema_version')!='aurora_memory_command_result_v1' or row.get('action')!=action:
        raise ValueError('Receipt action mismatch. Check request status.')
    if not isinstance(value,dict) or len(canonical(value))>32768:
        raise ValueError(row.get('reason') or 'Missing bounded console readback.')
    if row.get('success') is not True and not (action=='console_request' and isinstance(value.get('record'),dict)):
        raise ValueError(row.get('reason') or 'Console request unavailable.')
    return deepcopy(value)


class ChatConsolePane(ttk.Frame):
    """A view owns its observer/timer, never the controller console session."""
    def __init__(self,parent,host,*,root=None,client=None,view_owner=None,view_lease=None,location='dock'):
        super().__init__(parent);self.host=host
        self._view_owner=view_owner;self._view_lease=view_lease;self.location=location;self._layout_after=None
        self.client=client or RecoveryReceiptClient(root or Path(__file__).resolve().parent,lambda cmd:host.app.send_raw(cmd))
        self.cid=None;self.scope=None;self.revision=None;self.pending=None;self._after=None;self._closed=False
        self.uncertain=None;self._saved_draft='';self.records={};self.targets={};self.events={};self.event_target=None;self.displayed=None
        self.status=tk.StringVar(value='Connect console after opening a catalog. This console reads existing Chat evidence only.')
        self.result_id=tk.StringVar();self.request_id=tk.StringVar();self.target_page=0;self.target_next=None;self.history_next=None
        self.viewport=FocusViewport(self,padding=6);self.viewport.pack(fill='both',expand=True);body=self.viewport.inner
        bar=FlowBar(body);bar.pack(fill='x')
        self.connect_button=bar.add(ttk.Button(bar,text='Connect console',command=lambda:self.send('console_open')))
        self.refresh_button=bar.add(ttk.Button(bar,text='Refresh console',command=lambda:self.send('console_state')))
        self.help_button=bar.add(ttk.Button(bar,text='Capabilities',command=lambda:self.run('help')))
        self.targets_button=bar.add(ttk.Button(bar,text='List targets',command=lambda:self.run('targets')))
        self.move_button=None
        if view_owner is not None:
            self.move_button=bar.add(ttk.Button(bar,text='Dock back' if location=='popout' else 'Pop out',command=self.move_view))
        notice=ttk.Label(body,text='Read-only Chat tools. No shell, model sends or prompt attachment. Closing this view keeps the console session; runtime restart clears it.',justify='left',style='Muted.TLabel')
        notice.pack(fill='x',pady=4);bind_label_wrap(notice)
        label=ttk.Label(body,textvariable=self.status,justify='left');label.pack(fill='x');bind_label_wrap(label)
        self.target_tree=self.tree(body,('Chat target','ID'),3,extended=True)
        self.target_tree.bind('<<TreeviewSelect>>',lambda _e:self.controls())
        bar=FlowBar(body);bar.pack(fill='x')
        self.inspect_button=bar.add(ttk.Button(bar,text='Inspect selected',command=self.inspect))
        self.select_button=bar.add(ttk.Button(bar,text='Remember selection',command=self.remember))
        self.history_button=bar.add(ttk.Button(bar,text='History of selected',command=self.history))
        self.next_targets=bar.add(ttk.Button(bar,text='Next targets',command=lambda:self.run(f'targets {self.target_next}')))
        self.event_tree=self.tree(body,('Recorded event','Kind'),3)
        self.event_tree.bind('<<TreeviewSelect>>',lambda _e:self.controls())
        bar=FlowBar(body);bar.pack(fill='x')
        self.read_button=bar.add(ttk.Button(bar,text='Read original excerpt',command=self.read_original))
        self.next_history=bar.add(ttk.Button(bar,text='Next events',command=lambda:self.history(self.history_next)))
        ttk.Label(body,text='Command or JSON request (Ctrl+Enter runs; Tab moves focus)').pack(anchor='w',pady=(6,0))
        self.editor=self.textbox(body,4,editable=True)
        self.editor.bind('<Control-Return>',self.enter)
        self.editor.bind('<Control-Tab>',lambda _e:self.literal_tab())
        bar=FlowBar(body);bar.pack(fill='x')
        self.run_button=bar.add(ttk.Button(bar,text='Run read',command=lambda:self.run(self.draft())))
        self.save_button=bar.add(ttk.Button(bar,text='Save draft',command=self.save_draft))
        ttk.Label(body,text='Request ID — Check only looks up this ID; it never resends').pack(anchor='w',pady=(6,0))
        ttk.Entry(body,textvariable=self.request_id).pack(fill='x')
        self.status_button=ttk.Button(body,text='Check request status',command=self.check_request);self.status_button.pack(anchor='w')
        ttk.Label(body,text='Retained result ID (last 10 shown; exact older IDs accepted)').pack(anchor='w',pady=(6,0))
        self.result_box=ttk.Combobox(body,textvariable=self.result_id);self.result_box.pack(fill='x')
        bar=FlowBar(body);bar.pack(fill='x')
        self.inspect_result=bar.add(ttk.Button(bar,text='Inspect retained result',command=lambda:self.send('console_result',result_id=self.result_id.get())))
        self.export_button=bar.add(ttk.Button(bar,text='Export result as data',command=lambda:self.run(dict(operation='export',arguments=dict(result_id=self.result_id.get())))))
        self.copy_button=bar.add(ttk.Button(bar,text='Copy displayed result',command=self.copy_result))
        self.output=self.textbox(body,12)
        self.bind('<Destroy>',self.closed,add='+');self.controls()

    def tree(self,parent,columns,height,extended=False):
        box=ttk.Frame(parent);box.pack(fill='x',pady=4)
        tree=ttk.Treeview(box,columns=columns,show='headings',height=height,selectmode='extended' if extended else 'browse')
        for col in columns:tree.heading(col,text=col);tree.column(col,width=140,minwidth=60)
        tree.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(box,command=tree.yview);scroll.pack(side='right',fill='y');tree.configure(yscrollcommand=scroll.set)
        return tree

    def textbox(self,parent,height,editable=False):
        box=ttk.Frame(parent);box.pack(fill='both',expand=True)
        text=tk.Text(box,height=height,width=30,wrap='word',state='normal' if editable else 'disabled',takefocus=True,
            bg='#101b2d',fg='#dce6f7',insertbackground='#dce6f7')
        text.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(box,command=text.yview);scroll.pack(side='right',fill='y');text.configure(yscrollcommand=scroll.set)
        text.bind('<Tab>',lambda e:self.host.advance(e,False));text.bind('<Shift-Tab>',lambda e:self.host.advance(e,True))
        return text

    def scope_now(self):
        owner=self.host.owner or {}
        return (owner.get('session_id'),owner.get('owner_id'))

    def current_view(self):
        return not getattr(self,'_closed',False) and (self._view_owner is None or self._view_owner.current(self,self._view_lease))

    def move_view(self):
        if not self.current_view() or self._view_owner is None:return False
        return self._view_owner.dock() if self.location=='popout' else self._view_owner.pop_out()

    def controls(self):
        if not self.current_view():return
        if self.move_button is not None:self.move_button.configure(state='normal')
        if self.cid and self.scope!=self.scope_now():
            self.cid=None;self.revision=None;self.uncertain=None
            self.targets={};self.events={};self.target_tree.delete(*self.target_tree.get_children());self.event_tree.delete(*self.event_tree.get_children())
            self.status.set('Catalog/controller changed. Displayed results are historical. Connect explicitly; nothing is replayed.')
        owner=self.host.owner or {};idle=not self.pending
        ready=idle and not self.host.pending and self.host.available() and bool(owner.get('owner_id')) and not owner.get('owner_faulted')
        connected=ready and bool(self.cid);can_run=connected and not self.uncertain
        selected=self.target_tree.selection();event=self.event_tree.selection()
        for button,on in ((self.connect_button,ready),(self.refresh_button,connected),(self.help_button,can_run),(self.targets_button,can_run),
            (self.inspect_button,can_run and 1<=len(selected)<=4),(self.select_button,can_run and len(selected)==1),
            (self.history_button,can_run and len(selected)==1),(self.next_targets,can_run and self.target_next is not None),
            (self.read_button,can_run and len(event)==1),(self.next_history,can_run and self.history_next is not None),
            (self.run_button,can_run),(self.save_button,can_run),(self.status_button,connected),
            (self.inspect_result,connected),(self.export_button,can_run),(self.copy_button,bool(self.displayed))):
            button.configure(state='normal' if on else 'disabled')

    def draft(self):return self.editor.get('1.0','end-1c')
    def set_draft(self,text):
        if self.current_view():self.editor.delete('1.0','end');self.editor.insert('1.0',text)
    def literal_tab(self):
        if self.current_view():self.editor.insert('insert','\t')
        return 'break'
    def enter(self,_event):
        if self.current_view():self.run(self.draft())
        return 'break'

    def run(self,request):
        if not self.current_view():return False
        if self.uncertain:self.status.set('Check the unanswered request first. Nothing is resent.');return False
        try:request=parse_console_request(request)
        except (ValueError,TypeError) as error:self.status.set(str(error));return False
        return self.send('console_request',request=request,request_id='console-gui-'+uuid.uuid4().hex)

    def save_draft(self):
        if not self.current_view():return False
        return self.run(dict(operation='draft',arguments=dict(text=self.draft(),expected_revision=self.revision)))

    def inspect(self):
        if not self.current_view():return False
        return self.run(dict(operation='inspect',arguments=dict(targets=list(self.target_tree.selection()))))
    def remember(self):
        if not self.current_view():return False
        selected=self.target_tree.selection()
        if len(selected)==1:return self.run(dict(operation='select',arguments=dict(target=selected[0],expected_revision=self.revision)))

    def history(self,after=0):
        if not self.current_view():return False
        selected=self.target_tree.selection();target=self.event_target if after else (selected[0] if len(selected)==1 else None)
        if target:return self.run(dict(operation='history',arguments=dict(target=target,after=after or 0)))

    def read_original(self):
        if not self.current_view():return False
        selected=self.event_tree.selection();row=self.events.get(selected[0]) if selected else None
        if row:return self.run(dict(operation='read',arguments=dict(target=self.event_target,event_id=row['event_id'],event_hash=row['event_hash'])))

    def check_request(self):
        if not self.current_view():return False
        return self.send('console_request_status',request_id=self.request_id.get())

    def send(self,action,**fields):
        if not self.current_view():return False
        self.controls()
        if self._closed or self.pending or self.host.pending:return False
        owner=self.host.owner or {};scope=self.scope_now()
        if not self.host.available() or not all(scope) or owner.get('owner_faulted'):
            self.status.set('Runtime unavailable or catalog unbound. Refresh Chat status first; nothing queued.');return False
        if action!='console_open' and (not self.cid or self.scope!=scope):return False
        ids=dict(session_id=scope[0],owner_id=scope[1])
        if action!='console_open':ids['console_id']=self.cid
        try:command=encode_request(action,**ids,**fields)
        except (ValueError,TypeError) as error:self.status.set(str(error));return False
        self.pending=dict(action=action,fields=deepcopy(fields),scope=scope,cid=self.cid,draft=self.draft(),clean=self.draft()==self._saved_draft)
        if action=='console_request':self.request_id.set(fields['request_id'])
        try:
            self.client.start(command);self.status.set('Waiting for console receipt. No automatic retry.');self._after=self.after(80,self.poll)
        except Exception:self.failed(self.pending);self.pending=None;self.client.pending=None
        self.controls();return self.pending is not None

    def failed(self,request):
        if not self.current_view():return
        if request['action']=='console_request':self.uncertain=request['fields']['request_id']
        self.status.set('Outcome unknown. Check request ID '+str(self.uncertain or '')+'. Nothing is resent; the Chat catalog remains selected.')

    def poll(self):
        if not self.current_view():return
        self._after=None
        if self._closed or not self.pending:return
        request=self.pending
        try:receipt=self.client.poll()
        except Exception:receipt=dict(terminal=False)
        if receipt is None:self._after=self.after(80,self.poll);return
        self.pending=None
        if request['scope']!=self.scope_now():
            self.status.set('Late receipt belongs to a previous catalog; it was not applied.');self.controls();return
        try:self.accept(request,console_readback(receipt,request['action']))
        except (KeyError,TypeError,ValueError):self.failed(request)
        self.controls()

    def accept(self,request,value):
        if not self.current_view():return
        action=request['action'];fields=request['fields']
        if action=='console_open':
            cid=value.get('console_id')
            if not isinstance(cid,str) or len(cid)!=32 or any(c not in '0123456789abcdef' for c in cid):raise ValueError('Console identity missing.')
        elif value.get('console_id')!=request['cid']:raise ValueError('Console identity changed.')
        if action in ('console_open','console_state'):
            if value.get('catalog_id')!=(self.host.owner or {}).get('catalog_id') or type(value.get('revision')) is not int:raise ValueError('Foreign console state.')
            changed=self.cid!=value['console_id']
            if changed:
                self.records={};self.targets={};self.events={};self.target_tree.delete(*self.target_tree.get_children());self.event_tree.delete(*self.event_tree.get_children())
                self.target_next=None;self.history_next=None;self.event_target=None;self.result_id.set('');self.uncertain=None
            self.cid=value['console_id'];self.scope=request['scope'];self.revision=value['revision']
            if request['clean'] and self.draft()==request['draft']:self.set_draft(value['draft'])
            self._saved_draft=value['draft']
            self.result_box.configure(values=[r['result_id'] for r in value['results']])
            self.status.set(f"Console connected; revision {self.revision}. {value['requests']} retained requests; {value['results_omitted']} earlier results omitted. Draft edits kept. Selection: {value['selected'] or 'none'}.")
            return
        if action=='console_request_status':
            if value.get('request_id')!=fields['request_id']:raise ValueError('Request identity mismatch.')
            self.status.set('Request '+value['status']+'. Status lookup did not execute or repeat it.')
            if value['status']=='recorded':
                self.result_id.set(value['result_id'])
                if self.uncertain==fields['request_id']:self.uncertain=None
            else:self.status.set(self.status.get()+' It may still arrive; do not resubmit.')
            return
        record=value['record'];rid=record['result_id']
        body={k:v for k,v in record.items() if k!='result_sha256'}
        if not RESULT.fullmatch(rid) or hashlib.sha256(canonical(body)).hexdigest()!=record.get('result_sha256'):raise ValueError('Result digest mismatch.')
        if action=='console_result' and rid!=fields['result_id']:raise ValueError('Result identity mismatch.')
        if action=='console_request':
            digest=hashlib.sha256(canonical(fields['request'])).hexdigest()
            expected='console-result-'+hashlib.sha256(canonical([request['cid'],fields['request_id'],digest])).hexdigest()
            if rid!=expected or record['operation']!=fields['request']['operation']:raise ValueError('Request result mismatch.')
        self.records[rid]=deepcopy(record)
        # Local view metadata is bounded; exact older lookup stays controller-owned.
        while len(self.records)>10:self.records.pop(next(iter(self.records)))
        self.result_box.configure(values=list(self.records));self.result_id.set(rid);self.displayed=deepcopy(value)
        retained=action=='console_result' or value.get('duplicate_suppressed')
        self.output.configure(state='normal');self.output.delete('1.0','end')
        self.output.insert('1.0',f"{'Retained snapshot; source not rechecked' if retained else 'Observed result'}\n{record['operation']} — {record['status']} — {record['observed_at']}\n"+json.dumps(value,ensure_ascii=False,indent=2))
        self.output.configure(state='disabled');self.status.set('Result '+record['status']+'. '+('Historical snapshot. ' if retained else '')+'Not included in model context.')
        if retained:return
        data=record['data'];args=fields['request']['arguments'];op=record['operation']
        if record['status']!='ok':
            self.status.set('Unavailable: '+str(data.get('reason',record['status']))+'. No retry. Existing Chat controls remain available.')
            if op=='history':self.events={};self.event_tree.delete(*self.event_tree.get_children());self.history_next=None
            return
        if op in ('draft','select'):
            self.revision=data['new_revision']
            if op=='draft':self._saved_draft=args['text']
        elif op=='targets':
            self.targets={r['target']:r for r in data['entries'] if TARGET.fullmatch(r['target'])};self.target_tree.delete(*self.target_tree.get_children())
            for target,row in self.targets.items():self.target_tree.insert('', 'end',iid=target,values=(row['title'],row['chat_id']))
            self.target_page=data['offset'];self.target_next=data['offset']+len(self.targets) if data['omitted_after'] else None
        elif op=='history':
            self.event_target=args['target'];self.events={r['event_id']:r for r in data['entries']};self.event_tree.delete(*self.event_tree.get_children())
            for eid,row in self.events.items():self.event_tree.insert('', 'end',iid=eid,values=(eid,row['kind']))
            self.history_next=data['next_after']

    def copy_result(self):
        if self.current_view() and self.displayed:
            self.clipboard_clear();self.clipboard_append(json.dumps(self.displayed,ensure_ascii=False,indent=2))
            self.status.set('Copied the displayed result snapshot. Nothing was attached or sent.')

    def snapshot_view(self):
        """Capture only presentation/observer state; no source read or execution."""
        names=('cid','scope','revision','uncertain','_saved_draft','records','targets','events','event_target','displayed',
               'target_page','target_next','history_next','pending')
        state={name:deepcopy(getattr(self,name)) for name in names}
        state.update(draft=self.draft(),caret=self.editor.index('insert'),selection=[str(v) for v in self.editor.tag_ranges('sel')],
            editor_y=self.editor.yview(),output_y=self.output.yview(),viewport_y=self.viewport.canvas.yview(),
            output=self.output.get('1.0','end-1c'),status=self.status.get(),result_id=self.result_id.get(),request_id=self.request_id.get(),
            result_choices=tuple(self.result_box.cget('values')),target_selection=self.target_tree.selection(),event_selection=self.event_tree.selection())
        focused=self.focus_get()
        state['focus']=next((name for name in ('editor','output','target_tree','event_tree','result_box') if focused is getattr(self,name)),None)
        return state

    def restore_view(self,state):
        """Prepare a replacement while its lease is inactive; caller commits it."""
        for name in ('cid','scope','revision','uncertain','_saved_draft','records','targets','events','event_target','displayed',
                     'target_page','target_next','history_next','pending'):setattr(self,name,deepcopy(state[name]))
        self.editor.delete('1.0','end');self.editor.insert('1.0',state['draft']);self.editor.mark_set('insert',state['caret'])
        if len(state['selection'])==2:self.editor.tag_add('sel',*state['selection'])
        self.output.configure(state='normal');self.output.delete('1.0','end');self.output.insert('1.0',state['output']);self.output.configure(state='disabled')
        for name in ('status','result_id','request_id'):getattr(self,name).set(state[name])
        self.result_box.configure(values=state['result_choices'])
        for target,row in self.targets.items():self.target_tree.insert('', 'end',iid=target,values=(row['title'],row['chat_id']))
        for eid,row in self.events.items():self.event_tree.insert('', 'end',iid=eid,values=(eid,row['kind']))
        self.target_tree.selection_set(*state['target_selection']);self.event_tree.selection_set(*state['event_selection'])

    def resume_view(self,state=None):
        """Resume exactly the existing observer; never start or resend its command."""
        if not self.current_view():return
        self.controls()
        if self.pending:self._after=self.after(80,self.poll)
        if state is not None:
            def layout():
                self._layout_after=None
                if not self.current_view():return
                self.editor.yview_moveto(state['editor_y'][0]);self.output.yview_moveto(state['output_y'][0])
                self.viewport.canvas.yview_moveto(state['viewport_y'][0])
                if state['focus']:getattr(self,state['focus']).focus_set()
            self._layout_after=self.after_idle(layout)

    def retire_view(self):
        """Invalidate this view without dropping a shared in-flight receipt cursor."""
        self._closed=True
        if getattr(self,'_after',None) is not None:self.after_cancel(self._after);self._after=None
        if getattr(self,'_layout_after',None) is not None:self.after_cancel(self._layout_after);self._layout_after=None
        self.pending=None

    def destroy(self):
        if self._view_owner is not None and self.current_view():self._view_owner.view_destroying(self)
        self.retire_view();super().destroy()

    def closed(self,event):
        if event.widget is not self:return
        self.retire_view()
        if self._view_owner is None:self.client.pending=None
        # No console_close: catalog/runtime owns the volatile shared session.
