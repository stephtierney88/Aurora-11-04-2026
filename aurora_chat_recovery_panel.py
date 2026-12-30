"""Read-only restart observations. Navigation never opens or repairs a queue."""
from copy import deepcopy
import json
import tkinter as tk
from tkinter import ttk

from aurora_chat_recovery_overview import SCHEMA, RESULT_LIMIT
from aurora_execution_history import canonical
from aurora_input_recovery import is_digest
from aurora_panel_layout import FlowBar, bind_label_wrap


GUIDE = {
    'held_on_open':('Will be held','Queued when last saved. Inspect queue will open this queue and mark the input held. Nothing runs automatically.'),
    'uncertain_on_open':('Will be uncertain','A claim was interrupted. Opening this queue will mark it uncertain. Check receipts before any manual retry.'),
    'active_claim':('Active claim','A local claim owns this input. Use the matching active controls to inspect or cancel it.'),
    'queued':('Queued here','Waiting in this open Chat. Inspect queue to see its current position.'),
    'held':('Held','Inspect this input and its original context. A held input needs a deliberate decision before reuse.'),
    'uncertain':('Uncertain','An attempt may have started. Check delivery and result evidence before any retry.'),
    'queue_gap':('Missing queue evidence','The input original and queue do not agree. Preserve the records and inspect the original.'),
    'delivery_conflict':('Conflicting records','History and the saved attempt disagree. Inspect the original and its delivery records before any action.'),
    'submission_gap':('Possible submission','History shows a submission missing from this queue. Check the original for an answer before considering any retry.'),
    'response_gap':('Unconfirmed reply','The queue and recorded reply lack matching confirmation. Inspect the original and delivery evidence before deciding what to do.'),
    'response_confirmed':('Reply recorded','The original and recovery attempt agree. Inspect the exact reply in History.'),
    'cancelled':('Cancelled locally','Remote cancellation is unconfirmed. Inspect the last attempt before deciding what to do.'),
    'failed':('Failed','Inspect the last attempt and its delivery evidence.'),
    'not_sent':('Not sent','The receipt records no submission. Inspect the original before taking another action.'),
    'proposal_confirmed':('Proposal recorded','Generation returned a proposal. Check the separate edit row for application evidence.'),
    'proposal_only':('Proposal only','Check application status before acting. A proposal alone cannot establish whether the file changed.'),
    'proposal_unconfirmed':('Unconfirmed proposal','A staged proposal lacks its accepted terminal. Inspect original evidence.'),
    'application_gap':('Edit needs review','Application intent is recorded without a linked result. Inspect the direct receipt and backup before any follow-up.'),
    'applied':('Applied receipt','The linked historical receipt confirms a write. This inspection did not check current file contents.'),
    'not_dispatched':('No dispatch recorded','A linked historical receipt confirms this edit was not dispatched.'),
    'review_gap':('Review needs inspection','A reviewer reservation lacks a receipt. Inspect its status in Reviews. Never rerun to repair a link.'),
    'review_declare':('Setup started','The journal records a reviewer declaration only. Inspect setup before another action.'),
    'review_ready':('Setup recorded','Check status in Reviews for the current queue and expiry. This window has not opened the child.'),
    'review_dispatch':('Dispatch reserved','A dispatch was reserved. Check status, cancellation and outstanding results in Reviews.'),
    'review_result':('Result link recorded','Use Read answer in Reviews to verify the child, recovery and original before relying on the result.'),
    'review_close':('Closed receipt','A closed reviewer can retain a result. Use Reviews to check it.'),
    'saved_context':('Current snapshot','Load saved context to inspect its text. A saved version is separate from the next message selection.'),
    'copy_saved':('Reference copy','This revision records a copy. See its exact event in History. Later edits can change the saved selection.'),
    'handoff_saved':('Reviewer handoff','This revision records a reviewed excerpt. Check the parent receipt in History.'),
}


