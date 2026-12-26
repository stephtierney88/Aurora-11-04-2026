"""Read-only agent setup inspector. No worker/provider/settings activation."""
from concurrent.futures import ThreadPoolExecutor
import threading
import tkinter as tk
from tkinter import filedialog, ttk

from aurora_agent_manifest import MAX_PEERS
from aurora_agent_manifest_files import preview_agent_manifest_files, manifest_preview_text
from aurora_panel_layout import FlowBar, FocusViewport, fit_popout_window
from aurora_transcript_detail import TranscriptDetail


class AgentManifestPane(ttk.Frame):
    def __init__(self, parent, *, reserved_roots=()):
        super().__init__(parent, padding=12)
        self.fixed_roots=tuple(dict.fromkeys(str(p) for p in reserved_roots))
        if len(self.fixed_roots)>MAX_PEERS:raise ValueError('Too many reserved roots')
        self.candidate=None;self.peers=[];self.extra_roots=[];self.result=None
        self.generation=0;self.pending=None;self.cancel=threading.Event();self.closing=False
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='aurora-manifest-preview')
        self.status=tk.StringVar(value='Choose an agent manifest. No agent will start; credential stores are not read.')
        ttk.Label(self,text='Agent setup preview',font=('Segoe UI',16,'bold')).pack(anchor='w')
        bar=FlowBar(self);bar.pack(fill='x',pady=8)
        for label,callback in [('Choose manifest…',self.choose_candidate),('Add peers…',self.choose_peers),('Reserve folder…',self.choose_root)]:
            bar.add(ttk.Button(bar,text=label,command=callback))
        self.preview_button=ttk.Button(bar,text='Preview',command=self.preview);bar.add(self.preview_button)
        self.cancel_button=ttk.Button(bar,text='Cancel read',command=self.cancel_read);bar.add(self.cancel_button)
        status=ttk.Label(self,textvariable=self.status);status.pack(fill='x',pady=(0,8))
        status.bind('<Configure>',lambda e:status.configure(wraplength=max(120,e.width-8)))
        self.tabs=ttk.Notebook(self);self.tabs.pack(fill='both',expand=True)
        self.sources=ttk.Frame(self.tabs,padding=6);self.preview_page=ttk.Frame(self.tabs,padding=6)
        self.tabs.add(self.sources,text='Sources & coverage');self.tabs.add(self.preview_page,text='Preview snapshot')
        self.tree=ttk.Treeview(self.sources,columns=('role','path'),show='headings',height=8,selectmode='extended')
        self.tree.heading('role',text='Use');self.tree.column('role',width=125,minwidth=90,stretch=False)
        self.tree.heading('path',text='Selected file / reserved folder');self.tree.column('path',width=480,minwidth=120)
        y=ttk.Scrollbar(self.sources,orient='vertical',command=self.tree.yview)
        x=ttk.Scrollbar(self.sources,orient='horizontal',command=self.tree.xview)
        self.tree.configure(yscrollcommand=y.set,xscrollcommand=x.set)
        self.sources.columnconfigure(0,weight=1);self.sources.rowconfigure(0,weight=1)
        self.tree.grid(row=0,column=0,sticky='nsew');y.grid(row=0,column=1,sticky='ns');x.grid(row=1,column=0,sticky='ew')
        ttk.Button(self.sources,text='Remove selected',command=self.remove_selected).grid(row=2,column=0,sticky='w',pady=6)
        help_label=ttk.Label(self.sources,text='Only listed sources are read. Fixed reservations cannot be removed. Other live owners remain unknown.')
        help_label.grid(row=3,column=0,columnspan=2,sticky='ew')
        help_label.bind('<Configure>',lambda e:help_label.configure(wraplength=max(120,e.width-8)))
        self.detail=TranscriptDetail(self.preview_page,readable_formatter=manifest_preview_text)
        self.detail.pack(fill='both',expand=True);self.detail.show({})
        self.bind('<Destroy>',lambda e:self.close() if e.widget is self else None,add='+')
        self._after=self.after(80,self.poll);self.refresh_sources();self.controls()

    def refresh_sources(self):
        self.tree.delete(*self.tree.get_children())
        if self.candidate:self.tree.insert('', 'end',iid='agent',values=('Agent manifest',self.candidate))
        for role,values,label in [('peer',self.peers,'Peer manifest'),('fixed',self.fixed_roots,'Reserved (fixed)'),('extra',self.extra_roots,'Reserved folder')]:
            for i,path in enumerate(values):self.tree.insert('','end',iid=f'{role}:{i}',values=(label,path))

    def changed(self):
        self.generation+=1;self.cancel.set();self.refresh_sources();self.tabs.select(self.sources)
        self.status.set('Selections changed. Preview to compare. Previous snapshot is historical.' if self.result else 'Selected sources only. Preview to inspect; nothing will start.')
        self.controls()

    def set_candidate(self, path):
        self.candidate=str(path);self.changed()

    def add_peers(self, paths):
        values=list(dict.fromkeys([*self.peers,*(str(p) for p in paths)]))
        if len(values)>MAX_PEERS:self.status.set('Select at most 32 peer files. Selection unchanged.');return
        self.peers=values;self.changed()

    def add_root(self, path):
        value=str(path)
        if value in (*self.fixed_roots,*self.extra_roots):return
        if len(self.fixed_roots)+len(self.extra_roots)>=MAX_PEERS:self.status.set('At most 32 reserved folders.');return
        self.extra_roots.append(value);self.changed()

    def choose_candidate(self):
        path=filedialog.askopenfilename(parent=self.winfo_toplevel(),title='Choose agent manifest JSON',filetypes=[('JSON','*.json'),('All files','*')])
        if path:self.set_candidate(path)

    def choose_peers(self):
        paths=filedialog.askopenfilenames(parent=self.winfo_toplevel(),title='Choose peer manifest JSON files',filetypes=[('JSON','*.json'),('All files','*')])
        if paths:self.add_peers(paths)

    def choose_root(self):
        path=filedialog.askdirectory(parent=self.winfo_toplevel(),title='Reserve an existing runtime, ledger or owner folder')
        if path:self.add_root(path)

    def remove_selected(self):
        selected=set(self.tree.selection())
        if 'agent' in selected:self.candidate=None
        self.peers=[p for i,p in enumerate(self.peers) if f'peer:{i}' not in selected]
        self.extra_roots=[p for i,p in enumerate(self.extra_roots) if f'extra:{i}' not in selected]
        self.changed()

    def controls(self):
        self.preview_button.configure(state='normal' if self.candidate and self.pending is None and not self.closing else 'disabled')
        self.cancel_button.configure(state='normal' if self.pending is not None and not self.cancel.is_set() else 'disabled')

    def preview(self):
        if not self.candidate or self.pending is not None or self.closing:return
        self.cancel=threading.Event();cancel=self.cancel
        def check():
            if cancel.is_set():raise RuntimeError('Read cancelled')
        self.request_generation=self.generation
        self.pending=self.executor.submit(preview_agent_manifest_files,self.candidate,peers=tuple(self.peers),
            reserved_roots=(*self.fixed_roots,*self.extra_roots),check=check)
        self.status.set('Reading selected manifests and local metadata… previous result remains historical.');self.controls()

    def cancel_read(self):
        self.cancel.set();self.status.set('Cancelling read. Previous snapshot remains historical.');self.controls()

    def poll(self):
        if self.closing:return
        if self.pending is not None and self.pending.done():
            try:
                value=self.pending.result()
                if self.cancel.is_set() or self.request_generation!=self.generation:
                    self.status.set('Read discarded after cancellation/selection change. Preview again. Previous snapshot is historical.')
                else:
                    changed=self.result is not None and self.result['sources']!=value['sources']
                    self.result=value;self.detail.show(value);self.tabs.select(self.preview_page)
                    self.status.set(('Source set/content changed. ' if changed else '')+value['preview']['status'].title()+
                        ' declaration snapshot only · no activation or verified account. Refresh with Preview.')
            except Exception as error:
                self.status.set('Preview not completed: '+str(error)+'. Previous snapshot remains historical; no activation.')
            finally:self.pending=None
        self.controls();self._after=self.after(100,self.poll)

    def close(self):
        if self.closing:return
        self.closing=True;self.cancel.set();self.after_cancel(self._after)
        self.cleanup_future=self.executor.submit(lambda:None)
        self.executor.shutdown(wait=False)


