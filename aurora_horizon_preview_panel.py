"""Receipt-backed, read-only horizon comparison inspector; no merge/apply authority."""
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from aurora_goal_store import MEMORY_RESULT_SCHEMA
from aurora_horizon_identity import HORIZON_FIELDS
from aurora_horizon_preview import PREVIEW_SCHEMA, TEXT_PREVIEW_CHARS, PRESERVATION_REASONS, validate_preservation_review
from aurora_panel_layout import FlowBar, FocusViewport, bind_label_wrap, fit_popout_window
from aurora_recovery_panel import RecoveryReceiptClient

COMMAND = 'PREVIEW_HORIZON_REFRESH'
PAGE_SIZE = 50
NOTICE = 'Compare current plans with a hierarchy refresh. Preview only; nothing is merged or applied.'


def preview_receipt(receipt, view, offset, limit=PAGE_SIZE):
    """Accept only the requested bounded terminal readback, never a global last-result."""
    results = receipt.get('memory_command_results', [])
    matches = [r for r in results if isinstance(r, dict) and r.get('command') == COMMAND] if isinstance(results, list) else []
    if receipt.get('terminal') is not True or len(matches) != 1:
        raise ValueError(receipt.get('reason') or 'Exact terminal preview receipt unavailable. Refresh explicitly; no automatic retry.')
    result = matches[0]
    if (result.get('schema_version') != MEMORY_RESULT_SCHEMA or result.get('success') is not True
            or result.get('changed') is not False or result.get('effect_status') != 'unchanged'):
        raise ValueError(result.get('reason') or 'Preview did not confirm an unchanged read.')
    p = result.get('readback')
    if not isinstance(p, dict) or len(json.dumps(p, allow_nan=False)) > 2*1024*1024:
        raise ValueError('Missing or oversized preview.')
    digest = lambda value: isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)
    if (p.get('schema_version') != PREVIEW_SCHEMA or p.get('read_only') is not True or p.get('apply_supported') is not False
            or (p.get('view'), p.get('offset'), p.get('limit')) != (view, offset, limit)
            or view not in {'all', *HORIZON_FIELDS} or p.get('source_id') != 'hierarchical_tasks'
            or p.get('effective_sync') not in ('legacy', 'preserve') or p.get('provenance_recording') not in ('off', 'record')
            or not digest(p.get('snapshot_version'))
            or not isinstance(p.get('source_version'),str) or not p['source_version'].startswith('sha256:')
            or not digest(p['source_version'][7:])):
        raise ValueError('Preview identity, policy or request bounds do not match.')
    if any(type(p.get(k)) is not int or p[k] < 0 for k in ('total', 'offset', 'limit', 'omitted_before', 'omitted_after')):
        raise ValueError('Invalid page counts.')
    entries = p.get('entries')
    if (not isinstance(entries, list) or len(entries) != min(limit, max(0, p['total']-offset))
            or p['omitted_before'] != min(offset, p['total']) or p['omitted_after'] != max(0, p['total']-offset-limit)):
        raise ValueError('Incomplete preview page.')
    horizons = set(HORIZON_FIELDS) if view == 'all' else {view}
    summaries = p.get('summaries')
    if not isinstance(summaries, dict) or set(summaries) != horizons:
        raise ValueError('Incomplete horizon summaries.')
    count_keys = ('current_count', 'keep_candidates', 'refresh_candidates', 'incoming_candidates', 'incoming_omitted_by_cap',
                  'cap', 'combined_before_overlap_resolution', 'cap_overflow', 'equal_text_overlap_pairs',
                  'legacy_result_count', 'preserve_result_count', 'effective_result_count')
    for s in summaries.values():
        if (not isinstance(s, dict) or any(type(s.get(k)) is not int or s[k] < 0 for k in count_keys)
                or s.get('overlap_is_identity') is not False or type(s.get('removed_source_uncertain')) is not bool
                or s.get('metadata_status') not in ('aligned', 'out_of_sync', 'unavailable')
                or not isinstance(s.get('classifications'), dict)
                or any(k not in ('unknown', 'derived', 'explicit_correction', 'explicit_content')
                       or type(v) is not int or v < 0 for k,v in s['classifications'].items())
                or sum(s['classifications'].values()) != s['current_count']):
            raise ValueError('Invalid horizon summary.')
    if sum(s['current_count']+s['incoming_candidates'] for s in summaries.values()) != p['total']:
        raise ValueError('Summary/page totals disagree.')
    if 'preservation_review' in p:
        validate_preservation_review(p['preservation_review'], horizons)
    for row in entries:
        if (not isinstance(row, dict) or row.get('horizon') not in horizons or row.get('kind') not in ('current', 'incoming')
                or not isinstance(row.get('text'), str) or len(row['text']) > TEXT_PREVIEW_CHARS
                or type(row.get('text_chars')) is not int or row['text_chars'] < len(row['text'])
                or row.get('text_truncated') is not (row['text_chars'] > len(row['text']))
                or not digest(row.get('text_sha256')) or row.get('freshness') != 'unknown'):
            raise ValueError('Invalid or unbounded preview row.')
        if row['kind'] == 'current' and row.get('classification') not in ('unknown', 'derived', 'explicit_correction', 'explicit_content'):
            raise ValueError('Unknown classification.')
    return copy.deepcopy(p)


