"""Explicit navigation revision viewer; publication lives in a separate optional editor."""
import json
import tkinter as tk
from tkinter import ttk

from aurora_panel_layout import FlowBar,bind_label_wrap,fit_popout_window,ui_scale
from aurora_transcript_detail import ArchiveViewport,TranscriptDetail
from aurora_transcript_explorer import TranscriptJob

LINK_LABELS={'catalogued_range':'Listed range (not verified)','unregistered_segment':'Segment not in catalogue',
             'outside_segment':'Outside segment bounds','active_segment':'Active segment (not sealed)'}
MEMBER_LABELS={'in_draft':'Chapter available','missing_from_draft':'Chapter missing from this revision'}


def readable_navigation(value):
    """Human-readable labels with exact metadata handles and honest coverage scope."""
    if not value:return 'Load current navigation or enter an exact revision ID. No files are scanned automatically.'
    if 'handle' not in value:
        return value.get('error') or value.get('scope') or 'Select a chapter or collection. Raw JSON retains the complete response.'
    lines=[value.get('title',''),json.dumps(value['handle'],ensure_ascii=False),value.get('description',''),
           'Keywords: '+', '.join(value.get('keywords',[])),
           'Metadata created: '+str(value.get('created_at') or 'unknown'),
           'Metadata updated: '+str(value.get('updated_at') or 'unknown')]
    for row in value.get('ranges',[]):
        h=row['handle'];lines.extend(['',f"Events {h['start_seq']}–{h['end_seq']} · {h['segment_id']}",
            f"Link: {LINK_LABELS.get(row['link_status'],row['link_status'])} · declared coverage: {row['declared_coverage']} · declared storage: {row['declared_storage_state']}",
            'Source bytes not checked. Segment-wide dates: '+str(row['time_start'] or 'unknown')+' → '+str(row['time_end'] or 'unknown')])
    for row in value.get('members',[]):
        lines.append(f"Chapter {row['chapter_id']} · {MEMBER_LABELS.get(row['status'],row['status'])} · ranges: {row['range_count'] if row['range_count'] is not None else 'unknown'}")
    if value.get('backlink_count'):
        lines.extend(['',f"Backlinks: {value['backlink_count']} · omitted from this preview: {value['backlinks_omitted']}"])
        for row in value['backlinks']:lines.append(f"{row['chapter_id']} · {row['relation'].replace('_',' ')} · {row['segment_id']} events {row['start_seq']}–{row['end_seq']}")
    lines.extend(['','Navigation metadata only. No transcript body, image, restoration or prompt attachment.'])
    return '\n'.join(lines)


