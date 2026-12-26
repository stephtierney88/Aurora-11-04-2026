"""Metadata previews with a separate opt-in shared-settings inclusion inspector."""
import json
import tkinter as tk
from tkinter import ttk

from aurora_navigation_card import DEFAULTS, normalize_options
from aurora_panel_layout import FlowBar, bind_label_wrap, fit_popout_window, ui_scale
from aurora_transcript_detail import ArchiveViewport, TranscriptDetail
from aurora_transcript_explorer import TranscriptJob

OPTION_LABELS=dict(max_chars='Text characters',max_tokens='Estimated tokens',max_cards='Card cap',label_chars='Label characters',description_chars='Description characters',max_keywords='Keyword cap')
RECOVERY_LABELS=dict(omitted='Select omitted sources',header='Raise limits to header minimum',
    double='Double text budgets (bounded)',cards='Raise card cap to selection count',fields='Expand shortened metadata fields')


def preview_recovery(value,action):
    """Plan a deliberate GUI-only change from frozen evidence; never run a preview."""
    if value.get('status') not in ('preview','budget_too_small'):
        raise ValueError('Preview current choices before choosing recovery.')
    options=normalize_options(value['options']);selected=list(value['selection']);before=dict(options)
    if action=='omitted':selected=[row['source_id'] for row in value['coverage']['omissions']]
    elif action=='header':
        options['max_chars']=max(options['max_chars'],value['usage']['minimum_header_characters'])
        options['max_tokens']=max(options['max_tokens'],value['usage']['minimum_header_estimated_tokens'])
    elif action=='double':
        options['max_chars']=min(32768,options['max_chars']*2)
        options['max_tokens']=min(8192,options['max_tokens']*2)
    elif action=='cards':options['max_cards']=max(options['max_cards'],len(selected))
    elif action=='fields':
        for card in value['cards']:
            for field,key in (('title','label_chars'),('description','description_chars'),('keywords','max_keywords')):
                counts=card.get('display_shortening',{}).get(field)
                if counts:options[key]=max(options[key],counts['original'])
    else:raise ValueError('Unsupported preview recovery action.')
    options=normalize_options(options)
    if not selected or (selected==value['selection'] and options==before):
        raise ValueError('This recovery would make no change. Choose another action or adjust limits manually.')
    if len(selected)>16 or len(set(selected))!=len(selected) or not set(selected)<=set(value['selection']):
        raise ValueError('Recovery cannot expand the selected roots.')
    changes=[f'{OPTION_LABELS[key]} {before[key]} → {options[key]}' for key in options if before[key]!=options[key]]
    if selected!=value['selection']:changes.append(f"selection {len(value['selection'])} → {len(selected)} omitted sources")
    note='; '.join(changes)+'. Choose Preview selected; nothing was read or attached.'
    if action=='header':note+=' The header minimum does not provide room for cards.'
    if action=='fields':note+=' Only already included cards informed these limits; larger fields may cause budget omissions.'
    if action=='double':note+=' Existing ceilings are 32768 characters / 8192 estimated tokens; inclusion is not guaranteed.'
    return dict(action=action,source=dict(value['source']),selection_before=list(value['selection']),selection=selected,
        options_before=before,options=options,note=note)


