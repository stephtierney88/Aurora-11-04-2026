"""Receipt-backed recovery window; the runtime owns storage, tasks and adoption."""
import json
import uuid
import tkinter as tk
from tkinter import ttk, filedialog

from aurora_readback_operator import COMMAND, SCHEMA, encode_request
from aurora_readback_store import SCOPE_FIELDS
from aurora_recovery_panel import RecoveryReceiptClient
from aurora_panel_layout import FlowBar, FocusViewport, fit_popout_window
from aurora_transcript_detail import TranscriptDetail


def result_from_receipt(receipt,expected_action=None):
    rows=[r for r in receipt.get('memory_command_results',[]) if isinstance(r,dict) and r.get('command')==COMMAND]
    if receipt.get('terminal') is not True or len(rows)!=1 or rows[0].get('recovery_schema')!=SCHEMA:
        raise ValueError(receipt.get('reason') or 'Exact terminal recovery receipt unavailable; outcome unknown. Refresh before another action.')
    result=rows[0]
    if result.get('success') is not True:raise ValueError(result.get('reason') or 'Recovery outcome uncertain. Inspect retained evidence; no automatic retry.')
    value=result.get('readback'); action=result.get('action')
    if (expected_action is not None and action!=expected_action or type(value) is not dict
            or len(json.dumps(value,ensure_ascii=True))>256*1024):raise ValueError('Incomplete or mismatched recovery receipt. Refresh; no automatic retry.')
    required={'status':('session_id','task','live_rows'), 'open':('session_id','task','live_rows'),
        'close':('session_id','task','live_rows'),'list':('offset','total','rows','next_offset'),
        'inspect':('record','provenance','recorded_at'),'preview':('ticket','fits','target'),
        'save_preview':('version','provenance'),'save':('status',),'adopt':('status',)}
    if action not in required or any(k not in value for k in required[action]):raise ValueError('Incomplete recovery receipt; refresh status.')
    if action in ('status','open','close'):
        if type(value['task']) is not dict or type(value['live_rows']) is not list or len(value['live_rows'])>10 or any(
            type(r) is not dict or any(k not in r for k in ('record_id','task_id','phase')) for r in value['live_rows']):
            raise ValueError('Incomplete runtime selection; refresh status.')
    if action=='list' and (type(value['rows']) is not list or len(value['rows'])>10 or any(type(r) is not dict or
            any(k not in r for k in ('artifact_id','artifact_sha256','publication')) for r in value['rows'])):
        raise ValueError('Incomplete saved-result list; refresh status.')
    if action=='preview' and (type(value['target']) is not dict or not value['target'].get('task_id') or type(value['fits']) is not bool):
        raise ValueError('Incomplete adoption preview; preview again.')
    return value


def readable(value):
    if 'recovery_feedback' in value:
        return 'RECOVERY FEEDBACK\n'+value['recovery_feedback']+'\n\nThis feedback does not establish a successful new operation. Raw JSON retains the received evidence when available.'
    if 'record' in value and 'provenance' in value:
        row=value['record']; origin=value['provenance']
        return (f"SAVED COMMAND RESULT · {row['status']}\nRecorded delivery: {row['phase']} · Current delivery: unknown\n"
            f"Saved: {value['recorded_at']}\nOriginal task: {origin['task_id']}\nRecord: {origin['record_id']}\n"
            'Coverage: reviewed receipt fields only; not the whole original file or process output.\n\n'+
            json.dumps(row.get('results',{}),ensure_ascii=False,indent=2))
    if 'ticket' in value:
        return (f"ADOPTION PREVIEW\nTarget task: {value['target']['task_id']}\n"
            f"Recorded delivery: {value['recorded_delivery_phase']} · Current delivery: unknown\n"
            f"Fits current limits: {value['fits']} · Payload: {value['payload_chars']} characters\n"
            'Tokens are counted when an actual request is built.\nNo inference starts. No action is replayed.\n'
            'Use the acknowledgement control, then Adopt. Changes to the task or queue require a fresh preview.')
    if 'status' in value:
        status=value['status']
        explanation={
            'adopted':'Historical result is available to a later eligible request. This does not prove model delivery.',
            'duplicate_target':'This artifact already has recovery evidence for the target. No second adoption was performed.',
            'duplicate_terminal':'Existing completion evidence returned. No new operation was performed.',
            'stored':'Exact receipt copy stored. Saving does not queue delivery.',
        }.get(status,'Inspect the retained evidence below. This status does not prove model delivery.')
        return f'RECOVERY RESULT · {status}\n{explanation}\nNo inference starts. No original action is replayed.\n\n'+json.dumps(value,ensure_ascii=False,indent=2)
    return json.dumps(value,ensure_ascii=False,indent=2)


