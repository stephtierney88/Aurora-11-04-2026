"""Explicit generation target preparation, reusing the read selection/browser UI."""
from copy import deepcopy
import tkinter as tk
from tkinter import ttk

from aurora_chat_workspace_review_panel import WorkspaceSelectionReview,parse_sources,selection_text
from aurora_chat_workspace_edit_policy import checked_edit_selection,edit_selection
from aurora_chat_workspace_policy import checked_workspace_selection
from aurora_execution_history import canonical
from aurora_panel_layout import FlowBar,bind_label_wrap


def edit_selection_text(workspace,edit):
    target=next(s for s in workspace['manifest']['entries'] if s['source_id']==edit['target_id'])
    text=selection_text(workspace).replace('File declarations: NOT VERIFIED. Exact size and SHA-256 are checked at each read.',
        'Target revision and file identity were observed during preparation. Other files are checked when read; all reads recheck revisions.')
    return (text+'\n\nProposal target: '+target['path']+'\nTarget identity: '+str(edit['target_identity'])+
        '\nTarget/replacement limits: '+str(edit['max_target_bytes'])+'/'+str(edit['max_replacement_bytes'])+' UTF-8 bytes.'+
        '\nGeneration saves one proposal only. It never writes the target. Editor policy remains unknown; Preview/Apply needs its own later review.')


