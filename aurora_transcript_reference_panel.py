"""Bounded archive-range reference preview/publication with explicit local workers."""
import copy
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from aurora_panel_layout import FlowBar,bind_label_wrap,fit_popout_window,ui_scale
from aurora_transcript_explorer import TranscriptJob
from aurora_transcript_detail import TranscriptDetail,ArchiveViewport


class RangeReferenceDialog(tk.Toplevel):
    def __init__(self,browser,read_options=None):
        super().__init__(browser);self.withdraw();self.browser=browser;self.path=browser.path;self.version=browser.version
        self.read_options=copy.deepcopy(read_options)
        if self.read_options:
            self.path=Path(self.read_options['location']);self.version=self.read_options['expected_version']
            self.row=dict(title=self.read_options['metadata']['title'],handle=dict(segment_id=self.read_options['segment_id'],
                start_seq=self.read_options['start_seq'],end_seq=self.read_options['end_seq']))
        else:self.row=browser.chosen()
        self.job=None;self.callback=None;self.closed=False;self.terminal=False
        self.preview_result=None;self.preview_request=None;self.last_result=None
        self.title('Aurora — Reference an archive range');self.configure(bg='#0b1220');self.minsize(360,400)
        fit_popout_window(self,round(850*ui_scale(browser)),round(760*ui_scale(browser)),browser.panel.app)
        self.viewport=ArchiveViewport(self);self.viewport.pack(fill='both',expand=True);box=self.viewport.inner
        box.columnconfigure(0,weight=1);box.rowconfigure(4,weight=1)
        h=self.row['handle'];page=None if self.read_options else browser.page;events=page['events'] if page else []
        self.start=tk.StringVar(value=str(events[0]['seq'] if events else h['start_seq']))
        self.end=tk.StringVar(value=str(events[-1]['seq'] if events else min(h['end_seq'],h['start_seq']+19)))
        self.representation=tk.StringVar(value=browser.representation.get());self.label=tk.StringVar(value=self.row['title'][:160])
        self.description=tk.StringVar();self.keywords=tk.StringVar(value='[]');self.reference_id=tk.StringVar()
        if self.read_options:
            self.end.set(str(h['end_seq']));self.representation.set(self.read_options['representation'])
            self.description.set(self.read_options['metadata']['description']);self.keywords.set(json.dumps(self.read_options['metadata']['keywords']))
        info=ttk.Label(box,text=f"{self.path}\nSegment {h['segment_id']} · available events {h['start_seq']}–{h['end_seq']}\nSelect 1–100 events (128 KiB maximum). Full source integrity is checked. This creates an archive reference only; no context attachment.")
        info.grid(row=0,column=0,sticky='ew');bind_label_wrap(info)
        self.source_label=info
        if self.read_options:info.configure(text=str(info.cget('text'))+'\nVerified read handoff: range, representation and source are frozen. Labels remain editable. Preview rechecks the exact content digest before publication.')
        form=ttk.Frame(box);form.grid(row=1,column=0,sticky='ew',pady=6);form.columnconfigure(1,weight=1);self.inputs=[]
        for row,(name,var) in enumerate((('First event (inclusive)',self.start),('Last event (inclusive)',self.end),('Title',self.label),('Description',self.description),('Keywords (JSON list)',self.keywords))):
            ttk.Label(form,text=name).grid(row=row,column=0,sticky='w',padx=(0,8));entry=ttk.Entry(form,textvariable=var)
            entry.grid(row=row,column=1,sticky='ew',pady=2);self.inputs.append(entry)
        ttk.Label(form,text='Representation').grid(row=5,column=0,sticky='w')
        self.picker=ttk.Combobox(form,textvariable=self.representation,values=('plain','gzip'),state='readonly',width=10);self.picker.grid(row=5,column=1,sticky='w')
        bar=FlowBar(box);bar.grid(row=2,column=0,sticky='ew',pady=4)
        self.preview_button=bar.add(ttk.Button(bar,text='Preview exact range',command=self.preview))
        self.publish_button=bar.add(ttk.Button(bar,text='Publish previewed reference',command=self.publish))
        self.cancel_button=bar.add(ttk.Button(bar,text='Cancel operation',command=self.cancel));bar.add(ttk.Button(bar,text='Close',command=self.destroy))
        receipt=FlowBar(box);receipt.grid(row=3,column=0,sticky='ew',pady=4);receipt.add(ttk.Label(receipt,text='Reference ID:'))
        self.id_entry=ttk.Entry(receipt,textvariable=self.reference_id,width=35);receipt.add(self.id_entry)
        self.inspect_button=receipt.add(ttk.Button(receipt,text='Inspect saved reference',command=self.inspect))
        self.copy_button=receipt.add(ttk.Button(receipt,text='Copy verified handle',command=self.copy_handle))
        self.adopt_button=receipt.add(ttk.Button(receipt,text='Preview workspace adoption…',command=self.adopt))
        self.detail_view=TranscriptDetail(box);self.detail_view.grid(row=4,column=0,sticky='nsew');self.text=self.detail_view.text
        self.status=tk.StringVar(value='Preview shows the exact historical events and provenance before publication.')
        footer=ttk.Label(box,textvariable=self.status);footer.grid(row=5,column=0,sticky='ew',pady=4);bind_label_wrap(footer)
        for var in (self.start,self.end,self.representation,self.label,self.description,self.keywords):var.trace_add('write',lambda *_:self.invalidate())
        self.reference_id.trace_add('write',lambda *_:self.controls())
        self.protocol('WM_DELETE_WINDOW',self.destroy);self.bind('<Escape>',lambda _e:self.destroy());self.controls();self.deiconify()

    def invalidate(self):
        self.preview_result=None;self.preview_request=None
        if self.last_result is not None and not self.terminal:
            self.render({});self.status.set('Selection changed. Preview the new range before publication.')
        self.controls()

    def controls(self):
        busy=self.job is not None;last=self.last_result or {}
        copied=last.get('reference_verified') and last.get('reference_id')==self.reference_id.get().strip()
        for button,enabled in ((self.preview_button,not self.terminal),(self.publish_button,self.preview_result is not None and not self.terminal),
            (self.inspect_button,bool(self.reference_id.get().strip())),(self.copy_button,copied),
            (self.adopt_button,copied and hasattr(self.browser.panel,'archive_adoption_dialog'))):
            button.configure(state='normal' if enabled and not busy else 'disabled')
        self.cancel_button.configure(state='normal' if busy else 'disabled');self.id_entry.configure(state='disabled' if busy else 'normal')
        for index,widget in enumerate(self.inputs):widget.configure(state='disabled' if busy or self.terminal or (self.read_options and index<2) else 'normal')
        self.picker.configure(state='disabled' if busy or self.terminal or self.read_options else 'readonly')

    def request(self):
        request=dict(catalog_file=self.path.name,segment_id=self.row['handle']['segment_id'],expected_version=self.version,
            start_seq=int(self.start.get()),end_seq=int(self.end.get()),representation=self.representation.get(),
            metadata=dict(title=self.label.get(),description=self.description.get(),keywords=json.loads(self.keywords.get())))
        if self.read_options:
            if any(request[key]!=self.read_options[key] for key in ('catalog_file','segment_id','expected_version','start_seq','end_seq','representation')):
                raise ValueError('Frozen read selection changed; read the desired range again.')
            request['read_evidence']=copy.deepcopy(self.read_options['read_evidence'])
        return request

    def preview(self):
        if self.job is not None or self.terminal:return
        self.invalidate()
        try:request=self.request()
        except (ValueError,TypeError) as error:self.status.set('Invalid range/keywords: '+str(error));return
        self.preview_request=request;self.start_job(dict(request,operation='reference_preview'))

    def publish(self):
        if self.job is not None or self.terminal or self.preview_result is None:return
        if self.request()!=self.preview_request:self.invalidate();return
        self.reference_id.set(self.preview_result['reference_id'])
        self.terminal=True
        self.start_job(dict(self.preview_request,operation='reference_publish',preview_hash=self.preview_result['preview_hash']))

    def inspect(self):
        if self.job is None and self.reference_id.get().strip():
            self.start_job(dict(catalog_file=self.path.name,operation='reference_inspect',reference_id=self.reference_id.get().strip()))

    def start_job(self,request):
        self.operation=request['operation'];self.last_result=None;self.status.set('Local reference operation running… No model call.')
        self.render({})
        self.job=TranscriptJob(self.path.parent,request,timeout=35);self.controls();self.callback=self.after(40,self.poll)

    def render(self,result):
        self.detail_view.show(result)

    def poll(self):
        self.callback=None
        if self.closed or self.job is None:return
        result=self.job.poll()
        if result is None:self.callback=self.after(40,self.poll);return
        self.job=None;self.last_result=result;self.render(result)
        if self.operation=='reference_preview' and result.get('status')=='preview' and self.request()==self.preview_request:
            self.preview_result=result;self.reference_id.set(result['reference_id'])
            self.status.set(f"Verified {result['event_count']} selected events. Review contents and provenance, then explicitly publish.")
        else:
            self.preview_result=None
            self.status.set(result.get('error') or (str(result.get('status'))+'. '+result.get('scope','')))
        self.controls()

    def copy_handle(self):
        result=self.last_result or {}
        if result.get('reference_verified') and result.get('reference_id')==self.reference_id.get().strip():
            self.clipboard_clear();self.clipboard_append(json.dumps({k:result[k] for k in ('reference_id','reference_file','selection')},ensure_ascii=False))
            self.status.set('Copied verified archive reference handle. No workspace import or prompt attachment.')

    def adopt(self):
        result=self.last_result or {}
        if result.get('reference_verified') and result.get('reference_id')==self.reference_id.get().strip():
            self.browser.panel.archive_adoption_dialog(result['reference_file'])

    def cancel(self):
        if self.callback is not None:self.after_cancel(self.callback);self.callback=None
        if self.job is not None:
            self.last_result=self.job.cancel();self.job=None;self.preview_result=None;self.render(self.last_result)
            message='Publication uncertain; inspect reference '+self.reference_id.get() if self.operation=='reference_publish' else 'Read/preview cancelled; previous immutable references remain.'
            self.status.set(message)
            if self.operation=='reference_publish' and not self.browser.closed and self.browser.path==self.path:self.browser.status.set(message)
        self.controls()

    def destroy(self):
        if not self.closed:self.cancel();self.closed=True
        super().destroy()
