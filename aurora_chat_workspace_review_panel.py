"""Reviewed explicit workspace declarations; no local file reads or implicit sends."""
from copy import deepcopy
import hashlib
import json
import tkinter as tk
from tkinter import ttk

from aurora_agent_manifest import _unique_object
from aurora_chat_workspace_policy import workspace_manifest, workspace_policy, checked_workspace_selection, LIMITS
from aurora_execution_history import canonical
from aurora_panel_layout import FlowBar, bind_label_wrap


def parse_sources(text):
    if len(text.encode('utf-8'))>16384:raise ValueError('Manifest text exceeds 16 KiB.')
    return workspace_manifest(json.loads(text,object_pairs_hook=_unique_object))['entries']


def selection_digest(selection):
    return hashlib.sha256(canonical(selection)).hexdigest()


def selection_text(selection):
    p=selection['policy']['limits']
    lines=['Selected Chat: '+selection['scope']['chat_id'],
        'Workspace: '+selection['direct_binding']['workspace_root'],
        'Selection revision: '+str(selection['revision']),
        'Service: '+selection['direct_service_id'],
        'File declarations: NOT VERIFIED. Exact size and SHA-256 are checked at each read.',
        f"Limits: {p['tool_calls']} calls / {p['model_requests']} model requests / {p['deadline_seconds']}s / {p['excerpt_bytes']} bytes per excerpt / {p['result_bytes']} result bytes / {p['metadata_events']} files per page.",
        'Sources:']
    for source in selection['manifest']['entries']:
        lines += [source['label']+' · '+source['path'],
            f"  ID {source['source_id']} · {source['source_bytes']} bytes · SHA-256 {source['expected_sha256']}"]
    lines += ['Only these files can be read. No writes or process commands. Preparing does not queue or run a message.']
    return '\n'.join(lines)