def open_agent_manifest_preview(app, *, reserved_roots=()):
    fixed=tuple(dict.fromkeys(str(p) for p in reserved_roots))
    if len(fixed)>MAX_PEERS:raise ValueError('Too many reserved roots')
    existing=getattr(app,'_agent_manifest_window',None)
    if existing is not None and existing.winfo_exists():
        pane=existing.pane
        if pane.fixed_roots!=fixed:
            if len(set((*fixed,*pane.extra_roots)))>MAX_PEERS:raise ValueError('Too many reserved roots')
            pane.fixed_roots=fixed;pane.extra_roots=[p for p in pane.extra_roots if p not in fixed];pane.changed()
        existing.lift();return existing
    window=tk.Toplevel(app);app._agent_manifest_window=window
    window.title('Aurora · Agent setup preview (read only)');fit_popout_window(window,780,640,app)
    viewport=FocusViewport(window,padding=0);viewport.pack(fill='both',expand=True)
    pane=AgentManifestPane(viewport.inner,reserved_roots=fixed);pane.pack(fill='both',expand=True)
    window.pane=pane;window.viewport=viewport
    def wheel(event):
        if viewport.contains(event.widget) and not isinstance(event.widget,(tk.Text,ttk.Treeview)) and event.delta:
            viewport.canvas.yview_scroll(-int(event.delta/120) or (-1 if event.delta>0 else 1),'units');return 'break'
    window.bind('<MouseWheel>',wheel,add='+')
    window.bind('<Escape>',lambda e:window.destroy())
    return window
