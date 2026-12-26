"""Explicit metadata-first transcript browser; all file work runs off the Tk thread."""
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk,filedialog

from aurora_panel_layout import FlowBar,bind_label_wrap,fit_popout_window,ui_scale
from aurora_transcript_explorer import TranscriptJob
from aurora_transcript_detail import TranscriptDetail,ArchiveViewport
from aurora_transcript_projection import compact_utc_range


class TranscriptBrowser(tk.Toplevel):
    @classmethod
    def open(cls,panel):
        current=getattr(panel,'transcript_browser',None)
        if current is not None and current.winfo_exists():
            current.deiconify();current.lift();return current
        panel.transcript_browser=cls(panel);return panel.transcript_browser

    def __init__(self,panel):
        super().__init__(panel);self.withdraw();self.panel=panel
        self.path=None;self.version=None;self.job=None;self.callback=None;self.closed=False
        self.rows={};self.page=None;self.offset=0;self.list_next=None;self.next_after=None
        self.body_key=None;self.last_result=None;self.next_action=None
        self.catalog_metadata=None;self.metadata_dialog=None;self.reference_dialog=None;self.navigation_dialog=None;self.storage_dialog=None
        self.restore_segment=None
        self.archive_dialogs={};self.source_views={}
        self.title('Aurora — Transcript archives');self.configure(bg='#0b1220');self.minsize(360,360)
        fit_popout_window(self,round(1050*ui_scale(panel)),round(760*ui_scale(panel)),panel.app)
        self.viewport=ArchiveViewport(self);self.viewport.pack(fill='both',expand=True);body=self.viewport.inner
        body.columnconfigure(0,weight=1);body.rowconfigure(4,weight=1);body.rowconfigure(7,weight=2)
        self.status=tk.StringVar(value='Choose a catalogue. Nothing is scanned, loaded into context or executed automatically.')
        self.location=tk.StringVar(value='No catalogue selected')
        label=ttk.Label(body,textvariable=self.location);label.grid(row=0,column=0,sticky='ew');bind_label_wrap(label)
        top=FlowBar(body);top.grid(row=1,column=0,sticky='ew',pady=4)
        self.choose_button=top.add(ttk.Button(top,text='Choose catalogue…',command=self.choose))
        self.refresh_button=top.add(ttk.Button(top,text='Refresh metadata',command=self.refresh))
        self.copy_button=top.add(ttk.Button(top,text='Copy selected handle',command=self.copy_handle))
        self.edit_button=top.add(ttk.Button(top,text='Edit metadata…',command=self.edit_metadata))
        self.reference_button=top.add(ttk.Button(top,text='Reference range…',command=self.reference_range))
        self.navigation_button=top.add(ttk.Button(top,text='Chapters & collections…',command=self.open_navigation))
        self.storage_button=top.add(ttk.Button(top,text='Storage inspection…',command=self.open_storage))
        self.discovery_button=top.add(ttk.Button(top,text='Navigation card preview…',command=self.open_discovery))
        self.cancel_button=top.add(ttk.Button(top,text='Cancel read',command=self.cancel))
        top.add(ttk.Button(top,text='Close',command=self.destroy))
        self.query=tk.StringVar();self.match=tk.StringVar(value='all');self.start=tk.StringVar();self.end=tk.StringVar()
        search=FlowBar(body);search.grid(row=2,column=0,sticky='ew',pady=4)
        search.add(ttk.Label(search,text='Metadata:'))
        entry=ttk.Entry(search,textvariable=self.query,width=30);search.add(entry);entry.bind('<Return>',lambda _e:self.refresh())
        match_picker=ttk.Combobox(search,textvariable=self.match,values=('all','any','phrase'),state='readonly',width=8);search.add(match_picker)
        start_entry=ttk.Entry(search,textvariable=self.start,width=22);end_entry=ttk.Entry(search,textvariable=self.end,width=22)
        search.add(ttk.Label(search,text='From:'));search.add(start_entry)
        search.add(ttk.Label(search,text='Until:'));search.add(end_entry)
        self.filter_inputs=((entry,'normal'),(match_picker,'readonly'),(start_entry,'normal'),(end_entry,'normal'))
        hint=ttk.Label(body,text='Search metadata only. Date example: 2026-11-10T00:00:00Z (or an explicit offset). From includes; Until excludes. Table dates are UTC; exact dates remain in details. File presence is not verification.')
        hint.grid(row=3,column=0,sticky='ew');bind_label_wrap(hint)
        area=ttk.Frame(body);area.grid(row=4,column=0,sticky='nsew',pady=6);area.columnconfigure(0,weight=1);area.rowconfigure(0,weight=1)
        columns=('title','range','dates','coverage','plain','gzip')
        self.tree=ttk.Treeview(area,columns=columns,show='headings',height=8,selectmode='browse')
        for key,label,width in zip(columns,('Segment','Events','Recorded UTC range','Coverage','Original','Gzip'),(220,90,330,90,145,145)):
            self.tree.heading(key,text=label);self.tree.column(key,width=width,minwidth=70)
        self.tree.grid(row=0,column=0,sticky='nsew')
        sy=ttk.Scrollbar(area,command=self.tree.yview);sy.grid(row=0,column=1,sticky='ns')
        sx=ttk.Scrollbar(area,orient='horizontal',command=self.tree.xview);sx.grid(row=1,column=0,sticky='ew')
        self.tree.configure(yscrollcommand=sy.set,xscrollcommand=sx.set)
        self.tree.bind('<<TreeviewSelect>>',lambda _e:self.select());self.tree.bind('<Return>',lambda _e:self.read())
        pages=FlowBar(body);pages.grid(row=5,column=0,sticky='ew')
        self.previous_button=pages.add(ttk.Button(pages,text='Previous segments',command=lambda:self.refresh(max(0,self.offset-20),keep_version=True)))
        self.next_button=pages.add(ttk.Button(pages,text='Next segments',command=lambda:self.refresh(self.list_next,keep_version=True)))
        self.representation=tk.StringVar(value='plain')
        pages.add(ttk.Label(pages,text='Read representation:'))
        picker=ttk.Combobox(pages,textvariable=self.representation,values=('plain','gzip'),state='readonly',width=9)
        picker.bind('<<ComboboxSelected>>',lambda _e:self.select());pages.add(picker)
        self.read_button=pages.add(ttk.Button(pages,text='Verify / read selected',command=self.read))
        self.message_search_button=pages.add(ttk.Button(pages,text='Search messages…',command=self.open_message_search))
        self.more_button=pages.add(ttk.Button(pages,text='Next event page',command=lambda:self.read(more=True)))
        self.detail_title=tk.StringVar(value='Select a segment to inspect metadata; Verify / read explicitly loads historical events.')
        detail=ttk.Label(body,textvariable=self.detail_title);detail.grid(row=6,column=0,sticky='ew',pady=4);bind_label_wrap(detail)
        self.detail_view=TranscriptDetail(body);self.detail_view.grid(row=7,column=0,sticky='nsew');self.text=self.detail_view.text
        footer=ttk.Label(body,textvariable=self.status);footer.grid(row=8,column=0,sticky='ew',pady=5);bind_label_wrap(footer)
        self.protocol('WM_DELETE_WINDOW',self.destroy);self.bind('<Escape>',lambda _e:self.destroy())
        self.controls();self.deiconify()

    def chosen(self):
        selected=self.tree.selection();return self.rows.get(selected[0]) if selected else None

    def controls(self):
        busy=self.job is not None;selected=self.chosen()
        for button,enabled in ((self.choose_button,True),(self.refresh_button,self.path is not None),
            (self.copy_button,bool(selected) and bool(self.version)),(self.edit_button,bool(self.version) and self.catalog_metadata is not None),
            (self.reference_button,bool(selected) and bool(self.version)),
            (self.navigation_button,self.path is not None),(self.storage_button,self.path is not None),
            (self.discovery_button,bool(self.version) and bool(self.rows)),
            (self.previous_button,self.offset>0 and bool(self.version)),(self.next_button,self.list_next is not None and bool(self.version)),
            (self.read_button,bool(selected) and bool(self.version)),(self.more_button,self.next_after is not None)):
            button.configure(state='normal' if enabled and not busy else 'disabled')
        self.message_search_button.configure(state='normal' if selected and self.version and not busy else 'disabled')
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        for widget,state in self.filter_inputs:widget.configure(state='disabled' if busy else state)

    def choose(self):
        path=filedialog.askopenfilename(parent=self,title='Choose a sealed transcript catalogue',filetypes=[('Transcript catalogue','catalog-*.json')])
        if path:self.load_catalog(path)

    def edit_metadata(self):
        if self.job is not None or not self.version or self.catalog_metadata is None:return
        from aurora_transcript_metadata_panel import MetadataDialog
        return self.open_archive_dialog('metadata',MetadataDialog)

    def reference_range(self):
        if self.job is not None or not self.version or not self.chosen():return
        from aurora_transcript_reference_panel import RangeReferenceDialog
        return self.open_archive_dialog('reference',RangeReferenceDialog)

    def open_navigation(self):
        if self.job is not None or self.path is None:return
        from aurora_transcript_navigation_panel import NavigationBrowser
        return self.open_archive_dialog('navigation',NavigationBrowser)

    def open_discovery(self):
        if self.job is not None or not self.version or not self.rows:return
        from aurora_navigation_card_panel import NavigationCardDialog
        return self.open_archive_dialog('discovery',NavigationCardDialog)

    def open_message_search(self):
        """Open a fixed segment/version search; existing source dialogs retain their drafts."""
        if self.job is not None or not self.version or not self.chosen():return
        from aurora_historical_search_panel import HistoricalSearchDialog
        key='message_search:'+self.chosen()['handle']['segment_id']+':'+self.version
        return self.open_archive_dialog(key,HistoricalSearchDialog)

    def open_archive_dialog(self,kind,factory):
        """Reuse one owned window per kind/source without rebinding or discarding drafts."""
        key=(kind,self.path);dialog=self.archive_dialogs.get(key)
        if dialog is None or not dialog.winfo_exists():
            dialog=factory(self);self.archive_dialogs[key]=dialog;self.register_source_view(dialog)
        setattr(self,kind+'_dialog',dialog)
        self.refresh_source_views();dialog.deiconify();dialog.lift();return dialog

    def register_source_view(self,dialog):
        """Annotate the existing heading; source identity stays fixed for this window."""
        label=dialog.source_label;variable=str(label.cget('textvariable'))
        description=str(label.getvar(variable) if variable else label.cget('text'))
        prefix=str(dialog.path)+'\n'
        dialog.source_description=description[len(prefix):] if description.startswith(prefix) else description
        dialog.source_notice=tk.StringVar(master=dialog);dialog.source_notice_label=label
        label.configure(textvariable=dialog.source_notice)
        dialog.title(dialog.title()+' · '+dialog.path.name)
        self.source_views[str(dialog)]=dialog
        def forget(event):
            if event.widget is dialog:
                self.source_views.pop(str(dialog),None)
                for key,value in list(self.archive_dialogs.items()):
                    if value is dialog:self.archive_dialogs.pop(key,None)
        dialog.bind('<Destroy>',forget,add='+');self.refresh_source_views()

    def refresh_source_views(self):
        for dialog in list(self.source_views.values()):
            if not dialog.winfo_exists():continue
            matches=dialog.path==self.path
            state='Matches main archive selection.' if matches else 'Main browser has a different catalogue selected. Actions here still use this fixed source.'
            dialog.source_notice.set('Fixed source: '+str(dialog.path)+'\n'+state+'\n'+dialog.source_description)
            dialog.source_notice_label.configure(foreground='#9fc9f5' if matches else '#f0c96b')

    def load_catalog(self,path):
        self.cancel();self.path=Path(path).absolute();self.location.set(str(self.path));self.restore_segment=None
        self.clear_catalog();self.clear_body();self.offset=0
        self.refresh_source_views()
        self.refresh()

    def clear_catalog(self):
        """Invalidate catalogue-derived actions without changing open frozen drafts."""
        self.version=None;self.catalog_metadata=None;self.list_next=None
        self.rows={};self.tree.delete(*self.tree.get_children())

    def open_storage(self):
        if self.job is not None or self.path is None:return
        from aurora_transcript_storage_panel import StorageInspector
        return self.open_archive_dialog('storage',StorageInspector)

    def refresh(self,offset=0,keep_version=False):
        if self.path is None or self.job is not None:return
        request=dict(operation='catalog',catalog_file=self.path.name,query=self.query.get(),match=self.match.get(),
            start=self.start.get().strip() or None,end=self.end.get().strip() or None,offset=offset,limit=20)
        if keep_version:request['expected_version']=self.version
        selected=self.chosen()
        if self.rows:self.restore_segment=selected['handle']['segment_id'] if selected else None
        self.offset=offset;self.clear_body();self.clear_catalog()
        self.start_job(request)

    def render_text(self,value):
        self.detail_view.show(value)

    def clear_body(self):
        self.page=None;self.next_after=None;self.body_key=None;self.render_text({})
        self.detail_title.set('No verified event page loaded. Select metadata or explicitly Verify / read.')

    def select(self):
        self.clear_body();row=self.chosen()
        if row:self.render_text(row)
        self.detail_title.set('Metadata only — choose Verify / read to inspect the selected representation.');self.controls()

    def read(self,more=False):
        row=self.chosen()
        if not row or not self.version or self.job is not None:return
        key=(row['handle']['segment_id'],self.representation.get())
        if more and (key!=self.body_key or self.next_after is None):return
        after=self.next_after if more else 0
        self.clear_body();self.body_key=key
        self.start_job(dict(operation='read',catalog_file=self.path.name,expected_version=self.version,
            segment_id=key[0],representation=key[1],after=after,limit=20))

    def start_job(self,request):
        self.next_action=request;self.last_result=None;self.status.set('Reading selected archive locally… Cancel is available. No model call.')
        try:self.job=TranscriptJob(self.path.parent,request,timeout=35)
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
        request=self.next_action;self.last_result=result
        if result.get('status')!='ok':
            selected=self.chosen()
            if selected:self.restore_segment=selected['handle']['segment_id']
            self.clear_body();self.clear_catalog();self.render_text(result)
            self.status.set(str(result.get('error') or result.get('reason') or result.get('status','Read failed'))+
                ' · Use Refresh metadata to reload explicitly. No archive changed.')
        elif request['operation']=='catalog':
            self.version=result['catalog_version'];self.list_next=result['next_offset'];self.catalog_metadata=result['editable_metadata']
            for card in result['hits']:
                key=card['handle']['segment_id'];self.rows[key]=card;h=card['handle']
                self.tree.insert('','end',iid=key,values=(card['title'],f"{h['start_seq']}–{h['end_seq']}",
                    compact_utc_range(card['time_start'],card['time_end']),card['coverage'],
                    *('Present (not checked)' if card['presence'][name]=='present_unverified' else card['presence'][name] for name in ('plain','gzip'))))
            self.status.set(f"{result['title']} · {len(result['hits'])} of {result['total']} matching segments. Metadata only; no bodies searched.")
            if self.restore_segment in self.rows:
                self.tree.selection_set(self.restore_segment);self.tree.see(self.restore_segment);self.select()
        else:
            current=self.chosen();key=(current['handle']['segment_id'],self.representation.get()) if current else None
            if key!=self.body_key:
                self.clear_body();self.status.set('Selection changed during read; result discarded. Select and read again.')
            else:
                self.page=result;self.next_after=result['next_after'];self.render_text(result)
                self.detail_title.set(f"Verified {result['representation']} · {len(result['events'])} historical events · partial recording coverage")
                self.status.set('Full segment integrity verified before this page. No restoration, prompt attachment or execution.')
        self.controls()

    def copy_handle(self):
        row=self.chosen()
        if row:
            self.clipboard_clear();self.clipboard_append(json.dumps(dict(catalog_file=str(self.path),catalog_version=self.version,**row['handle']),ensure_ascii=False))
            self.status.set('Copied catalogue/version/segment handle. Nothing attached to context.')

    def cancel(self):
        if self.callback is not None:
            self.after_cancel(self.callback);self.callback=None
        if self.job is not None:
            self.last_result=self.job.cancel();self.job=None;self.clear_body();self.status.set('Read cancelled; no history changed.')
        self.controls()

    def destroy(self):
        if not self.closed:self.cancel();self.closed=True
        dialogs=list(self.archive_dialogs.values())+[self.metadata_dialog,self.reference_dialog,self.navigation_dialog,self.storage_dialog]
        for dialog in dict.fromkeys(dialogs):
            if dialog is not None and dialog.winfo_exists():dialog.destroy()
        self.archive_dialogs.clear();self.source_views.clear()
        super().destroy()
