"""Explicit attachment-material preview and application through runtime receipts."""
import json
import copy
import tkinter as tk
from tkinter import ttk
from aurora_panel_layout import FlowBar,bind_label_wrap,fit_popout_window,ui_scale
from aurora_transcript_detail import ArchiveViewport


class AttachmentDialog(tk.Toplevel):
    def __init__(self,panel,source_id='',read_options=None):
        super().__init__(panel);self.withdraw();self.panel=panel;self.pending=None;self.preview_result=None;self.last_result=None;self.closed=False;self.timeout=None
        self.read_evidence=None;self.receipt_id=None
        self.title('Aurora — Preview attachment material');self.minsize(360,360);self.configure(bg='#0b1220')
        fit_popout_window(self,round(900*ui_scale(panel)),round(670*ui_scale(panel)),panel.app)
        self.viewport=ArchiveViewport(self);self.viewport.pack(fill='both',expand=True)
        box=self.viewport.inner;box.columnconfigure(0,weight=1);box.rowconfigure(6,weight=1)
        label=ttk.Label(box,text='1. Choose a source and destination.  2. Preview the model text and size.  3. Apply when ready. Originals stay intact; preview makes no model call.')
        label.grid(row=0,column=0,sticky='ew');bind_label_wrap(label)
        self.source_id=tk.StringVar(value=source_id);self.mode=tk.StringVar(value='pointer');self.destination=tk.StringVar(value='pinned')
        self.offset=tk.StringVar(value='0');self.length=tk.StringVar(value='500');self.status=tk.StringVar(value='Select a registered source, then preview. Nothing is applied automatically.')
        self.source_records={r['id']:r for r in panel.state().get('records',[])}
        self.source_choices={f"{r['label']} [{r['id']}]":r['id'] for r in self.source_records.values()}
        chosen=next((label for label,identity in self.source_choices.items() if identity==source_id),source_id)
        self.source_id.set(chosen)
        source_row=ttk.Frame(box);source_row.grid(row=1,column=0,sticky='ew',pady=6);source_row.columnconfigure(1,weight=1)
        ttk.Label(source_row,text='Source').grid(row=0,column=0,sticky='w',padx=(0,8))
        self.source_box=ttk.Combobox(source_row,textvariable=self.source_id,values=list(self.source_choices),width=25);self.source_box.grid(row=0,column=1,sticky='ew')
        self.source_info=tk.StringVar()
        source_info=ttk.Label(source_row,textvariable=self.source_info,style='Muted.TLabel');source_info.grid(row=1,column=0,columnspan=2,sticky='ew',pady=(4,0));bind_label_wrap(source_info)
        bar=FlowBar(box);bar.grid(row=2,column=0,sticky='ew',pady=4);bar.add(ttk.Label(bar,text='Destination'))
        self.dest_box=ttk.Combobox(bar,textvariable=self.destination,values=('pinned','system','handoff','reference'),state='readonly',width=12);bar.add(self.dest_box)
        bar.add(ttk.Label(bar,text='Material'))
        self.mode_box=ttk.Combobox(bar,textvariable=self.mode,values=('pointer','excerpt','full'),state='readonly',width=12);bar.add(self.mode_box)
        self.explanation=tk.StringVar()
        explanation=ttk.Label(box,textvariable=self.explanation,style='Muted.TLabel');explanation.grid(row=3,column=0,sticky='ew');bind_label_wrap(explanation)
        ranges=FlowBar(box);ranges.grid(row=4,column=0,sticky='ew')
        ranges.add(ttk.Label(ranges,text='Excerpt: first character (0-based)'));self.start_entry=ranges.add(ttk.Entry(ranges,textvariable=self.offset,width=9))
        ranges.add(ttk.Label(ranges,text='Length (characters)'));self.length_entry=ranges.add(ttk.Entry(ranges,textvariable=self.length,width=9))
        actions=FlowBar(box);actions.grid(row=5,column=0,sticky='ew',pady=6)
        self.preview_button=actions.add(ttk.Button(actions,text='Preview size and text',command=self.preview))
        self.apply_button=actions.add(ttk.Button(actions,text='Apply attachment',command=self.apply))
        self.activity_button=actions.add(ttk.Button(actions,text='Inspect Activity',command=lambda:self.inspect('activity')))
        self.sources_button=actions.add(ttk.Button(actions,text='Choose sources',command=lambda:self.inspect('sources')))
        actions.add(ttk.Button(actions,text='Close',command=self.destroy))
        self.notebook=ttk.Notebook(box);self.notebook.grid(row=6,column=0,sticky='nsew')
        area=ttk.Frame(self.notebook);self.notebook.add(area,text='Model text');area.columnconfigure(0,weight=1);area.rowconfigure(0,weight=1)
        self.text=tk.Text(area,wrap='word',state='disabled',bg='#131c2b',fg='#e9eef5',font=('Segoe UI',11),width=25,height=14);self.text.grid(row=0,column=0,sticky='nsew')
        scroll=ttk.Scrollbar(area,command=self.text.yview);scroll.grid(row=0,column=1,sticky='ns');self.text.configure(yscrollcommand=scroll.set)
        evidence=ttk.Frame(self.notebook);self.notebook.add(evidence,text='Receipt / identity');evidence.columnconfigure(0,weight=1);evidence.rowconfigure(0,weight=1)
        self.evidence=tk.Text(evidence,wrap='word',state='disabled',bg='#131c2b',fg='#e9eef5',width=25,height=14);self.evidence.grid(row=0,column=0,sticky='nsew')
        evidence_scroll=ttk.Scrollbar(evidence,command=self.evidence.yview);evidence_scroll.grid(row=0,column=1,sticky='ns');self.evidence.configure(yscrollcommand=evidence_scroll.set)
        source=ttk.Frame(self.notebook);self.notebook.add(source,text='Source details');source.columnconfigure(0,weight=1);source.rowconfigure(0,weight=1)
        self.source_details=tk.Text(source,wrap='word',state='disabled',bg='#131c2b',fg='#e9eef5',font=('Segoe UI',11),width=25,height=14)
        self.source_details.grid(row=0,column=0,sticky='nsew')
        source_scroll=ttk.Scrollbar(source,command=self.source_details.yview);source_scroll.grid(row=0,column=1,sticky='ns');self.source_details.configure(yscrollcommand=source_scroll.set)
        for widget in (self.text,self.evidence,self.source_details):
            widget.bind('<Tab>',lambda _e,w=widget:self.advance_focus(w,False))
            widget.bind('<Shift-Tab>',lambda _e,w=widget:self.advance_focus(w,True))
        footer=ttk.Label(box,textvariable=self.status);footer.grid(row=7,column=0,sticky='ew',pady=6);bind_label_wrap(footer)
        for var in (self.source_id,self.destination,self.mode,self.offset,self.length):var.trace_add('write',lambda *_:self.invalidate())
        if read_options is not None:self.use_read_options(read_options)
        self.protocol('WM_DELETE_WINDOW',self.destroy);self.bind('<Escape>',lambda _e:self.destroy());self.controls();self.deiconify();self.source_box.focus_set()

    def use_read_options(self,options):
        from aurora_attachment_views import normalize
        if self.pending:raise ValueError('An attachment request is pending. Inspect its receipt before replacing this draft.')
        value=normalize(options)
        if 'read_evidence' not in value:raise ValueError('Verified read evidence is required for this handoff.')
        self.read_evidence=None
        self.source_id.set(next((label for label,identity in self.source_choices.items() if identity==value['source_id']),value['source_id']))
        self.mode.set('excerpt');self.offset.set(str(value['offset']));self.length.set(str(value['length']))
        self.destination.set(value['destination']);self.read_evidence=copy.deepcopy(value['read_evidence'])
        self.invalidate();self.status.set('Verified read range is frozen. Choose a destination, then Preview; nothing attached.')

    def selected_source_id(self):
        value=self.source_id.get().strip()
        return self.source_choices.get(value,value)

    def inspect(self,target):
        """Navigate without replacing frozen evidence or resubmitting an operation."""
        try:
            note=self.panel.inspect_attachment(target,source_id=self.selected_source_id(),request_id=self.pending or self.receipt_id)
            self.status.set(note+' This draft and receipt are unchanged; no retry or read was submitted.')
        except (ValueError,tk.TclError) as error:self.status.set('Inspection unavailable: '+str(error)+'. Draft retained; no automatic retry.')

    def advance_focus(self,widget,backwards):
        target=widget.tk_focusPrev() if backwards else widget.tk_focusNext()
        if target is not None:target.focus_set()
        return 'break'

    def controls(self):
        busy=self.pending is not None
        identity=self.selected_source_id();record=self.source_records.get(identity)
        description=(record or {}).get('description') or 'No description'
        brief=description if len(description)<=140 else description[:140]+'… (full description in Source details)'
        self.source_info.set((f"{record.get('characters','?')} source characters · {brief}" if record else
            'Choose a named source, or paste its exact source ID. This entry is not a named source from the current list.'))
        details=(f"Source: {record.get('label','')}\nID: {identity}\nSource characters: {record.get('characters','?')}\nDescription: {description}\n"
                 'Saved metadata from when this editor opened; Preview checks the current source/version.' if record else self.source_info.get())
        if self.source_details.get('1.0','end-1c')!=details:
            self.source_details.configure(state='normal');self.source_details.delete('1.0','end');self.source_details.insert('1.0',details);self.source_details.configure(state='disabled')
        modes={'pointer':'Pointer: a short description and source link; the original body stays out.',
               'excerpt':'Excerpt: only the chosen character range, plus its source link.',
               'full':'Full: the complete source text, subject to the attachment size limit.'}
        destinations={'pinned':'Pinned adds persistent context to model requests.', 'system':'System adds a persistent system source.',
                      'handoff':'Handoff adds a persistent handoff source.', 'reference':'Reference keeps the source available without injecting its text.'}
        self.explanation.set(modes.get(self.mode.get(),'')+' '+destinations.get(self.destination.get(),''))
        if self.read_evidence:self.explanation.set(self.explanation.get()+' Verified read selection is frozen; Receipt / identity shows its historical version and digest.')
        self.source_box.configure(state='disabled' if busy or self.read_evidence else 'normal')
        self.dest_box.configure(state='disabled' if busy else 'readonly')
        self.mode_box.configure(state='disabled' if busy or self.read_evidence else 'readonly')
        for entry in (self.start_entry,self.length_entry):entry.configure(state='normal' if not busy and not self.read_evidence and self.mode.get()=='excerpt' else 'disabled')
        self.preview_button.configure(state='normal' if not busy and self.source_id.get() else 'disabled')
        self.apply_button.configure(state='normal' if not busy and self.preview_result and self.preview_result['can_apply'] else 'disabled')

    def invalidate(self):
        self.preview_result=None
        self.status.set('Selection changed. Preview again before applying; any displayed text belongs to the previous preview.')
        self.controls()

    def options(self):
        from aurora_attachment_views import normalize
        options=dict(source_id=self.selected_source_id(),destination=self.destination.get(),mode=self.mode.get())
        if self.mode.get()=='excerpt':options.update(offset=int(self.offset.get()),length=int(self.length.get()))
        if self.read_evidence:options['read_evidence']=copy.deepcopy(self.read_evidence)
        return normalize(options)

    def send(self,op,**options):
        previous=self.panel.pending_request;self.panel.run('CONTEXT_SOURCE',op=op,**options)
        current=self.panel.pending_request
        if not current or current==previous:self.status.set(self.panel.status.get());return
        self.pending=current;self.receipt_id=current;self.operation=op;self.last_result=None;self.timeout=self.after(30000,self.waiting)
        self.status.set('Awaiting exact runtime receipt '+current+'. No automatic retry.');self.controls()

    def waiting(self):
        self.timeout=None
        if self.pending:self.status.set('Still waiting for '+self.pending+'. Inspect Activity; closing does not cancel this admitted command.')

    def preview(self):
        if self.pending:return
        self.invalidate()
        try:self.send('preview_attachment',**self.options())
        except ValueError as error:self.status.set(str(error))

    def apply(self):
        p=self.preview_result
        if self.pending or not p or not p['can_apply']:return
        try:
            if self.options()!=p['selector']:raise ValueError('Selection changed; preview again.')
            self.preview_result=None
            self.send('apply_attachment',**p['selector'],**{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
        except ValueError as error:self.invalidate();self.status.set(str(error))

    def receive_receipt(self,result):
        if self.closed or self.pending is None or result.get('request_id')!=self.pending:return
        self.receipt_id=self.pending
        if self.timeout is not None:self.after_cancel(self.timeout);self.timeout=None
        uncertain=result.get('status') in {'uncertain','duplicate_uncertain'} or result.get('terminal') is False
        if not uncertain:self.pending=None
        effect=next((r for r in result.get('history_command_results',[]) if r.get('command')=='CONTEXT_SOURCE'),{})
        self.last_result=effect;p=effect.get('attachment_preview');self.preview_result=None
        display=effect.get('text') or effect.get('reason') or result.get('reason') or 'No model text was returned. Inspect Receipt / identity for details.'
        if effect.get('success') and not uncertain and self.operation=='apply_attachment':
            display='Attachment applied successfully. Use Preview size and text to inspect the current model text again; Receipt / identity contains the application evidence.'
            if self.read_evidence:display='Verified excerpt attached successfully. Receipt / identity retains its source version and digest. Read again to prepare another change; nothing is refreshed automatically.'
        if p:
            omitted=p.get('preview_text_omitted',0)
            display=(f"{p['selector']['mode'].title()} → {p['selector']['destination']} · {p['selected_characters']} model-text characters (including reference text) · "
                     f"{omitted} characters omitted from this display\n\n")+display
        self.text.configure(state='normal');self.text.delete('1.0','end');self.text.insert('1.0',display);self.text.configure(state='disabled')
        self.evidence.configure(state='normal');self.evidence.delete('1.0','end');self.evidence.insert('1.0',json.dumps(
            {'request_id':result.get('request_id'),'receipt_status':result.get('status'),'receipt_terminal':result.get('terminal'),
             'receipt_reason':result.get('reason'),**{k:v for k,v in effect.items() if k not in {'text','context'}}},ensure_ascii=False,indent=2));self.evidence.configure(state='disabled')
        self.notebook.select(0)
        if uncertain:
            display='Outcome unconfirmed. Saved attachment state may exist, but this receipt does not confirm completion. Inspect Activity and the workspace before any deliberate retry. No automatic replay.'
            self.text.configure(state='normal');self.text.delete('1.0','end');self.text.insert('1.0',display);self.text.configure(state='disabled')
            self.status.set(display+' Request: '+self.pending)
        elif effect.get('success') and p:
            if self.operation=='preview_attachment':self.preview_result=p
            self.status.set(f"{effect['effect_status']} · {p['selector']['mode']} → {p['selector']['destination']} · attached characters {p['attached_characters_before']} → {p['attached_characters_after']} / 64000 · estimated attachment tokens {p['accounting_before']['text_estimate']} → {p['accounting_after']['text_estimate']}. "+('Over limit; choose a smaller view.' if not p['can_apply'] else 'Original source unchanged.'))
        else:self.status.set(effect.get('reason') or result.get('reason') or 'No verified receipt. Inspect current workspace before retrying.')
        self.controls()

    def destroy(self):
        if not self.closed:
            self.closed=True
            if self.timeout is not None:self.after_cancel(self.timeout);self.timeout=None
            if self.pending:self.panel.status.set('Attachment request '+self.pending+' may still be running. Inspect Activity/workspace; no automatic retry.')
        super().destroy()