def readable_preview(value):
    if not value:return 'Choose 1–16 rows, then Preview selected. Selection does not read a source body or attach context.'
    if value.get('status') not in ('preview','budget_too_small'):
        return str(value.get('error') or value.get('reason') or value.get('status','Preview unavailable'))+'\nRefresh the originating source view, then explicitly reload choices here. Nothing was attached.'
    source=value['source'];usage=value['usage'];coverage=value['coverage']
    lines=['FROZEN METADATA PREVIEW — not included in a model request',
        'Source: '+source['location'],'Version: '+source['version'],
        'Proposed placement: after Init, before history; context data, not system instructions.',
        f"Selected {coverage['selected']} · included {coverage['included']} · omitted {coverage['omitted']} · unselected roots {coverage['unselected']}",
        f"Complete proposed text: {usage['characters']} / {value['options']['max_chars']} characters · {usage['estimated_tokens']} / {value['options']['max_tokens']} estimated tokens",
        'Token estimate: '+usage['token_method'],
        'Bodies read: 0. Current content availability is unknown. Descendants were not traversed.']
    if value['status']=='budget_too_small':
        lines.append(f"Budget too small for the header: needs at least {usage['minimum_header_characters']} characters and {usage['minimum_header_estimated_tokens']} estimated tokens. No proposed text emitted.")
    for card in value['cards']:
        lines.extend(['','SOURCE: '+card['title'],card['description'],'Keywords: '+(', '.join(card['keywords']) or 'none'),
            'Handle: '+json.dumps(card['handle'],ensure_ascii=False,sort_keys=True)])
        if 'source_created_at' in card:
            lines.extend(['Record created: '+str(card['source_created_at'])+' · '+card.get('time_basis','unknown'),
                'Declared binding: '+card.get('declared_binding','unknown')+' (this preview changes nothing).'])
        else:
            lines.extend(['Time range: '+str(card.get('time_start'))+' → '+str(card.get('time_end'))+' · '+card.get('time_basis','unknown'),
                'Declared coverage/storage: '+str(card.get('declared_coverage'))+' / '+str(card.get('declared_storage'))])
        lines.append('Past declared verification: '+str(card.get('declared_verified_at'))+'; not verified by this preview.')
        for field,counts in card.get('display_shortening',{}).items():
            lines.append(f"Shortened {field}: {counts['shown']} of {counts['original']} {counts['unit']} shown.")
    for omission in coverage['omissions']:
        lines.append('\nOMITTED '+omission['source_id']+': '+omission['reason'].replace('_',' '))
    lines.extend(['','Proposed text view and Copy text retain the exact budgeted text. Raw JSON includes diagnostics outside that budget.',value['scope']])
    return '\n'.join(lines)


class NavigationPreviewDetail(TranscriptDetail):
    def __init__(self,parent):
        super().__init__(parent,readable_formatter=readable_preview)
        self.picker.configure(values=('Readable','Proposed text','Raw JSON'))

    def render(self):
        if self.mode.get()!='Proposed text':return super().render()
        self.text.configure(state='normal');self.text.delete('1.0','end')
        self.text.insert('1.0',self.value.get('text',''));self.text.configure(state='disabled')