def observed_state_signature(state):
    """Detect changes in exported evidence only; this is not the runtime comparison hash."""
    material = {key: state.get(key) for key in HORIZON_FIELDS.values()}
    material['policies'] = {key: (state.get('modes') or {}).get(key) for key in ('horizon_sync', 'horizon_provenance')}
    material['settings_version'] = (state.get('settings') or {}).get('version')
    runtime = (state.get('processes') or {}).get('runtime') or {}
    material['runtime'] = {key: runtime.get(key) for key in ('pid', 'running', 'create_time')}
    return hashlib.sha256(json.dumps(material, sort_keys=True, default=str).encode()).hexdigest()


def comparison_text(p):
    lines = [f"Effective refresh: {p['effective_sync']} | Provenance recording: {p['provenance_recording']}"]
    for horizon, s in p['summaries'].items():
        lines.append(f"{horizon.title()}: current {s['current_count']}; incoming {s['incoming_candidates']}; "
                     f"effective result count {s['effective_result_count']} ({p['effective_sync']}).")
        lines.append(f"  Hypothetical keep {s['keep_candidates']} / refresh {s['refresh_candidates']}; cap {s['cap']}; "
                     f"overflow {s['cap_overflow']}; equal-text pairs {s['equal_text_overlap_pairs']} (not identity).")
        lines.append(f"  Incoming omitted by cap {s['incoming_omitted_by_cap']}; writer metadata {s['metadata_status']}; "
                     f"unknown writers {s['classifications'].get('unknown',0)}; removed source uncertain: {s['removed_source_uncertain']}.")
        review = (p.get('preservation_review') or {}).get('horizons', {}).get(horizon)
        if review:
            lines.append('  Preservation review: '+('resolve the following before any future apply:' if review['reasons']
                         else 'no detected structural conflict; still requires explicit review, not proof of semantic independence.'))
            lines.extend('    '+PRESERVATION_REASONS[reason] for reason in review['reasons'])
        else:
            lines.append('  Preservation review unavailable in this older receipt; no readiness inference.')
    lines.extend([f"Page: {len(p['entries'])} of {p['total']} rows; omitted before {p['omitted_before']}, after {p['omitted_after']}.",
                  f"Source: {p['source_id']}\nSource version: {p['source_version']}\nComparison: {p['snapshot_version']}",
                  'Versions describe this snapshot only; they are not an apply authorization.',
                  'Keep/refresh candidates are hypothetical. Unknown writers stay unknown.',
                  'Source/metadata changes may not appear in partial state exports; Refresh to recheck.'])
    return '\n'.join(lines)


def entry_detail_text(row):
    """Put the selected plan before technical evidence so narrow views remain useful."""
    label=row.get('classification','incoming candidate').replace('_',' ')
    return (f"{row['horizon'].title()} · {row['kind']} · {label}\n\n{row['text']}\n\n"
            f"Text: {len(row['text'])} of {row['text_chars']} characters; shortened: {row['text_truncated']}\n"
            f"Why: {row.get('reason','Proposed by the frozen hierarchy; not yet a retained entry.')}\n"
            f"Origin: {row.get('origin_kind') or 'unknown'} | Freshness: {row['freshness']}\n"
            f"Proposal: {row['proposal']} (hypothetical)\nEntry ID: {row.get('entry_id') or 'none / unknown'}\n"
            f"Entry version: {row.get('entry_version') or 'none / unknown'}\nGoal link: {row.get('goal_uid') or 'none / unknown'}\n"
            f"Source relation: {row.get('source_relation','incoming source')}\nFull-text digest: {row['text_sha256']}")


