"""Selected-Chat drafts and explicit input/run actions over the existing GUI bridge."""
from copy import deepcopy
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import uuid

from aurora_chat_operator import encode_request
from aurora_chat_reader_policy import history_reader_policy, LIMITS
from aurora_panel_layout import FlowBar,bind_label_wrap
from aurora_recovery_panel import RecoveryReceiptClient
from aurora_chat_workspace_review_panel import WorkspaceSelectionReview, selection_digest, selection_text
from aurora_chat_workspace_policy import checked_workspace_selection

ROUTES={'Inherit':None,'API':'api_key','Subscription':'openai_chatgpt'}


class ChatComposerPane(ttk.Frame):
    def __init__(self,parent,host,*,cancel_client=None):
        super().__init__(parent);self.host=host;self.states={};self.key=None;self.loading=False
        self.active=None;self.cancel_pending=None;self._after=None
        self.cancel_client=cancel_client or RecoveryReceiptClient(host.client.root,host.app.send_raw)
        self.route=tk.StringVar(value='Inherit');self.use_context=tk.BooleanVar(value=False)
        self.reader=tk.BooleanVar(value=False);self.reader_note=tk.StringVar();self.selected_note=tk.StringVar()
        self.workspace=tk.BooleanVar(value=False);self.workspace_review=None;self.call_originals=None;self.edit_review=None
        self.edit_generation=tk.BooleanVar(value=False);self.edit_setup=None
        self.limit_window=None
        self.message=tk.StringVar(value='Select a Chat. Drafts stay in this panel session; Send does not enable inference.')
        options=FlowBar(self);options.pack(fill='x',pady=5)
        options.add(ttk.Label(options,text='This message route'))
        self.route_box=options.add(ttk.Combobox(options,textvariable=self.route,values=tuple(ROUTES),state='readonly',width=14))
        self.context_check=options.add(ttk.Checkbutton(options,text='Use inspected context snapshot',variable=self.use_context))
        reader_bar=FlowBar(self);reader_bar.pack(fill='x',pady=(0,3))
        self.reader_check=reader_bar.add(ttk.Checkbutton(reader_bar,text="Allow this Chat's history reads",variable=self.reader,command=self.reader_changed,takefocus=True))
        self.limits_button=reader_bar.add(ttk.Button(reader_bar,text='Reader limits…',command=self.edit_limits,takefocus=True))
        self.reader_check.bind('<Button-1>',lambda _e:self.reader_check.focus_set(),add='+')
        self.reader_check.bind('<Tab>',lambda _e:self.focus_control(self.limits_button if str(self.limits_button['state'])!='disabled' else self.workspace_check if str(self.workspace_check['state'])!='disabled' else self.editor))
        self.reader_check.bind('<Shift-Tab>',lambda _e:self.focus_control(self.context_check))
        self.limits_button.bind('<Tab>',lambda _e:self.focus_control(self.workspace_check if str(self.workspace_check['state'])!='disabled' else self.editor))
        self.limits_button.bind('<Shift-Tab>',lambda _e:self.focus_control(self.reader_check))
        label=ttk.Label(self,textvariable=self.reader_note,justify='left');label.pack(fill='x');bind_label_wrap(label)
        workspace_bar=FlowBar(self);workspace_bar.pack(fill='x',pady=(0,3))
        self.workspace_check=workspace_bar.add(ttk.Checkbutton(workspace_bar,text='Use reviewed workspace files',variable=self.workspace,command=self.workspace_changed,takefocus=True))
        self.workspace_button=workspace_bar.add(ttk.Button(workspace_bar,text='Review workspace files…',command=self.review_workspace,takefocus=True))
        self.workspace_check.bind('<Tab>',lambda _e:self.focus_control(self.workspace_button))
        self.workspace_check.bind('<Shift-Tab>',lambda _e:self.focus_control(self.limits_button if str(self.limits_button['state'])!='disabled' else self.reader_check))
        self.workspace_button.bind('<Tab>',lambda _e:self.focus_control(self.edit_check if str(self.edit_check['state'])!='disabled' else self.editor))
        self.workspace_button.bind('<Shift-Tab>',lambda _e:self.focus_control(self.workspace_check))
        edit_bar=FlowBar(self);edit_bar.pack(fill='x',pady=(0,3))
        self.edit_check=edit_bar.add(ttk.Checkbutton(edit_bar,text='Propose one file edit',variable=self.edit_generation,command=self.edit_changed,takefocus=True))
        self.edit_setup_button=edit_bar.add(ttk.Button(edit_bar,text='Review edit target…',command=self.prepare_edit,takefocus=True))
        self.edit_check.bind('<Tab>',lambda _e:self.focus_control(self.edit_setup_button))
        self.edit_check.bind('<Shift-Tab>',lambda _e:self.focus_control(self.workspace_button))
        self.edit_setup_button.bind('<Tab>',lambda _e:self.focus_control(self.editor))
        self.edit_setup_button.bind('<Shift-Tab>',lambda _e:self.focus_control(self.edit_check))
        self.editor=tk.Text(self,height=4,width=40,wrap='word',undo=True,bg='#101b2d',fg='#dce6f7',insertbackground='#dce6f7')
        self.editor.pack(fill='x');self.editor.bind('<<Modified>>',self.modified)
        self.editor.bind('<Control-Return>',lambda _e:self.send(True))
        self.editor.bind('<Tab>',lambda e:host.advance(e,False))
        self.editor.bind('<Shift-Tab>',lambda e:host.advance(e,True))
        self.editor.bind('<Control-Tab>',self.literal_tab)
        hint=ttk.Label(self,text='Enter: newline · Ctrl+Enter: Send · Tab: next control · Ctrl+Tab: insert tab',style='Muted.TLabel')
        hint.pack(fill='x');bind_label_wrap(hint)
        bar=FlowBar(self);bar.pack(fill='x',pady=5)
        self.send_button=bar.add(ttk.Button(bar,text='Send',command=lambda:self.send(True)))
        self.queue_button=bar.add(ttk.Button(bar,text='Queue only',command=lambda:self.send(False)))
        self.context_preview_button=bar.add(ttk.Button(bar,text='Context shelf / preview…',command=lambda:host.open_context_preview('Draft preview')))
        self.inspect_button=bar.add(ttk.Button(bar,text='Inspect queue',command=lambda:self.inspect_queue(0)))
        self.run_button=bar.add(ttk.Button(bar,text='Run selected',command=self.run_selected))
        self.cancel_button=bar.add(ttk.Button(bar,text='Cancel active run',command=self.cancel_run))
        label=ttk.Label(self,textvariable=self.message,justify='left');label.pack(fill='x');bind_label_wrap(label)
        self.queue=ttk.Treeview(self,columns=('phase','attempt','profile','id'),show='headings',height=4,selectmode='browse')
        for name,width in (('phase',95),('attempt',60),('profile',70),('id',200)):
            self.queue.heading(name,text=name.title());self.queue.column(name,width=width,minwidth=55 if name!='id' else 80,stretch=name=='id')
        self.queue.pack(fill='x',pady=5);self.queue.bind('<<TreeviewSelect>>',lambda _e:self.controls())
        label=ttk.Label(self,textvariable=self.selected_note,justify='left');label.pack(fill='x');bind_label_wrap(label)
        paging=FlowBar(self);paging.pack(fill='x')
        self.prev= paging.add(ttk.Button(paging,text='Previous inputs',command=lambda:self.inspect_queue(max(0,self.chat_state()['offset']-30))))
        self.next= paging.add(ttk.Button(paging,text='Next inputs',command=lambda:self.inspect_queue(self.chat_state()['offset']+30)))
        self.read_button=paging.add(ttk.Button(paging,text='Read last confirmed reply',command=lambda:self.read_reply(0)))
        self.more_button=paging.add(ttk.Button(paging,text='Next reply excerpt',command=lambda:self.read_reply(self.chat_state()['next_reply'])))
        self.reader_status_button=paging.add(ttk.Button(paging,text='Inspect reader outcome',command=self.inspect_reader))
        self.details_button=paging.add(ttk.Button(paging,text='Input details',command=self.input_details))
        self.call_originals_button=paging.add(ttk.Button(paging,text='Call originals…',command=self.inspect_call_originals))
        self.edit_review_button=paging.add(ttk.Button(paging,text='Review proposed edit…',command=self.review_edit))
        box=ttk.Frame(self);box.pack(fill='both',expand=True)
        self.output=tk.Text(box,height=10,width=45,wrap='word',state='disabled',bg='#101b2d',fg='#dce6f7',takefocus=True)
        self.output.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(box,command=self.output.yview);scroll.pack(side='right',fill='y');self.output.configure(yscrollcommand=scroll.set)
        self.output.bind('<Tab>',lambda e:host.advance(e,False));self.output.bind('<Shift-Tab>',lambda e:host.advance(e,True))
        self.bind('<Destroy>',self.closed,add='+');self.controls()

    def chat_state(self,key=None):
        return self.states.setdefault(key or self.key,dict(draft='',route='Inherit',context=False,reader=False,reader_policy=history_reader_policy(),rows={},offset=0,total=0,
            message='Ready. Send prepares an exact plan, queues once and runs that input. Inference must already be enabled.',
            outstanding=None,reply=None,reply_input=None,text='',next_reply=None,rows_owner=None,page_known=False,reader_views={},
            workspace=False,workspace_selection=None,workspace_owner=None,workspace_views={},workspace_reviewed={},edit_views={},
            edit_generation=False,edit_workspace_selection=None,edit_selection=None,edit_owner=None,edit_reviewed={}))

    def edit_generation_available(self):
        owner=self.host.owner or {}
        return not owner.get('owner_faulted') and 'selected_workspace_edit_generation' in owner.get('capabilities',[]) and owner.get('edit_execution')=='explicit_run_edit_proposal_only'

    def edit_ready(self):
        state=self.chat_state() if self.key else {}
        return bool(self.edit_generation_available() and state.get('edit_selection') and state.get('edit_workspace_selection') and state.get('edit_owner')==self.owner_identity())

    def edit_changed(self):
        if self.edit_generation.get():self.workspace.set(False);self.reader.set(False)
        if self.key:self.chat_state().update(edit_generation=self.edit_generation.get(),workspace=self.workspace.get(),reader=self.reader.get())
        self.controls()

    def prepare_edit(self):
        if not self.key or self.host.pending or not self.edit_generation_available():return
        if self.edit_setup is not None and not self.edit_setup.closed:self.edit_setup.lift();return
        from aurora_chat_edit_selection_panel import EditSelectionReview
        self.edit_setup=EditSelectionReview(self)

    def edit_review_key(self,row):
        return (row['version'],row['workspace_task']['selection_sha256'],row['workspace_edit_task']['selection_sha256'],self.owner_identity())

    def edit_available(self):
        owner=self.host.owner or {}
        return not owner.get('owner_faulted') and owner.get('edit_application')=='explicit_preview_apply_only'

    def review_edit(self):
        if not self.key or self.host.pending or not self.rows_current() or not self.edit_available():return
        row=self.chat_state()['rows'].get(next(iter(self.queue.selection()),''))
        view=self.chat_state()['edit_views'].get(row['entry_id']) if row else None
        if not view or not view.get('candidate_reference') or view.get('input_version')!=row['version']:return
        if self.edit_review is not None and not self.edit_review.closed:self.edit_review.destroy()
        from aurora_chat_edit_panel import EditProposalReview
        self.edit_review=EditProposalReview(self,row,view)

    def workspace_available(self,inspection=False):
        owner=self.host.owner or {}
        return not owner.get('owner_faulted') and ('workspace_turn_inspection' if inspection else 'selected_workspace_reader') in owner.get('capabilities',[])

    def workspace_ready(self):
        state=self.chat_state() if self.key else {}
        return bool(self.workspace_available() and state.get('workspace_selection') and state.get('workspace_owner')==self.owner_identity())

    def workspace_changed(self):
        if self.workspace.get():self.reader.set(False);self.edit_generation.set(False)
        if self.key:self.chat_state().update(workspace=self.workspace.get(),reader=self.reader.get(),edit_generation=self.edit_generation.get())
        self.controls()

    def review_workspace(self):
        if not self.key or self.host.pending or not self.workspace_available():return
        if self.workspace_review is not None and not self.workspace_review.closed:self.workspace_review.lift();return
        self.workspace_review=WorkspaceSelectionReview(self)

    def reader_available(self,inspection=False):
        owner=self.host.owner or {}
        return not owner.get('owner_faulted') and ('reader_turn_inspection' if inspection else 'own_chat_history_reader') in owner.get('capabilities',[])

    @staticmethod
    def limits_text(policy):
        p=policy['limits']
        return f"{p['tool_calls']} reads · {p['model_requests']} model requests · {p['deadline_seconds']}s · {p['metadata_events']} events/page · {p['excerpt_chars']} chars/excerpt · {p['result_bytes']} result bytes"

    def reader_changed(self):
        if self.reader.get():self.workspace.set(False);self.edit_generation.set(False)
        if self.key:self.chat_state().update(reader=self.reader.get(),workspace=self.workspace.get(),edit_generation=self.edit_generation.get())
        self.controls()

    @staticmethod
    def focus_control(widget):
        widget.focus_set();return 'break'

    def edit_limits(self):
        if not self.key or self.host.pending or not self.reader_available():return
        if self.limit_window is not None and self.limit_window.winfo_exists():self.limit_window.lift();return
        key=self.key;window=tk.Toplevel(self);self.limit_window=window;window.title('Reader limits — next message')
        window.transient(self.winfo_toplevel());window.resizable(False,False)
        frame=ttk.Frame(window,padding=12);frame.pack(fill='both',expand=True)
        ttk.Label(frame,text='Local draft only. Queued inputs keep their saved limits.').grid(row=0,column=0,columnspan=2,sticky='w',pady=(0,8))
        self.limit_vars={};labels={'metadata_events':'Events per page','excerpt_chars':'Characters per excerpt','tool_calls':'Total reads',
            'model_requests':'Model requests','deadline_seconds':'Deadline (seconds)','result_bytes':'Result bytes'}
        for index,(name,maximum) in enumerate(LIMITS.items(),1):
            ttk.Label(frame,text=f'{labels[name]} (1–{maximum})').grid(row=index,column=0,sticky='w',padx=(0,12),pady=3)
            var=tk.StringVar(value=str(self.chat_state()['reader_policy']['limits'][name]));self.limit_vars[name]=var
            ttk.Entry(frame,textvariable=var,width=10).grid(row=index,column=1,sticky='ew')
        self.limit_error=tk.StringVar();ttk.Label(frame,textvariable=self.limit_error,wraplength=390).grid(row=7,column=0,columnspan=2,sticky='w')
        def apply():
            if self.key!=key:self.limit_error.set('Chat changed. Close and reopen these limits.');return
            try:policy=history_reader_policy(limits={k:int(v.get()) for k,v in self.limit_vars.items()})
            except (ValueError,TypeError) as error:self.limit_error.set(str(error));return
            self.chat_state()['reader_policy']=policy;window.destroy();self.limit_window=None;self.controls()
        self.limit_apply=ttk.Button(frame,text='Use for next message',command=apply);self.limit_apply.grid(row=8,column=0,sticky='w',pady=(8,0))
        ttk.Button(frame,text='Close',command=window.destroy).grid(row=8,column=1,pady=(8,0))
        window.bind('<Escape>',lambda _e:window.destroy())

    def inspect_reader(self):
        if not self.key or not self.rows_current():return
        row=self.chat_state()['rows'].get(next(iter(self.queue.selection()),''))
        if row and row.get('workspace_edit_task') and (self.edit_available() or self.edit_generation_available()):self.request('edit_status',self.scope(),self.key,entry_id=row['entry_id'],version=row['version'])
        elif row and row.get('workspace_task') and self.workspace_available(True):self.request('workspace_status',self.scope(),self.key,entry_id=row['entry_id'],version=row['version'])
        elif row and row.get('reader_task') and self.reader_available(True):self.request('reader_status',self.scope(),self.key,entry_id=row['entry_id'],version=row['version'])

    def input_details(self):
        if not self.key:return
        entry=next(iter(self.queue.selection()),'');state=self.chat_state();row=state['rows'].get(entry)
        if row:
            state['text']=json.dumps(dict(input=row,reader_outcome=state['reader_views'].get(entry),workspace_outcome=state['workspace_views'].get(entry),edit_outcome=state['edit_views'].get(entry)),indent=2,ensure_ascii=False)
            self.render();self.queue.selection_set(entry)

    def inspect_call_originals(self):
        if not self.key or self.host.pending or not self.rows_current():return
        row=self.chat_state()['rows'].get(next(iter(self.queue.selection()),''));view=self.chat_state()['edit_views' if row and row.get('workspace_edit_task') else 'workspace_views'].get(row['entry_id']) if row else None
        if not view or not view.get('call_evidence') or view.get('input_version')!=row['version']:return
        if self.call_originals is not None and not self.call_originals.closed:self.call_originals.destroy()
        from aurora_chat_workspace_evidence_panel import WorkspaceCallOriginals
        self.call_originals=WorkspaceCallOriginals(self,row,view)

    def literal_tab(self,event):
        event.widget.insert('insert','\t');return 'break'

    def owner_identity(self):
        owner=self.host.owner or {}
        return (owner.get('session_id'),owner.get('owner_id'))

    def rows_current(self):
        return bool(self.key and self.chat_state()['rows_owner']==self.owner_identity() and self.host.owner and self.host.owner.get('owner_id'))

    def modified(self,_event=None):
        if self.editor.edit_modified():
            if self.key and not self.loading:self.chat_state()['draft']=self.editor.get('1.0','end-1c')
            self.editor.edit_modified(False)

    def switch(self):
        if self.key:
            self.chat_state().update(draft=self.editor.get('1.0','end-1c'),route=self.route.get(),context=self.use_context.get(),reader=self.reader.get(),workspace=self.workspace.get(),edit_generation=self.edit_generation.get())
        owner=self.host.owner or {};chat=self.host.selected
        new=(owner.get('catalog_id'),chat) if owner.get('catalog_id') and chat in self.host.rows else None
        if new==self.key:self.controls();return
        if self.edit_review is not None and not self.edit_review.closed:self.edit_review.destroy()
        if self.edit_setup is not None and not self.edit_setup.closed:self.edit_setup.destroy()
        self.key=new;state=self.chat_state() if new else None;self.loading=True
        self.editor.delete('1.0','end')
        if state:self.editor.insert('1.0',state['draft'])
        self.editor.edit_modified(False);self.loading=False
        self.route.set(state['route'] if state else 'Inherit');self.use_context.set(state['context'] if state else False)
        self.reader.set(state['reader'] if state else False)
        self.workspace.set(state['workspace'] if state else False)
        self.edit_generation.set(state['edit_generation'] if state else False)
        self.render()

    def render(self):
        state=self.chat_state() if self.key else None
        selection=next(iter(self.queue.selection()),'');self.queue.delete(*self.queue.get_children())
        if state:
            for entry,row in state['rows'].items():self.queue.insert('','end',iid=entry,values=(row.get('phase','original unavailable'),row.get('attempt','?'),'Edit proposal' if row.get('workspace_edit_task') else 'Workspace' if row.get('workspace_task') else 'Reader' if row.get('reader_task') else 'Text',entry))
            if selection in state['rows']:self.queue.selection_set(selection)
            prefix='Historical input snapshot; Inspect queue before Run. ' if state['rows'] and not self.rows_current() else ''
            coverage=(f" Inputs {state['offset']+len(state['rows'])}/{state['total']}." if state['page_known'] else
                f" Known receipts: {len(state['rows'])}; Inspect queue for page coverage.")
            self.message.set(prefix+state['message']+coverage)
        else:self.message.set('Select a Chat. Drafts stay in this panel session; the legacy composer is separate.')
        self.output.configure(state='normal');self.output.delete('1.0','end')
        if state:self.output.insert('1.0',state['text'])
        self.output.configure(state='disabled');self.controls()

    def controls(self):
        bound=bool(self.key and self.host.owner and self.host.owner.get('owner_id'));idle=not self.host.pending
        state=self.chat_state() if self.key else {};row=state.get('rows',{}).get(next(iter(self.queue.selection()),''))
        available=self.reader_available();workspace_available=self.workspace_available()
        draft_ready=(not self.reader.get() or available) and (not self.workspace.get() or self.workspace_ready()) and (not self.edit_generation.get() or self.edit_ready()) and sum(bool(v.get()) for v in (self.reader,self.workspace,self.edit_generation))<=1
        edit_row=bool(row and row.get('workspace_edit_task'));workspace_row=bool(row and row.get('workspace_task') and not edit_row)
        call_view=state.get('edit_views' if edit_row else 'workspace_views',{}).get(row['entry_id'],{}) if row else {}
        reviewed=bool(workspace_row and state['workspace_reviewed'].get(row['entry_id'])==(row['version'],row['workspace_task']['selection_sha256'],self.owner_identity()))
        self.set_control_label(self.send_button,'Send workspace' if self.workspace.get() else 'Send reader' if self.reader.get() else 'Send')
        self.set_control_label(self.queue_button,'Queue workspace' if self.workspace.get() else 'Queue reader' if self.reader.get() else 'Queue only')
        self.set_control_label(self.run_button,('Run unavailable' if not workspace_available else 'Run workspace' if reviewed else 'Review workspace') if workspace_row else 'Run reader' if row and row.get('reader_task') else 'Run selected')
        self.set_control_label(self.reader_status_button,'Inspect workspace outcome' if workspace_row else 'Inspect reader outcome')
        if edit_row:
            edit_reviewed=state['edit_reviewed'].get(row['entry_id'])==self.edit_review_key(row)
            self.set_control_label(self.run_button,('Generate edit proposal' if edit_reviewed else 'Review queued edit') if row.get('phase')=='queued' and self.edit_generation_available() else 'Inspect edit proposal')
            self.set_control_label(self.reader_status_button,'Inspect edit outcome')
        if self.edit_generation.get():
            self.set_control_label(self.send_button,'Generate proposal');self.set_control_label(self.queue_button,'Queue edit proposal')
        self.reader_note.set(('Next message: history reader. '+self.limits_text(state['reader_policy']) if self.reader.get() and state else 'Next message: ordinary text. History reads are off.')+
            (' Reader mode is unavailable on this controller; turn it off to send text.' if self.reader.get() and not available else ''))
        if self.workspace.get():
            selected=state.get('workspace_selection')
            self.reader_note.set(('Next message: selected workspace reads · '+str(len(selected['manifest']['entries']))+' files · revision '+str(selected['revision'])+'. Declarations are verified at read time.' if self.workspace_ready() else
                'Workspace selection missing or stale. Review files again, or turn this mode off for ordinary text.'))
        self.selected_note.set(('Selected input: history reader · '+row['phase']+'. Saved limits: '+self.limits_text(row['reader_task']['policy'])+
            '. Draft changes do not alter this input.'+(' Inspect reader outcome to confirm acceptance.' if row['phase']=='responded' else '')) if row and row.get('reader_task') else
            'Selected input: ordinary text · '+row['phase']+'.' if row else 'Select an input to inspect its saved profile and outcome.')
        if workspace_row:self.selected_note.set('Selected input: workspace reads · '+row['phase']+' · '+str(row['workspace_task']['source_count'])+' files. '+('Review scope and limits before Run. ' if not reviewed else 'Reviewed selection; queued files and limits remain frozen. ')+('Workspace commands are unavailable on this controller.' if not workspace_available else 'Inspect workspace outcome for saved evidence.'))
        if self.edit_generation.get():
            selected=state.get('edit_selection')
            self.reader_note.set(('Next message: propose one edit to '+selected['target_id']+'. Generation saves a proposal only; Preview/Apply is separate.' if self.edit_ready() else 'Edit selection missing or stale. Review the edit target, or turn this mode off for ordinary text.'))
        if edit_row:self.selected_note.set('Selected input: edit proposal · '+row['phase']+'. '+('Review the frozen target and limits before generation. ' if row['phase']=='queued' else '')+'No file is applied by generation. Inspect outcome, then Review proposed edit separately.')
        for widget,yes in ((self.send_button,bound and idle and draft_ready and not state.get('outstanding')),
                (self.context_preview_button,bound and self.host.context_preview_available()),
                (self.queue_button,bound and idle and draft_ready and not state.get('outstanding')),(self.inspect_button,bound and idle),
                (self.reader_check,bound and idle and (available or self.reader.get())),
                (self.limits_button,bound and idle and self.reader.get() and available),
                (self.workspace_check,bound and idle and (workspace_available or self.workspace.get())),
                (self.workspace_button,bound and idle and workspace_available),
                (self.edit_check,bound and idle and (self.edit_generation_available() or self.edit_generation.get())),
                (self.edit_setup_button,bound and idle and self.edit_generation_available()),
                (self.run_button,bound and idle and self.rows_current() and row and ((edit_row and (self.edit_available() or self.edit_generation_available())) or (not edit_row and row.get('phase')=='queued' and (not workspace_row or workspace_available) and (not row.get('reader_task') or available)))),
                (self.cancel_button,self.active and self.host.pending and not self.cancel_pending),
                (self.reader_status_button,bound and idle and self.rows_current() and row and ((row.get('reader_task') and self.reader_available(True)) or (workspace_row and self.workspace_available(True)) or (edit_row and (self.edit_available() or self.edit_generation_available())))),
                (self.details_button,bound and idle and row),
                (self.call_originals_button,bound and idle and self.rows_current() and row and call_view.get('call_evidence') and call_view.get('input_version')==row['version']),
                (self.edit_review_button,bound and idle and self.rows_current() and edit_row and self.edit_available() and call_view.get('candidate_reference') and call_view.get('input_version')==row['version']),
                (self.read_button,bound and idle and state.get('reply')),
                (self.more_button,bound and idle and state.get('next_reply') is not None),
                (self.prev,bound and idle and state.get('offset',0)>0),
                (self.next,bound and idle and state.get('offset',0)+30<state.get('total',0))):
            widget.configure(state='normal' if yes else 'disabled')
        if self.host.rows.get(self.host.selected,{}).get('managed_reviewer'):
            self.reader_note.set('Temporary child Chat. Use Reviewers for Run, Stop and the frozen route. History remains available.')
            for button in (self.send_button,self.queue_button,self.run_button,self.context_preview_button,
                           self.reader_check,self.limits_button,self.workspace_check,self.workspace_button,
                           self.edit_check,self.edit_setup_button,self.edit_review_button):
                button.configure(state='disabled')
        if self.edit_review is not None:self.edit_review.controls()
        if self.edit_setup is not None and not self.edit_setup.closed:self.edit_setup.current()

    @staticmethod
    def set_control_label(widget,text):
        if widget['text']!=text:
            widget.configure(text=text)
            widget.master._schedule()  # Reflow only changed labels; do not overlap adjacent controls.

    def scope(self):
        owner=self.host.owner
        return dict(session_id=owner['session_id'],owner_id=owner['owner_id'],chat_id=self.key[1])

    def request(self,action,scope,key,**fields):
        return self.host.submit(action,_scope=scope,_callback=self.receive,_key=key,chat_id=scope['chat_id'],**fields)

    def send(self,run):
        if not self.key or self.host.pending or not self.host.owner:return 'break'
        if sum(bool(v.get()) for v in (self.reader,self.workspace,self.edit_generation))>1:self.message.set('Choose one next-message profile. Nothing queued.');return 'break'
        if self.edit_generation.get() and not self.edit_ready():self.message.set('Review the current edit target and limits first. Nothing queued.');return 'break'
        if self.workspace.get() and (self.reader.get() or not self.workspace_ready()):self.message.set('Review the current workspace selection and choose one reader profile. Nothing queued.');return 'break'
        if self.reader.get() and not self.reader_available():self.message.set('Reader mode unavailable. Turn it off for ordinary text; nothing queued.');return 'break'
        state=self.chat_state()
        if state['outstanding']:self.message.set('Previous submission unresolved. Inspect queue before another Send.');return 'break'
        text=self.editor.get('1.0','end-1c')
        if not text.strip() or len(text)>8192:self.message.set('Enter 1–8192 characters. Nothing queued.');return 'break'
        ref=None
        if self.use_context.get():
            context=self.host.context
            if not context or not context.get('reference'):self.message.set('Inspect a saved context revision first, or turn off the context checkbox.');return 'break'
            ref=deepcopy(context['reference'])
        state['draft']=text
        request_id='gui-'+uuid.uuid4().hex;scope=self.scope()
        state['outstanding']=dict(text=text,scope=scope,context=ref,run=run,reader_policy=deepcopy(state['reader_policy']) if self.reader.get() else None,
            workspace_selection=deepcopy(state['edit_workspace_selection'] if self.edit_generation.get() else state['workspace_selection']) if self.workspace.get() or self.edit_generation.get() else None,
            edit_selection=deepcopy(state['edit_selection']) if self.edit_generation.get() else None,
            identity=dict(client_id='chat_composer',request_id=request_id,message_id=request_id))
        override=ROUTES[self.route.get()];state['message']='Preparing selected route; account access is checked only by dispatch.'
        if not self.request('plan',scope,self.key,request_overrides={} if override is None else {'auth.mode':override}):
            state['outstanding']=None
        self.render();return 'break'

    def inspect_queue(self,offset):
        if self.key and self.host.owner:self.request('inputs',self.scope(),self.key,offset=offset,limit=30)

    def run_selected(self):
        if not self.key or self.host.pending or not self.rows_current():return
        row=self.chat_state()['rows'].get(next(iter(self.queue.selection()),''))
        if row and row.get('workspace_edit_task') and row.get('phase')!='queued':self.inspect_reader();return
        if row and row.get('phase')=='queued':self.start_run(self.scope(),self.key,row)

    def start_run(self,scope,key,row):
        if row.get('workspace_edit_task'):
            state=self.chat_state(key)
            if not self.edit_generation_available():state['message']='Edit generation unavailable on this controller. Nothing run.';self.render();return
            if state['edit_reviewed'].get(row['entry_id'])!=self.edit_review_key(row):
                self.request('edit_status',scope,key,entry_id=row['entry_id'],version=row['version']);return
        elif row.get('workspace_task'):
            state=self.chat_state(key)
            if not self.workspace_available():state['message']='Workspace entry unavailable on this controller. Nothing run.';self.render();return
            if state['workspace_reviewed'].get(row['entry_id'])!=(row['version'],row['workspace_task']['selection_sha256'],self.owner_identity()):
                self.request('workspace_status',scope,key,entry_id=row['entry_id'],version=row['version']);return
        if row.get('reader_task') and not self.reader_available():
            self.chat_state(key)['message']='Reader entry unavailable on this controller. Nothing run.';self.render();return
        self.active=dict(scope=deepcopy(scope),key=key,entry_id=row['entry_id'])
        if not self.request('run_edit' if row.get('workspace_edit_task') else 'run_workspace' if row.get('workspace_task') else 'run_reader' if row.get('reader_task') else 'run',scope,key,entry_id=row['entry_id'],version=row['version'],timeout=60):self.active=None

    def _accept_edit(self,state,scope,key,fields,value,row):
        if (value.get('scope')!={'catalog_id':key[0],'chat_id':key[1]} or value.get('entry_id')!=fields['entry_id'] or value.get('input_version')!=fields['version']):raise ValueError('Edit inspection identity changed.')
        selected=checked_workspace_selection(value['selection'],value['scope'])
        from aurora_chat_workspace_edit_policy import checked_edit_selection
        from aurora_chat_edit_panel import edit_outcome_text
        edit=checked_edit_selection(value['edit_selection'],selected)
        if (not row or row['version']!=fields['version'] or not row.get('workspace_edit_task')
                or row['workspace_task']['selection_sha256']!=selection_digest(selected) or row['workspace_edit_task']['selection']!=edit):raise ValueError('Inspected proposal differs from selected input.')
        state['edit_views'][row['entry_id']]=deepcopy(value)
        state['edit_reviewed'][row['entry_id']]=(row['version'],row['workspace_task']['selection_sha256'],row['workspace_edit_task']['selection_sha256'],(scope['session_id'],scope['owner_id']))
        state['message']=edit_outcome_text(value)+' Review proposed edit opens the separate Preview/Apply controls.'
        from aurora_chat_edit_selection_panel import edit_selection_text
        state['text']=state['message']+'\n\n'+edit_selection_text(selected,edit)+'\n\nSaved proposal metadata (no source reread):\n'+json.dumps(value,indent=2,ensure_ascii=False)

    def show_recovered(self,row,message,*,edit=None):
        """Show only the selected receipt. Preserve drafts, pending submissions and the active review."""
        if (not self.key or self.host.pending or self.host.managed()
                or row.get('scope')!={'catalog_id':self.key[0],'chat_id':self.key[1]}):
            raise ValueError('The selected Chat changed during recovery.')
        state=self.chat_state()
        entry=row['entry_id']
        if edit is not None:
            if self.edit_review is not None and not self.edit_review.closed:
                raise ValueError('A different edit is open. Its review has been preserved.')
            self._accept_edit(state,self.scope(),self.key,dict(entry_id=entry,version=row['version']),edit,row)
        else:
            state.update(message=message,text='Selected input '+entry+' · '+row['phase'])
        state.update(rows={entry:deepcopy(row)},offset=0,total=0,page_known=False,rows_owner=self.owner_identity())
        self.render()
        self.queue.selection_set(entry);self.queue.focus(entry);self.controls()
        self.host.tabs.select(self)
        if edit is not None:self.review_edit()

    def receive(self,request,value):
        action=request['action'];scope=request['scope'];key=request['key'];state=self.chat_state(key);fields=request['fields']
        intent=state['outstanding']
        if action=='plan':
            if self.key!=key:state['outstanding']=None;state['message']='Selection changed during preparation. Nothing queued.'
            else:
                plan=value['plan']
                if plan['chat_id']!=scope['chat_id'] or plan['catalog_id']!=key[0]:raise ValueError('Foreign Chat plan.')
                extra={'context_reference':intent['context']} if intent['context'] else {}
                action='enqueue_context' if extra else 'enqueue'
                if intent['reader_policy'] is not None:
                    if not self.reader_available():raise ValueError('Reader capability changed during preparation; nothing queued.')
                    action='enqueue_reader';extra=dict(context_reference=intent['context'],reader_policy=intent['reader_policy'])
                if intent.get('workspace_selection') is not None:
                    if not self.workspace_available():raise ValueError('Workspace capability changed during preparation; nothing queued.')
                    action='enqueue_workspace';extra=dict(context_reference=intent['context'],workspace_selection=intent['workspace_selection'])
                if intent.get('edit_selection') is not None:
                    if not self.edit_generation_available():raise ValueError('Edit generation capability changed; nothing queued.')
                    action='enqueue_edit';extra['edit_selection']=intent['edit_selection']
                state['message']='Queueing exact input on '+plan['route']['mode']+' ('+plan['route']['source']+').'
                self.request(action,scope,key,text=intent['text'],identity=intent['identity'],plan=plan,**extra)
        elif action in ('enqueue','enqueue_context','enqueue_reader','enqueue_workspace','enqueue_edit'):
            row=value['receipt']
            if row.get('scope')!={'catalog_id':key[0],'chat_id':key[1]}:raise ValueError('Foreign input receipt.')
            if action in ('enqueue_workspace','enqueue_edit') and row['workspace_task']['selection_sha256']!=selection_digest(intent['workspace_selection']):raise ValueError('Queued workspace selection changed.')
            if action=='enqueue_edit' and (row['workspace_edit_task']['selection_sha256']!=selection_digest(intent['edit_selection']) or row['identity']!=intent['identity']):raise ValueError('Queued edit target or request identity changed.')
            state['outstanding']=None;state['message']='Input queued.' if value['queued_now'] else 'Duplicate suppressed; no run started.'
            if state['rows_owner']!=(scope['session_id'],scope['owner_id']):state['rows']={};state['offset']=0;state['total']=0
            state['rows_owner']=(scope['session_id'],scope['owner_id'])
            state['page_known']=False
            state['rows'][row['entry_id']]=row;state['total']=max(state['total'],len(state['rows']))
            if action=='enqueue_workspace':
                state['workspace_reviewed'][row['entry_id']]=(row['version'],row['workspace_task']['selection_sha256'],(scope['session_id'],scope['owner_id']))
            if action=='enqueue_edit':state['edit_reviewed'][row['entry_id']]=(row['version'],row['workspace_task']['selection_sha256'],row['workspace_edit_task']['selection_sha256'],(scope['session_id'],scope['owner_id']))
            if state['draft']==intent['text']:state['draft']=''
            if self.key==key and self.editor.get('1.0','end-1c')==intent['text']:
                self.editor.delete('1.0','end');self.editor.edit_modified(False)
            if value['queued_now'] and intent['run'] and self.key==key:self.start_run(scope,key,row)
            elif value['queued_now'] and intent['run']:state['message']='Queued for the original Chat. Selection changed; use Inspect queue / Run selected.'
        elif action=='inputs':
            if value.get('scope')!={'catalog_id':key[0],'chat_id':key[1]}:raise ValueError('Foreign input page.')
            state.update(rows={r['entry_id']:r for r in value['entries']},offset=value['offset'],total=value['total'],rows_owner=(scope['session_id'],scope['owner_id']),page_known=True)
            state['message']='Queue snapshot. Only queued inputs can Run; held/uncertain work needs explicit recovery.'
            if intent and any(r.get('identity')==intent['identity'] for r in value['entries']):
                state['outstanding']=None;state['message']='Original submission found. No resend or automatic run; inspect its phase.'
                if state['draft']==intent['text']:state['draft']=''
                if self.key==key and self.editor.get('1.0','end-1c')==intent['text']:
                    self.editor.delete('1.0','end');self.editor.edit_modified(False)
        elif action=='run_edit':
            self.active=None
            previous=state['rows'].get(fields['entry_id']);returned=value.get('input',{})
            if (value.get('scope')!={'catalog_id':key[0],'chat_id':key[1]} or value.get('input',{}).get('entry_id')!=fields['entry_id']
                    or value.get('status')!='proposed' or value.get('proposal_status') not in ('proposed','no_change')
                    or value.get('application_available') is not False or value.get('write_dispatched') is not False
                    or not value.get('response') or not value.get('terminal') or not previous
                    or returned.get('workspace_edit_task')!=previous.get('workspace_edit_task') or returned.get('identity')!=previous.get('identity')):raise ValueError('Proposal completion is not confirmed by this receipt.')
            row=value['input'];state['rows'][row['entry_id']]=row
            state['message']='Proposal saved; no file was applied. Inspect its evidence and use Review proposed edit for separate Preview/Apply.'
            state['text']=state['message']+'\n\n'+json.dumps(value,indent=2,ensure_ascii=False)
            if self.key==key:
                self.render();self.queue.selection_set(row['entry_id']);self.controls()
                self.request('edit_status',scope,key,entry_id=row['entry_id'],version=row['version'])
        elif action in ('run','run_reader','run_workspace'):
            self.active=None
            if value.get('scope')!={'catalog_id':key[0],'chat_id':key[1]}:raise ValueError('Foreign run result.')
            if action in ('run_reader','run_workspace'):
                terminal=value.get('terminal',{});reply=value.get('response',{})
                if (terminal.get('outcome')!='accepted' or terminal.get('final_reference')!={k:reply.get(k) for k in ('event_id','event_hash')}
                        or value.get('input',{}).get('entry_id')!=fields['entry_id']):
                    raise ValueError('Reader final acceptance is not confirmed by this receipt.')
            row=value['input'];state['rows'][row['entry_id']]=row;state['reply']=value['response'];state['reply_input']=row['entry_id'];state['next_reply']=None
            state['message']=(f"Reader answer accepted · {value['request_count']} model requests · {value['tool_call_count']} reads · {value['emitted_result_bytes']} result bytes. Read reply for the original answer."
                if action=='run_reader' else 'Response received. Reply commands were not executed. Read reply for the original text.')
            if action=='run_reader':state['reader_views'][row['entry_id']]=deepcopy(value)
            if action=='run_workspace':
                state['workspace_views'][row['entry_id']]=deepcopy(value)
                state['message']=f"Workspace answer accepted · {value['request_count']} model requests · {value['tool_call_count']} calls · {value['emitted_result_bytes']} saved result bytes. Read reply for the original answer."
            if self.key==key:self.read_reply(0)
        elif action=='workspace_status':
            if (value.get('scope')!={'catalog_id':key[0],'chat_id':key[1]} or value.get('entry_id')!=fields['entry_id'] or value.get('input_version')!=fields['version']):raise ValueError('Workspace inspection identity changed.')
            selected=checked_workspace_selection(value['selection'],value['scope']);row=state['rows'].get(fields['entry_id'])
            if not row or row['version']!=fields['version'] or row['workspace_task']['selection_sha256']!=selection_digest(selected):raise ValueError('Inspected selection differs from queued input.')
            state['workspace_views'][row['entry_id']]=deepcopy(value)
            state['workspace_reviewed'][row['entry_id']]=(row['version'],selection_digest(selected),(scope['session_id'],scope['owner_id']))
            labels={'accepted':'Workspace answer accepted','final_staged':'Answer saved; acceptance unconfirmed. Do not resend','unresolved':'Workspace outcome unresolved; no replay','failed':'Workspace failed','cancelled':'Workspace cancelled','not_recorded':'No workspace run recorded. Review below, then Run workspace to start'}
            state['message']=labels[value['status']]+f" · {value['recorded_results']}/{value['tool_call_count']} saved results · {value['pending_calls']} unresolved calls."
            if value['status']=='accepted':state['reply']=value['final'];state['reply_input']=fields['entry_id'];state['next_reply']=None
            elif state.get('reply_input')==fields['entry_id']:state['reply']=None;state['next_reply']=None
            state['text']=state['message']+'\n\n'+selection_text(selected)+'\n\nInspection does not reread files, resend work or include context.\n\nExact recorded evidence:\n'+json.dumps({k:v for k,v in value.items() if k!='selection'},indent=2)
        elif action=='edit_status':
            self._accept_edit(state,scope,key,fields,value,state['rows'].get(fields['entry_id']))
        elif action=='reader_status':
            if value.get('scope')!={'catalog_id':key[0],'chat_id':key[1]} or value.get('entry_id')!=fields['entry_id'] or value.get('input_version')!=fields['version']:
                raise ValueError('Reader inspection identity changed.')
            state['reader_views'][fields['entry_id']]=deepcopy(value)
            labels={'accepted':'Reader answer accepted','final_staged':'Answer saved; acceptance unconfirmed. Do not resend',
                'unresolved':'Reader outcome unresolved; no replay','failed':'Reader failed','cancelled':'Reader cancelled',
                'not_recorded':'No reader lifecycle recorded for this attempt'}
            state['message']=labels[value['status']]+f" · {value['submission_count']} submission admissions · {value['recorded_results']}/{value['tool_call_count']} read results · {value['pending_calls']} unresolved reads."
            if value['status']=='accepted':
                state['reply']=value['final'];state['reply_input']=fields['entry_id'];state['next_reply']=None
            state['text']=state['message']+'\n\nSubmission admissions mean possible I/O, not remote confirmation. Inspecting does not resend or include context.\n\n'+json.dumps(value,indent=2)
        elif action=='read_original':
            if value.get('scope')!={'catalog_id':key[0],'chat_id':key[1]} or any(value.get(k)!=fields[k] for k in ('event_id','event_hash','offset')):
                raise ValueError('Original reply reference changed.')
            state['text']='Reply input: '+state['reply_input']+'\n\n'+value['text']+f"\n\n[Original excerpt {value['offset']}–{value['offset']+len(value['text'])} of {value['total_chars']} characters; {value['omitted_after']} remaining]"
            state['next_reply']=value['offset']+len(value['text']) if value['omitted_after'] else None
        if self.key==key:self.render()

    def failed(self,request):
        if self.workspace_review is not None:self.workspace_review.failed(request)
        if self.call_originals is not None:self.call_originals.failed(request)
        if self.edit_review is not None:self.edit_review.failed(request)
        if self.edit_setup is not None:self.edit_setup.failed(request)
        if request.get('callback')!=self.receive:return
        state=self.chat_state(request['key']);action=request['action']
        if action=='plan':state['outstanding']=None
        if action in ('run','run_reader','run_workspace','run_edit'):self.active=None
        state['message']='Action not confirmed. Refresh status and Inspect queue; do not infer completion or resend.'
        if self.key==request['key']:self.render()

    def read_reply(self,offset):
        if not self.key or not self.host.owner:return
        reply=self.chat_state()['reply']
        if reply:self.request('read_original',self.scope(),self.key,event_id=reply['event_id'],event_hash=reply['event_hash'],offset=offset,limit=2048)

    def cancel_run(self):
        if not self.active or self.cancel_pending:return
        active=deepcopy(self.active)
        try:
            self.cancel_client.start(encode_request('cancel_run',**active['scope'],entry_id=active['entry_id']))
            self.cancel_pending=active;self._after=self.after(80,self.poll_cancel)
        except Exception:self.message.set('Cancellation unconfirmed; inspect the original run. No resend.')
        self.controls()

    def poll_cancel(self):
        self._after=None
        if not self.cancel_pending:return
        receipt=self.cancel_client.poll()
        if receipt is None:self._after=self.after(80,self.poll_cancel);return
        active=self.cancel_pending;self.cancel_pending=None
        from aurora_chat_workspace_panel import chat_readback
        try:chat_readback(receipt,'cancel_run');message='Cancellation requested. Remote effects remain unconfirmed; inspect the final input receipt.'
        except Exception:message='Cancellation unconfirmed; inspect the original run. No resend.'
        self.chat_state(active['key'])['message']=message
        if self.key==active['key']:self.render()
        self.controls()

    def closed(self,event):
        if event.widget is not self:return
        if self.workspace_review is not None and not self.workspace_review.closed:self.workspace_review.destroy()
        if self.call_originals is not None and not self.call_originals.closed:self.call_originals.destroy()
        if self.edit_review is not None and not self.edit_review.closed:self.edit_review.destroy()
        if self.edit_setup is not None and not self.edit_setup.closed:self.edit_setup.destroy()
        if self.limit_window is not None and self.limit_window.winfo_exists():self.limit_window.destroy()
        if self._after is not None:self.after_cancel(self._after);self._after=None
        self.cancel_client.pending=None;self.cancel_pending=None
