"""Draft instructions/reference snapshots; exact saves use the existing Chat ledger."""
from copy import deepcopy
import json
import tkinter as tk
from tkinter import ttk
import uuid

from aurora_chat_context import normalize_context,context_reference,context_version
from aurora_chat_history import event_identity
from aurora_execution_history import canonical
from aurora_panel_layout import FlowBar,bind_label_wrap


def checked_context(value,key):
    scope=dict(catalog_id=key[0],chat_id=key[1])
    if (value.get('scope')!=scope or type(value.get('revision')) is not int or value['revision']<0
            or value.get('runtime_activation') is not False or value.get('origin')!='operator_supplied_text'):
        raise ValueError('Context snapshot identity is invalid.')
    config=normalize_context(value['config'])
    if value.get('version')!=context_version(scope,value['revision'],config):raise ValueError('Context version differs from its text.')
    if value['revision']:
        ref=context_reference(value['reference'])
        if ref['version']!=value['version']:raise ValueError('Context reference version differs.')
    elif value.get('reference') is not None or config!=dict(instructions='',references=[]):raise ValueError('Invalid empty context snapshot.')
    return deepcopy(value)


class ChatContextPane(ttk.Frame):
    def __init__(self,parent,host):
        super().__init__(parent);self.host=host;self.key=None;self.states={};self.painting=False
        self.copy_window=None
        self.project_window=None
        self.status=tk.StringVar(value='Select a Chat, then Load saved context.')
        bar=FlowBar(self);bar.pack(fill='x',pady=5)
        self.load_button=bar.add(ttk.Button(bar,text='Load saved context',command=self.load))
        self.reset_button=bar.add(ttk.Button(bar,text='Use saved text',command=self.use_saved))
        self.review_button=bar.add(ttk.Button(bar,text='Review draft',command=self.review))
        self.save_button=bar.add(ttk.Button(bar,text='Save reviewed',command=self.save))
        self.inspect_button=bar.add(ttk.Button(bar,text='Inspect prior save',command=self.inspect_save))
        self.preview_button=bar.add(ttk.Button(bar,text='Context shelf / preview…',command=host.open_context_preview))
        self.copy_button=bar.add(ttk.Button(bar,text='Copy references…',command=self.open_copy))
        self.project_button=bar.add(ttk.Button(bar,text='Project shelves…',command=self.open_projects))
        label=ttk.Label(self,textvariable=self.status,justify='left');label.pack(fill='x');bind_label_wrap(label)
        hint=ttk.Label(self,text='Save stores a text snapshot. To send it: Inspect selected, then choose Use inspected context snapshot in Message / results. References are supplied text, not live files.',justify='left',style='Muted.TLabel')
        hint.pack(fill='x',pady=4);bind_label_wrap(hint)
        ttk.Label(self,text='Instructions · up to 8,000 characters').pack(anchor='w')
        self.instructions=self.textbox(self,5)
        ttk.Label(self,text='Text references · up to 8; order is preserved').pack(anchor='w',pady=(5,0))
        self.refs=ttk.Treeview(self,show='tree',height=3,selectmode='browse');self.refs.pack(fill='x')
        self.refs.bind('<<TreeviewSelect>>',self.select_ref)
        buttons=FlowBar(self);buttons.pack(fill='x')
        self.add_button=buttons.add(ttk.Button(buttons,text='Add reference',command=self.add_ref))
        self.remove_button=buttons.add(ttk.Button(buttons,text='Remove from draft',command=self.remove_ref))
        self.up_button=buttons.add(ttk.Button(buttons,text='Move up',command=lambda:self.move_ref(-1)))
        self.down_button=buttons.add(ttk.Button(buttons,text='Move down',command=lambda:self.move_ref(1)))
        ttk.Label(self,text='Reference label · up to 160 characters').pack(anchor='w')
        self.label=tk.StringVar();self.label_entry=ttk.Entry(self,textvariable=self.label);self.label_entry.pack(fill='x')
        ttk.Label(self,text='Reference text · up to 8,000 characters').pack(anchor='w')
        self.reference_text=self.textbox(self,5)
        ttk.Label(self,text='Review / saved version / receipt').pack(anchor='w',pady=(5,0))
        self.output=self.textbox(self,9);self.output.configure(state='disabled')
        self.label.trace_add('write',self.edited)
        self.instructions.bind('<<Modified>>',self.text_changed);self.reference_text.bind('<<Modified>>',self.text_changed)
        self.render(form=True)

    def textbox(self,parent,height):
        box=ttk.Frame(parent);box.pack(fill='both',expand=True)
        text=tk.Text(box,width=40,height=height,wrap='word',takefocus=True,bg='#101b2d',fg='#dce6f7',insertbackground='#dce6f7')
        text.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(box,command=text.yview);scroll.pack(side='right',fill='y');text.configure(yscrollcommand=scroll.set)
        text.bind('<Tab>',lambda e:self.host.advance(e,False));text.bind('<Shift-Tab>',lambda e:self.host.advance(e,True))
        text.bind('<Control-Tab>',lambda e:(e.widget.insert('insert','\t'),'break')[1])
        return text

    def view(self,key=None):
        return self.states.setdefault(key or self.key,dict(base=None,owner=None,draft=None,selected=None,reviewed=None,attempt=None,confirmed=None,notice=''))

    def current(self):
        owner=self.host.owner or {}
        return bool(self.key and owner.get('owner_id') and self.view()['owner']==(owner.get('session_id'),owner.get('owner_id')))

    def scope(self,key=None):
        owner=self.host.owner
        return dict(session_id=owner['session_id'],owner_id=owner['owner_id'],chat_id=(key or self.key)[1])

    def capture(self):
        if not self.key or self.painting:return
        state=self.view()
        if state['draft'] is None:
            if not self.instructions.get('1.0','end-1c') and not self.instructions.edit_modified():return
            state['draft']=dict(instructions='',references=[])
        state['draft']['instructions']=self.instructions.get('1.0','end-1c')
        i=state['selected']
        if i is not None:state['draft']['references'][i]=dict(label=self.label.get(),text=self.reference_text.get('1.0','end-1c'))
        self.instructions.edit_modified(False);self.reference_text.edit_modified(False)

    def switch(self):
        self.capture();owner=self.host.owner or {};chat=self.host.selected
        key=(owner.get('catalog_id'),chat) if owner.get('catalog_id') and chat in self.host.rows else None
        if key!=self.key:self.key=key;self.render(form=True)
        else:self.render()

    def text_changed(self,event):
        if not event.widget.edit_modified():return
        event.widget.edit_modified(False);self.edited()

    def edited(self,*_):
        if self.painting or not self.key:return
        if self.view()['draft'] is None:self.view()['draft']=dict(instructions='',references=[])
        self.capture();state=self.view();state['reviewed']=None;state['notice']='Unsaved context draft. Review before Save.'
        i=state['selected']
        if i is not None and self.refs.exists(str(i)):self.refs.item(str(i),text=self.label.get() or '(Unlabeled reference)')
        self.render()

    def project_copy_pending(self,key=None):
        attempt=self.view(key).get('project_attempt')
        return bool(attempt and attempt['action']=='apply_project_copy')

    def projects_available(self):
        row=self.host.rows.get(self.host.selected,{})
        owner=self.host.owner or {}
        return bool(self.key and not self.host._closed and owner.get('owner_id') and not owner.get('owner_faulted')
                    and self.key==(owner.get('catalog_id'),self.host.selected)
                    and 'project_shelves' in owner.get('capabilities',[])
                    and row.get('status')=='created' and not row.get('managed_reviewer')
                    and not any(self.view().get(k) for k in ('attempt','copy_attempt','handoff_attempt')))

    def open_projects(self):
        if not self.projects_available() or self.host.pending:return None
        from aurora_chat_project_panel import ProjectShelvesWindow
        if self.project_window and not self.project_window.current():self.project_window.destroy()
        if self.project_window is None:self.project_window=ProjectShelvesWindow(self)
        self.project_window.lift()
        return self.project_window

    def copy_available(self):
        owner=self.host.owner or {}
        row=self.host.rows.get(self.host.selected,{})
        return bool(self.key and not self.host._closed and owner.get('owner_id') and not owner.get('owner_faulted')
                    and self.key==(owner.get('catalog_id'),self.host.selected)
                    and 'reviewed_reference_copy' in owner.get('capabilities',[]) and not self.project_copy_pending()
                    and row.get('status')=='created' and not row.get('managed_reviewer')
                    and not self.view().get('attempt') and not self.view().get('handoff_attempt'))

    def open_copy(self):
        if not self.copy_available() or self.host.pending:return None
        from aurora_chat_context_sharing_panel import ReferenceCopyWindow
        if self.copy_window and not self.copy_window.current():self.copy_window.destroy()
        if self.copy_window is None:self.copy_window=ReferenceCopyWindow(self)
        self.copy_window.lift()
        return self.copy_window

    def controls(self):
        state=self.view() if self.key else {};idle=not self.host.pending
        bound=bool(self.key and self.host.owner and self.host.owner.get('owner_id'))
        ready=bool(self.current() and state.get('base') and not state.get('attempt')
                   and not state.get('copy_attempt') and not state.get('handoff_attempt') and not self.project_copy_pending())
        self.project_button.configure(text='Inspect project request…' if state.get('project_attempt') else 'Project shelves…',
                                      state='normal' if idle and self.projects_available() else 'disabled')
        if self.project_window is not None:self.project_window.controls()
        self.copy_button.configure(text='Inspect prior copy…' if state.get('copy_attempt') else 'Copy references…',
                                   state='normal' if idle and self.copy_available() else 'disabled')
        if self.copy_window is not None:self.copy_window.controls()
        refs=(state.get('draft') or {}).get('references',[]);i=state.get('selected')
        for button,yes in ((self.load_button,bound and idle),(self.reset_button,ready and idle),(self.review_button,ready and idle),
                (self.preview_button,bound and self.host.context_preview_available()),
                (self.save_button,ready and idle and state.get('reviewed') is not None),(self.inspect_button,bound and idle and state.get('attempt')),
                (self.add_button,bound and len(refs)<8),(self.remove_button,bound and i is not None),
                (self.up_button,bound and i is not None and i>0),(self.down_button,bound and i is not None and i+1<len(refs))):
            button.configure(state='normal' if yes else 'disabled')
        self.instructions.configure(state='normal' if bound else 'disabled')
        self.reference_text.configure(state='normal' if bound and i is not None else 'disabled')
        self.label_entry.configure(state='normal' if bound and i is not None else 'disabled')
        if self.host.rows.get(self.host.selected,{}).get('managed_reviewer'):
            for widget in (self.save_button,self.preview_button,self.review_button,self.add_button,
                           self.remove_button,self.up_button,self.down_button,self.instructions,self.label_entry,self.reference_text):
                widget.configure(state='disabled')

    def select_ref(self,_event=None):
        if self.painting or not self.key:return
        selected=next(iter(self.refs.selection()),None);i=int(selected) if selected is not None else None
        if i==self.view()['selected']:return
        self.capture();self.view()['selected']=i;self.render(form=True)

    def add_ref(self):
        if not self.key:return
        if self.view()['draft'] is None:self.view()['draft']=dict(instructions='',references=[])
        self.capture();state=self.view();refs=state['draft']['references']
        if len(refs)>=8:return
        refs.append(dict(label='Reference '+str(len(refs)+1),text=''));state.update(selected=len(refs)-1,reviewed=None,notice='New reference is only a draft; add its text before Review.')
        self.render(form=True)

    def remove_ref(self):
        if not self.key or self.view()['selected'] is None:return
        self.capture();state=self.view();state['draft']['references'].pop(state['selected'])
        state.update(selected=None,reviewed=None,notice='Reference removed from draft only. Save is separate.');self.render(form=True)

    def move_ref(self,delta):
        if not self.key or self.view()['selected'] is None:return
        self.capture();state=self.view();refs=state['draft']['references'];i=state['selected'];j=i+delta
        if not 0<=j<len(refs):return
        refs[i],refs[j]=refs[j],refs[i];state.update(selected=j,reviewed=None,notice='Reference order changed in draft only.');self.render(form=True)

    def load(self,key=None):
        key=key or self.key
        if not key or self.host.pending or not self.host.owner:return
        if key==self.key:self.capture()
        self.host.submit('context',_scope=self.scope(key),_callback=self.receive,_key=key,chat_id=key[1])

    def use_saved(self):
        if not self.current() or not self.view()['base'] or self.view()['attempt']:return
        state=self.view();state.update(draft=deepcopy(state['base']['config']),selected=None,reviewed=None,notice='Saved text copied into draft. Nothing saved or selected for sending.')
        self.render(form=True)

    def review(self):
        if (not self.current() or not self.view()['base'] or self.view()['attempt']
                or self.view().get('copy_attempt') or self.view().get('handoff_attempt')
                or self.project_copy_pending() or self.host.pending):return
        self.capture();state=self.view()
        try:state['reviewed']=normalize_context(state['draft']);state['notice']='Draft reviewed locally. Save checks the exact loaded version.'
        except ValueError as error:state['reviewed']=None;state['notice']='Invalid draft: '+str(error)
        self.render()

    def save(self):
        if not self.current() or self.host.pending:return
        self.capture();state=self.view()
        if state['attempt'] or state.get('copy_attempt') or state.get('handoff_attempt') or self.project_copy_pending() or state['reviewed'] is None:return
        if state['reviewed']!=state['draft']:state['reviewed']=None;self.render();return
        state['attempt']=dict(chat_id=self.key[1],config=deepcopy(state['reviewed']),version=state['base']['version'],request_id='gui-context-'+uuid.uuid4().hex)
        state['reviewed']=None;state['notice']='Save submitted; waiting for its exact receipt.'
        if not self.host.submit('save_context',_scope=self.scope(),_callback=self.receive,_key=self.key,**state['attempt']):
            state['notice']='Save submission unconfirmed. Refresh status and Inspect prior save before saving again.'
        self.render()

    def inspect_save(self):
        if self.key and self.view()['attempt'] and not self.host.pending and self.host.owner:
            self.host.submit('inspect_context_save',_scope=self.scope(),_callback=self.receive,_key=self.key,**self.view()['attempt'])

    def confirm(self,state,value,key,fields):
        view=checked_context(value['context'],key);receipt=value['receipt'];ref=view['reference'];scope=view['scope']
        if (view['config']!=fields['config'] or not ref or receipt.get('scope')!=scope
                or receipt.get('kind')!='chat_context_revision' or receipt.get('runtime_activation') is not False
                or receipt.get('event_id')!=event_identity(scope,'context',fields['request_id'])
                or receipt.get('event_id')!=ref['event_id'] or receipt.get('event_hash')!=ref['event_hash']
                or receipt.get('context_version')!=view['version'] or receipt.get('context_revision')!=view['revision']):
            raise ValueError('Context save receipt differs from the exact submitted intent.')
        state.update(confirmed=dict(receipt=deepcopy(receipt),context=view),attempt=None,reviewed=None,base=None,
                     notice='Exact context Save confirmed. Loading current version; draft retained.')

    def receive(self,request,value):
        key=request['key'];state=self.view(key);action=request['action'];fields=request['fields']
        if self.key==key:self.capture()
        if action=='context':
            view=checked_context(value,key);state.update(base=view,owner=(request['scope']['session_id'],request['scope']['owner_id']),reviewed=None)
            if state['draft'] is None:state['draft']=deepcopy(view['config'])
            state['notice']=f"Saved context revision {view['revision']} loaded. Draft retained; Use saved text replaces it explicitly."
        elif action=='save_context':self.confirm(state,value,key,fields);self.load(key)
        else:
            if (value.get('scope')!=dict(catalog_id=key[0],chat_id=key[1]) or value.get('request_id')!=fields['request_id']
                    or value.get('expected_version')!=fields['version'] or value.get('read_only') is not True):raise ValueError('Context save inspection identity differs.')
            if value.get('save_status')=='confirmed':self.confirm(state,value,key,fields);self.load(key)
            elif value.get('save_status')=='not_recorded':
                state.update(attempt=None,reviewed=None,notice='No saved event for this intent. Load/review before another explicit Save.');self.load(key)
            else:state['notice']='Prior save has a different intent. New Save remains blocked; no automatic retry.'
        if self.key==key:self.render(form=action=='context')

    def failed(self,request):
        if self.project_window is not None:self.project_window.failed(request)
        if self.copy_window is not None:self.copy_window.failed(request)
        if request.get('callback')!=self.receive:return
        state=self.view(request['key']);state.update(owner=None,reviewed=None,notice='Outcome unavailable/unconfirmed; draft retained. Refresh status and Inspect prior save. Faulted history needs catalog Close/reopen. No automatic retry.')
        if self.key==request['key']:self.render()

    def render(self,form=False):
        state=self.view() if self.key else None
        if form:
            self.painting=True
            try:
                draft=(state or {}).get('draft') or dict(instructions='',references=[])
                self.refs.delete(*self.refs.get_children())
                for i,ref in enumerate(draft['references']):self.refs.insert('','end',iid=str(i),text=ref['label'] or '(Unlabeled reference)')
                i=state['selected'] if state else None
                if i is not None:self.refs.selection_set(str(i))
                ref=draft['references'][i] if i is not None else dict(label='',text='')
                for widget,text in ((self.instructions,draft['instructions']),(self.reference_text,ref['text'])):
                    widget.configure(state='normal');widget.delete('1.0','end');widget.insert('1.0',text);widget.edit_modified(False)
                self.label.set(ref['label'])
            finally:self.painting=False
        self.status.set(state['notice'] if state and state['notice'] else 'Select a Chat, then Load saved context.')
        lines=['Draft text is not automatically included in any request. Full configuration limit: 16 KiB; no truncation.']
        if state and state['base']:
            base=state['base'];lines += [f"Saved revision {base['revision']}",'Version: '+base['version'],'Reference: '+json.dumps(base['reference'])]
            if not self.current():lines.append('Historical snapshot; refresh owner and Load saved before saving.')
        if state and state['reviewed'] is not None:lines += ['',f"REVIEWED DRAFT · {len(canonical(state['reviewed']))} bytes",json.dumps(state['reviewed'],ensure_ascii=False,indent=2)]
        if state and state['confirmed']:lines += ['','Last confirmed Save receipt (historical):',json.dumps(state['confirmed']['receipt'],indent=2)]
        if state and state['attempt']:lines += ['','Unresolved Save ID: '+state['attempt']['request_id']]
        if state and state.get('copy_attempt'):
            lines+=['','Unconfirmed copy  '+state['copy_attempt']['request_id'],
                    'Inspect prior copy to check its receipt. No automatic retry.']
        if state and state.get('copy_receipt'):
            lines+=['','Last confirmed reference copy (historical)',json.dumps(state['copy_receipt'],indent=2)]
        if state and state.get('project_attempt'):
            lines+=['','Unconfirmed project request  '+state['project_attempt']['fields']['request_id'],
                    'Use Inspect project request before another change.']
        if state and state.get('project_receipt'):
            lines+=['','Last confirmed project operation (historical)',json.dumps(state['project_receipt'],indent=2)]
        if state and state.get('handoff_attempt'):
            lines+=['','Unconfirmed reviewer save. Open Reviewers → Reviews → Inspect handoff.']
        if state and state.get('handoff_receipt'):
            lines+=['','Last confirmed reviewer handoff (historical)',json.dumps(state['handoff_receipt'],indent=2)]
        self.output.configure(state='normal');self.output.delete('1.0','end');self.output.insert('1.0','\n'.join(lines));self.output.configure(state='disabled');self.controls()
