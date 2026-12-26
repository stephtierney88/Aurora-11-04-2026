"""Optional read-only archive storage inspector; listing and verification are distinct."""
import json
import tkinter as tk
from tkinter import ttk

from aurora_panel_layout import FlowBar, bind_label_wrap, fit_popout_window, ui_scale
from aurora_transcript_detail import ArchiveViewport, TranscriptDetail
from aurora_transcript_explorer import TranscriptJob
from aurora_transcript_storage_inspection import inspection_availability

FAMILY_LABELS = dict(all='All file types',staging='Staging candidates',catalogue='Catalogues',catalogue_edit='Catalogue edit records',
    navigation_edit='Navigation edit records',navigation_head='Current navigation pointers',navigation_revision='Navigation revisions',
    segment_plain='Plain transcript exports',segment_gzip='Compressed transcript exports',reference='Saved references',
    guard='Recording guard',unrecognized='Other entries')
PRESENCE_LABELS = dict(file='File present — not verified',missing='Declared file missing',directory='Directory — not opened',
    unsafe_link='Unsafe link — not followed',unavailable='Metadata unavailable',special='Special entry — not opened',
    not_present_at_inventory='Not present at inventory time')
ATTENTION_LABELS = dict(staging_candidate='Staging; ownership unknown',receipt_not_present='Receipt not present',intent_not_present='Intent not present',
    counterpart_unusable='Counterpart not usable',not_in_selected_catalogue='Not in selected catalogue',missing='Declared file missing',
    directory_instead_of_file='Directory in place of file',unsafe_link='Unsafe link',unavailable='Unavailable',special='Special entry')


def readable_storage(value):
    """Explain evidence boundaries; Raw JSON retains every received field."""
    if not value:return 'Load inventory to list filenames and metadata. Selecting a row reads no file content. Verify selected is a separate action.'
    if value.get('error'):return 'Operation rejected: '+value['error']+'\nReload inventory explicitly. No cleanup, retry or context change occurred.'
    lines=[];entry=value.get('entry')
    if entry:
        lines.extend([entry['name'], 'File type: '+FAMILY_LABELS.get(entry['family'],entry['family']),
            'Inventory presence: '+PRESENCE_LABELS.get(entry['entry_type'],entry['entry_type']),
            'Bytes: '+str(entry.get('bytes') if entry.get('bytes') is not None else 'unknown'),
            'Filesystem modified (UTC): '+str(entry.get('modified_at') or 'unknown')+' — not event/publication time.',
            'Attention: '+(', '.join(ATTENTION_LABELS.get(x,x) for x in entry.get('attention',[])) or 'No filename/stat flag; content still unverified.'),
            'Ownership scope: '+str(entry.get('conversation_scope','unknown')).replace('_',' ')])
        if entry.get('counterpart'):
            c=entry['counterpart'];lines.append('Counterpart: '+c['name']+' · '+PRESENCE_LABELS.get(c['presence'],c['presence'])+' (presence is not receipt verification)')
        lines.extend(['',entry.get('next_step','')])
    if value.get('status')=='inventory':
        lines.extend([f"Inventory: {value['entries_scanned']} directory entries; {value['total']} match these filters.",
            f"Attention flags across the inventory: {value['attention_count']}. These are not confirmed failures or orphan declarations.",
            'Names/stat metadata and one catalogue only. No file content verification has run.'])
    if 'authority' in value:
        publication=value.get('publication_status','not_checked')
        labels={'uncertain':'UNCERTAIN — a completed publication receipt is not established.',
                'not_checked':'Not checked by this inspection.', 'applied':'Applied, according to the recorded receipt.',
                'unchanged':'No-op, according to the recorded receipt.'}
        lines.extend(['','Inspection result: '+str(value.get('status')),
            'Publication outcome: '+labels.get(publication,publication),
            'Verifier: '+str(value.get('authority') or 'none'),
            'Verified scope: '+str(value.get('verification_scope','not performed')),
            'Local event bytes read: '+('yes' if value.get('event_bodies_read') else 'no'),
            'Event bodies returned: '+('yes' if value.get('event_bodies_returned') else 'no'),
            'Omitted fields: '+(', '.join(value.get('omitted_fields',[])) or 'none declared')])
        for key,item in value.get('evidence',{}).items():
            label=key.replace('_',' ').capitalize()
            lines.append(label+': '+(json.dumps(item,ensure_ascii=False,indent=2) if isinstance(item,(dict,list)) else str(item)))
    for key,label in (('catalog_version','Catalogue version'),('inventory_version','Inventory stat-manifest version')):
        if value.get(key):lines.extend(['',label+': '+value[key]])
    lines.extend(['',value.get('scope',''),'No cleanup, replay, receipt repair or prompt attachment. Raw JSON retains the exact response.'])
    return '\n'.join(lines)