class HorizonPreviewPane(ttk.Frame):
    """Manual refresh, exact receipts, bounded pages and explicit historical status."""
    def __init__(self, parent, app, root=None):
        super().__init__(parent)
        self.app = app
        self.client = RecoveryReceiptClient(root or Path(__file__).resolve().parent, app.send_raw)
        self.page = None
        self._after = None
        self.active = False
        self.request = None
        self.observed = None
        self.stale = False
        self.received_at = ''
        self.message_override = False
        self.scroll = FocusViewport(self, background='#0b1320')
        self.scroll.pack(fill='both', expand=True)
        body = self.scroll.inner
        label = ttk.Label(body, text=NOTICE, justify='left');label.pack(fill='x', padx=8, pady=6);bind_label_wrap(label)
        bar = FlowBar(body);bar.pack(fill='x', padx=8)
        bar.add(ttk.Label(bar, text='Horizon'))
        self.view = tk.StringVar(value='all')
        self.scope = bar.add(ttk.Combobox(bar, textvariable=self.view, values=('all', *HORIZON_FIELDS), state='readonly', width=12))
        self.scope.bind('<<ComboboxSelected>>', lambda _e:self.scope_changed())
        self.refresh_button = bar.add(ttk.Button(bar, text='Refresh preview', command=self.refresh))
        self.previous = bar.add(ttk.Button(bar, text='Previous page', command=lambda:self.page_step(-1)))
        self.next = bar.add(ttk.Button(bar, text='Next page', command=lambda:self.page_step(1)))
        self.draft_button = bar.add(ttk.Button(bar, text='Choose a draft…', command=self.open_draft))
        self.status = tk.StringVar(value='Choose a horizon, then Refresh preview.')
        label = ttk.Label(body, textvariable=self.status, justify='left');label.pack(fill='x', padx=8, pady=8);bind_label_wrap(label)
        ttk.Label(body,text='Comparison totals and source',style='Muted.TLabel').pack(anchor='w',padx=8)
        self.summary = self.text_area(body, 5)
        self.write(self.summary,'No comparison requested yet. Refresh preview to inspect the current and incoming plans.')
        ttk.Label(body,text='Plans · select a row to read its text and evidence',style='Muted.TLabel').pack(anchor='w',padx=8)
        holder = ttk.Frame(body);holder.pack(fill='x', padx=8, pady=6);holder.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(holder, columns=('text','kind','classification'), show='headings', height=6)
        for key, title, width in (('text','Plan preview',260),('kind','Horizon / source',135),('classification','Writer / candidate',150)):
            self.tree.heading(key,text=title);self.tree.column(key,width=width,minwidth=260 if key=='text' else 80,stretch=key=='text')
        self.tree.grid(row=0,column=0,sticky='nsew')
        sy=ttk.Scrollbar(holder,orient='vertical',command=self.tree.yview);sy.grid(row=0,column=1,sticky='ns')
        sx=ttk.Scrollbar(holder,orient='horizontal',command=self.tree.xview);sx.grid(row=1,column=0,sticky='ew')
        self.tree.configure(yscrollcommand=sy.set,xscrollcommand=sx.set)
        self.tree.bind('<<TreeviewSelect>>',lambda _e:self.select())
        self.tree.bind('<Return>',lambda _e:self.select())
        ttk.Label(body,text='Selected plan and evidence',style='Muted.TLabel').pack(anchor='w',padx=8)
        self.detail = self.text_area(body, 9)
        self.write(self.detail,'Select a plan after refreshing. Its text appears first; identity and source evidence follow.')
        self.copy_button = ttk.Button(body,text='Copy displayed detail',command=self.copy_detail)
        self.copy_button.pack(anchor='w',padx=8,pady=6)
        self.bind('<Destroy>',self.closed,add='+')
        self.controls()

    @staticmethod
    def text_area(body, height):
        frame=ttk.Frame(body);frame.pack(fill='x',padx=8,pady=4);frame.columnconfigure(0,weight=1)
        text=tk.Text(frame,height=height,width=1,wrap='word',font='TkDefaultFont',background='#111c2c',foreground='#dfebf8',insertbackground='white',takefocus=True)
        text.grid(row=0,column=0,sticky='nsew')
        scroll=ttk.Scrollbar(frame,orient='vertical',command=text.yview);scroll.grid(row=0,column=1,sticky='ns')
        text.configure(yscrollcommand=scroll.set,state='disabled');return text

    @staticmethod
    def write(widget, text):
        widget.configure(state='normal');widget.delete('1.0','end');widget.insert('1.0',text);widget.configure(state='disabled')

    def available(self):
        try:
            status,_=self.app._get_control_panel_settings_snapshot()
            age=(status.get('state') or {}).get('age_seconds')
            return bool((status.get('runtime') or {}).get('running')) and age is not None and 0<=age<=10
        except Exception:
            return False

    def set_active(self, active):
        self.active=active
        if self._after is not None:self.after_cancel(self._after);self._after=None
        if not active and self.client.pending:
            self.client.pending=None;self.request=None
            self.status.set('Closed while waiting. The read may finish in Activity; no automatic resend.')
        if active:self.tick()

    def scope_changed(self):
        if self.page:self.stale=True
        self.message_override=True
        self.status.set('Horizon selection changed. Refresh preview to load this scope. Displayed rows are the previous snapshot.')
        self.controls()

    def refresh(self, offset=0):
        if self.client.pending:return
        if not self.available():
            self.status.set('Runtime unavailable or export stale. Start a paused runtime, then Refresh preview. No request queued.');self.controls();return
        self.request=(self.view.get(),offset,PAGE_SIZE)
        self.message_override=False
        self.observed=observed_state_signature(self.app.state_cache or {})
        self.stale=False
        try:
            self.client.start(f'{COMMAND}({self.request[0]},{offset},{PAGE_SIZE})')
            self.status.set('Waiting for this preview request’s exact receipt. Previous rows remain historical.')
        except Exception as error:
            self.request=None
            self.message_override=True
            self.status.set(f'Preview submission unconfirmed ({type(error).__name__}). Refresh explicitly; no automatic retry.')
        self.controls()

    def page_step(self, direction):
        if not self.page or self.stale or self.view.get()!=self.page['view']:return
        self.refresh(max(0,self.page['offset']+direction*self.page['limit']))

    def tick(self):
        self._after=None
        if not self.active:return
        if self.observed is not None and (not self.available() or self.observed!=observed_state_signature(self.app.state_cache or {})):
            self.stale=True
        receipt=self.client.poll() if self.client.pending else None
        if receipt is not None:
            try:
                page=preview_receipt(receipt,*self.request)
                previous=self.page
                self.page=page;self.received_at=datetime.now(timezone.utc).isoformat(timespec='seconds')
                self.write(self.summary,comparison_text(page))
                self.tree.delete(*self.tree.get_children())
                for i,row in enumerate(page['entries']):
                    self.tree.insert('','end',iid=str(i),values=(' '.join(row['text'].split())[:160],row['horizon']+' / '+row['kind'],row.get('classification','incoming').replace('_',' ')))
                if page['entries']:self.tree.selection_set('0');self.select()
                else:self.write(self.detail,'No rows on this page. Inspect the summary counts or return to Previous page.')
                changed=previous and previous['snapshot_version']!=page['snapshot_version']
                self.status.set(('Snapshot changed between requests; pages are not merged. ' if changed else '')+
                    f'Historical snapshot, not live · {self.received_at}. Refresh to recheck.')
            except (ValueError,TypeError,KeyError) as error:
                self.status.set(str(error)+' Previous rows, if any, remain historical.');self.stale=True
                self.message_override=True
            self.request=None
        if self.stale and self.page and not self.client.pending and not self.message_override:
            self.status.set(f'Stale or unconfirmed snapshot from {self.received_at}: exported state, availability or scope changed. Refresh explicitly. No apply is available.')
        self.controls()
        self._after=self.after(300 if self.client.pending else 1000,self.tick)

    def select(self):
        selected=self.tree.selection()
        if not self.page or not selected:return
        row=self.page['entries'][int(selected[0])]
        self.write(self.detail,entry_detail_text(row))

    def copy_detail(self):
        self.clipboard_clear();self.clipboard_append(self.detail.get('1.0','end-1c'))

    def open_draft(self):
        from aurora_horizon_draft_panel import open_horizon_draft
        return open_horizon_draft(self.app,self.view.get())

    def controls(self):
        pending=bool(self.client.pending)
        self.scope.configure(state='disabled' if pending else 'readonly')
        self.refresh_button.configure(state='disabled' if pending else 'normal')
        usable=self.page is not None and not pending and not self.stale and self.view.get()==self.page['view']
        self.previous.configure(state='normal' if usable and self.page['offset']>0 else 'disabled')
        self.next.configure(state='normal' if usable and self.page['omitted_after']>0 else 'disabled')
        self.copy_button.configure(state='normal' if self.page else 'disabled')

    def closed(self,event):
        if event.widget is self:self.set_active(False)


def open_horizon_preview(app):
    """Use the open workspace inspector; legacy layout gets a separate read-only window."""
    workspace=getattr(app,'open_workspace',None)
    if workspace and workspace.enabled:
        workspace.show_inspector('Horizons');return workspace.horizon_preview
    window=getattr(app,'horizon_preview_window',None)
    if window is not None and window.winfo_exists():window.deiconify();window.lift();return window.preview
    window=tk.Toplevel(app);app.horizon_preview_window=window;window.title('Horizon refresh preview — read only')
    window.preview=HorizonPreviewPane(window,app);window.preview.pack(fill='both',expand=True)
    fit_popout_window(window,920,720)
    window.bind('<Escape>',lambda _e:window.destroy())
    window.preview.set_active(True)
    return window.preview