class NavigationCardDialog(tk.Toplevel):
    READ_KIND='transcript_catalogue'
    RELOAD_LABEL='Use current browser page'
    ID_LABEL='Exact segment ID'
    CHOICE_HINT='Ctrl/Shift-click for several rows (1–16). Limits cover the entire proposed text. Token counts are heuristic; current-page choices are not the full archive.'

    def source_path(self,browser):return browser.path

    def owner_app(self,browser):return browser.panel.app

    def __init__(self,browser):
        super().__init__(browser);self.withdraw();self.browser=browser;self.path=self.source_path(browser)
        self.closed=False;self.job=None;self.callback=None;self.version=None;self.rows={};self.result=None
        self.request=None;self.request_signature=None;self.input_signature=None;self.loading=False
        self.search_windows={}
        self.read_windows={}
        self.inclusion_window=None
        self.recovery_evidence=None
        self.title('Aurora — Navigation card preview');self.configure(bg='#0b1220');self.minsize(360,400)
        fit_popout_window(self,round(1050*ui_scale(browser)),round(800*ui_scale(browser)),self.owner_app(browser))
        self.viewport=ArchiveViewport(self);self.viewport.pack(fill='both',expand=True);body=self.viewport.inner;body.columnconfigure(0,weight=1)
        self.source_label=ttk.Label(body,text=str(self.path)+'\nPreview a compact map to selected sources. This does not attach context or read source bodies.')
        self.source_label.grid(row=0,column=0,sticky='ew');bind_label_wrap(self.source_label)
        self.status=tk.StringVar(value='Nothing previewed.');self.choices_note=tk.StringVar()
        bar=FlowBar(body);bar.grid(row=1,column=0,sticky='ew',pady=5)
        self.reload_button=bar.add(ttk.Button(bar,text=self.RELOAD_LABEL,command=self.load_choices))
        self.preview_button=bar.add(ttk.Button(bar,text='Preview selected',command=self.preview))
        self.search_button=bar.add(ttk.Button(bar,text='Search selected…',command=self.open_search))
        self.read_button=bar.add(ttk.Button(bar,text='Read one saved source…',command=self.open_read))
        self.recovery_button=bar.add(ttk.Menubutton(bar,text='Recovery…'))
        self.recovery_menu=tk.Menu(self.recovery_button,tearoff=False);self.recovery_button.configure(menu=self.recovery_menu)
        for action,label in RECOVERY_LABELS.items():
            self.recovery_menu.add_command(label=label,command=lambda key=action:self.recover(key))
        self.cancel_button=bar.add(ttk.Button(bar,text='Cancel preview',command=self.cancel))
        self.copy_text_button=bar.add(ttk.Button(bar,text='Copy text',command=lambda:self.copy('text')))
        self.copy_handles_button=bar.add(ttk.Button(bar,text='Copy handles',command=lambda:self.copy('handles')))
        self.inclusion_button=bar.add(ttk.Button(bar,text='Request inclusion…',command=self.open_inclusion))
        bar.add(ttk.Button(bar,text='Close',command=self.destroy))
        label=ttk.Label(body,textvariable=self.choices_note);label.grid(row=2,column=0,sticky='ew');bind_label_wrap(label)
        area=ttk.Frame(body);area.grid(row=3,column=0,sticky='nsew',pady=5);area.columnconfigure(0,weight=1);area.rowconfigure(0,weight=1)
        self.tree=ttk.Treeview(area,columns=('title','id'),show='headings',selectmode='extended',height=6)
        for key,title,width in (('title','Source label',320),('id',self.ID_LABEL,540)):
            self.tree.heading(key,text=title);self.tree.column(key,width=width,minwidth=100)
        self.tree.grid(row=0,column=0,sticky='nsew')
        sy=ttk.Scrollbar(area,command=self.tree.yview);sy.grid(row=0,column=1,sticky='ns')
        sx=ttk.Scrollbar(area,orient='horizontal',command=self.tree.xview);sx.grid(row=1,column=0,sticky='ew')
        self.tree.configure(yscrollcommand=sy.set,xscrollcommand=sx.set)
        self.tree.bind('<<TreeviewSelect>>',lambda _e:self.changed())
        self.variables={};self.inputs=[]
        options=FlowBar(body);options.grid(row=4,column=0,sticky='ew',pady=5)
        for key,default in DEFAULTS.items():
            group=ttk.Frame(options);ttk.Label(group,text=OPTION_LABELS[key]).pack(side='left',padx=(0,4))
            var=tk.StringVar(value=str(default));self.variables[key]=var
            entry=ttk.Entry(group,textvariable=var,width=7);entry.pack(side='left');self.inputs.append(entry);options.add(group)
            var.trace_add('write',lambda *_:self.changed())
        label=ttk.Label(body,text=self.CHOICE_HINT)
        label.grid(row=5,column=0,sticky='ew');bind_label_wrap(label)
        self.detail=NavigationPreviewDetail(body);self.detail.grid(row=6,column=0,sticky='nsew',pady=5);body.rowconfigure(6,weight=1)
        label=ttk.Label(body,textvariable=self.status);label.grid(row=7,column=0,sticky='ew');bind_label_wrap(label)
        self.protocol('WM_DELETE_WINDOW',self.destroy);self.bind('<Escape>',lambda _e:self.destroy())
        self.load_choices();self.deiconify()

    def signature(self):
        return (self.version,tuple(sorted(self.tree.selection())),tuple((key,var.get()) for key,var in self.variables.items()))

    def controls(self):
        busy=self.job is not None;count=len(self.tree.selection())
        self.preview_button.configure(state='normal' if not busy and self.version and 1<=count<=16 else 'disabled')
        self.search_button.configure(state='normal' if not busy and self.version and 1<=count<=16 else 'disabled')
        self.read_button.configure(state='normal' if not busy and self.version and count==1 else 'disabled')
        self.reload_button.configure(state='disabled' if busy else 'normal')
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        self.copy_text_button.configure(state='normal' if not busy and self.result and self.result.get('text') else 'disabled')
        self.copy_handles_button.configure(state='normal' if not busy and self.result else 'disabled')
        ready=not busy and self.result is not None and self.signature()==self.request_signature
        enabled=False
        for index,action in enumerate(RECOVERY_LABELS):
            try:
                if not ready:raise ValueError('No current preview.')
                preview_recovery(self.result,action);available=True
            except (ValueError,KeyError,TypeError):available=False
            self.recovery_menu.entryconfigure(index,state='normal' if available else 'disabled');enabled|=available
        self.recovery_button.configure(state='normal' if enabled else 'disabled')
        for entry in self.inputs:entry.configure(state='disabled' if busy else 'normal')
        for window in list(self.search_windows.values()):
            if window.winfo_exists():window.observe_parent()
        for window in list(self.read_windows.values()):
            if window.winfo_exists():window.observe_parent()
        self.inclusion_button.configure(state='normal' if callable(getattr(self.owner_app(self.browser),'_submit_settings_transaction',None)) else 'disabled')
        if self.inclusion_window is not None and self.inclusion_window.winfo_exists():self.inclusion_window.observe_parent()

    def open_read(self,identity=None):
        if self.job is not None:return
        selected=self.tree.selection() if identity is None else (identity,)
        if not self.version or len(selected)!=1 or selected[0] not in self.rows:
            self.status.set('Select exactly one saved source to read. Nothing was opened.');return
        key=(self.version,selected[0]);window=self.read_windows.get(key)
        if window is not None and window.winfo_exists():window.deiconify();return window
        from aurora_selective_read_panel import SelectiveReadDialog
        try:window=SelectiveReadDialog(self,selected[0])
        except (ValueError,KeyError,TypeError) as error:self.status.set(str(error));return
        self.read_windows[key]=window
        def remove(event):
            if event.widget is window and self.read_windows.get(key) is window:self.read_windows.pop(key,None)
        window.bind('<Destroy>',remove,add='+');return window

    def open_inclusion(self):
        if not callable(getattr(self.owner_app(self.browser),'_submit_settings_transaction',None)):return
        if self.inclusion_window is not None and self.inclusion_window.winfo_exists():
            self.inclusion_window.deiconify();return self.inclusion_window
        from aurora_navigation_inclusion_panel import NavigationInclusionDialog
        self.inclusion_window=NavigationInclusionDialog(self)
        return self.inclusion_window

    def open_search(self):
        if self.job is not None:return
        selected=tuple(sorted(self.tree.selection()))
        if not self.version or not 1<=len(selected)<=16:
            self.status.set('Select 1–16 roots to search explicitly; empty never means all.');return
        from aurora_navigation_search_panel import NavigationSearchDialog
        key=(self.version,tuple(sorted(self.rows)),selected)
        window=self.search_windows.get(key)
        if window is not None and window.winfo_exists():window.deiconify();return window
        window=NavigationSearchDialog(self,selected);self.search_windows[key]=window
        def remove(event):
            if event.widget is window and self.search_windows.get(key) is window:self.search_windows.pop(key,None)
        window.bind('<Destroy>',remove,add='+')
        return window

    def build_search_request(self,selected,version,options):
        return dict(operation='discovery_search',catalog_file=self.path.name,expected_version=version,segment_ids=selected,**options)

    def recover(self,action):
        if self.closed or self.job is not None or not self.result or self.signature()!=self.request_signature:
            self.status.set('Recovery requires a current completed preview. No choices changed.');return
        try:
            plan=preview_recovery(self.result,action)
            if plan['source']['version']!=self.version or plan['source']['location']!=str(self.path) or not set(plan['selection'])<=self.rows.keys():
                raise ValueError('Source choices changed; refresh and preview again.')
        except (ValueError,KeyError,TypeError) as error:self.status.set(str(error));return
        self.loading=True
        try:
            self.tree.selection_set(plan['selection'])
            for key,value in plan['options'].items():self.variables[key].set(str(value))
        finally:self.loading=False
        self.recovery_evidence=plan;self.changed();self.status.set(plan['note'])

    def changed(self):
        if self.loading:return
        signature=self.signature()
        if signature!=self.input_signature:
            if self.job is not None:self.cancel()
            self.result=None;self.detail.show({});self.input_signature=signature
            self.status.set(f'{len(self.tree.selection())} selected. Preview 1–16 explicitly; earlier text is invalidated when selection or limits change.')
        self.controls()

    def load_choices(self):
        if self.job is not None:return
        if self.browser.path!=self.path or self.browser.job is not None or not self.browser.version:
            self.status.set('Return to this fixed catalogue in the main browser and Refresh metadata, then use its current page. Existing choices are unchanged.');return
        self.loading=True
        try:
            self.version=self.browser.version;self.rows={key:dict(row) for key,row in self.browser.rows.items()}
            self.tree.delete(*self.tree.get_children())
            for key,row in self.rows.items():self.tree.insert('','end',iid=key,values=(row['title'],key))
            selected=[key for key in self.browser.tree.selection() if key in self.rows]
            self.tree.selection_set(selected)
            self.choices_note.set(f'{len(self.rows)} candidates from browser page starting at {self.browser.offset}. Change pages in the main browser, then use its current page here.\nFrozen catalogue version: {self.version}')
        finally:self.loading=False
        self.input_signature=None;self.changed()

    def preview(self):
        if self.job is not None:return
        self.result=None;self.detail.show({})
        try:
            selected=list(self.tree.selection())
            if not self.version or not 1<=len(selected)<=16:raise ValueError('Choose 1–16 rows explicitly; empty does not mean all.')
            options={}
            for key,var in self.variables.items():
                try:options[key]=int(var.get())
                except ValueError:raise ValueError(OPTION_LABELS[key]+' must be a whole number.') from None
            options=normalize_options(options)
            self.request=self.build_request(selected,options)
            self.request_signature=self.signature();self.input_signature=self.request_signature
            self.job=self.launch_job(self.request)
        except (OSError,ValueError,RuntimeError) as error:self.finish(dict(status='error',error=str(error)));return
        self.status.set('Previewing selected metadata… No model call or source-body read.');self.controls();self.callback=self.after(40,self.poll)

    def build_request(self,selected,options):
        return dict(operation='discovery_preview',catalog_file=self.path.name,expected_version=self.version,segment_ids=selected,options=options)

    def launch_job(self,request):return TranscriptJob(self.path.parent,request,timeout=20)

    def poll(self):
        self.callback=None
        if self.closed or self.job is None:return
        result=self.job.poll()
        if result is None:self.callback=self.after(40,self.poll);return
        self.job=None;self.finish(result)

    def finish(self,result):
        self.result=None
        if result.get('status') in ('preview','budget_too_small'):
            source=result.get('source',{})
            if (self.signature()!=self.request_signature or source.get('version')!=self.version or source.get('location')!=str(self.path)
                or result.get('selection')!=sorted(self.tree.selection()) or result.get('options')!=(self.request or {}).get('options')):
                result=dict(status='discarded',error='Selection, limits or source changed; late preview discarded.')
            else:self.result=result
        self.detail.show(result)
        if self.result:
            coverage=result['coverage']
            self.status.set(f"Frozen preview: {coverage['included']} included, {coverage['omitted']} omitted. Nothing attached. "+('Increase limits to fit the header.' if result['status']=='budget_too_small' else 'Changes on disk require a fresh preview.'))
        else:self.status.set(str(result.get('error') or result.get('reason') or result.get('status'))+' · Refresh source metadata and reload choices if the source changed.')
        self.controls()

    def copy(self,kind):
        if self.job is not None or not self.result or self.signature()!=self.request_signature:return
        value=self.result.get('text','') if kind=='text' else json.dumps(dict(source=self.result['source'],selection=self.result['selection'],
            handles=[card['handle'] for card in self.result['cards']],omissions=self.result['coverage']['omissions']),ensure_ascii=False,indent=2)
        if not value:return
        self.clipboard_clear();self.clipboard_append(value);self.status.set('Copied frozen '+kind+'. Nothing attached; re-preview after source changes.')

    def cancel(self):
        if self.callback is not None:self.after_cancel(self.callback);self.callback=None
        if self.job is not None:
            self.job.cancel();self.job=None;self.result=None;self.detail.show({});self.status.set('Preview cancelled. Choices and limits retained; no archive changed.')
        self.controls()

    def destroy(self):
        for window in list(self.read_windows.values()):
            if window.winfo_exists():window.destroy()
        self.read_windows.clear()
        if self.inclusion_window is not None and self.inclusion_window.winfo_exists():self.inclusion_window.destroy()
        for window in list(self.search_windows.values()):
            if window.winfo_exists():window.destroy()
        self.search_windows.clear()
        if not self.closed:self.cancel();self.closed=True
        super().destroy()
