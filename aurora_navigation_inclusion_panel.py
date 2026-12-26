"""Deliberate navigation inclusion through the existing panel settings authority."""
import copy
import json
import tkinter as tk
from tkinter import ttk

from aurora_navigation_context import DEFAULT_CONFIG, configuration_from_preview, normalize_navigation, format_navigation
from aurora_panel_layout import FlowBar, bind_label_wrap, fit_popout_window, ui_scale
from aurora_transcript_detail import ArchiveViewport, TranscriptDetail

ACTIONS=('Use current preview','Off (keep selection)','Off (clear selection)')


def inclusion_change(preview, action, omission, current, *, responses_policy='reject'):
    """Build a proposed shared value without reading files or changing runtime state."""
    if action=='Off (clear selection)':return normalize_navigation(json.dumps(dict(mode='off',responses_policy=responses_policy)))
    if action=='Off (keep selection)':
        value=json.loads(normalize_navigation(current));value['mode']='off'
        value['responses_policy']=responses_policy
        return normalize_navigation(json.dumps(value))
    if action!='Use current preview':raise ValueError('Choose a supported inclusion action.')
    if not preview or preview.get('status')!='preview' or not preview.get('cards'):
        raise ValueError('Preview selected sources first. A header alone cannot enable inclusion.')
    if preview['coverage']['omitted'] and omission!='allow':
        raise ValueError('Selected sources were omitted. Recover/re-preview, or explicitly choose allow omissions.')
    return configuration_from_preview(preview,omission_policy=omission,responses_policy=responses_policy)


def describe_configuration(value):
    """Readable setting scope; the Raw JSON view retains the complete evidence."""
    try:
        config=json.loads(normalize_navigation(value if isinstance(value,str) else json.dumps(value)))
    except (ValueError,TypeError):return 'Unknown or unavailable configuration.'
    lines=['Mode: '+config['mode']+(' (selection retained)' if config['mode']=='off' and config.get('source') else '')]
    lines.append('Responses history policy: '+config.get('responses_policy','reject'))
    if config.get('source'):
        source=config['source'];lines.extend(['Source: '+source['kind']+' · '+source['location'],
            'Version: '+source['version'],'Selected IDs: '+', '.join(config['selection']),
            'Omitted sources: '+config['omission_policy'],
            'Preview limits: '+', '.join(str(k)+'='+str(v) for k,v in config['options'].items())])
    return '\n'.join(lines)


def readable_inclusion(value):
    lines=['CURRENT EXPORTED SETTING (may lag receipts)',
        'Export timestamp: '+str(value.get('timestamp') or 'unknown'),
        'Runtime active: '+str(value.get('runtime_active','unknown')),
        describe_configuration(value.get('current_setting')),
        'Session setting; applies to subsequent requests. Does not start inference.', '',
        'LATEST PREPARATION / REJECTION (separate from the accounting ledger)']
    latest=value.get('latest_preparation') or {}
    lines.extend([format_navigation(latest) if latest else 'No preparation evidence exported.',
        'Request: '+str(latest.get('inference_request_id') or 'unknown'),'',
        'LAST ACCOUNTED REQUEST (may be older than the latest rejection)'])
    accounted=value.get('last_accounted') or {}
    lines.extend([format_navigation(accounted) if accounted else 'No accounted navigation evidence.',
        'Request: '+str(value.get('accounted_request_id') or 'unknown'),
        'Accounting and wire observation do not prove the provider used a source.', '',
        'CURRENT SOURCE PREVIEW (not itself an applied setting)'])
    coverage=value.get('preview_coverage') or {}
    if coverage:
        lines.append(f"Selected {coverage['selected']} · included {coverage['included']} · omitted {coverage['omitted']}")
        lines.extend('Omitted '+row['source_id']+': '+row['reason'] for row in coverage.get('omissions',[]))
    else:lines.append('No current source preview.')
    lines.extend(['','THIS WINDOW: SETTING PREVIEW / RECEIPT'])
    receipt=value.get('receipt') or {};tx=receipt.get('transaction') or {}
    if tx:
        lines.extend([str(tx.get('operation'))+': '+str(tx.get('status')), 'Transaction: '+str(tx.get('transaction_id')),
            'Settings versions: '+str(tx.get('before_version'))+' → '+str(tx.get('after_version'))])
        for row in tx.get('changes',[]):
            lines.extend(['BEFORE',describe_configuration(row.get('before_value')),
                'PROPOSED' if tx.get('operation')=='preview' else 'AFTER',
                describe_configuration(row.get('projected_value') if tx.get('operation')=='preview' else row.get('after_value')),
                'Timing: '+str(row.get('apply_timing','unknown'))])
        lines.extend(str(row.get('code'))+': '+str(row.get('message')) for row in tx.get('rejections',[]))
    else:lines.append('No confirmed transaction receipt.'+(' '+str(receipt.get('error')) if receipt.get('error') else ''))
    lines.append('Raw JSON retains exact settings, receipts and diagnostic fields. Undo is session-bound and version-checked.')
    return '\n'.join(lines)


