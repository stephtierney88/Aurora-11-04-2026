"""Selected-root metadata browser; file I/O belongs to the controller's direct slot."""
from copy import deepcopy
import hashlib
import json
import tkinter as tk
from tkinter import ttk

from aurora_agent_manifest import _unique_object
from aurora_chat_workspace_discovery import checked_anchor,checked_paths,relative_path
from aurora_chat_workspace_policy import workspace_manifest
from aurora_execution_history import canonical
from aurora_panel_layout import FlowBar,bind_label_wrap


def merge_observations(text,observations):
    entries=json.loads(text,object_pairs_hook=_unique_object)
    if entries!=[]:entries=workspace_manifest(entries)['entries']
    paths={e['path'].casefold():i for i,e in enumerate(entries)}
    for observed in observations:
        path=relative_path(observed['path']);old=paths.get(path.casefold())
        if old is not None:entry=dict(entries[old],expected_sha256=observed['expected_sha256'],source_bytes=observed['source_bytes']);entries[old]=entry
        else:
            label=path.split('/')[-1]
            while len(label.encode('utf-8'))>160:label=label[:-1]
            entries.append(dict(source_id='source-'+hashlib.sha256(path.casefold().encode()).hexdigest()[:20],label=label,path=path,
                expected_sha256=observed['expected_sha256'],source_bytes=observed['source_bytes']))
            paths[path.casefold()]=len(entries)-1
    return workspace_manifest(entries)['entries'] if entries else []


