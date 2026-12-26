"""Explicit preview/apply catalogue labels; file work uses owned hidden jobs."""
import json
import tkinter as tk
from tkinter import ttk
import uuid

from aurora_panel_layout import FlowBar,bind_label_wrap,fit_popout_window,ui_scale
from aurora_transcript_explorer import TranscriptJob
from aurora_transcript_detail import ArchiveViewport


class MetadataDialog(tk.Toplevel):
    def __init__(self,browser):
        super().__init__(browser);self.withdraw();self.browser=browser
        self.path=browser.path;self.version=browser.version;self.job=None;self.callback=None;self.closed=False
        self.preview_result=None;self.preview_text=None;self.last_result=None;self.terminal=False
        self.segment=browser.chosen();self.conversation=browser.catalog_metadata
        self.title('Aurora — Archive metadata');self.configure(bg='#0b1220');self.minsize(360,400)
        fit_popout_window(self,round(800*ui_scale(browser)),round(720*ui_scale(browser)),browser.panel.app)
        self.viewport=ArchiveViewport(self);self.viewport.pack(fill='both',expand=True);box=self.viewport.inner
        box.columnconfigure(0,weight=1);box.rowconfigure(3,weight=1);box.rowconfigure(6,weight=1)
        label=ttk.Label(box,text=str(self.path)+'\nEdits change catalogue labels only. Original events, IDs and dates stay fixed.')
        self.source_label=label
        label.grid(row=0,column=0,sticky='ew');bind_label_wrap(label)
        self.scope=tk.StringVar(value='Selected segment' if self.segment else 'Conversation')
        bar=FlowBar(box);bar.grid(row=1,column=0,sticky='ew',pady=4)
        bar.add(ttk.Label(bar,text='Edit:'))
        self.picker=ttk.Combobox(bar,textvariable=self.scope,values=('Conversation','Selected segment') if self.segment else ('Conversation',),state='readonly',width=22)
        bar.add(self.picker);self.picker.bind('<<ComboboxSelected>>',lambda _e:self.populate())
        bar.add(ttk.Button(bar,text='Close',command=self.destroy))
        hint=ttk.Label(box,text='Edit JSON values below: title, description, keyword tags and participants; conversation also has project_id. Lists use ["tag", "another"]. Preview validates limits and shows before/after.')
        hint.grid(row=2,column=0,sticky='ew');bind_label_wrap(hint)
        self.editor=self.make_text(box,3,10,editable=True)
        self.editor.bind('<<Modified>>',self.changed)
        actions=FlowBar(box);actions.grid(row=4,column=0,sticky='ew',pady=6)
        self.preview_button=actions.add(ttk.Button(actions,text='Preview changes',command=self.preview))
        self.apply_button=actions.add(ttk.Button(actions,text='Apply previewed metadata',command=self.apply))
        self.cancel_button=actions.add(ttk.Button(actions,text='Cancel operation',command=self.cancel))
        inspect=FlowBar(box);inspect.grid(row=5,column=0,sticky='ew',pady=4)
        inspect.add(ttk.Label(inspect,text='Edit receipt ID:'))
        self.edit_id=tk.StringVar();self.id_entry=ttk.Entry(inspect,textvariable=self.edit_id,width=34);inspect.add(self.id_entry)
        self.inspect_button=inspect.add(ttk.Button(inspect,text='Inspect edit result',command=self.inspect))
        self.evidence=self.make_text(box,6,10)
        self.status=tk.StringVar(value='No edits applied. Preview first; changing the form invalidates its preview.')
        footer=ttk.Label(box,textvariable=self.status);footer.grid(row=7,column=0,sticky='ew',pady=4);bind_label_wrap(footer)
        self.edit_id.trace_add('write',lambda *_:self.controls())
        self.protocol('WM_DELETE_WINDOW',self.destroy);self.bind('<Escape>',lambda _e:self.destroy())
        self.populate();self.deiconify()

    def make_text(self,parent,row,height,editable=False):
        area=ttk.Frame(parent);area.grid(row=row,column=0,sticky='nsew');area.rowconfigure(0,weight=1);area.columnconfigure(0,weight=1)
        text=tk.Text(area,wrap='word',height=height,width=25,bg='#131c2b',fg='#e9eef5',insertbackground='#e9eef5',state='normal' if editable else 'disabled')
        text.grid(row=0,column=0,sticky='nsew');scroll=ttk.Scrollbar(area,command=text.yview);scroll.grid(row=0,column=1,sticky='ns');text.configure(yscrollcommand=scroll.set)
        return text

    def sid(self):return self.segment['handle']['segment_id'] if self.scope.get()=='Selected segment' else None

    def contents(self):return self.editor.get('1.0','end-1c')

    def populate(self):
        if self.job is not None or self.terminal:return
        data=self.segment['editable_metadata'] if self.sid() else self.conversation
        self.editor.delete('1.0','end');self.editor.insert('1.0',json.dumps(data,ensure_ascii=False,indent=2));self.invalidate()

    def invalidate(self):
        self.preview_result=None;self.preview_text=None;self.controls()

    def changed(self,_event=None):
        if self.editor.edit_modified():self.editor.edit_modified(False);self.invalidate()

    def controls(self):
        busy=self.job is not None
        for button,enabled in ((self.preview_button,not self.terminal),(self.apply_button,self.preview_result is not None and not self.terminal),
            (self.inspect_button,bool(self.edit_id.get().strip()))):button.configure(state='normal' if enabled and not busy else 'disabled')
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        self.picker.configure(state='disabled' if busy or self.terminal else 'readonly')
        self.editor.configure(state='disabled' if busy or self.terminal else 'normal')
        self.id_entry.configure(state='disabled' if busy else 'normal')

    def render(self,result):
        self.evidence.configure(state='normal');self.evidence.delete('1.0','end');self.evidence.insert('1.0',json.dumps(result,ensure_ascii=False,indent=2));self.evidence.configure(state='disabled')

    def preview(self):
        if self.job is not None or self.terminal:return
        self.invalidate()
        try:changes=json.loads(self.contents())
        except ValueError as error:self.status.set('Invalid JSON: '+str(error));return
        self.preview_text=self.contents()
        self.start(dict(operation='metadata_preview',expected_version=self.version,segment_id=self.sid(),changes=changes))

    def apply(self):
        if self.job is not None or self.terminal or self.preview_result is None:return
        if self.contents()!=self.preview_text:self.invalidate();self.status.set('Form changed; preview again.');return
        result=self.preview_result;self.edit_id.set(uuid.uuid4().hex);self.terminal=True
        self.start(dict(operation='metadata_apply',expected_version=self.version,segment_id=result['segment_id'],
            changes=result['changes'],preview_hash=result['request_hash'],edit_id=self.edit_id.get()))

    def inspect(self):
        if self.job is None and self.edit_id.get().strip():
            self.start(dict(operation='metadata_status',edit_id=self.edit_id.get().strip()))

    def start(self,request):
        request['catalog_file']=self.path.name;self.operation=request['operation'];self.last_result=None
        self.status.set('Local metadata operation running…');self.job=TranscriptJob(self.path.parent,request,timeout=35)
        self.controls();self.callback=self.after(40,self.poll)

    def poll(self):
        self.callback=None
        if self.closed or self.job is None:return
        result=self.job.poll()
        if result is None:self.callback=self.after(40,self.poll);return
        self.job=None;self.last_result=result;self.render(result)
        status=result.get('status')
        if self.operation=='metadata_preview' and status=='preview' and self.contents()==self.preview_text:
            self.preview_result=result;self.status.set('Review before/after below. Apply changes only catalogue metadata.')
        else:
            self.preview_result=None
            self.status.set(result.get('error') or ('Edit '+str(result.get('edit_id',''))+': '+str(status)+'. Inspect evidence; no automatic replay.'))
        if self.operation=='metadata_apply':self.invalidate_browser()
        self.controls()

    def invalidate_browser(self):
        if not self.browser.closed and self.browser.path==self.path:
            self.browser.cancel();self.browser.version=None;self.browser.catalog_metadata=None;self.browser.clear_body();self.browser.controls()
            self.browser.status.set('Metadata operation finished or interrupted. Refresh catalogue. Receipt ID: '+self.edit_id.get())

    def cancel(self):
        if self.callback is not None:self.after_cancel(self.callback);self.callback=None
        if self.job is not None:
            self.last_result=self.job.cancel();self.job=None;self.render(self.last_result);self.preview_result=None
            if self.operation=='metadata_apply':self.terminal=True;self.invalidate_browser()
            message='Metadata publication is uncertain; inspect edit ID '+self.edit_id.get() if self.operation=='metadata_apply' else 'Inspection cancelled; prior edit evidence is unchanged.' if self.operation=='metadata_status' else 'Preview cancelled; no metadata publication requested.'
            self.status.set(message)
        self.controls()

    def destroy(self):
        if not self.closed:self.cancel();self.closed=True
        super().destroy()