class NavigationInclusionDialog(tk.Toplevel):
    def __init__(self,parent):
        super().__init__(parent);self.withdraw();self.parent=parent;self.app=parent.owner_app(parent.browser)
        self.closed=False;self.pending=None;self.prepared=None;self.receipt=None;self.rollback_handle='';self.rollback_version=None
        self.submission=None;self.timer=None
        self.action=tk.StringVar(value=ACTIONS[0]);self.omission=tk.StringVar(value='reject')
        try:policy=json.loads(normalize_navigation((getattr(self.app,'state_cache',{}) or {}).get('modes',{}).get('context_navigation',DEFAULT_CONFIG))).get('responses_policy','reject')
        except (ValueError,TypeError):policy='reject'
        self.responses_policy=tk.StringVar(value=policy)
        self.status=tk.StringVar(value='Choose an action, then Preview setting change. Opening this window changes nothing.')
        self.title('Aurora — Request inclusion');self.configure(bg='#0b1220');self.minsize(360,400)
        fit_popout_window(self,round(1000*ui_scale(parent)),round(720*ui_scale(parent)),self.app)
        self.viewport=ArchiveViewport(self);self.viewport.pack(fill='both',expand=True)
        body=self.viewport.inner;body.columnconfigure(0,weight=1);body.rowconfigure(3,weight=1)
        label=ttk.Label(body,text='Optional metadata; source bodies stay external. Preview setting change → inspect before/after → Apply. Stale sources stop the request.\nResponses: reject preserves the old gate. fresh_chain_on_change starts from current local context when selection changes or is removed; no remote deletion or uncertain-work reset. Use that policy for Off too when removing retained cards.')
        label.grid(row=0,column=0,sticky='ew');bind_label_wrap(label)
        choices=FlowBar(body);choices.grid(row=1,column=0,sticky='ew',pady=5)
        choices.add(ttk.Combobox(choices,textvariable=self.action,values=ACTIONS,state='readonly',width=24))
        choices.add(ttk.Label(choices,text='Omitted sources:'))
        choices.add(ttk.Combobox(choices,textvariable=self.omission,values=('reject','allow'),state='readonly',width=8))
        choices.add(ttk.Label(choices,text='Responses history:'))
        choices.add(ttk.Combobox(choices,textvariable=self.responses_policy,values=('reject','fresh_chain_on_change'),state='readonly',width=23))
        bar=FlowBar(body);bar.grid(row=2,column=0,sticky='ew',pady=5)
        self.preview_button=bar.add(ttk.Button(bar,text='Preview setting change',command=self.preview))
        self.apply_button=bar.add(ttk.Button(bar,text='Apply previewed change',command=self.apply))
        self.undo_button=bar.add(ttk.Button(bar,text='Undo this apply',command=self.undo))
        bar.add(ttk.Button(bar,text='Refresh evidence',command=self.refresh))
        bar.add(ttk.Button(bar,text='Copy evidence',command=self.copy))
        bar.add(ttk.Button(bar,text='Close',command=self.destroy))
        self.detail=TranscriptDetail(body,readable_formatter=readable_inclusion);self.detail.grid(row=3,column=0,sticky='nsew')
        label=ttk.Label(body,textvariable=self.status);label.grid(row=4,column=0,sticky='ew');bind_label_wrap(label)
        label=ttk.Label(body,text='Closing discards this window’s draft, not an admitted transaction. Its receipt remains in the main settings controls. No automatic retries. Undo uses only this window’s last apply handle.')
        label.grid(row=5,column=0,sticky='ew');bind_label_wrap(label)
        for var in (self.action,self.omission,self.responses_policy):var.trace_add('write',lambda *_:self.observe_parent())
        self.protocol('WM_DELETE_WINDOW',self.destroy);self.bind('<Escape>',lambda _e:self.destroy())
        self.refresh();self.timer=self.after(250,self.tick);self.deiconify()

    def signature(self):
        source=self.parent.result or {}
        return (self.action.get(),self.omission.get(),self.responses_policy.get(),self.parent.signature(),source.get('text_sha256'))

    def current_preview(self):
        parent=self.parent
        if parent.job is not None or not parent.result or parent.signature()!=parent.request_signature:
            raise ValueError('A current completed source preview is required. Preview selected again.')
        if parent.source_path(parent.browser)==parent.path:
            current=(parent.browser.state().get('version') if parent.result['source']['kind']=='context_workspace' else parent.browser.version)
            if current and current!=parent.version:raise ValueError('Exported source changed. Reload source choices and preview again.')
        source=parent.result.get('source',{})
        if source.get('location')!=str(parent.path) or source.get('version')!=parent.version:
            raise ValueError('Source identity changed. Preview selected again.')
        return parent.result

    def observe_parent(self):
        if self.closed:return
        if self.prepared and self.prepared['signature']!=self.signature():
            self.prepared=None;self.status.set('Choices changed. Preview the setting change again before applying.')
        self.controls()

    def controls(self):
        busy=bool(self.pending or getattr(self.app,'settings_transaction_pending',None))
        self.preview_button.configure(state='disabled' if busy else 'normal')
        self.apply_button.configure(state='normal' if not busy and self.prepared else 'disabled')
        self.undo_button.configure(state='normal' if not busy and self.rollback_handle else 'disabled')

    def refresh(self):
        if self.closed:return
        state=getattr(self.app,'state_cache',{}) or {};record=(state.get('context_accounting') or {}).get('latest') or {}
        raw=(state.get('modes') or {}).get('context_navigation')
        try:current=json.loads(normalize_navigation(raw))
        except (ValueError,TypeError):current='Unknown or invalid exported setting'
        value=dict(timestamp=state.get('timestamp'),runtime_active=((state.get('processes') or {}).get('runtime') or {}).get('active'),
            current_setting=current,latest_preparation=copy.deepcopy(state.get('navigation_context') or {}),
            last_accounted=copy.deepcopy((record.get('assembled') or {}).get('navigation_context') or {}),
            accounted_request_id=record.get('request_id'),receipt=copy.deepcopy(self.receipt),
            preview_coverage=copy.deepcopy((self.parent.result or {}).get('coverage') or {}))
        if value!=self.detail.value:
            # A fresh export timestamp is not new inclusion/receipt evidence.
            # Keep an operator's place while still displaying the current timestamp.
            evidence=lambda row:{key:item for key,item in row.items() if key!='timestamp'}
            self.detail.show(value,preserve_view=evidence(value)==evidence(self.detail.value))
        self.observe_parent()

    def tick(self):
        self.timer=None
        if not self.closed:self.refresh();self.timer=self.after(250,self.tick)

    def submit(self,operation,**kwargs):
        if self.pending or getattr(self.app,'settings_transaction_pending',None):
            self.status.set('Another settings transaction is waiting. Inspect its receipt before continuing.');return
        record=self.app._submit_settings_transaction(operation,activity_label='Navigation inclusion',inline_results=True,
            result_callback=self.completed,**kwargs)
        if record:
            self.pending=record['request_id'];self.status.set('Waiting for exact '+operation+' receipt: '+self.pending)
        else:
            self.prepared=None;self.status.set(self.app.settings_transaction_status_var.get())
        self.controls()

    def preview(self):
        if self.pending or getattr(self.app,'settings_transaction_pending',None):return
        self.prepared=None
        try:
            _,snapshot=self.app._get_control_panel_settings_snapshot(require_effective=True)
            current=next(row['value'] for row in snapshot['settings'] if row['key']=='context.navigation')
            value=inclusion_change(self.current_preview() if self.action.get()==ACTIONS[0] else None,self.action.get(),self.omission.get(),current,
                responses_policy=self.responses_policy.get())
            self.submission=dict(value=value,signature=self.signature(),version=snapshot['version'])
            self.submit('preview',changes=[dict(key='context.navigation',value=value)],expected_version=snapshot['version'])
        except (ValueError,KeyError,StopIteration) as error:self.status.set(str(error));self.controls()

    def apply(self):
        self.observe_parent()
        if not self.prepared:return
        try:
            if self.action.get()==ACTIONS[0]:self.current_preview()
        except ValueError as error:self.prepared=None;self.status.set(str(error));self.controls();return
        ready=self.prepared;self.prepared=None
        self.submit('apply',changes=[dict(key='context.navigation',value=ready['value'])],expected_version=ready['version'])

    def undo(self):
        if self.rollback_handle:self.submit('rollback',rollback_handle=self.rollback_handle,expected_version=self.rollback_version)

    def completed(self,result):
        if self.closed or not self.pending or result.get('request_id')!=self.pending:return
        self.pending=None;self.prepared=None;self.receipt=copy.deepcopy(result)
        tx=result.get('transaction') or {};status=tx.get('status','unknown');operation=tx.get('operation','unknown')
        if operation=='preview' and status=='previewed' and self.submission and self.submission['signature']==self.signature():
            rows=tx.get('changes') or []
            if (len(rows)==1 and rows[0].get('key')=='context.navigation' and rows[0].get('requested_value')==self.submission['value']
                and tx.get('before_version')==self.submission['version']):self.prepared=dict(self.submission)
        if operation=='apply' and status in ('applied','applied_noop'):
            self.rollback_handle=(tx.get('rollback_handle') or {}).get('handle_id','');self.rollback_version=tx.get('after_version')
        elif operation=='rollback' and status=='rolled_back':self.rollback_handle='';self.rollback_version=None
        self.status.set('Setting '+operation+': '+status+'. '+('Inspect before/after, then Apply.' if self.prepared else
            'No model request started. Inspect evidence; refresh/re-preview before another change.')+
            (' Outcome uncertain; do not replay automatically.' if not tx or result.get('error') else ''))
        self.refresh()

    def copy(self):
        self.clipboard_clear();self.clipboard_append(json.dumps(self.detail.value,ensure_ascii=False,indent=2))

    def destroy(self):
        if not self.closed:
            self.closed=True
            if self.timer is not None:self.after_cancel(self.timer);self.timer=None
        super().destroy()
