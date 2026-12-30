"""Temporary reviewer windows, bound to one parent and one controller session."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import time
import tkinter as tk
from tkinter import ttk
import uuid

from aurora_chat_reader_policy import LIMITS
from aurora_chat_reviewer_material_panel import MaterialPicker, label, table, textbox, write, enable, exact_excerpt
from aurora_chat_worker_material import PROFILE, SCHEMA, WORKER_ID, worker_spec
from aurora_chat_reviewer_handoff import ACTIONS as HANDOFF_ACTIONS
from aurora_chat_operator import encode_request
from aurora_execution_history import canonical
from aurora_input_recovery import is_digest
from aurora_panel_layout import FlowBar, FocusViewport
from aurora_recovery_panel import RecoveryReceiptClient

ROUTES = {'API':'api_key','Subscription':'openai_chatgpt'}
LIMIT_LABELS = dict(metadata_events='Events per read',excerpt_chars='Characters per excerpt',
                    tool_calls='History reads',model_requests='Model requests',
                    deadline_seconds='Run seconds',result_bytes='Result bytes')
HELP = dict(
    preparation_unconfirmed='Setup was interrupted. Sync only if the original receipts exist.',
    queued='Queued. Choose Run to start a review using the displayed route.',
    held='The controller restarted before Run. Requeue to keep the same task and expiry.',
    running='Running. Stop affects only this review.',
    stop_requested='Stop requested. Wait for the transport to finish.',
    draining='The request is draining. Refresh to check when it is safe to close.',
    expired='Eligibility expired. Stop any queued input before closing.',
    clock_held='The clock changed. Execution is held. You may stop this review.',
    cancelled='Stopped locally. Remote cancellation is unconfirmed.',
    failed='The review failed. Inspect the evidence before creating another review.',
    uncertain='The attempt is uncertain. No retry or automatic replay is allowed.',
    result_unlinked='The answer was accepted. Sync receipts to repair its link without running again.',
    accepted_result='Answer ready. Reading it leaves the parent Chat unchanged.',
    closed='This reviewer is closed. Its original records are retained.',
)


def route_text(route, source):
    name = {'api_key':'API','openai_chatgpt':'Subscription'}.get(route, 'Unknown')
    origin = {'worker_override':'reviewer override','request_override':'reviewer override',
              'provided_default':'inherited default','chat_override':'parent Chat override',
              'new_chat_default':'new Chat default'}.get(source,'unconfirmed')
    return f'{name} ({origin})'


def policy_text(policy):
    v = policy['limits']
    return (f"{v['model_requests']} model request{'s' if v['model_requests'] != 1 else ''} · "
            f"{v['tool_calls']} history read{'s' if v['tool_calls'] != 1 else ''} · {v['deadline_seconds']} s per run\n"
            f"{v['metadata_events']} events per page · {v['excerpt_chars']} chars per excerpt · {v['result_bytes']} total result bytes")


def preview_text(value):
    settings = value['effective']
    auth = settings['auth.mode']
    source = auth['source'] if auth['source']=='request_override' else value['parent_effective']['auth.mode']['source']
    lines = [
        route_text(value['route'],source) + ' · ' + settings['model.text']['value'] + ' · Chat Completions',
        'Account access and remaining quota have not been checked.',
        f"{value['lifetime_seconds']} s from creation · {value['material_bytes']:,} / 16,384 context bytes",
        f"System instructions · {value['instruction_chars']} characters",
        f"Reference data · {len(value['references'])} item{'s' if len(value['references']) != 1 else ''}",
    ]
    lines.extend(f"  {i}. {row['label']} · {row['chars']} chars" for i,row in enumerate(value['references'],1))
    lines.extend((policy_text(value['policy']), 'Only the copied text and this child’s own history are available.'))
    return '\n'.join(lines)


def _validate_row(value, parent, expected=None):
    worker = value.get('worker_id')
    if (value.get('schema')!=SCHEMA or value.get('profile')!=PROFILE or value.get('parent_id')!=parent
            or type(worker) is not str or not WORKER_ID.fullmatch(worker)
            or (expected is not None and worker!=expected) or value.get('status') not in HELP
            or not is_digest(value.get('version')) or not is_digest(value.get('stop_version'))
            or type(value.get('child_id')) is not str
            or any(type(value.get(k)) is not bool for k in ('can_run','can_stop','can_sync','can_close','can_requeue'))
            or value.get('parent_injection') is not False or value.get('automatic_dispatch') is not False):
        raise ValueError('The receipt does not match this reviewer. Refresh the list.')
    return deepcopy(value)


class ReviewerWindow(tk.Toplevel):
    """A non-modal view with independent receipt polling for Run and exact Stop."""
    def __init__(self, host, parent_id, *, client=None, stop_client=None):
        super().__init__(host)
        self.host = host
        self.parent_id = parent_id
        self.scope = {key:host.owner[key] for key in ('session_id','owner_id')}
        self.source_scope = dict(catalog_id=host.owner['catalog_id'],chat_id=parent_id)
        self.client = client or RecoveryReceiptClient(host.client.root,host.app.send_raw)
        self.stop_client = stop_client or RecoveryReceiptClient(host.client.root,host.app.send_raw)
        self.pending = self.stopping = self._timer = None
        self.closed = self.created = False
        self.request_id = 'review-'+uuid.uuid4().hex
        self.ticket = self.selected = self.answer = None
        self.unconfirmed = None
        self.offset = self.total = 0
        self.rows = {}
        self._traces = []
        self.title('Temporary reviewers')
        self.transient(host.winfo_toplevel())
        self.geometry(f"{min(760,self.winfo_screenwidth()-50)}x{min(770,self.winfo_screenheight()-90)}")
        self.minsize(440,510)
        self.bind('<Escape>',self.dismiss)
        self.bind('<Destroy>',self._destroyed,add='+')
        frame = ttk.Frame(self,padding=12)
        frame.pack(fill='both',expand=True)
        row = host.rows.get(parent_id,{})
        name = (row.get('metadata') or {}).get('title',parent_id)
        label(frame,text=f"Parent Chat · {name[:60]} · {parent_id[-8:]}",style='CardTitle.TLabel')
        self.status = tk.StringVar(value='Create queues one review. Only Run contacts a model.')
        label(frame,textvariable=self.status)
        self.tabs=ttk.Notebook(frame)
        self.tabs.pack(fill='both',expand=True,pady=(6,0))
        self.setup=FocusViewport(self.tabs,padding=10)
        self.tabs.add(self.setup,text='New review')
        self.selection=tk.StringVar(value='No saved context  ·  0 excerpts')
        self.material=MaterialPicker(self.tabs,self)
        self.tabs.add(self.material,text='Choose text')
        self.reviews=FocusViewport(self.tabs,padding=10)
        self.tabs.add(self.reviews,text='Reviews')
        self._setup_form(self.setup.inner)
        self._review_form(self.reviews.inner)
        self.tabs.bind('<<NotebookTabChanged>>',self._tab_changed)
        self.bind('<Control-Return>',self._shortcut)
        self.controls()

    def _setup_form(self, parent):
        self.name=tk.StringVar(value='Temporary reviewer')
        label(parent,text='Reviewer name')
        self.name_entry=ttk.Entry(parent,textvariable=self.name)
        self.name_entry.pack(fill='x')
        label(parent,text='What should this reviewer check?')
        self.objective=textbox(parent,4,writable=True)
        self.objective.bind('<<Modified>>',self._objective_changed)
        self.objective.bind('<Control-Return>',self._shortcut)
        self.objective.edit_modified(False)
        label(parent,textvariable=self.selection)
        choices=FlowBar(parent)
        choices.pack(fill='x')
        self.choose_button=choices.add(ttk.Button(choices,text='Choose text…',command=lambda:self.tabs.select(self.material)))
        self.clear_material=choices.add(ttk.Button(choices,text='Clear selection',command=self.material.clear))
        self.route=tk.StringVar(value='Inherit')
        self.transport=tk.StringVar(value='Inherit')
        self.lifetime=tk.StringVar(value='900')
        options=ttk.Frame(parent)
        options.pack(fill='x',pady=(8,3))
        options.columnconfigure(1,weight=1)
        self.fields=[]
        for i,(name,var,values) in enumerate((
                ('Billing',self.route,('Inherit','Subscription','API')),
                ('Transport',self.transport,('Inherit','Chat Completions')),
                ('Lifetime in seconds',self.lifetime,None))):
            ttk.Label(options,text=name).grid(row=i,column=0,sticky='w',padx=(0,8),pady=2)
            widget=(ttk.Combobox(options,textvariable=var,values=values,state='readonly',width=17) if values
                    else ttk.Entry(options,textvariable=var,width=12))
            widget.grid(row=i,column=1,sticky='ew',pady=2)
            self.fields.append(widget)
        self.limits={k:tk.StringVar(value=str(v)) for k,v in LIMITS.items()}
        self.advanced=tk.BooleanVar(value=False)
        self.limits_button=ttk.Checkbutton(parent,text='Lower the reader limits',variable=self.advanced,
                                           command=self._toggle_limits)
        self.limits_button.pack(anchor='w',pady=(3,0))
        self.limit_box=ttk.Frame(parent)
        self.limit_box.columnconfigure(1,weight=1)
        for i,(key,var) in enumerate(self.limits.items()):
            ttk.Label(self.limit_box,text=LIMIT_LABELS[key]).grid(row=i,column=0,sticky='w')
            ttk.Entry(self.limit_box,textvariable=var,width=10).grid(row=i,column=1,sticky='ew',padx=6,pady=2)
            ttk.Label(self.limit_box,text=f'≤ {LIMITS[key]}').grid(row=i,column=2,sticky='w')
        self.approval=FlowBar(parent)
        self.approval.pack(fill='x',pady=(7,3))
        self.preview_button=self.approval.add(ttk.Button(self.approval,text='Preview',command=self.preview))
        self.create_button=self.approval.add(ttk.Button(self.approval,text='Create & queue',command=self.create))
        self.new_button=self.approval.add(ttk.Button(self.approval,text='Start another',command=self.reset))
        self.preview_output=textbox(parent,8)
        write(self.preview_output,'Preview the copied text, route and limits before creating a child Chat.\nNo parent history is shared automatically.')
        for variable in (self.name,self.route,self.transport,self.lifetime,self.advanced,*self.limits.values()):
            self._traces.append((variable,variable.trace_add('write',self.changed)))

    def _review_form(self, parent):
        bar=FlowBar(parent)
        bar.pack(fill='x')
        self.refresh_button=bar.add(ttk.Button(bar,text='Refresh reviews',command=self.refresh))
        self.back=bar.add(ttk.Button(bar,text='Previous page',command=lambda:self.refresh(max(0,self.offset-10))))
        self.more=bar.add(ttk.Button(bar,text='Next page',command=lambda:self.refresh(self.offset+10)))
        self.page_text=tk.StringVar(value='Refresh reviews to list this Chat’s reviewers.')
        label(parent,textvariable=self.page_text)
        self.tree=table(parent,[('title','Reviewer',190),('state','Status',142),('route','Billing',104)])
        self.tree.bind('<<TreeviewSelect>>',self.select)
        self.tree.bind('<Return>',lambda _:self.inspect())
        self.summary=tk.StringVar(value='Select a reviewer to see its scope and status.')
        label(parent,textvariable=self.summary)
        self.actions=FlowBar(parent)
        self.actions.pack(fill='x',pady=4)
        for attr,text,fn in (
                ('inspect_button','Check status',self.inspect),('run_button','Run',self.run),
                ('stop_button','Stop',self.stop),('requeue_button','Requeue held',lambda:self.act('requeue_reviewer')),
                ('sync_button','Sync receipts',lambda:self.act('sync_reviewer')),
                ('close_button','Close reviewer',lambda:self.act('close_reviewer'))):
            setattr(self,attr,self.actions.add(ttk.Button(self.actions,text=text,command=fn)))
        reads=FlowBar(parent)
        reads.pack(fill='x',pady=3)
        self.read_button=reads.add(ttk.Button(reads,text='Read answer',command=lambda:self.read(0)))
        self.earlier=reads.add(ttk.Button(reads,text='Earlier',command=lambda:self.read(max(0,self.answer['offset']-2048))))
        self.later=reads.add(ttk.Button(reads,text='More',command=lambda:self.read(self.answer['offset']+2048)))
        self.evidence=reads.add(ttk.Button(reads,text='Show receipts',command=self.show_receipts))
        self.output=textbox(parent,11)
        label(parent,text='Reading keeps this answer separate from the parent Chat. Closing this window leaves the review running.')
        self.handoff=None
        if 'reviewer_result_handoff' in self.host.owner.get('capabilities',[]):
            from aurora_chat_reviewer_handoff_panel import ReviewerHandoff
            self.handoff=ReviewerHandoff(self,parent)

    def _tab_changed(self, _event=None):
        if self.tabs.select()==str(self.reviews) and not self.rows and not self.pending:
            self.refresh()

    def _shortcut(self,_event):
        if self.tabs.select()==str(self.setup) and self.preview_button.instate(['!disabled']):self.preview()
        return 'break'

    def _toggle_limits(self):
        if self.advanced.get():self.limit_box.pack(fill='x',before=self.approval,pady=4)
        else:self.limit_box.pack_forget()

    def _objective_changed(self,_event=None):
        if self.objective.edit_modified():
            self.objective.edit_modified(False)
            self.changed()

    def changed(self,*_):
        if self.closed:return
        if self.ticket:
            self.ticket=None
            write(self.preview_output,'Selection or settings changed. Preview again.')
        self.controls()

    def current(self):
        owner=self.host.owner or {}
        return (not self.closed and not self.host._closed and not owner.get('owner_faulted')
                and self.source_scope['catalog_id']==owner.get('catalog_id')
                and all(owner.get(k)==v for k,v in self.scope.items())
                and 'temporary_reviewer_run' in owner.get('capabilities',[]))

    def controls(self):
        if self.closed or not hasattr(self,'output'):return
        usable=self.current()
        idle=usable and not self.pending and not self.stopping
        fresh=idle and not self.created
        locked = self.created or bool(self.pending and self.pending['action']=='create_reviewer')
        enable(self.name_entry,not locked)
        enable(self.limits_button,not locked)
        for widget in (*self.fields,*self.limit_box.winfo_children()):
            if isinstance(widget,ttk.Entry):enable(widget,not locked)
        self.objective.configure(state='disabled' if locked else 'normal')
        self.material.controls(fresh)
        enable(self.choose_button,fresh)
        enable(self.clear_material,fresh and (self.material.snapshot or self.material.excerpts))
        enable(self.preview_button,fresh and self.objective.get('1.0','end-1c').strip())
        enable(self.create_button,fresh and self.ticket)
        enable(self.new_button,idle and self.created)
        enable(self.refresh_button,idle)
        enable(self.back,idle and self.offset>0)
        enable(self.more,idle and self.offset+10<self.total)
        selected=self.selected or {}
        running=self.pending and self.pending['action']=='run_reviewer'
        enable(self.inspect_button,idle and selected)
        enable(self.stop_button,usable and not self.stopping and (running or (idle and selected.get('can_stop'))))
        for button,key in ((self.run_button,'can_run'),(self.requeue_button,'can_requeue'),(self.sync_button,'can_sync'),
                           (self.close_button,'can_close'),(self.read_button,'result_reference')):
            enable(button,idle and selected.get(key))
        enable(self.earlier,idle and self.answer and self.answer['omitted_before'])
        enable(self.later,idle and self.answer and self.answer['omitted_after'])
        enable(self.evidence,idle and selected)
        if self.handoff is not None:self.handoff.controls(idle)
        if not usable:self.status.set('Controller changed. Reopen Reviewers from the current Chat.')

    def show_setup(self):
        self.tabs.select(self.setup)

    def reset(self):
        if self.pending or not self.created:return
        self.request_id='review-'+uuid.uuid4().hex
        self.ticket=None
        self.created=False
        self.unconfirmed=None
        self.controls()
        self.objective.delete('1.0','end')
        self.objective.edit_reset()
        self.name.set('Temporary reviewer')
        self.route.set('Inherit')
        self.transport.set('Inherit')
        self.lifetime.set('900')
        self.advanced.set(False)
        self._toggle_limits()
        for k,v in self.limits.items():v.set(str(LIMITS[k]))
        self.material.clear()
        self.show_setup()
        self.status.set('Ready for a new objective. No material selected.')
        write(self.preview_output,'Preview before creating another review.')
        self.objective.focus_set()
        self.controls()

    def spec(self):
        try:
            lifetime=int(self.lifetime.get())
            limits={k:int(v.get()) for k,v in self.limits.items()} if self.advanced.get() else {}
        except ValueError as exc:
            raise ValueError('Lifetime and limits must be whole numbers.') from exc
        overrides={}
        if self.route.get()!='Inherit':overrides['auth.mode']=ROUTES[self.route.get()]
        if self.transport.get()=='Chat Completions':overrides['model.transport']='chat_completions'
        snapshot=self.material.snapshot
        return worker_spec(client_id='reviewer-gui',request_id=self.request_id,title=self.name.get(),
            objective=self.objective.get('1.0','end-1c'),context_reference=snapshot['reference'] if snapshot else None,
            excerpts=self.material.ranges(),overrides=overrides,limits=limits,lifetime_seconds=lifetime)

    def preview(self):
        if self.pending or self.created:return
        try:spec=self.spec()
        except (ValueError,KeyError) as exc:
            self.status.set(str(exc))
            return
        self.ticket=None
        self.submit('preview_reviewer',spec=spec)

    def create(self):
        if self.pending or self.created or not self.ticket:return
        try:
            if (canonical(self.spec())!=canonical(self.ticket['spec'])
                    or time.monotonic()>=self.ticket['expires']):
                raise ValueError('The selection or preview changed. Preview again.')
        except (ValueError,KeyError) as exc:
            self.changed()
            self.status.set(str(exc))
            return
        self.submit('create_reviewer',spec=self.ticket['spec'],review_sha256=self.ticket['review'])

    def refresh(self, offset=0):
        self.submit('reviewers',offset=offset,limit=10)

    def inspect(self):
        if self.selected:self.submit('reviewer_status',worker_id=self.selected['worker_id'])

    def act(self, action, **kwargs):
        row=self.selected
        if row:self.submit(action,worker_id=row['worker_id'],version=row['version'],**kwargs)

    def run(self):
        if self.selected and self.selected['can_run']:self.act('run_reviewer',timeout=60)

    def stop(self):
        if self.stopping:return
        if self.pending:
            if self.pending['action']!='run_reviewer':return
            args=self.pending['fields']
            self.submit('stop_reviewer',_interrupt=True,worker_id=args['worker_id'],version=args['version'])
        elif self.selected and self.selected['can_stop']:
            self.submit('stop_reviewer',worker_id=self.selected['worker_id'],version=self.selected['stop_version'])

    def read(self, offset):
        if self.selected and self.selected.get('result_reference'):
            self.act('read_reviewer_result',offset=offset,limit=2048)

    def show_receipts(self):
        if self.selected:
            self.answer=None
            write(self.output,json.dumps(self.selected,indent=2,ensure_ascii=False))
            self.controls()

    def submit(self,action,_interrupt=False,**fields):
        if self.closed or self.stopping or (self.pending and not _interrupt):return False
        if not self.current() or not self.host.available():
            self.status.set('Controller unavailable. Refresh Chat status before trying again.')
            return False
        if _interrupt and (not self.pending or self.pending['action']!='run_reviewer'):return False
        client = self.stop_client if _interrupt else self.client
        request = dict(action=action,fields=deepcopy(fields),started=time.monotonic())
        if action=='create_reviewer':request['expected_worker']=self.ticket['worker_id']
        if action=='read_reviewer_result':request['result_reference']=deepcopy(self.selected['result_reference'])
        try:
            wire=encode_request(action,**self.scope,chat_id=self.parent_id,**fields)
            client.start(wire,receipt_timeout=140 if action=='run_reviewer' else 45)
        except Exception as error:
            client.pending=None
            self.failed(request, error)
            self.controls()
            return False
        if _interrupt:self.stopping=request
        else:self.pending=request
        if self._timer is None:self._timer=self.after(80,self.poll)
        self.status.set({'run_reviewer':'Running the selected reviewer. Stop remains available.',
                         'stop_reviewer':'Requesting Stop for this review only.',
                         'create_reviewer':'Creating and queueing the reviewer. No model request yet.'}.get(action,'Waiting for the controller…'))
        self.controls()
        return True

    def _readback(self,receipt,request):
        from aurora_chat_workspace_panel import chat_readback
        if request['action']=='run_reviewer':
            # A stopped or uncertain Run returns a typed, non-successful disposition.
            # It must never be presented as a successful model response.
            matches=[r for r in receipt.get('memory_command_results',[]) if r.get('command')=='CHAT_WORKSPACE']
            if len(matches)==1 and receipt.get('terminal') is True:
                row=matches[0]
                view=row.get('readback')
                if (row.get('action')=='run_reviewer' and row.get('success') is False
                        and row.get('schema_version')=='aurora_memory_command_result_v1'
                        and type(view) is dict and view.get('decision')=='rejected'
                        and view.get('result_reference') is None and len(canonical(view))<=65536):
                    return deepcopy(view)
        return chat_readback(receipt,request['action'])

    def poll(self):
        self._timer=None
        if self.closed:return
        for name,client in (('stopping',self.stop_client),('pending',self.client)):
            request=getattr(self,name)
            if not request:continue
            try:
                receipt=client.poll()
                if receipt is None:continue
                setattr(self,name,None)
                if not self.current():continue
                value=self._readback(receipt,request)
                self.receive(request,value)
            except Exception as error:
                client.pending=None
                setattr(self,name,None)
                self.failed(request,error)
        self.controls()
        if self.pending or self.stopping:self._timer=self.after(80,self.poll)

    def failed(self,request,error):
        action=request['action']
        if action in HANDOFF_ACTIONS:
            self.handoff.failed(request)
            return
        if action in ('preview_reviewer','create_reviewer'):
            self.ticket=None
        if action=='create_reviewer':
            self.unconfirmed=request.get('expected_worker')
            self.status.set('Creation unconfirmed. Refresh reviews before another action. '+str(error)[:220])
        elif action in ('run_reviewer','close_reviewer','requeue_reviewer','stop_reviewer','sync_reviewer'):
            self.status.set('Check status before any further action. '+str(error)[:220])
            if self.selected and self.selected['worker_id']==request['fields'].get('worker_id'):
                for flag in ('can_run','can_requeue','can_sync','can_close'):
                    self.selected[flag]=False
                self.rows[self.selected['worker_id']]=deepcopy(self.selected)
        else:
            self.status.set(str(error)[:300] or 'No confirmed receipt. Refresh the original selection.')
        if action in ('reviewers','reviewer_status','read_reviewer_result'):
            self.answer=None
            write(self.output,'Original unavailable or changed. Refresh reviews. No request was retried.')

    def _row(self, value):
        key=value['worker_id']
        self.rows[key]=value
        route={'openai_chatgpt':'Subscription','api_key':'API'}.get(value['route'],'Unknown')
        values=(value.get('title') or 'Interrupted setup',value['status'].replace('_',' '),route)
        if self.tree.exists(key):self.tree.item(key,values=values)
        else:self.tree.insert('','end',iid=key,values=values)

    def select(self, _event=None):
        keys=self.tree.selection()
        if not keys or keys[0] not in self.rows:return
        if self.pending and self.pending['action']=='run_reviewer' and keys[0]!=self.pending['fields']['worker_id']:
            self.tree.selection_set(self.pending['fields']['worker_id'])
            self.status.set('Run is in progress. Stop still targets that exact review.')
            return
        row=self.rows[keys[0]]
        if self.selected and self.selected['worker_id']==keys[0] and self.selected['version']==row['version']:return
        self.display(row)

    def show_recovered(self,value,observed):
        """Present the inspected child without refreshing or opening its siblings."""
        if not self.current() or self.pending or self.stopping:
            raise ValueError('Reviewer controls are busy or changed. Refresh the original selection.')
        row=_validate_row(value,self.parent_id,observed['worker_id'])
        if row['child_id']!=observed['child_id']:raise ValueError('Reviewer child changed.')
        self._row(row)
        self.display(row)
        self.tabs.select(self.reviews)
        self.page_text.set('Located reviewer. Refresh reviews for the complete page.')
        self.status.set(HELP[row['status']])
        self.tree.focus_set()

    def display(self, value):
        self.selected=deepcopy(value)
        self.answer=None
        self.tree.selection_set(value['worker_id'])
        self.tree.focus(value['worker_id'])
        self.tree.see(value['worker_id'])
        when=value.get('expires_at')
        expires=datetime.fromtimestamp(when,timezone.utc).astimezone().strftime('%b %d, %H:%M:%S local') if when else 'Unconfirmed'
        route=route_text(value['route'],value['route_source'])
        refs = '1 reference' if value['reference_count']==1 else f"{value['reference_count']} references"
        self.summary.set(f"{HELP[value['status']]}\n{route} · {value.get('model') or 'model unconfirmed'}\n"
                         f"Eligible until {expires} · {refs} · {value['instruction_chars']} instruction chars")
        policy=policy_text(value['policy']) if value.get('policy') else 'Setup details unavailable.'
        usage=value.get('usage')
        tokens=str(usage['total_tokens'])+' reported tokens' if isinstance(usage,dict) else 'Token usage unknown'
        write(self.output,f"{value.get('title') or 'Temporary reviewer'}\n{policy}\n{tokens}\n\n"
              f"Child Chat {value['child_id']}\nReviewer {value['worker_id']}\n\n"
              'Only selected text is copied. This reviewer has no workspace or desktop tools.')
        self.controls()

    def receive(self,request,value):
        action, fields = request['action'],request['fields']
        if action in HANDOFF_ACTIONS:
            self.handoff.receive(request,value)
            return
        if action in ('read_original','context','history'):
            self.material.receive(action,fields,value)
        elif action=='preview_reviewer':
            if (value.get('parent_id')!=self.parent_id or value.get('profile')!=PROFILE
                    or not WORKER_ID.fullmatch(value['worker_id']) or not is_digest(value['review_sha256'])
                    or value.get('read_only') is not True or value.get('runtime_activation') is not False
                    or canonical(fields['spec'])!=canonical(self.spec())):
                raise ValueError('The draft or source changed during Preview. Preview it again.')
            text=preview_text(value)
            self.ticket=dict(spec=fields['spec'],review=value['review_sha256'],worker_id=value['worker_id'],
                             expires=request['started']+min(300,value['valid_seconds']))
            write(self.preview_output,text)
            self.status.set('Check the preview. Tab to Create & queue when ready. No model request yet.')
            self.setup.reveal(self.preview_output)
            # Repeated Space on Preview must never turn into Create.
            self.preview_button.focus_set()
        elif action=='reviewers':
            if (value.get('parent_id')!=self.parent_id or value.get('offset')!=fields['offset']
                    or type(value.get('entries')) is not list or len(value['entries'])>fields['limit']
                    or type(value.get('total')) is not int or value['total']<len(value['entries'])):
                raise ValueError('Unexpected reviewer list. Refresh the original Chat.')
            entries=[_validate_row(v,self.parent_id) for v in value['entries']]
            if len(set(v['worker_id'] for v in entries))!=len(entries):
                raise ValueError('The reviewer list contains a duplicate identity.')
            prior=self.selected['worker_id'] if self.selected else None
            self.tree.delete(*self.tree.get_children())
            self.rows.clear()
            self.selected=self.answer=None
            self.total,self.offset=value['total'],value['offset']
            for item in entries:self._row(item)
            if entries:
                if self.unconfirmed in self.rows:
                    prior=self.unconfirmed
                    self.unconfirmed=None
                    self.created=True
                    write(self.preview_output,'The existing reviewer was found. No second input was created.')
                self.display(self.rows.get(prior,entries[0]))
                self.page_text.set(f'{self.offset+1}–{self.offset+len(entries)} of {self.total} reviewers')
                self.status.set('Choose a review. Check status to refresh one row.')
            else:
                self.summary.set('Use New review to start a separate reviewer.')
                self.page_text.set('No reviews on this page.')
                self.status.set('No reviewer selected.')
                write(self.output,'')
        elif action=='read_reviewer_result':
            ref=request['result_reference']
            if (not self.selected or self.selected['worker_id']!=fields['worker_id']
                    or self.selected['version']!=fields['version'] or value.get('version')!=fields['version']
                    or value.get('parent_id')!=self.parent_id or value.get('worker_id')!=fields['worker_id']
                    or value.get('result_reference')!=ref or value.get('parent_injection') is not False):
                raise ValueError('The selected answer changed. Choose Read answer again.')
            self.answer=exact_excerpt(value,scope=dict(catalog_id=ref['catalog_id'],chat_id=ref['child_id']),
                                      event=ref['final'],offset=fields['offset'])
            write(self.output,self.answer['text'])
            self.status.set(f"Answer · characters {value['offset']+1}–{value['offset']+len(value['text'])} of {value['total_chars']}. Parent Chat unchanged.")
            self.reviews.reveal(self.output)
        elif action=='stop_reviewer' and value.get('status')=='stop_requested':
            if value.get('worker_id')!=fields['worker_id'] or value.get('parent_id')!=self.parent_id:
                raise ValueError('The Stop receipt belongs to another reviewer.')
            self.status.set('Stop requested. Check status after the active request drains.')
        else:
            expected=request.get('expected_worker',fields.get('worker_id'))
            item=_validate_row(value,self.parent_id,expected)
            if action=='create_reviewer':
                self.created=True
                self.unconfirmed=None
                self.ticket=None
                write(self.preview_output,'Review created. Use Start another for a new objective.')
                self.tabs.select(self.reviews)
                self.page_text.set('New review selected. Refresh reviews to see all entries.')
                if not self.host.pending and self.host.selected==self.parent_id:
                    if self.host.tree.exists(self.parent_id):self.host.tree.item(self.parent_id,open=True)
                    self.host.list_page(self.host.offset)
            self._row(item)
            if (action=='create_reviewer' or not self.selected or self.selected['worker_id']==expected):
                self.display(item)
                self.status.set('Review updated. See the selected row and details below.')
                if action=='create_reviewer':
                    self.status.set('Reviewer created. No request sent.' if item['status']=='queued' else HELP[item['status']])
                    # A held Space or Return cannot advance from Create into a billable Run.
                    self.tree.focus_set()
                elif action=='run_reviewer':self.status.set(HELP[item['status']])
            else:self.status.set('Receipt saved with its original reviewer. Your selection has not changed.')

    def dismiss(self,_event=None):
        self.destroy()
        return 'break'

    def _destroyed(self,event):
        if event.widget is not self or self.closed:return
        self.closed=True
        if self._timer is not None:
            self.after_cancel(self._timer)
            self._timer=None
        for var,key in self._traces:
            var.trace_remove('write',key)
        self.client.pending=self.stop_client.pending=None
        self.pending=self.stopping=None
        if self.host.reviewer_views.get(self.parent_id) is self:
            self.host.reviewer_views.pop(self.parent_id,None)