class NavigationBrowser(tk.Toplevel):
    def __init__(self,browser):
        super().__init__(browser);self.withdraw();self.browser=browser;self.path=browser.path
        self.closed=False;self.job=None;self.callback=None;self.loaded=None;self.rows={};self.links={};self.editor_dialog=None
        self.offset=0;self.next_offset=None;self.backlink=None;self.last_result=None;self.request=None;self.restore_id=None;self.restore_kind=None
        self.title('Aurora — Chapters & collections');self.configure(bg='#0b1220');self.minsize(360,400)
        fit_popout_window(self,round(1000*ui_scale(browser)),round(800*ui_scale(browser)),browser.panel.app)
        self.viewport=ArchiveViewport(self);self.viewport.pack(fill='both',expand=True);body=self.viewport.inner
        body.columnconfigure(0,weight=1)
        self.source=tk.StringVar(value=str(self.path)+'\nRead-only navigation. Load explicitly; no transcript bodies are read.')
        label=ttk.Label(body,textvariable=self.source);label.grid(row=0,column=0,sticky='ew');bind_label_wrap(label)
        self.source_label=label
        load=FlowBar(body);load.grid(row=1,column=0,sticky='ew',pady=5)
        self.current_button=load.add(ttk.Button(load,text='Load current',command=self.load_current))
        load.add(ttk.Label(load,text='Revision ID:'));self.revision=tk.StringVar()
        self.revision_entry=ttk.Entry(load,textvariable=self.revision,width=28);load.add(self.revision_entry)
        self.revision_entry.bind('<Return>',lambda _e:self.load_revision())
        self.revision_button=load.add(ttk.Button(load,text='Load revision',command=self.load_revision))
        self.parent_button=load.add(ttk.Button(load,text='Load parent revision',command=self.load_parent))
        self.edit_button=load.add(ttk.Button(load,text='Edit navigation draft…',command=self.open_editor))
        self.cancel_button=load.add(ttk.Button(load,text='Cancel read',command=self.cancel))
        load.add(ttk.Button(load,text='Close',command=self.destroy))
        self.snapshot_label=tk.StringVar(value='Nothing loaded. Loading a historical revision does not make it current.')
        note=ttk.Label(body,textvariable=self.snapshot_label);note.grid(row=2,column=0,sticky='ew');bind_label_wrap(note)
        bar=FlowBar(body);bar.grid(row=3,column=0,sticky='ew',pady=5)
        self.kind=tk.StringVar(value='chapters');self.query=tk.StringVar();self.match=tk.StringVar(value='all');self.item_id=tk.StringVar()
        self.kind_picker=ttk.Combobox(bar,textvariable=self.kind,values=('chapters','collections'),state='readonly',width=12);bar.add(self.kind_picker)
        self.kind_picker.bind('<<ComboboxSelected>>',lambda _e:self.change_kind())
        self.query_entry=ttk.Entry(bar,textvariable=self.query,width=25);bar.add(ttk.Label(bar,text='Labels:'));bar.add(self.query_entry)
        self.query_entry.bind('<Return>',lambda _e:self.search())
        self.match_picker=ttk.Combobox(bar,textvariable=self.match,values=('all','any','phrase'),state='readonly',width=8);bar.add(self.match_picker)
        self.search_button=bar.add(ttk.Button(bar,text='Search loaded revision',command=self.search))
        self.clear_button=bar.add(ttk.Button(bar,text='Clear filters',command=self.clear_filters))
        self.filter_note=tk.StringVar(value='Metadata labels only; literal matching. Select a collection member to open its chapter.')
        note=ttk.Label(body,textvariable=self.filter_note);note.grid(row=4,column=0,sticky='ew');bind_label_wrap(note)
        self.tree=self.make_tree(body,5,('title','id','count'),('Chapter / collection','Stable ID','Ranges / chapters'),(320,220,140),6)
        self.tree.bind('<<TreeviewSelect>>',lambda _e:self.select())
        pages=FlowBar(body);pages.grid(row=6,column=0,sticky='ew',pady=4)
        self.previous_button=pages.add(ttk.Button(pages,text='Previous page',command=lambda:self.search(max(0,self.offset-25))))
        self.next_button=pages.add(ttk.Button(pages,text='Next page',command=lambda:self.search(self.next_offset)))
        self.page_label=tk.StringVar(value='No results loaded');pages.add(ttk.Label(pages,textvariable=self.page_label))
        self.link_tree=self.make_tree(body,7,('target','range','status'),('Linked target','Events / ranges','Metadata status'),(300,130,230),4)
        self.link_tree.bind('<<TreeviewSelect>>',lambda _e:self.controls())
        self.link_tree.bind('<Double-1>',lambda _e:self.open_link());self.link_tree.bind('<Return>',lambda _e:self.open_link())
        actions=FlowBar(body);actions.grid(row=8,column=0,sticky='ew',pady=4)
        self.open_button=actions.add(ttk.Button(actions,text='Open chapter',command=self.open_link))
        self.backlinks_button=actions.add(ttk.Button(actions,text='Find range backlinks',command=self.find_backlinks))
        self.copy_button=actions.add(ttk.Button(actions,text='Copy selected handle',command=self.copy_handle))
        self.detail=TranscriptDetail(body,readable_formatter=readable_navigation);self.detail.grid(row=9,column=0,sticky='nsew')
        self.detail.show({});self.text=self.detail.text
        self.status=tk.StringVar(value='Choose Load current or Load revision. Publication and source reads are separate actions elsewhere.')
        label=ttk.Label(body,textvariable=self.status);label.grid(row=10,column=0,sticky='ew',pady=5);bind_label_wrap(label)
        self.revision.trace_add('write',lambda *_:self.controls())
        self.protocol('WM_DELETE_WINDOW',self.destroy);self.bind('<Escape>',lambda _e:self.destroy())
        self.controls();self.deiconify()

    def make_tree(self,parent,row,columns,labels,widths,height):
        frame=ttk.Frame(parent);frame.grid(row=row,column=0,sticky='nsew',pady=4);frame.columnconfigure(0,weight=1)
        tree=ttk.Treeview(frame,columns=columns,show='headings',height=height,selectmode='browse')
        for key,label,width in zip(columns,labels,widths):tree.heading(key,text=label);tree.column(key,width=width,minwidth=80)
        tree.grid(row=0,column=0,sticky='nsew')
        sy=ttk.Scrollbar(frame,command=tree.yview);sy.grid(row=0,column=1,sticky='ns')
        sx=ttk.Scrollbar(frame,orient='horizontal',command=tree.xview);sx.grid(row=1,column=0,sticky='ew')
        tree.configure(yscrollcommand=sy.set,xscrollcommand=sx.set);return tree

    def chosen(self):
        selected=self.tree.selection();return self.rows.get(selected[0]) if selected else None

    def chosen_link(self):
        selected=self.link_tree.selection();return self.links.get(selected[0]) if selected else None

    def controls(self):
        busy=self.job is not None;link=self.chosen_link()
        for button,enabled in ((self.current_button,True),(self.edit_button,True),(self.revision_button,bool(self.revision.get().strip())),
            (self.parent_button,bool(self.loaded and self.loaded.get('parent_revision_id'))),(self.search_button,bool(self.loaded)),
            (self.clear_button,bool(self.loaded)),(self.previous_button,self.offset>0 and bool(self.loaded)),
            (self.next_button,self.next_offset is not None and bool(self.loaded)),
            (self.copy_button,bool(self.chosen()) and bool(self.loaded)),
            (self.open_button,bool(link and 'chapter_id' in link and link['status']=='in_draft')),
            (self.backlinks_button,bool(link and 'handle' in link))):
            button.configure(state='normal' if enabled and not busy else 'disabled')
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        for widget,normal in ((self.revision_entry,'normal'),(self.query_entry,'normal'),(self.kind_picker,'readonly'),(self.match_picker,'readonly')):
            widget.configure(state='disabled' if busy else normal)

    def open_editor(self):
        if self.job is not None:return
        if self.editor_dialog is not None and self.editor_dialog.winfo_exists():
            self.editor_dialog.deiconify();self.editor_dialog.lift();return self.editor_dialog
        from aurora_transcript_navigation_editor import NavigationEditor
        self.editor_dialog=NavigationEditor(self);self.browser.register_source_view(self.editor_dialog);return self.editor_dialog

    def clear_rows(self):
        self.rows={};self.links={};self.next_offset=None
        self.tree.delete(*self.tree.get_children());self.link_tree.delete(*self.link_tree.get_children());self.detail.show({})

    def reset_filters(self):
        self.query.set('');self.item_id.set('');self.backlink=None;self.offset=0

    def load_current(self):
        if self.job is not None:return
        self.reset_filters();self.loaded=None;self.start_job(dict(operation='navigation_browse',kind=self.kind.get(),limit=25),loading=True)

    def load_revision(self):
        if self.job is not None or not self.revision.get().strip():return
        revision_id=self.revision.get().strip();self.reset_filters();self.loaded=None
        self.start_job(dict(operation='navigation_browse',revision_id=revision_id,kind=self.kind.get(),limit=25),loading=True)

    def load_parent(self):
        if self.job is None and self.loaded and self.loaded.get('parent_revision_id'):
            self.revision.set(self.loaded['parent_revision_id']);self.load_revision()

    def change_kind(self):
        self.item_id.set('');self.search()

    def clear_filters(self):
        if self.job is None:self.reset_filters();self.search()

    def search(self,offset=0):
        if self.job is not None or not self.loaded or offset is None:return
        request=dict(operation='navigation_browse',revision_id=self.loaded['revision_id'],expected_version=self.loaded['catalog_version'],
            kind=self.kind.get(),query=self.query.get(),match=self.match.get(),offset=offset,limit=25)
        if self.item_id.get():request['item_id']=self.item_id.get()
        if self.backlink:request.update(self.backlink)
        self.offset=offset;self.start_job(request,loading=False)

    def start_job(self,request,*,loading):
        selected=self.tree.selection()
        if self.rows:
            self.restore_id=selected[0] if selected else None
            self.restore_kind=self.request['kind'] if self.request else None
        self.clear_rows();self.page_label.set('Reading metadata…');self.loading=loading
        if loading:self.snapshot_label.set('Loading the requested revision metadata… Previous page cleared.')
        self.request=dict(request,catalog_file=self.path.name);self.last_result=None
        self.status.set('Reading navigation metadata locally… No transcript bodies or model calls.')
        try:self.job=TranscriptJob(self.path.parent,self.request,timeout=35)
        except (OSError,ValueError,RuntimeError) as error:
            self.finish(dict(status='error',error=str(error)));return
        self.controls();self.callback=self.after(40,self.poll)

    def poll(self):
        self.callback=None
        if self.closed or self.job is None:return
        result=self.job.poll()
        if result is None:self.callback=self.after(40,self.poll);return
        self.job=None;self.finish(result)

    def finish(self,result):
        self.last_result=result
        if result.get('status')=='empty':
            self.loaded=None;self.clear_rows();self.detail.show(result)
            self.snapshot_label.set('No saved chapters or collections yet. Archive events remain unchanged.')
            self.page_label.set('No chapters yet')
            self.status.set('No chapters yet. Choose Edit navigation draft… then Read current versions, edit and Preview publication.')
        elif result.get('status')!='ok':
            self.loaded=None;self.clear_rows();self.snapshot_label.set('No usable navigation page. Reload explicitly.')
            self.page_label.set('No results');self.detail.show(result)
            self.status.set(str(result.get('error') or result.get('scope') or result.get('status','Read failed'))+
                ' · Use Load current or Load revision explicitly. Open editor drafts are retained.')
        else:
            if self.loading:
                self.loaded={key:result.get(key) for key in ('revision_id','catalog_version','source_catalog_version','source_catalogue_matches',
                    'parent_revision_id','source_mode','publication_status','edit_id','navigation_version')}
                self.revision.set(result['revision_id'])
            self.next_offset=result['next_offset']
            for card in result['hits']:
                key=card['handle'].get('chapter_id') or card['handle']['collection_id'];self.rows[key]=card
                self.tree.insert('','end',iid=key,values=(card['title'],key,len(card.get('ranges',card.get('members',[])))))
            info=self.loaded
            source='Current pointer at load time' if info['source_mode']=='current_at_load' else 'Historical revision (not activated)'
            publication='UNCERTAIN — inspect publication '+str(info.get('edit_id')) if info['publication_status']=='uncertain' else 'not checked for this historical revision' if info['publication_status']=='not_checked' else str(info['publication_status'])
            match='matches the loaded catalogue' if info['source_catalogue_matches'] else 'DIFFERS from the loaded catalogue'
            self.snapshot_label.set(f"{source} · publication: {publication}\nRevision: {info['revision_id']}\nSource catalogue version {match}. Metadata integrity only; source bytes not checked.")
            self.filter_note.set('Exact chapter: '+self.item_id.get() if self.item_id.get() else 'Backlinks: '+json.dumps(self.backlink) if self.backlink else 'Metadata labels only; literal matching. Select a collection member to open its chapter.')
            self.page_label.set(f"{len(result['hits'])} of {result['total']} matching {self.request['kind']} · offset {self.offset}")
            self.status.set('Frozen revision loaded. No selection, filter or link here attaches context or reads transcript bodies.')
            self.detail.show(result)
            if self.restore_kind==self.request['kind'] and self.restore_id in self.rows:
                self.tree.selection_set(self.restore_id);self.tree.see(self.restore_id);self.select()
        self.controls()

    def select(self):
        self.links={};self.link_tree.delete(*self.link_tree.get_children());row=self.chosen();self.detail.show(row or {})
        if row:
            for index,link in enumerate(row.get('ranges',row.get('members',[]))):
                key=str(index);self.links[key]=link
                if 'handle' in link:
                    h=link['handle'];values=(h['segment_id'],f"{h['start_seq']}–{h['end_seq']}",LINK_LABELS.get(link['link_status'],link['link_status'])+' · '+link['declared_coverage'])
                else:values=(link['chapter_id'],str(link['range_count'] if link['range_count'] is not None else 'unknown'),MEMBER_LABELS.get(link['status'],link['status']))
                self.link_tree.insert('','end',iid=key,values=values)
        self.controls()

    def open_link(self):
        link=self.chosen_link()
        if self.job is not None or not link or 'chapter_id' not in link or link['status']!='in_draft':return
        self.kind.set('chapters');self.reset_filters();self.item_id.set(link['chapter_id']);self.search()

    def find_backlinks(self):
        link=self.chosen_link()
        if self.job is not None or not link or 'handle' not in link:return
        h=link['handle'];self.reset_filters();self.kind.set('chapters')
        self.backlink={k:h[k] for k in ('segment_id','start_seq','end_seq')};self.search()

    def copy_handle(self):
        row=self.chosen()
        if self.job is None and self.loaded and row:
            value=dict(row['handle'],revision_id=self.loaded['revision_id'],catalog_version=self.loaded['catalog_version'],catalog_file=str(self.path))
            self.clipboard_clear();self.clipboard_append(json.dumps(value,ensure_ascii=False));self.status.set('Copied navigation handle. Nothing attached or executed.')

    def cancel(self):
        if self.callback is not None:self.after_cancel(self.callback);self.callback=None
        if self.job is not None:
            self.last_result=self.job.cancel();self.job=None;self.loaded=None;self.clear_rows()
            self.page_label.set('Read cancelled');self.snapshot_label.set('No usable page. Reload explicitly.')
            self.status.set('Navigation read cancelled. No metadata, context or archive content changed.')
        self.controls()

    def destroy(self):
        if not self.closed:
            if self.editor_dialog is not None and self.editor_dialog.winfo_exists():self.editor_dialog.destroy()
            self.cancel();self.closed=True
        super().destroy()
