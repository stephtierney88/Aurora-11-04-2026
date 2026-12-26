"""Archive adoption UI; all source writes go through the existing runtime bridge."""
import json
import tkinter as tk
from tkinter import ttk,filedialog

from aurora_panel_layout import FlowBar,bind_label_wrap,fit_popout_window,ui_scale


class ArchiveAdoptionDialog(tk.Toplevel):
    def __init__(self,panel,path=''):
        super().__init__(panel);self.withdraw();self.panel=panel;self.pending=None;self.preview_result=None;self.closed=False;self.last_result=None;self.timeout=None
        self.title('Aurora — Adopt an archive reference');self.configure(bg='#0b1220');self.minsize(360,360)
        fit_popout_window(self,round(850*ui_scale(panel)),round(650*ui_scale(panel)),panel.app)
        box=ttk.Frame(self,padding=12);box.pack(fill='both',expand=True);box.columnconfigure(0,weight=1);box.rowconfigure(4,weight=1)
        info=ttk.Label(box,text='Add a verified historical excerpt to the context workspace as a reference-only candidate. Preview checks its immutable evidence and the workspace version. Adoption does not attach it to Init, System, Handoff or active chat.')
        info.grid(row=0,column=0,sticky='ew');bind_label_wrap(info)
        self.path=tk.StringVar(value=str(path));self.source_id=tk.StringVar();self.status=tk.StringVar(value='Choose a saved transcript-reference file, then preview through the runtime.')
        self.entry=ttk.Entry(box,textvariable=self.path);self.entry.grid(row=1,column=0,sticky='ew',pady=6)
        bar=FlowBar(box);bar.grid(row=2,column=0,sticky='ew')
        self.choose_button=bar.add(ttk.Button(bar,text='Choose reference…',command=self.choose))
        self.preview_button=bar.add(ttk.Button(bar,text='Preview workspace adoption',command=self.preview))
        self.apply_button=bar.add(ttk.Button(bar,text='Adopt as reference only',command=self.apply))
        bar.add(ttk.Button(bar,text='Close',command=self.destroy))
        inspect=FlowBar(box);inspect.grid(row=3,column=0,sticky='ew',pady=5);inspect.add(ttk.Label(inspect,text='Workspace source ID:'))
        self.id_entry=ttk.Entry(inspect,textvariable=self.source_id,width=34);inspect.add(self.id_entry)
        self.inspect_button=inspect.add(ttk.Button(inspect,text='Inspect adoption',command=self.inspect))
        self.attach_button=inspect.add(ttk.Button(inspect,text='Preview attachment…',command=self.attach))
        area=ttk.Frame(box);area.grid(row=4,column=0,sticky='nsew');area.columnconfigure(0,weight=1);area.rowconfigure(0,weight=1)
        self.text=tk.Text(area,wrap='word',state='disabled',width=25,height=14,bg='#131c2b',fg='#e9eef5');self.text.grid(row=0,column=0,sticky='nsew')
        scroll=ttk.Scrollbar(area,command=self.text.yview);scroll.grid(row=0,column=1,sticky='ns');self.text.configure(yscrollcommand=scroll.set)
        footer=ttk.Label(box,textvariable=self.status);footer.grid(row=5,column=0,sticky='ew',pady=5);bind_label_wrap(footer)
        self.path.trace_add('write',lambda *_:self.invalidate());self.source_id.trace_add('write',lambda *_:self.controls())
        self.protocol('WM_DELETE_WINDOW',self.destroy);self.bind('<Escape>',lambda _e:self.destroy());self.controls();self.deiconify()

    def invalidate(self):self.preview_result=None;self.last_result=None;self.controls()

    def controls(self):
        busy=self.pending is not None
        adopted=(self.last_result or {}).get('archive_adoption',{})
        for button,enabled in ((self.choose_button,True),(self.preview_button,bool(self.path.get().strip())),
            (self.apply_button,bool(self.preview_result and self.preview_result.get('can_apply'))),(self.inspect_button,bool(self.source_id.get().strip())),
            (self.attach_button,bool((self.last_result or {}).get('success') and adopted.get('status')=='registered' and adopted.get('source_id')==self.source_id.get().strip()))):
            button.configure(state='normal' if enabled and not busy else 'disabled')
        self.entry.configure(state='disabled' if busy else 'normal');self.id_entry.configure(state='disabled' if busy else 'normal')

    def choose(self):
        selected=filedialog.askopenfilename(parent=self,title='Choose a saved archive reference',filetypes=[('Archive reference','transcript-reference-*.json')])
        if selected:self.path.set(selected)

    def send(self,op,**options):
        if self.pending is not None:return
        previous=self.panel.pending_request;self.panel.run('CONTEXT_SOURCE',op=op,**options)
        current=self.panel.pending_request
        if not current or current==previous:self.status.set(self.panel.status.get());return
        self.pending=current;self.operation=op;self.last_result=None;self.status.set('Awaiting exact runtime receipt '+current+'. No automatic retry.')
        self.timeout=self.after(30000,self.waiting);self.controls()

    def waiting(self):
        self.timeout=None
        if self.pending:self.status.set('Still awaiting receipt '+self.pending+'. Inspect Activity; closing this view does not cancel the runtime command. No automatic retry.')

    def preview(self):
        if self.pending:return
        self.invalidate();self.send('preview_archive_reference',path=self.path.get().strip())

    def apply(self):
        p=self.preview_result
        if self.pending or not p or not p.get('can_apply'):return
        if self.path.get().strip()!=p['path']:self.invalidate();self.status.set('Path changed; preview again.');return
        self.source_id.set(p['source_id']);self.preview_result=None
        self.send('adopt_archive_reference',path=p['path'],expected_version=p['expected_version'],reference_digest=p['reference_digest'],preview_hash=p['preview_hash'])

    def inspect(self):
        if not self.pending:self.preview_result=None;self.send('inspect_archive_adoption',source_id=self.source_id.get().strip())

    def attach(self):
        result=self.last_result or {};adopted=result.get('archive_adoption',{})
        if self.pending or not result.get('success') or adopted.get('status')!='registered' or adopted.get('source_id')!=self.source_id.get().strip():return
        window=getattr(self.panel,'attachment_window',None)
        if window is not None and window.winfo_exists() and window.pending:
            self.status.set('An attachment operation is pending. Wait for its receipt before opening this source.');return
        self.panel.attachment_dialog(adopted['source_id'])
        self.status.set('Opened attachment controls for the adopted source. Preview and Apply are separate; no automatic attachment.')

    def receive_receipt(self,result):
        if self.closed or self.pending is None or result.get('request_id')!=self.pending:return
        if self.timeout is not None:self.after_cancel(self.timeout);self.timeout=None
        self.pending=None
        effect=next((r for r in result.get('history_command_results',[]) if r.get('command')=='CONTEXT_SOURCE'),{})
        self.last_result=effect;adoption=effect.get('archive_adoption')
        self.text.configure(state='normal');self.text.delete('1.0','end');self.text.insert('1.0',json.dumps(effect or result,ensure_ascii=False,indent=2));self.text.configure(state='disabled')
        if effect.get('success') and adoption:
            self.source_id.set(adoption['source_id'])
            if self.operation=='preview_archive_reference':
                self.preview_result=adoption
                # Runtime canonicalizes the locator. Do not invalidate this freshly verified preview.
                if self.path.get().strip()!=adoption['path']:self.path.set(adoption['path']);self.preview_result=adoption
            self.status.set(adoption['status']+'. '+adoption['scope'])
        else:
            self.preview_result=None;self.status.set(effect.get('reason') or result.get('reason') or 'No verified operation receipt. Inspect source ID before retrying.')
        self.last_result=effect
        self.controls()

    def destroy(self):
        if not self.closed:
            self.closed=True
            if self.timeout is not None:self.after_cancel(self.timeout);self.timeout=None
            if self.pending:self.panel.status.set('Archive adoption request '+self.pending+' may still be running. Inspect its receipt/source ID; no automatic retry.')
        super().destroy()