class WorkspaceSelectionReview(tk.Toplevel):
    """Prepare with the controller, then separately apply a reviewed local draft."""
    def __init__(self,composer):
        super().__init__(composer);self.c=composer;self.key=composer.key;self.scope=composer.scope()
        self.prepared=None;self.frozen=None;self.closed=False;self.browser=None
        self.title('Review workspace files — next message');self.transient(composer.winfo_toplevel())
        self.geometry('720x680');self.minsize(420,480)
        frame=ttk.Frame(self,padding=10);frame.pack(fill='both',expand=True)
        note=ttk.Label(frame,text='Browse the selected workspace and discover revisions, or paste an explicit JSON manifest. File listing/hashing uses the controller; this editor never opens source files.',justify='left')
        note.pack(fill='x');bind_label_wrap(note)
        self.editor=tk.Text(frame,height=7,width=40,wrap='word',undo=True);self.editor.pack(fill='both',expand=True,pady=5)
        state=composer.chat_state();self.editor.insert('1.0',state.get('workspace_manifest_text','[]'))
        self.editor.bind('<Tab>',lambda e:composer.host.advance(e,False));self.editor.bind('<Shift-Tab>',lambda e:composer.host.advance(e,True))
        limits=ttk.Frame(frame);limits.pack(fill='x');limits.columnconfigure(1,weight=1)
        self.variables={};policy=state.get('workspace_policy') or workspace_policy(limits={'excerpt_bytes':1024,'deadline_seconds':30})
        labels={'metadata_events':'Files per page','excerpt_bytes':'Bytes per excerpt','tool_calls':'Total calls','model_requests':'Model requests','deadline_seconds':'Deadline (seconds)','result_bytes':'Result bytes'}
        for i,(name,maximum) in enumerate(LIMITS.items()):
            ttk.Label(limits,text=f'{labels[name]} (1–{maximum})').grid(row=i,column=0,sticky='w',padx=(0,8))
            var=tk.StringVar(value=str(policy['limits'][name]));self.variables[name]=var
            ttk.Entry(limits,textvariable=var,width=10).grid(row=i,column=1,sticky='w')
            var.trace_add('write',self.invalidate)
        bar=FlowBar(frame);bar.pack(fill='x',pady=6)
        self.browse_button=bar.add(ttk.Button(bar,text='Browse workspace files…',command=self.browse,
            state='normal' if 'workspace_file_discovery' in (composer.host.owner or {}).get('capabilities',[]) else 'disabled'))
        self.prepare_button=bar.add(ttk.Button(bar,text='Prepare review',command=self.prepare))
        self.apply_button=bar.add(ttk.Button(bar,text='Use reviewed selection',command=self.apply,state='disabled'))
        bar.add(ttk.Button(bar,text='Close',command=self.destroy))
        self.message=tk.StringVar(value='Uses the controller’s already selected direct workspace. Review its exact scope below before applying.')
        label=ttk.Label(frame,textvariable=self.message,justify='left');label.pack(fill='x');bind_label_wrap(label)
        box=ttk.Frame(frame);box.pack(fill='both',expand=True)
        self.output=tk.Text(box,height=9,width=40,wrap='word',state='disabled');self.output.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(box,command=self.output.yview);scroll.pack(side='right',fill='y');self.output.configure(yscrollcommand=scroll.set)
        self.output.bind('<Tab>',lambda e:composer.host.advance(e,False));self.output.bind('<Shift-Tab>',lambda e:composer.host.advance(e,True))
        self.editor.edit_modified(False);self.editor.bind('<<Modified>>',self.changed)
        self.bind('<Escape>',lambda _e:self.destroy());self.bind('<Destroy>',self.on_destroy,add='+')

    def current(self):
        return not self.closed and self.c.key==self.key and self.c.owner_identity()==(self.scope['session_id'],self.scope['owner_id'])

    def browse(self):
        if not self.current() or self.c.host.pending or 'workspace_file_discovery' not in (self.c.host.owner or {}).get('capabilities',[]):return
        if self.browser is not None and not self.browser.closed:self.browser.lift();return
        from aurora_chat_workspace_browser_panel import WorkspaceFileBrowser
        self.browser=WorkspaceFileBrowser(self);self.browser.browse('.')

    def values(self):
        return parse_sources(self.editor.get('1.0','end-1c')),workspace_policy(limits={k:int(v.get()) for k,v in self.variables.items()})

    def invalidate(self,*_args):
        self.prepared=None
        if hasattr(self,'apply_button'):self.apply_button.configure(state='disabled')

    def changed(self,_event=None):
        if self.editor.edit_modified():self.invalidate();self.editor.edit_modified(False)

    def prepare(self):
        if not self.current() or self.c.host.pending:self.message.set('Chat/controller changed or busy. Close and reopen this review.');return
        try:sources,policy=self.values()
        except (ValueError,TypeError) as error:self.message.set(str(error));return
        self.invalidate();self.editor.edit_modified(False);self.frozen=deepcopy((sources,policy));state=self.c.chat_state()
        state['workspace_manifest_text']=self.editor.get('1.0','end-1c');state['workspace_policy']=policy
        revision=(state.get('workspace_selection') or {}).get('revision',0)+1
        if self.c.host.submit('prepare_workspace',_scope=self.scope,_callback=self.receive,_key=self.key,
                chat_id=self.key[1],sources=sources,workspace_policy=policy,selection_revision=revision):
            self.message.set('Preparing exact controller/workspace association. Nothing queued or read.')

    def receive(self,request,value):
        if not self.current():return
        try:
            if canonical(self.values())!=canonical(self.frozen):self.message.set('Draft changed during preparation. Prepare review again.');return
            selected=checked_workspace_selection(value['selection'],dict(catalog_id=self.key[0],chat_id=self.key[1]))
            if (selected['manifest']['entries']!=request['fields']['sources'] or selected['policy']!=request['fields']['workspace_policy']
                    or selected['revision']!=request['fields']['selection_revision'] or selected['controller_session']!=self.scope['session_id']
                    or value.get('root_identity_verified') is not True or value.get('file_contents_read') is not False):raise ValueError('Workspace preparation identity changed.')
        except (ValueError,TypeError,KeyError) as error:self.invalidate();self.message.set(str(error));return
        self.prepared=selected;self.output.configure(state='normal');self.output.delete('1.0','end');self.output.insert('1.0',selection_text(selected));self.output.configure(state='disabled')
        self.apply_button.configure(state='normal');self.message.set('Review the exact workspace, files and limits. Applying changes only the next-message draft.')

    def apply(self):
        if not self.current() or self.c.host.pending or self.prepared is None:return
        try:
            if canonical(self.values())!=canonical(self.frozen):self.invalidate();return
        except (ValueError,TypeError):self.invalidate();return
        self.c.chat_state().update(workspace_selection=deepcopy(self.prepared),workspace_owner=self.c.owner_identity(),workspace=True)
        self.c.workspace.set(True);self.c.workspace_changed();self.destroy()

    def failed(self,request):
        if self.browser is not None:self.browser.failed(request)
        if not self.closed and request.get('callback')==self.receive:
            self.invalidate();self.message.set('Preparation unconfirmed. Refresh controller status, then reopen review. Nothing queued.')

    def on_destroy(self,event):
        if event.widget is self:self.closed=True
