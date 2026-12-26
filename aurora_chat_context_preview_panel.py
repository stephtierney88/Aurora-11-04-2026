"""One read-only context window over existing Chat receipt ownership; never Send."""
from copy import deepcopy
import hashlib
import json
import re
import tkinter as tk
from tkinter import ttk
import uuid

from aurora_chat_context import context_reference
from aurora_chat_inputs import checked_plan
from aurora_execution_history import canonical
from aurora_input_recovery import identity_key,is_digest
from aurora_panel_layout import FlowBar,bind_label_wrap

MODES=('Available context','Draft preview','Selected input','Recorded turn')


def summary_text(value):
    if value['action']=='context_request_evidence':
        return ('Recorded turn: '+value.get('phase',value['status'])+'. Request body not recorded. '
            'Original references and local delivery evidence are separate from provider receipt.')
    if value['status']=='blocked':
        return 'Preview unavailable: '+str(value.get('reason','unknown')).replace('_',' ')+'. Use the existing input/profile inspector; nothing is retried.'
    if value['action']=='context_shelf':
        return 'Available and selected context are separate. Eligibility does not mean sent. Whole-snapshot selection stays in Message / results.'
    count=value.get('message_count');size=value.get('runtime_payload_bytes')
    return (f'Runtime assembly: {count} messages · {size} bytes. Provider wire and tokens: unavailable. '
        +('Pending/FIFO constraints: this is a current-state hypothesis. ' if not value.get('fifo_eligible') else '')
        +'Preview does not queue or send; dispatch and Responses checks remain separate.')