class EditSelectionReview(WorkspaceSelectionReview):
    """Prepare one edit selection; Use changes only the local next-message draft."""
    def __init__(self,composer):
        self.retired=False;self.prepared_edit=None
        super().__init__(composer)
        self.title('Prepare an edit proposal — next message');self.geometry('760x760');self.minsize(440,600)
        state=composer.chat_state();self.editor.delete('1.0','end');self.editor.insert('1.0',state.get('edit_manifest_text',state.get('workspace_manifest_text','[]')))
        policy=state.get('edit_policy')
        if policy:
            for k,v in self.variables.items():v.set(str(policy['limits'][k]))
        options=ttk.Frame(self.editor.master);options.pack(fill='x',after=self.editor,pady=5)
        label=ttk.Label(options,text='Choose one target from the declared files. Other selected files provide read-only context.',justify='left');label.pack(fill='x');bind_label_wrap(label)
        bar=FlowBar(options);bar.pack(fill='x')
        self.target=tk.StringVar();self.choices={}
        self.target_box=bar.add(ttk.Combobox(bar,textvariable=self.target,state='readonly',width=32,postcommand=self.refresh_targets))
        self.target.trace_add('write',self.invalidate)
        self.max_target=tk.StringVar(value=str(state.get('edit_max_target',8192)))
        replacement=state.get('edit_max_replacement');self.max_replacement=tk.StringVar(value='' if replacement is None else str(replacement))
        bar=FlowBar(options);bar.pack(fill='x')
        bar.add(ttk.Label(bar,text='Target byte cap (1–8192)'));bar.add(ttk.Entry(bar,textvariable=self.max_target,width=7))
        bar.add(ttk.Label(bar,text='Replacement cap (blank = policy)'));bar.add(ttk.Entry(bar,textvariable=self.max_replacement,width=7))
        self.max_target.trace_add('write',self.invalidate);self.max_replacement.trace_add('write',self.invalidate)
        self.refresh_targets()
        selected=state.get('edit_selection')
        if selected:
            self.target.set(next((label for label,sid in self.choices.items() if sid==selected['target_id']),''))
        self.prepare_button.configure(text='Prepare edit target');self.prepare_button.master._schedule()
        self.apply_button.configure(text='Use for proposal generation')
        self.message.set('Select a target and Prepare. This observes its revision and identity but does not queue, call the model or write a file.')
        self.editor.edit_modified(False)

    def current(self):
        if not super().current() and not self.retired:
            self.retired=True
            if not self.closed:
                self.invalidate();self.message.set('Chat/controller changed. This preparation is retired; close it and review the current target again.')
        return not self.retired and super().current()

    def refresh_targets(self):
        try:sources=parse_sources(self.editor.get('1.0','end-1c'))
        except (ValueError,TypeError):sources=[]
        choices={s['path']+' ['+s['source_id']+']':s['source_id'] for s in sources}
        if choices!=self.choices:
            self.choices=choices;self.target_box.configure(values=tuple(choices))
            if self.target.get() not in choices:self.target.set('')

    def invalidate(self,*_args):
        super().invalidate();self.prepared_edit=None
        if hasattr(self,'target_box'):self.refresh_targets()

    def values(self):
        sources,policy=super().values()
        target_id=self.choices.get(self.target.get())
        if not target_id or target_id not in {s['source_id'] for s in sources}:raise ValueError('Choose one target from the current manifest.')
        maximum=int(self.max_target.get());replacement=int(self.max_replacement.get()) if self.max_replacement.get().strip() else None
        if not 1<=maximum<=8192 or replacement is not None and not 1<=replacement<=8192:raise ValueError('Edit byte caps must be 1–8192; blank replacement uses the selected policy.')
        return sources,policy,dict(target_id=target_id,editor_policy='unknown',max_target_bytes=maximum,max_replacement_bytes=replacement)

    def prepare(self):
        if not self.current() or self.c.host.pending:self.message.set('Chat/controller changed or busy. Reopen this preparation.');return
        try:sources,policy,options=self.values()
        except (ValueError,TypeError) as error:self.message.set(str(error));return
        self.invalidate();self.editor.edit_modified(False);self.frozen=deepcopy((sources,policy,options));state=self.c.chat_state()
        state.update(edit_manifest_text=self.editor.get('1.0','end-1c'),edit_policy=policy,edit_max_target=options['max_target_bytes'],edit_max_replacement=options['max_replacement_bytes'])
        revision=(state.get('edit_workspace_selection') or {}).get('revision',0)+1
        if self.c.host.submit('prepare_edit',_scope=self.scope,_callback=self.receive,_key=self.key,
                chat_id=self.key[1],sources=sources,workspace_policy=policy,selection_revision=revision,**options):
            self.message.set('Observing the exact target revision and identity. No model request, queue entry or write.')

    def receive(self,request,value):
        if not self.current():return
        try:
            if canonical(self.values())!=canonical(self.frozen):raise ValueError('Draft changed during preparation. Prepare again explicitly.')
            fields=request['fields'];workspace=checked_workspace_selection(value['selection'],dict(catalog_id=self.key[0],chat_id=self.key[1]))
            edit=checked_edit_selection(value['edit_selection'],workspace)
            expected=edit_selection(workspace,target_identity=edit['target_identity'],**{k:fields[k] for k in ('target_id','editor_policy','max_target_bytes','max_replacement_bytes')})
            if (workspace['manifest']['entries']!=fields['sources'] or workspace['policy']!=fields['workspace_policy'] or workspace['revision']!=fields['selection_revision']
                    or workspace['controller_session']!=self.scope['session_id'] or edit!=expected
                    or any(value.get(k) is not True for k in ('root_identity_verified','target_revision_observed','target_identity_observed'))
                    or value.get('file_contents_returned') is not False or value.get('application_available') is not False or value.get('write_dispatched') is not False):raise ValueError('Edit preparation identity or evidence changed.')
        except (ValueError,TypeError,KeyError) as error:self.invalidate();self.message.set(str(error));return
        self.prepared=workspace;self.prepared_edit=edit
        self.output.configure(state='normal');self.output.delete('1.0','end');self.output.insert('1.0',edit_selection_text(workspace,edit));self.output.configure(state='disabled')
        self.apply_button.configure(state='normal');self.message.set('Review the target, identity and limits. Use changes only the next-message draft; generation cannot Apply.')

    def apply(self):
        if not self.current() or self.c.host.pending or self.prepared is None or self.prepared_edit is None:return
        try:
            if canonical(self.values())!=canonical(self.frozen):self.invalidate();return
        except (ValueError,TypeError):self.invalidate();return
        self.c.chat_state().update(edit_workspace_selection=deepcopy(self.prepared),edit_selection=deepcopy(self.prepared_edit),edit_owner=self.c.owner_identity(),edit_generation=True)
        self.c.edit_generation.set(True);self.c.edit_changed();self.destroy()