def _destination(row):
    if row['kind']=='reviewer':return 'Reviewers button'
    if row['status']=='saved_context':return 'Saved context tab'
    if row['kind']=='context' or row['status'] in ('response_confirmed','queue_gap','response_gap','submission_gap','delivery_conflict'):
        return 'History tab'
    return 'Message tab'


def _check_page(value,scope,fields):
    if (value.get('schema')!=SCHEMA or value.get('scope')!=scope or value.get('read_only') is not True
            or any(value.get(k) is not False for k in ('queue_opened','model_request','replay_attempted',
                    'execution_authorized','direct_service_checked','child_queues_opened'))
            or len(canonical(value))>RESULT_LIMIT or not is_digest(value.get('version'))
            or fields['version'] not in (None,value['version']) or value.get('offset')!=fields['offset']
            or type(value.get('rows')) is not list or len(value['rows'])>fields['limit']
            or type(value.get('total_rows')) is not int or value['total_rows']<0):
        raise ValueError('Recovery page identity or coverage changed.')
    end=fields['offset']+len(value['rows'])
    if (end>value['total_rows'] or value.get('next_offset')!=(end if end<value['total_rows'] else None)
            or not value['rows'] and end<value['total_rows']
            or sum(value['counts'].values())!=value['total_rows']):
        raise ValueError('Incomplete recovery page.')
    for row in value['rows']:
        if row.get('status') not in GUIDE or row.get('kind') not in ('input','context','edit','reviewer'):
            raise ValueError('Unknown recovery entry.')
        if 'history_link' in row:
            link=row['history_link']
            if (row['kind']=='reviewer' or type(link) is not dict
                    or set(link)!={'event_id','event_hash','sequence','kind'}
                    or type(link['sequence']) is not int or not 1<=link['sequence']<=value['history']['events']
                    or type(link['event_id']) is not str or not link['event_id'].startswith('h-')
                    or not is_digest(link['event_id'][2:]) or not is_digest(link['event_hash'])
                    or type(link['kind']) is not str or not link['kind'].startswith('chat_')):
                raise ValueError('Invalid recovery history link.')
            target=row.get('result') or row.get('intent') or row.get('candidate') or row.get('original')
            if target and target!={k:link[k] for k in ('event_id','event_hash')}:
                raise ValueError('History link differs from the recorded evidence.')