class ContextShelfWindow(tk.Toplevel):
    def __init__(self,host,mode='Available context'):
        super().__init__(host);self.host=host;self.c=host.composer;self.key=self.c.key;self.scope=self.c.scope()
        self.closed=False;self.retired=False;self.stale=True;self.epoch=0;self.issued=None
        self.page=None;self.selection=None;self.signature=None;self.offset=0;self.next_offset=None;self.page_offsets=[0]
        self.parts={};self.next_excerpt=None;self.rows={};self.traces=[];self.bindings=[]
        self.title('Chat context shelf / preview');self.transient(host.winfo_toplevel());self.geometry('780x700');self.minsize(440,540)
        frame=ttk.Frame(self,padding=10);frame.pack(fill='both',expand=True)
        title=ttk.Label(frame,text='Context for '+self.key[1],justify='left');title.pack(fill='x');bind_label_wrap(title)
        hint=ttk.Label(frame,text='Read-only inspection. Save, Use inspected context and Send remain in their existing controls.',justify='left');hint.pack(fill='x');bind_label_wrap(hint)
        bar=FlowBar(frame);bar.pack(fill='x',pady=5)
        self.mode=tk.StringVar(value=mode);self.mode_box=bar.add(ttk.Combobox(bar,textvariable=self.mode,values=MODES,state='readonly',width=20))
        self.refresh_button=bar.add(ttk.Button(bar,text='Refresh view',command=self.refresh))
        self.previous_button=bar.add(ttk.Button(bar,text='Previous page',command=lambda:self.page_at(self.page_offsets[self.page_offsets.index(self.offset)-1])))
        self.next_button=bar.add(ttk.Button(bar,text='Next page',command=lambda:self.page_at(self.next_offset)))
        self.close_button=bar.add(ttk.Button(bar,text='Close',command=self.destroy))
        row=ttk.Frame(frame);row.pack(fill='x');ttk.Label(row,text='Recorded turn ID').pack(side='left')
        self.turn=tk.StringVar();self.turn_entry=ttk.Entry(row,textvariable=self.turn);self.turn_entry.pack(side='left',fill='x',expand=True,padx=5)
        current=self.selected_input();reply=self.c.chat_state().get('reply') or {}
        self.turn.set((current or {}).get('turn_id') or reply.get('inference_request_id',''))
        self.message=tk.StringVar(value='Choose a view, then Refresh view. No automatic reads.')
        label=ttk.Label(frame,textvariable=self.message,justify='left');label.pack(fill='x',pady=5);bind_label_wrap(label)
        self.coverage=tk.StringVar(value='No observation loaded.');label=ttk.Label(frame,textvariable=self.coverage,justify='left');label.pack(fill='x');bind_label_wrap(label)
        box=ttk.Frame(frame);box.pack(fill='both',expand=True,pady=5)
        self.tree=ttk.Treeview(box,columns=('state','kind','label'),show='headings',height=6,selectmode='browse')
        for name,width in (('state',95),('kind',140),('label',300)):
            self.tree.heading(name,text=name.title());self.tree.column(name,width=width,minwidth=60,stretch=True)
        self.tree.grid(row=0,column=0,sticky='nsew');box.rowconfigure(0,weight=1);box.columnconfigure(0,weight=1)
        ttk.Scrollbar(box,command=self.tree.yview).grid(row=0,column=1,sticky='ns')
        vertical=box.grid_slaves(row=0,column=1)[0];self.tree.configure(yscrollcommand=vertical.set)
        horizontal=ttk.Scrollbar(box,orient='horizontal',command=self.tree.xview);horizontal.grid(row=1,column=0,sticky='ew');self.tree.configure(xscrollcommand=horizontal.set)
        bar=FlowBar(frame);bar.pack(fill='x')
        self.part=tk.StringVar();self.part_box=bar.add(ttk.Combobox(bar,textvariable=self.part,state='readonly',width=28))
        self.read_button=bar.add(ttk.Button(bar,text='Read selected excerpt',command=lambda:self.read(0)))
        self.more_button=bar.add(ttk.Button(bar,text='Next excerpt',command=lambda:self.read(self.next_excerpt)))
        self.tabs=ttk.Notebook(frame);self.tabs.pack(fill='both',expand=True,pady=5)
        detail=ttk.Frame(self.tabs);text=ttk.Frame(self.tabs);self.tabs.add(detail,text='Details / references');self.tabs.add(text,text='Expanded text')
        self.details=self.text_box(detail);self.output=self.text_box(text)
        self.tree.bind('<<TreeviewSelect>>',self.select_row);self.tree.bind('<Return>',lambda _e:self.read(0))
        self.part_box.bind('<<ComboboxSelected>>',self.part_changed)
        self.mode.trace_add('write',self.mode_changed);self.turn.trace_add('write',self.local_changed)
        for var in (self.c.route,self.c.use_context,self.c.reader,self.c.workspace,self.c.edit_generation):
            self.traces.append((var,var.trace_add('write',self.local_changed)))
        for widget,event in ((self.c.editor,'<<Modified>>'),(self.c.queue,'<<TreeviewSelect>>')):
            self.bindings.append((widget,event,widget.bind(event,self.local_changed,add='+')))
        self.bind('<Escape>',lambda _e:self.destroy());self.bind('<Destroy>',self.on_destroy,add='+');self.controls()

    def text_box(self,parent):
        box=ttk.Frame(parent);box.pack(fill='both',expand=True)
        text=tk.Text(box,width=35,height=7,wrap='word',state='disabled',takefocus=True)
        scroll=ttk.Scrollbar(box,command=text.yview);scroll.pack(side='right',fill='y');text.pack(fill='both',expand=True);text.configure(yscrollcommand=scroll.set)
        text.bind('<Tab>',lambda e:self.host.advance(e,False));text.bind('<Shift-Tab>',lambda e:self.host.advance(e,True));return text

    @staticmethod
    def put(widget,text):
        widget.configure(state='normal');widget.delete('1.0','end');widget.insert('1.0',text);widget.configure(state='disabled')

    def current(self):
        return (not self.closed and not self.retired and self.c.key==self.key
            and self.c.owner_identity()==(self.scope['session_id'],self.scope['owner_id']) and self.host.context_preview_available())

    def selected_input(self):
        if not self.c.rows_current():return None
        return self.c.chat_state()['rows'].get(next(iter(self.c.queue.selection()),''))

    def local_signature(self):
        mode=self.mode.get();saved=self.host.context_editor.view() if self.host.context_editor.key==self.key else {}
        common=[mode,(saved.get('base') or {}).get('version')]
        if mode=='Recorded turn':return canonical(common+[self.turn.get()])
        if mode=='Selected input':
            row=self.selected_input();return canonical(common+[row.get('entry_id') if row else None,row.get('version') if row else None])
        ref=(self.host.context or {}).get('reference');common.extend([self.c.use_context.get(),ref])
        if mode=='Draft preview':common.extend([self.c.editor.get('1.0','end-1c'),self.c.route.get(),self.c.reader.get(),self.c.workspace.get(),self.c.edit_generation.get()])
        return canonical(common)

    def invalidate(self,message):
        self.epoch+=1;self.stale=True;self.next_offset=None;self.next_excerpt=None
        self.message.set(message);self.coverage.set('Stale or not loaded. Refresh before paging or reading.');self.put(self.output,'')

    def local_changed(self,*_):
        if self.closed:return
        if self.signature is not None and self.signature!=self.local_signature():
            self.signature=None;self.invalidate('Selection or draft changed. Refresh view; nothing was saved or sent.')
        self.controls()

    def mode_changed(self,*_):
        if self.closed:return
        self.signature=None;self.selection=None;self.page=None;self.rows={};self.tree.delete(*self.tree.get_children());self.parts={};self.part.set('')
        self.invalidate('View changed. Refresh explicitly.');self.controls()

    def controls(self):
        if self.closed:return
        current=self.current()
        if not current and not self.retired:
            self.retired=True;self.invalidate('Chat/controller changed. This view is retired; reopen from the selected Chat.')
        if current and self.signature is not None and self.signature!=self.local_signature():
            self.signature=None;self.invalidate('Selection or draft changed. Refresh view; nothing was saved or sent.')
        idle=current and not self.host.pending;loaded=idle and self.page is not None and not self.stale
        for button,yes in ((self.refresh_button,idle),(self.previous_button,loaded and self.offset>0),
            (self.next_button,loaded and self.next_offset is not None),(self.read_button,loaded and bool(self.parts)),
            (self.more_button,loaded and self.next_excerpt is not None)):
            button.configure(state='normal' if yes else 'disabled')
        self.turn_entry.configure(state='normal' if current and self.mode.get()=='Recorded turn' else 'disabled')

    def submit(self,action,**fields):
        if not self.current() or self.host.pending:return False
        self.issued=dict(action=action,epoch=self.epoch,signature=self.signature,fields=deepcopy(fields),part=self.part.get())
        accepted=self.host.submit(action,_scope=self.scope,_callback=self.receive,_key=self.key,chat_id=self.key[1],**fields)
        if not accepted:self.issued=None
        self.controls();return accepted

    def selected_context(self):
        if not self.c.use_context.get():return None
        ref=(self.host.context or {}).get('reference')
        if ref is None:raise ValueError('Inspect a saved snapshot first, or turn off Use inspected context in the composer.')
        return context_reference(ref)

    def refresh(self):
        if not self.current() or self.host.pending:return
        self.invalidate('Reading the selected view. No queue, Save or model request.');self.page=None;self.selection=None
        self.page_offsets=[0]
        self.signature=self.local_signature()
        try:
            mode=self.mode.get()
            if mode=='Available context':self.submit('context_shelf',context_reference=self.selected_context(),offset=0,limit=25,version=None)
            elif mode=='Draft preview':
                if any(v.get() for v in (self.c.reader,self.c.workspace,self.c.edit_generation)):
                    raise ValueError('Full preview is supported for ordinary text only. Keep the selected profile and use its existing inspector.')
                text=self.c.editor.get('1.0','end-1c')
                if not text.strip() or len(text)>8192:raise ValueError('Enter an ordinary draft of 1–8192 characters, then Refresh.')
                self.selection=dict(kind='draft',text=text,context_reference=self.selected_context(),identity=dict(client_id='context_preview',request_id='preview-'+uuid.uuid4().hex,message_id='draft-'+uuid.uuid4().hex))
                from aurora_chat_composer_panel import ROUTES
                route=ROUTES[self.c.route.get()];self.submit('plan',request_overrides={} if route is None else {'auth.mode':route})
            elif mode=='Selected input':
                row=self.selected_input()
                if row is None:raise ValueError('Inspect queue and select an input in Message / results first.')
                self.selection=dict(kind='input',entry_id=row['entry_id'],version=row['version'])
                self.submit('preview_context',selection=self.selection,offset=0,limit=25,version=None)
            else:
                turn=self.turn.get().strip()
                if not re.fullmatch('turn-[0-9a-f]{32}',turn):raise ValueError('Select a completed ordinary input or enter its exact recorded turn ID.')
                self.submit('context_request_evidence',turn_id=turn)
        except ValueError as error:self.message.set(str(error));self.controls()

    def page_at(self,offset):
        if not self.current() or self.host.pending or self.stale or not self.page or offset is None:return
        if self.page['action']=='context_shelf':self.submit('context_shelf',context_reference=self.page['selected_context_reference'],offset=offset,limit=25,version=self.page['version'])
        elif self.page['action']=='preview_context':self.submit('preview_context',selection=self.selection,offset=offset,limit=25,version=self.page['version'])

    def select_row(self,_event=None):
        if self.closed:return
        row=self.rows.get(next(iter(self.tree.selection()),''));self.parts={};self.epoch+=1;self.next_excerpt=None;self.put(self.output,'')
        self.coverage.set('Selected row metadata. Choose an excerpt or original, then Read; no text fetched by selection.')
        self.tabs.select(0)
        if row:
            if self.page and self.page['action']=='preview_context' and self.page['status']=='available':
                for index,role in zip(row.get('message_indexes',[]),row.get('roles',[])):self.parts[f'Message {index+1} · {role}']=('message',index)
            for index,ref in enumerate(row.get('references',[])):
                if not re.fullmatch('h-[0-9a-f]{64}',str(ref.get('event_id'))) or not is_digest(ref.get('event_hash')):raise ValueError('Invalid source reference.')
                self.parts[f'Original {index+1} · {ref["event_id"][:12]}']=('original',deepcopy(ref))
            self.put(self.details,json.dumps(row,indent=2,ensure_ascii=False))
        self.part_box.configure(values=tuple(self.parts));self.part.set(next(iter(self.parts),''));self.controls()

    def part_changed(self,_event=None):
        self.epoch+=1;self.next_excerpt=None;self.put(self.output,'');self.coverage.set('Excerpt selection changed. Read explicitly.');self.controls()

    def read(self,offset):
        if not self.current() or self.host.pending or self.stale or not self.page or offset is None:return
        part=self.parts.get(self.part.get())
        if not part:return
        if part[0]=='message':self.submit('read_context_preview',selection=self.selection,version=self.page['version'],message_index=part[1],offset=offset,limit=2048)
        else:self.submit('read_original',**part[1],offset=offset,limit=2048)

    def receive(self,request,value):
        if self.closed:return
        issued=self.issued
        if not self.current():self.controls();return
        if (not issued or issued['action']!=request['action'] or issued['epoch']!=self.epoch
                or issued['signature']!=self.local_signature() or request['key']!=self.key):
            self.invalidate('A late response belongs to an older view. Refresh explicitly.');self.controls();return
        self.issued=None;fields=request['fields'];action=request['action']
        if request['scope']!=self.scope or {k:v for k,v in fields.items() if k!='chat_id'}!=issued['fields']:raise ValueError('Observation request identity changed.')
        if action=='plan':
            plan=checked_plan(value['plan'],dict(catalog_id=self.key[0],chat_id=self.key[1]))
            if value.get('plan_sha256')!=hashlib.sha256(canonical(plan)).hexdigest():raise ValueError('Plan digest changed.')
            self.selection['plan']=plan;self.submit('preview_context',selection=self.selection,offset=0,limit=25,version=None);return
        if action=='read_original':
            if (value.get('scope')!=dict(catalog_id=self.key[0],chat_id=self.key[1]) or any(value.get(k)!=fields[k] for k in ('event_id','event_hash','offset'))
                    or value.get('included_in_model_context') is not False or type(value.get('text')) is not str or len(value['text'])>fields['limit']):raise ValueError('Original excerpt identity or bounds changed.')
            text=value['text'];self.next_excerpt=fields['offset']+len(text) if value['omitted_after'] else None
            total=value.get('total_chars')
            if type(total) is not int or total<fields['offset']+len(text) or value.get('omitted_after')!=total-fields['offset']-len(text):raise ValueError('Original coverage changed.')
            self.coverage.set(f'Original · characters {fields["offset"]}–{fields["offset"]+len(text)}/{value["total_chars"]}. Read only; may be a JSON event.')
            self.put(self.output,text);self.tabs.select(1);self.controls();return
        expected=dict(self.scope,catalog_id=self.key[0])
        if (value.get('schema')!='aurora.chat-context-preview.v1' or value.get('scope')!=expected or value.get('action')!=action
                or not is_digest(value.get('version')) or len(canonical(value))>32768
                or value.get('observation_only') is not True or any(value.get(k) is not False for k in ('dispatch_authorized','input_enqueued','provider_called'))):raise ValueError('Context observation scope or safety fields changed.')
        if fields.get('version') is not None and fields['version']!=value['version']:raise ValueError('Observation version changed.')
        if action=='read_context_preview':
            if (value.get('message_index')!=fields['message_index'] or value.get('offset')!=fields['offset']
                    or type(value.get('content')) is not str or len(value['content'])>fields['limit'] or not is_digest(value.get('content_sha256'))):raise ValueError('Preview excerpt differs from selected message.')
            end=fields['offset']+len(value['content']);total=value.get('total_characters');next_offset=value.get('next_offset')
            if (type(total) is not int or total<end or value.get('remaining_characters')!=total-end or next_offset!=(end if end<total else None)
                    or value.get('reread_source') is not False):raise ValueError('Preview excerpt coverage changed.')
            self.next_excerpt=next_offset;self.put(self.output,value['content']);self.tabs.select(1)
            self.coverage.set(f'Runtime message · characters {value["offset"]}–{value["offset"]+len(value["content"])}/{value["total_characters"]}. Not a send receipt.');self.controls();return
        if action=='preview_context':
            selected=value.get('selected',{});intent=fields['selection']
            if selected.get('kind')!=intent['kind'] or selected.get('entry_id')!=(intent.get('entry_id') or identity_key(intent['identity'])):raise ValueError('Selected input identity changed.')
            if intent['kind']=='input' and selected.get('input_version')!=intent['version']:raise ValueError('Selected queued input version changed.')
            if intent['kind']=='draft' and value.get('selected_context_reference')!=intent['context_reference']:raise ValueError('Selected context reference changed.')
            if intent['kind']=='draft' and value.get('plan_sha256')!=hashlib.sha256(canonical(intent['plan'])).hexdigest():raise ValueError('Preview plan differs from frozen draft plan.')
        if action=='context_shelf' and value.get('selected_context_reference')!=fields['context_reference']:raise ValueError('Shelf selection changed.')
        if action=='context_request_evidence':
            if value.get('turn_id')!=fields['turn_id'] or value.get('request_body_recorded') is not False or value.get('request_body') is not None:raise ValueError('Recorded request evidence changed.')
            refs=[value[k] for k in ('input_reference','delivery_reference','response_reference') if value.get(k)]
            rows=[dict(row_id='recorded',state=value['status'],kind='recorded_evidence',label='Request body not recorded',references=refs,message_indexes=[],roles=[],evidence=value)]
        else:
            rows=value.get('rows')
            if not isinstance(rows,list) or len(rows)>fields['limit'] or value.get('offset')!=fields['offset']:raise ValueError('Invalid metadata page.')
            if any(not is_digest(r.get('row_id')) for r in rows) or len({r['row_id'] for r in rows})!=len(rows):raise ValueError('Invalid metadata row identities.')
            total=value.get('total_rows');end=fields['offset']+len(rows)
            if (type(total) is not int or total<0 or value.get('next_offset')!=(end if end<total else None)
                    or value.get('omitted_before')!=min(fields['offset'],total) or value.get('omitted_after')!=max(0,total-end)):
                raise ValueError('Invalid metadata coverage.')
        for row in rows:
            if not all(type(row.get(k)) is str for k in ('kind','state','label')):raise ValueError('Invalid metadata labels.')
            for ref in row.get('references',[]):
                if not re.fullmatch('h-[0-9a-f]{64}',str(ref.get('event_id'))) or not is_digest(ref.get('event_hash')):raise ValueError('Invalid original reference.')
            if any(type(index) is not int or index<0 for index in row.get('message_indexes',[])):raise ValueError('Invalid message index.')
        self.page=deepcopy(value);self.stale=False;self.offset=value.get('offset',0);self.next_offset=value.get('next_offset')
        if self.offset not in self.page_offsets:self.page_offsets.append(self.offset)
        self.rows={r['row_id']:r for r in rows};self.tree.delete(*self.tree.get_children())
        for row in rows:self.tree.insert('','end',iid=row['row_id'],values=(row['state'],row['kind'].replace('_',' '),row.get('label') or row.get('reason','').replace('_',' ')))
        self.message.set(summary_text(value));self.coverage.set('Observation '+value['version'][:12]+' · '+(f'rows {self.offset+1 if rows else 0}–{self.offset+len(rows)}/{value.get("total_rows",len(rows))}' if rows else 'No rows.'))
        self.put(self.details,json.dumps(value,indent=2,ensure_ascii=False));self.put(self.output,'');self.next_excerpt=None
        if rows:self.tree.selection_set(next((r['row_id'] for r in rows if r.get('message_indexes')),rows[0]['row_id']))
        else:self.parts={};self.part.set('');self.part_box.configure(values=())
        self.controls()

    def failed(self,request,reason):
        if self.closed or request.get('callback')!=self.receive:return
        self.issued=None;self.retired=True;self.invalidate('Observation unconfirmed: '+str(reason)+'. Refresh controller and reopen; no retry.');self.controls()

    def on_destroy(self,event):
        if event.widget is not self:return
        self.closed=True;self.issued=None
        for var,token in self.traces:
            try:var.trace_remove('write',token)
            except tk.TclError:pass
        for widget,event_name,token in self.bindings:
            try:widget.unbind(event_name,token)
            except tk.TclError:pass
        if self.host.shelf_view is self:self.host.shelf_view=None