class StorageInspector(tk.Toplevel):
    def __init__(self,browser):
        super().__init__(browser);self.withdraw();self.browser=browser;self.path=browser.path
        self.closed=False;self.job=None;self.callback=None;self.loaded=None;self.rows={};self.request=None;self.last_result=None
        self.offset=0;self.next_offset=None;self.restore_name=None
        self.title('Aurora — Archive storage');self.configure(bg='#0b1220');self.minsize(360,400)
        fit_popout_window(self,round(1050*ui_scale(browser)),round(800*ui_scale(browser)),browser.panel.app)
        self.viewport=ArchiveViewport(self);self.viewport.pack(fill='both',expand=True);body=self.viewport.inner;body.columnconfigure(0,weight=1)
        label=ttk.Label(body,text=str(self.path)+'\nInventory lists filenames and metadata. Verify selected may read local event bytes, but returns no event text.')
        self.source_label=label
        label.grid(row=0,column=0,sticky='ew');bind_label_wrap(label)
        bar=FlowBar(body);bar.grid(row=1,column=0,sticky='ew',pady=5)
        self.load_button=bar.add(ttk.Button(bar,text='Load / refresh inventory',command=self.refresh))
        self.cancel_button=bar.add(ttk.Button(bar,text='Cancel read',command=self.cancel))
        bar.add(ttk.Button(bar,text='Close',command=self.destroy))
        filters=FlowBar(body);filters.grid(row=2,column=0,sticky='ew',pady=4)
        filters.add(ttk.Label(filters,text='File type:'));self.family=tk.StringVar(value=FAMILY_LABELS['all']);self.attention=tk.BooleanVar(value=False)
        self.family_picker=ttk.Combobox(filters,textvariable=self.family,values=tuple(FAMILY_LABELS.values()),state='readonly',width=26);filters.add(self.family_picker)
        self.attention_toggle=filters.add(ttk.Checkbutton(filters,text='Attention flags only',variable=self.attention))
        self.filter_button=filters.add(ttk.Button(filters,text='Apply filters',command=self.apply_filters))
        self.snapshot=tk.StringVar(value='Nothing loaded. Opening this window performs no scan.')
        label=ttk.Label(body,textvariable=self.snapshot);label.grid(row=3,column=0,sticky='ew');bind_label_wrap(label)
        area=ttk.Frame(body);area.grid(row=4,column=0,sticky='nsew',pady=5);area.columnconfigure(0,weight=1);area.rowconfigure(0,weight=1)
        self.tree=ttk.Treeview(area,columns=('name','family','presence','attention'),show='headings',height=8,selectmode='browse')
        for key,label,width in zip(('name','family','presence','attention'),('Filename','File type','Inventory presence','Attention'),(440,210,210,260)):
            self.tree.heading(key,text=label);self.tree.column(key,width=width,minwidth=90)
        self.tree.grid(row=0,column=0,sticky='nsew')
        sy=ttk.Scrollbar(area,command=self.tree.yview);sy.grid(row=0,column=1,sticky='ns')
        sx=ttk.Scrollbar(area,orient='horizontal',command=self.tree.xview);sx.grid(row=1,column=0,sticky='ew')
        self.tree.configure(yscrollcommand=sy.set,xscrollcommand=sx.set)
        self.tree.bind('<<TreeviewSelect>>',lambda _e:self.select())
        # Enter/double-click selects metadata only; verification remains a named explicit button.
        self.tree.bind('<Return>',lambda _e:self.select())
        pages=FlowBar(body);pages.grid(row=5,column=0,sticky='ew',pady=4)
        self.previous_button=pages.add(ttk.Button(pages,text='Previous page',command=lambda:self.page(max(0,self.offset-25))))
        self.next_button=pages.add(ttk.Button(pages,text='Next page',command=lambda:self.page(self.next_offset)))
        self.page_label=tk.StringVar(value='No inventory');pages.add(ttk.Label(pages,textvariable=self.page_label))
        actions=FlowBar(body);actions.grid(row=6,column=0,sticky='ew',pady=4)
        self.verify_button=actions.add(ttk.Button(actions,text='Verify selected',command=self.verify))
        self.copy_button=actions.add(ttk.Button(actions,text='Copy selected handle',command=self.copy_handle))
        self.selection_note=tk.StringVar(value='Select a row to see inventory metadata. No content read occurs on selection.')
        label=ttk.Label(body,textvariable=self.selection_note);label.grid(row=7,column=0,sticky='ew');bind_label_wrap(label)
        self.detail=TranscriptDetail(body,readable_formatter=readable_storage);self.detail.grid(row=8,column=0,sticky='nsew');self.detail.show({})
        self.text=self.detail.text;self.status=tk.StringVar(value='Load inventory explicitly. No scan, content read or cleanup has run.')
        label=ttk.Label(body,textvariable=self.status);label.grid(row=9,column=0,sticky='ew',pady=5);bind_label_wrap(label)
        self.family.trace_add('write',lambda *_:self.controls());self.attention.trace_add('write',lambda *_:self.controls())
        self.protocol('WM_DELETE_WINDOW',self.destroy);self.bind('<Escape>',lambda _e:self.destroy());self.controls();self.deiconify()

    def chosen(self):
        selected=self.tree.selection();return self.rows.get(selected[0]) if selected else None

    def filters(self):
        return dict(family=next((key for key,value in FAMILY_LABELS.items() if value==self.family.get()),'all'),attention_only=bool(self.attention.get()))

    def controls(self):
        busy=self.job is not None;row=self.chosen();dirty=bool(self.loaded and self.filters()!=self.loaded['filters'])
        supported=bool(row and inspection_availability(row)['status']=='supported')
        for button,enabled in ((self.load_button,True),(self.filter_button,bool(self.loaded)),
            (self.previous_button,bool(self.loaded) and self.offset>0 and not dirty),
            (self.next_button,bool(self.loaded) and self.next_offset is not None and not dirty),
            (self.verify_button,bool(self.loaded) and supported),(self.copy_button,bool(self.loaded) and bool(row))):
            button.configure(state='normal' if enabled and not busy else 'disabled')
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        self.family_picker.configure(state='disabled' if busy else 'readonly');self.attention_toggle.configure(state='disabled' if busy else 'normal')
        if self.loaded:
            active=self.loaded['filters'];self.snapshot.set('Loaded: '+FAMILY_LABELS[active['family']]+(' · attention flags only' if active['attention_only'] else '')+
                '. Inventory is filename/stat metadata; Verify selected checks that item separately.'+(' Filters changed; Apply filters to update.' if dirty else ''))

    def clear(self):
        self.loaded=None;self.rows={};self.next_offset=None;self.tree.delete(*self.tree.get_children());self.detail.show({})
        self.page_label.set('No usable inventory');self.snapshot.set('No usable snapshot. Load inventory explicitly.')
        self.selection_note.set('Select a row after loading inventory.')

    def refresh(self):
        if self.job is None:self.list_page(0,fenced=False)

    def apply_filters(self):
        if self.job is None and self.loaded:self.list_page(0,fenced=True)

    def page(self,offset):
        if self.job is None and self.loaded and offset is not None and self.filters()==self.loaded['filters']:
            self.list_page(offset,fenced=True)

    def list_page(self,offset,*,fenced):
        request=dict(operation='storage_inventory',offset=offset,limit=25,**self.filters())
        if fenced:request.update(expected_version=self.loaded['catalog_version'],expected_inventory_version=self.loaded['inventory_version'])
        row=self.chosen();self.restore_name=row['name'] if row else None
        self.clear();self.start(request)

    def selected_metadata(self):
        row=self.chosen()
        if not row or not self.loaded:return {}
        return dict(status='inventory_item',entry=row,catalog_version=self.loaded['catalog_version'],inventory_version=self.loaded['inventory_version'],
                    scope='Inventory metadata only. Selection reads no content; presence and filename pairing are not verification.')

    def select(self):
        if self.job is not None:return
        row=self.chosen();shown=self.detail.value
        same_verified=bool(row and shown.get('authority') and shown.get('entry',{}).get('name')==row['name'] and
                           self.loaded and shown.get('inventory_version')==self.loaded['inventory_version'])
        if not same_verified:self.detail.show(self.selected_metadata())
        self.selection_note.set(inspection_availability(row)['reason'] if row else 'Select a row. Content verification is explicit.')
        self.controls()

    def verify(self):
        row=self.chosen()
        if self.job is not None or not self.loaded or not row or inspection_availability(row)['status']!='supported':return
        self.start(dict(operation='storage_inspect',entry_name=row['name'],expected_version=self.loaded['catalog_version'],
                        expected_inventory_version=self.loaded['inventory_version']))

    def copy_handle(self):
        if self.job is None and self.loaded and self.chosen():
            handle=dict(catalog_file=str(self.path),entry_name=self.chosen()['name'],catalog_version=self.loaded['catalog_version'],inventory_version=self.loaded['inventory_version'])
            self.clipboard_clear();self.clipboard_append(json.dumps(handle,ensure_ascii=False));self.status.set('Copied exact selection and versions. Nothing attached or executed.')

    def start(self,request):
        self.request=dict(request,catalog_file=self.path.name);self.last_result=None;self.detail.show({})
        self.status.set('Reading inventory metadata…' if request['operation']=='storage_inventory' else 'Verifying selected evidence… No publication outcome established yet.')
        try:self.job=TranscriptJob(self.path.parent,self.request,timeout=35)
        except (OSError,ValueError,RuntimeError) as error:self.finish(dict(status='error',error=str(error)));return
        self.controls();self.callback=self.after(40,self.poll)

    def poll(self):
        self.callback=None
        if self.closed or self.job is None:return
        result=self.job.poll()
        if result is None:self.callback=self.after(40,self.poll);return
        self.job=None;self.finish(result)

    def finish(self,result):
        self.last_result=result;operation=self.request['operation']
        if operation=='storage_inventory' and result.get('status')=='inventory':
            self.loaded=dict(catalog_version=result['catalog_version'],inventory_version=result['inventory_version'],
                             filters={key:self.request[key] for key in ('family','attention_only')})
            self.rows={row['name']:row for row in result['hits']};self.offset=result['offset'];self.next_offset=result['next_offset']
            for row in result['hits']:
                self.tree.insert('','end',iid=row['name'],values=(row['name'],FAMILY_LABELS.get(row['family'],row['family']),PRESENCE_LABELS.get(row['entry_type'],row['entry_type']),
                    ', '.join(ATTENTION_LABELS.get(x,x) for x in row['attention']) or 'No filename/stat flag'))
            self.page_label.set(f"{len(self.rows)} of {result['total']} matches · offset {self.offset}")
            self.detail.show(result);self.status.set('Inventory loaded. File presence is not content verification; attention flags are not permission to clean up.')
            if self.restore_name in self.rows:self.tree.selection_set(self.restore_name);self.select()
        elif operation=='storage_inspect' and result.get('status') in ('inspected','unavailable','foreign_selection','unsupported_inspection'):
            row=self.chosen()
            if not row or row['name']!=self.request['entry_name']:
                self.select();self.status.set('Selection changed; late verification result discarded. Verify the new selection explicitly.')
            else:
                self.detail.show(result)
                publication=result.get('publication_status','not_checked')
                self.status.set('UNCERTAIN publication — inspect the evidence. No retry or repair was performed.' if publication=='uncertain' else
                    'Inspection finished. Publication: '+publication.replace('_',' ')+'. See verification scope; event bodies are not returned.')
        else:
            self.clear();self.detail.show(result);self.status.set(result.get('error') or 'Read did not complete: '+str(result.get('status'))+'. Load inventory explicitly.')
        self.controls()

    def cancel(self):
        if self.callback is not None:self.after_cancel(self.callback);self.callback=None
        if self.job is not None:
            self.last_result=self.job.cancel();self.job=None;self.clear();self.status.set('Read cancelled. Load inventory explicitly to continue; no archive changed.')
        self.controls()

    def destroy(self):
        if not self.closed:self.cancel();self.closed=True
        super().destroy()