class ChatRecoveryWindow(tk.Toplevel):
    def __init__(self,host):
        super().__init__(host)
        self.host=host
        self.scope=dict(catalog_id=host.owner['catalog_id'],chat_id=host.selected)
        self.owner={k:host.owner[k] for k in ('session_id','owner_id')}
        self.key=(self.scope['catalog_id'],host.selected)
        self.closed=self.retired=False
        self.page=self.issued=self.target_frame=None
        self.back=[]
        self.title('Restart overview')
        self.transient(host.winfo_toplevel())
        self.geometry('750x620')
        self.minsize(440,490)
        self.bind('<Escape>',lambda _event:self.destroy())
        self.main=root=ttk.Frame(self,padding=10)
        root.pack(fill='both',expand=True)
        title=host.rows[host.selected]['metadata']['title']
        self._label(root,text=f"{title[:64]} · {host.selected[-8:]}",style='CardTitle.TLabel')
        self._label(root,text='Read-only snapshot. Refresh checks records without opening the queue, retrying work or sending a message.')
        bar=FlowBar(root);bar.pack(fill='x',pady=4)
        self.refresh=bar.add(ttk.Button(bar,text='Refresh overview',command=self.load))
        self.previous=bar.add(ttk.Button(bar,text='Previous page',command=self.earlier))
        self.more=bar.add(ttk.Button(bar,text='Next page',command=self.later))
        self.close_button=bar.add(ttk.Button(bar,text='Close',command=self.destroy))
        self.summary=tk.StringVar(value='Refresh to inspect this Chat.')
        self._label(root,textvariable=self.summary)
        body=ttk.Frame(root)
        body.pack(fill='both',expand=True,pady=5)
        box=ttk.Frame(body);box.pack(fill='both',expand=True)
        self.table=ttk.Treeview(box,show='headings',columns=('record','status','identity'),height=5,selectmode='browse')
        for key,text,width in (('record','Record',98),('status','Observed state',200),('identity','ID / version',115)):
            self.table.heading(key,text=text)
            self.table.column(key,width=width,minwidth=70,stretch=True)
        scroll=ttk.Scrollbar(box,command=self.table.yview)
        scroll.pack(side='right',fill='y');self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(fill='both',expand=True)
        self.table.bind('<<TreeviewSelect>>',self.select)
        self.table.bind('<Return>',lambda e:(self.detail.focus_set(),'break')[1])
        self.hint=tk.StringVar(value='Select a record to see the evidence and where to look next.')
        self._label(body,textvariable=self.hint)
        box=ttk.Frame(body);box.pack(fill='both',expand=True)
        self.detail=tk.Text(box,wrap='word',height=5,width=24,state='disabled',takefocus=True,padx=6,pady=5)
        scroll=ttk.Scrollbar(box,command=self.detail.yview);scroll.pack(side='right',fill='y')
        self.detail.configure(yscrollcommand=scroll.set);self.detail.pack(fill='both',expand=True)
        self.detail.bind('<Tab>',lambda e:(self.goto.focus_set(),'break')[1])
        self.detail.bind('<Shift-Tab>',lambda e:(self.table.focus_set(),'break')[1])
        actions=FlowBar(root);actions.pack(fill='x',pady=(4,0))
        self.goto=actions.add(ttk.Button(actions,text='Show related view',width=23,command=self.navigate))
        self.locate_button=actions.add(ttk.Button(actions,text='Locate in History',command=self.locate))
        self.open_button=actions.add(ttk.Button(actions,text='Open record…',command=self.open_target))
        self.controls()

    def can_open(self):
        row=self.selected() or {}
        if ('open_recovery_target' not in (self.host.owner or {}).get('capabilities',())
                or row.get('owner_available') is not True):return False
        if row['kind']=='reviewer':return self.host.reviewers_available()
        if row['kind']=='edit':return self.host.composer.edit_available()
        return row['kind']=='input'

    def open_target(self):
        if not self.current() or self.host.pending or self.target_frame or not self.can_open():return
        from aurora_chat_recovery_target_panel import RecoveryTargetFrame
        self.target_frame=RecoveryTargetFrame(self)
        self.main.pack_forget()
        self.target_frame.pack(fill='both',expand=True)
        self.controls()
        self.target_frame.back.focus_set()

    @staticmethod
    def _label(parent,**kw):
        label=ttk.Label(parent,justify='left',**kw)
        label.pack(fill='x',pady=3);bind_label_wrap(label)

    def current(self):
        return (not self.closed and not self.retired and self.host.recovery_available()
                and self.host.selected==self.key[1] and self.host.owner['catalog_id']==self.key[0]
                and all(self.host.owner.get(k)==v for k,v in self.owner.items()))

    def controls(self):
        if self.closed:return
        if not self.current() and not self.retired:
            self.retired=True
            self._clear()
            self.summary.set('Chat or controller changed. Reopen the overview for the current selection.')
        if self.target_frame is not None:self.target_frame.controls()
        idle=self.current() and not self.host.pending and self.target_frame is None
        for widget,allow in ((self.refresh,idle),(self.open_button,idle and self.can_open()),(self.previous,idle and self.back),
                             (self.more,idle and self.page and self.page['next_offset'] is not None),
                             (self.goto,idle and self.page and self.table.selection()),
                             (self.locate_button,idle and self.selected() and self.selected().get('history_link'))):
            widget.configure(state='normal' if allow else 'disabled')

    def _clear(self):
        self.page=None
        self.table.delete(*self.table.get_children())
        self.hint.set('')
        self._details('')

    def load(self,offset=0,*,continuation=False):
        if not self.current() or self.host.pending:return
        version=self.page['version'] if continuation or offset else None
        fields=dict(chat_id=self.key[1],offset=offset,limit=20,version=version)
        if version is None:self.back=[]
        self._clear()
        self.issued=fields
        self.summary.set('Verifying the queue, transcript and reviewer journal…')
        if not self.host.submit('recovery_overview',_scope=self.owner,_key=self.key,
                                _callback=self.receive,**fields):
            self.issued=None
            self.summary.set('Refresh Chat status before inspecting this snapshot.')
        self.controls()

    def earlier(self):
        if self.current() and not self.host.pending and self.back and self.page:
            self.load(self.back.pop(),continuation=True)

    def later(self):
        if self.current() and not self.host.pending and self.page and self.page['next_offset'] is not None:
            self.back.append(self.page['offset'])
            self.load(self.page['next_offset'])

    def receive(self,request,value):
        if not self.current():return
        if request['fields']!=self.issued or request['scope']!=self.owner or request['key']!=self.key:
            raise ValueError('Recovery observation belongs to a different request.')
        _check_page(value,self.scope,self.issued)
        self.issued=None
        self.page=deepcopy(value)
        queue,history=value['queue'],value['history']
        state='Queue open' if queue['input_owner_open'] else 'Queue unopened'
        region=(f"Records {value['offset']+1}–{value['offset']+len(value['rows'])} of {value['total_rows']}"
                if value['rows'] else 'No retained records to display')
        self.summary.set(f"{state} · {queue['queued_here']} waiting here · {queue['tombstones']} compact receipts\n"
                         f"History {history['events']}/{history['limit']} events · {history['payload_bytes']:,} bytes · {region}")
        for i,row in enumerate(value['rows']):
            what=row.get('profile',row['kind']).title()
            identifier=(row.get('application_id') or row.get('worker_id') or row.get('entry_id') or '')[-10:]
            if row['kind']=='context':identifier=f"v{row['revision']}"
            self.table.insert('','end',iid=str(i),values=(what,GUIDE[row['status']][0],identifier))
        if value['rows']:
            self.table.selection_set('0');self.table.focus('0');self.select()
        else:self.hint.set('Only retained queue rows, saved context, edit and reviewer evidence appear here.')
        self.controls()

    def _details(self,text):
        self.detail.configure(state='normal');self.detail.delete('1.0','end')
        self.detail.insert('1.0',text);self.detail.configure(state='disabled')

    def selected(self):
        keys=self.table.selection()
        return self.page['rows'][int(keys[0])] if keys and self.page else None

    def select(self,_event=None):
        if not self.current():return
        row=self.selected()
        if row:
            self.hint.set(GUIDE[row['status']][1])
            self.goto.configure(text='Show '+_destination(row))
            self._details(json.dumps(row,indent=2,ensure_ascii=False))
        self.controls()

    def navigate(self):
        if not self.current() or self.host.pending:return
        row=self.selected()
        if not row:return
        target=_destination(row)
        host=self.host
        self.destroy()
        if target=='Reviewers button':
            host.reviewers_button.focus_set()
        else:
            view={'History tab':host.history,'Saved context tab':host.context_editor,'Message tab':host.composer}[target]
            host.tabs.select(view)
        host.status.set(GUIDE[row['status']][1])

    def locate(self):
        if not self.current() or self.host.pending:return
        link=(self.selected() or {}).get('history_link')
        if not link or self.host.history.key!=self.key:return
        host=self.host
        if host.history.locate(link):
            self.destroy()
            host.tabs.select(host.history)

    def destroy(self):
        if self.closed:return
        self.closed=True
        if self.host.recovery_view is self:self.host.recovery_view=None
        super().destroy()