class WorkspaceFileBrowser(tk.Toplevel):
    def __init__(self,review):
        super().__init__(review);self.review=review;self.c=review.c;self.scope=deepcopy(review.scope);self.key=review.key
        self.anchor=None;self.entries={};self.observed=None;self.draft=None;self.closed=False
        self.title('Browse selected workspace');self.transient(review);self.geometry('700x620');self.minsize(420,450)
        frame=ttk.Frame(self,padding=10);frame.pack(fill='both',expand=True)
        self.root_note=tk.StringVar(value='Uses only the current direct workspace. Listing opens no file contents.')
        label=ttk.Label(frame,textvariable=self.root_note,justify='left');label.pack(fill='x');bind_label_wrap(label)
        self.directory=tk.StringVar(value='.');ttk.Label(frame,text='Relative folder').pack(anchor='w');ttk.Entry(frame,textvariable=self.directory).pack(fill='x')
        bar=FlowBar(frame);bar.pack(fill='x',pady=4)
        bar.add(ttk.Button(bar,text='List folder',command=lambda:self.browse(self.directory.get())))
        bar.add(ttk.Button(bar,text='Open selected folder',command=self.open_folder))
        bar.add(ttk.Button(bar,text='Up',command=self.up))
        box=ttk.Frame(frame);box.pack(fill='both',expand=True)
        self.tree=ttk.Treeview(box,columns=('name','kind','bytes'),show='headings',selectmode='extended',height=7)
        for name,width in [('name',320),('kind',70),('bytes',90)]:self.tree.heading(name,text=name.title());self.tree.column(name,width=width,minwidth=60,stretch=name=='name')
        self.tree.pack(side='left',fill='both',expand=True);scroll=ttk.Scrollbar(box,command=self.tree.yview);scroll.pack(side='right',fill='y');self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind('<Return>',lambda _e:self.open_folder());self.tree.bind('<Double-1>',lambda _e:self.open_folder())
        self.exact=tk.StringVar();ttk.Label(frame,text='Or one exact relative file path (optional)').pack(anchor='w',pady=(5,0));ttk.Entry(frame,textvariable=self.exact).pack(fill='x')
        bar=FlowBar(frame);bar.pack(fill='x',pady=6)
        self.discover_button=bar.add(ttk.Button(bar,text='Discover revisions',command=self.discover))
        self.use_button=bar.add(ttk.Button(bar,text='Use observed revisions',command=self.use,state='disabled'))
        bar.add(ttk.Button(bar,text='Close',command=self.destroy))
        self.message=tk.StringVar(value='Select up to16 files. Discovery hashes at most16 MiB total; it returns no source text.')
        label=ttk.Label(frame,textvariable=self.message,justify='left');label.pack(fill='x');bind_label_wrap(label)
        self.output=tk.Text(frame,height=8,width=35,wrap='word',state='disabled');self.output.pack(fill='both',expand=True)
        self.output.bind('<Tab>',lambda e:self.c.host.advance(e,False));self.output.bind('<Shift-Tab>',lambda e:self.c.host.advance(e,True))
        self.bind('<Escape>',lambda _e:self.destroy());self.bind('<Destroy>',self.on_destroy,add='+')

    def current(self):return not self.closed and self.review.current()
    def submit(self,action,**fields):
        if not self.current() or self.c.host.pending:self.message.set('Chat changed or controller busy; no observation started.');return False
        return self.c.host.submit(action,_scope=self.scope,_callback=self.receive,_key=self.key,chat_id=self.key[1],**fields)
    def browse(self,directory):
        try:directory=relative_path(directory,directory=True)
        except ValueError as error:self.message.set(str(error));return
        if self.submit('browse_workspace',anchor=self.anchor,directory=directory):self.message.set('Listing selected folder; file contents remain unopened.')
    def open_folder(self):
        selected=self.tree.selection()
        if len(selected)==1 and self.entries[selected[0]]['kind']=='folder':self.browse(self.entries[selected[0]]['path'])
    def up(self):
        path=self.directory.get();self.browse(path.rsplit('/',1)[0] if '/' in path else '.')
    def discover(self):
        if self.anchor is None:self.message.set('List the selected workspace first.');return
        try:
            selected=[self.entries[k] for k in self.tree.selection()]
            if self.exact.get().strip():paths=checked_paths([self.exact.get().strip()])
            else:
                if any(e['kind']!='file' for e in selected):raise ValueError('Choose ordinary files only; open folders separately.')
                paths=checked_paths([e['path'] for e in selected])
            draft=self.review.editor.get('1.0','end-1c');merge_observations(draft,[])
        except (ValueError,TypeError) as error:self.message.set(str(error));return
        if self.submit('discover_workspace',anchor=self.anchor,paths=paths):
            self.draft=draft;self.observed=None;self.use_button.configure(state='disabled');self.message.set('Hashing selected files in the owned direct slot. Nothing queued or included.')
    def receive(self,request,value):
        if not self.current():return
        anchor=checked_anchor(value['anchor'])
        if anchor['scope']!={'catalog_id':self.key[0],'chat_id':self.key[1]} or anchor['session_id']!=self.scope['session_id'] or value.get('scope')!=anchor['scope']:raise ValueError('Foreign workspace observation.')
        if request['fields']['anchor'] is not None and canonical(anchor)!=canonical(request['fields']['anchor']):raise ValueError('Workspace observation anchor changed.')
        if request['action']=='browse_workspace':
            if value['directory']!=relative_path(request['fields']['directory'],directory=True):raise ValueError('Folder observation differs.')
            self.anchor=anchor;self.directory.set(value['directory']);self.root_note.set('Selected workspace: '+anchor['workspace_root'])
            self.tree.delete(*self.tree.get_children());self.entries={}
            for i,entry in enumerate(value['entries']):
                key=str(i);self.entries[key]=entry;self.tree.insert('','end',iid=key,values=(entry['name'],entry['kind'],entry['source_bytes'] if entry['source_bytes'] is not None else ''))
            self.message.set(f"{len(self.entries)} entries. Listing is metadata only; select files, then Discover revisions." if value['listing_complete'] else
                'Folder exceeds128 entries; no partial listing shown. Enter a narrower folder or an exact relative file below.')
        else:
            observations=value['observations']
            if [o['path'] for o in observations]!=checked_paths(request['fields']['paths']) or value.get('file_contents_returned') is not False:raise ValueError('Discovery result differs from selected files.')
            candidate=merge_observations(self.draft,observations)
            lines=[f"Observed {len(observations)} files / {value['verified_bytes']} verified bytes. File contents were not returned.",
                'Use will add/replace these declarations in the local manifest. Runtime reads still recheck the exact revision.']
            old=merge_observations(self.draft,[])  # Compare normalized Windows-relative spellings too.
            for o in observations:
                prior=next((e for e in old if e['path'].casefold()==o['path'].casefold()),None)
                lines += ['',o['path'],f"Observed: {o['source_bytes']} bytes · SHA-256 {o['expected_sha256']}"]
                if prior:lines += [f"Previous: {prior['source_bytes']} bytes · SHA-256 {prior['expected_sha256']}"]
            self.observed=candidate;self.output.configure(state='normal');self.output.delete('1.0','end');self.output.insert('1.0','\n'.join(lines));self.output.configure(state='disabled')
            self.use_button.configure(state='normal');self.message.set('Review observed versus previous revisions. No declaration has changed yet.')
    def use(self):
        if not self.current() or self.c.host.pending or self.observed is None:return
        if self.review.editor.get('1.0','end-1c')!=self.draft:self.message.set('Manifest changed. Discover again explicitly; nothing replaced.');return
        self.review.editor.delete('1.0','end');self.review.editor.insert('1.0',json.dumps(self.observed,indent=2));self.review.editor.edit_modified(False);self.review.invalidate()
        self.review.message.set('Observed revisions copied to the draft. Prepare review and inspect its exact scope before Use.');self.destroy()
    def failed(self,request):
        if not self.closed and request.get('callback')==self.receive:
            self.observed=None;self.use_button.configure(state='disabled');self.message.set('Observation unconfirmed. Check controller status; no automatic retry or manifest replacement.')
    def on_destroy(self,event):
        if event.widget is self:self.closed=True