class ReadbackRecoveryPane(ttk.Frame):
    def __init__(self,parent,app,root,*,client=None):
        super().__init__(parent,padding=12)
        self.client=client or RecoveryReceiptClient(root,app.send_raw)
        self.state={}; self.saved={}; self.live={}; self.page={}; self.draft=None; self.save_draft=None
        self.closed=False; self.operation=''; self.offset=0
        self.selection_generation=0; self.request_generation=None
        self.status=tk.StringVar(value='Refresh runtime status to begin. Recovery does not start inference.')
        self.identity=tk.StringVar(value='No runtime or store selected.')
        self.ack=tk.BooleanVar(value=False)
        self.fields={k:tk.StringVar() for k in ('root',*SCOPE_FIELDS)}
        ttk.Label(self,text='Saved command results',font=('Segoe UI',16,'bold')).pack(anchor='w')
        self.label(variable=self.identity)
        self.label('Inspect historical results, or deliberately copy one into a current task. Closing this viewer does not undo submitted work or close the runtime-owned store.')
        bar=FlowBar(self);bar.pack(fill='x',pady=6)
        self.buttons={}
        self.button(bar,'refresh','Refresh runtime',self.refresh)
        self.button(bar,'close_store','Close store',lambda:self.send('close',**self.ids()))
        self.button(bar,'show_result','Show result',self.show_result)
        self.tabs=ttk.Notebook(self);self.tabs.pack(fill='both',expand=True)
        self.saved_tab=ttk.Frame(self.tabs,padding=8); self.live_tab=ttk.Frame(self.tabs,padding=8); self.store_tab=ttk.Frame(self.tabs,padding=8)
        for page,name in ((self.saved_tab,'Saved results'),(self.live_tab,'Save current result'),(self.store_tab,'Store setup')):self.tabs.add(page,text=name)
        self.saved_tree=self.tree(self.saved_tab,('id','state'),('Saved artifact','Publication'))
        self.saved_tree.bind('<<TreeviewSelect>>',lambda _e:self.invalidate())
        actions=FlowBar(self.saved_tab);actions.pack(fill='x',pady=6)
        self.button(actions,'previous','Previous',lambda:self.list_saved(max(0,self.offset-10)))
        self.button(actions,'next','Next',lambda:self.list_saved(self.page.get('next_offset',0)))
        self.button(actions,'inspect','Inspect selected',self.inspect)
        self.button(actions,'preview','Preview for current task',self.preview)
        self.acknowledge=ttk.Checkbutton(self.saved_tab,text='Acknowledge unknown prior delivery',variable=self.ack,command=self.controls)
        self.acknowledge.pack(anchor='w',pady=4)
        self.label('Adoption needs a running bounded task with reviewed readbacks. It never creates a task or turns inference on.',parent=self.saved_tab)
        actions=FlowBar(self.saved_tab);actions.pack(fill='x')
        self.button(actions,'adopt','Adopt into selected task',self.adopt)
        self.live_tree=self.tree(self.live_tab,('id','state'),('Current record','Recorded delivery'))
        self.live_tree.bind('<<TreeviewSelect>>',lambda _e:self.invalidate())
        actions=FlowBar(self.live_tab);actions.pack(fill='x',pady=6)
        self.button(actions,'save_preview','Preview save',self.preview_save)
        self.button(actions,'save','Save reviewed copy',self.save)
        self.label('Shows the ten latest retained original receipts. Saving preserves this exact revision; it does not queue delivery.',parent=self.live_tab)
        self.entries={}
        for key in self.fields:
            self.label('Dedicated folder (new child folder or an existing recovery store)' if key=='root' else key.replace('_',' ').title(),parent=self.store_tab)
            row=ttk.Frame(self.store_tab);row.pack(fill='x',pady=(1,4))
            entry=ttk.Entry(row,textvariable=self.fields[key]);entry.pack(side='left',fill='x',expand=True);self.entries[key]=entry
            if key=='root':ttk.Button(row,text='Choose…',command=self.choose).pack(side='right')
        self.label('Scope labels must match an existing store. Use a new child path to create one; unrelated folders are rejected.',parent=self.store_tab)
        actions=FlowBar(self.store_tab);actions.pack(fill='x',pady=4)
        self.button(actions,'open','Open selected store',self.open_store)
        self.label(variable=self.status)
        self.detail=TranscriptDetail(self,readable_formatter=readable);self.detail.pack(fill='both',expand=True,pady=6)
        self.traces=[(v,v.trace_add('write',lambda *_:self.controls())) for v in self.fields.values()]
        self.bind('<Destroy>',self.destroyed,add='+');self.after_id=self.after(150,self.poll)
        self.controls()

    def label(self,text=None,variable=None,parent=None):
        label=ttk.Label(parent or self,text=text,textvariable=variable,justify='left');label.pack(fill='x',pady=3)
        label.bind('<Configure>',lambda e:label.configure(wraplength=max(100,e.width-8)))

    def button(self,parent,key,text,command):
        self.buttons[key]=parent.add(ttk.Button(parent,text=text,command=command))

    def tree(self,parent,cols,headings):
        frame=ttk.Frame(parent);frame.pack(fill='both',expand=True)
        tree=ttk.Treeview(frame,columns=cols,show='headings',selectmode='browse',height=4)
        for col,title in zip(cols,headings):tree.heading(col,text=title);tree.column(col,width=150,minwidth=70,stretch=True)
        y=ttk.Scrollbar(frame,command=tree.yview);x=ttk.Scrollbar(frame,orient='horizontal',command=tree.xview)
        tree.configure(yscrollcommand=y.set,xscrollcommand=x.set);y.pack(side='right',fill='y');x.pack(side='bottom',fill='x');tree.pack(fill='both',expand=True)
        return tree

    def ids(self):return {k:self.state[k] for k in ('session_id','owner_id')}
    def selected(self,tree,rows):return rows.get(tree.selection()[0]) if tree.selection() else None

    def invalidate(self):
        self.selection_generation+=1
        self.draft=None;self.save_draft=None;self.ack.set(False);self.controls()

    def controls(self):
        idle=not self.closed and not self.client.pending; opened=bool(self.state.get('owner_id'))
        row=self.selected(self.saved_tree,self.saved)
        known=bool(row and row.get('artifact_sha256'))
        task=self.state.get('task') or {}; eligible=task.get('status')=='running' and self.state.get('bounded') and self.state.get('reviewed')
        values=dict(refresh=idle,close_store=idle and opened,show_result=idle and bool(self.detail.value),open=idle and not opened and bool(self.state.get('session_id')) and all(v.get().strip() for v in self.fields.values()),
            previous=idle and opened and self.offset>0,next=idle and opened and self.page.get('next_offset') is not None,
            inspect=idle and opened and known,preview=idle and opened and known and eligible,
            adopt=idle and bool(self.draft and self.draft.get('fits')) and self.ack.get(),
            save_preview=idle and opened and bool(self.live_tree.selection()),save=idle and self.save_draft is not None)
        for k,b in self.buttons.items():b.configure(state='normal' if values[k] else 'disabled')
        for entry in self.entries.values():entry.configure(state='normal' if idle and not opened else 'disabled')
        self.acknowledge.configure(state='normal' if idle and self.draft else 'disabled')

    def send(self,action,**fields):
        if self.closed or self.client.pending:return
        try:self.client.start(encode_request(action,**fields))
        except Exception as error:self.status.set(str(error));self.invalidate();return
        self.operation=action;self.request_generation=self.selection_generation
        self.request_focus=self.current_focus()
        self.status.set('Waiting for runtime receipt… No automatic retry.');self.controls()

    def refresh(self):self.invalidate();self.send('status')
    def list_saved(self,offset=0):self.invalidate();self.offset=offset;self.send('list',**self.ids(),offset=offset)
    def choose(self):
        if self.client.pending or self.state.get('owner_id'):return
        path=filedialog.askdirectory(parent=self.winfo_toplevel(),title='Choose existing recovery store (or edit path to a new child folder)')
        if path:self.fields['root'].set(path)
    def open_store(self):self.send('open',session_id=self.state['session_id'],root=self.fields['root'].get(),scope={k:self.fields[k].get() for k in SCOPE_FIELDS})
    def artifact_fields(self):
        row=self.selected(self.saved_tree,self.saved)
        return {k:row[k] for k in ('artifact_id','artifact_sha256')}
    def inspect(self):self.send('inspect',**self.ids(),**self.artifact_fields())
    def preview(self):self.invalidate();self.send('preview',**self.ids(),**self.artifact_fields(),task_id=self.state['task']['task_id'])
    def adopt(self):
        if self.draft and self.ack.get():
            ticket=self.draft['ticket'];self.invalidate()
            self.send('adopt',**self.ids(),ticket=ticket,operation_id=uuid.uuid4().hex,acknowledge_delivery_unknown=True)
    def preview_save(self):
        row=self.selected(self.live_tree,self.live);self.invalidate()
        self.send('save_preview',**self.ids(),task_id=row['task_id'],record_id=row['record_id'])
    def save(self):
        if self.save_draft:
            p=self.save_draft;self.invalidate();self.send('save',**self.ids(),task_id=p['provenance']['task_id'],record_id=p['provenance']['record_id'],expected_version=p['version'])

    def accept(self,receipt):
        if self.closed:return
        if self.request_generation!=self.selection_generation:
            self.status.set('Selection changed while waiting. The previous response cannot enable this selection. Refresh or preview again; submitted work was not cancelled.')
            self.invalidate();return
        try:value=result_from_receipt(receipt,self.operation)
        except (ValueError,KeyError,TypeError) as error:
            self.feedback(str(error),receipt);self.invalidate();self.focus_result();return
        self.detail.show(value)
        action=self.operation
        if action in ('status','open','close'):
            self.invalidate();self.state=value;self.saved={};self.page={};self.saved_tree.delete(*self.saved_tree.get_children())
            self.live={r['record_id']:r for r in value['live_rows']};self.live_tree.delete(*self.live_tree.get_children())
            for key,row in self.live.items():self.live_tree.insert('', 'end',iid=key,values=(key,row['phase']))
            task=value['task'];self.identity.set(f"Runtime: {value['session_id']}\nStore: {value.get('root') or 'none'}\nScope: {json.dumps(value.get('scope'),ensure_ascii=False)}\nCurrent task: {task.get('task_id') or 'none'} · {task.get('status') or 'inactive'}")
            if not value.get('owner_id'):self.tabs.select(self.store_tab)
            else:self.tabs.select(self.saved_tab);self.list_saved();return
        elif action=='list':
            self.page=value;self.saved={r['artifact_id']:r for r in value['rows']};self.saved_tree.delete(*self.saved_tree.get_children())
            for key,row in self.saved.items():self.saved_tree.insert('', 'end',iid=key,values=(key,row['publication']))
        elif action=='preview':self.draft=value;self.ack.set(False)
        elif action=='save_preview':self.save_draft=value
        self.status.set({'list':f"{len(self.saved)} saved results shown. Availability is verified when inspected.",
            'preview':'Preview ready. Acknowledge unknown delivery before adopting.',
            'save_preview':'Exact save preview ready. Save is a separate action.',
            'save':'Save receipt received. Refresh to inspect the catalogue.',
            'adopt':'Adoption receipt received. Inspect status below; no inference was started.'}.get(action,'Receipt received. Inspect the evidence below.'))
        self.controls()
        self.focus_result()

    def show_result(self):
        """Reveal already received evidence; this never sends or adopts anything."""
        if not self.closed and self.detail.value:self.detail.text.focus_set()

    def focus_result(self):
        """Follow a deliberate action only while focus still belongs to its button."""
        key={'inspect':'inspect','preview':'preview','save_preview':'save_preview','save':'save','adopt':'adopt'}.get(self.operation)
        button=self.buttons.get(key)
        if button is not None and getattr(self,'request_focus',None) is button and self.current_focus() is button:
            self.show_result()

    def current_focus(self):
        """Tcl-owned popdowns have no Python widget; treat their focus as elsewhere."""
        try:return self.focus_get()
        except (KeyError,tk.TclError):return None

    def feedback(self,message,receipt=None):
        """Replace obsolete success/preview text while retaining bounded raw evidence."""
        value=dict(recovery_feedback=message)
        if isinstance(receipt,dict) and len(json.dumps(receipt,ensure_ascii=True))<=256*1024:
            value['receipt']=receipt
        self.status.set(message);self.detail.show(value)

    def poll(self):
        if self.closed:return
        # Manual refresh/test polling must not accumulate independent timer chains.
        if self.after_id is not None:self.after_cancel(self.after_id)
        self.after_id=None
        try:
            receipt=self.client.poll()
            if receipt is not None:self.accept(receipt)
        except Exception:
            self.status.set('Recovery feedback unavailable; outcome unknown. Refresh and inspect retained evidence. No automatic retry.')
            self.invalidate()
        finally:
            if not self.closed:
                self.controls();self.after_id=self.after(150,self.poll)

    def destroyed(self,event):
        if event.widget is not self:return
        self.closed=True
        if self.after_id is not None:self.after_cancel(self.after_id)
        for v,trace in self.traces:v.trace_remove('write',trace)


def open_readback_recovery(app,root):
    old=getattr(app,'_readback_recovery_window',None)
    if old is not None and old.winfo_exists():old.lift();return old
    window=tk.Toplevel(app);window.title('Aurora · Saved command results');fit_popout_window(window,850,800,app)
    viewport=FocusViewport(window,padding=0);viewport.pack(fill='both',expand=True)
    pane=ReadbackRecoveryPane(viewport.inner,app,root);pane.pack(fill='both',expand=True)
    window.pane=pane;window.viewport=viewport;app._readback_recovery_window=window
    window.bind('<Escape>',lambda _e:window.destroy())
    def wheel(event):
        if viewport.contains(event.widget) and not isinstance(event.widget,(tk.Text,ttk.Treeview)) and event.delta:
            viewport.canvas.yview_scroll(-int(event.delta/120) or (-1 if event.delta>0 else 1),'units');return 'break'
    window.bind('<MouseWheel>',wheel,add='+')
    return window
