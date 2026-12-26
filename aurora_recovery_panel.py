"""Receipt-backed recovered-input browser; the runtime remains the write authority."""
import copy
import json
import time
import tkinter as tk
from tkinter import ttk

from aurora_control_plane import control_plane_paths, journal_offsets, read_jsonl_batch, extract_request_identity
from aurora_input_recovery import (ACTIVE, PHASES, RESULT_SCHEMA, ARCHIVE_SCHEMA, MAX_BYTES,
    identity_key, is_digest, parse_arguments, validate_archive_descriptor, validate_archive_original)
from aurora_panel_layout import FlowBar, FocusViewport, bind_label_wrap, fit_popout_window, ui_scale
from aurora_delivery_receipts import TERMINAL_PHASES

PAGE_SIZE = 10
NOTICE = ("Retry queues the original text using current context/settings. If inference is enabled, it may run immediately. "
          "Closing this window does not cancel input. Cancel queued input does not undo actions or stop remote work.")
REPAIR_NOTICE = ('Repair changes delivery bookkeeping only. It does not resend input, restore a reply/context, '
                 'or prove action success or remote cancellation. Apply requires paused inference and idle model work; '
                 'the runtime rechecks evidence, locks and cancellation. Retry remains separate.')
REPAIR_PHASES = {'claimed', 'preparing', 'prepared', 'submitted', 'uncertain'}
ARCHIVE_PREVIEW = 'PREVIEW_INPUT_RECOVERY_ARCHIVE_ACTIVATION'
ARCHIVE_APPLY = 'ACTIVATE_INPUT_RECOVERY_ARCHIVE'
ARCHIVE_NOTICE = ('Preserves the original file and all duplicate protection. Original copies may contain private message text. '
                  'Apply requires paused inference, no queued/active work and execution unlocked. No input is replayed.')


def archive_receipt_result(receipt, command):
    """Require one exact terminal typed result, including failed/uncertain outcomes."""
    raw_results=receipt.get('memory_command_results', [])
    if not isinstance(raw_results,list):raise ValueError('Malformed archive receipt results.')
    results = [r for r in raw_results
               if isinstance(r, dict) and r.get('command') == command]
    if (receipt.get('terminal') is not True or len(results) != 1
            or results[0].get('schema_version') != RESULT_SCHEMA):
        raise ValueError(receipt.get('reason') or 'Exact terminal archive receipt unavailable; outcome unconfirmed.')
    return results[0]


def archive_activation_candidate(receipt, limit):
    """Validate a bounded frozen candidate; never execute returned command text."""
    result = archive_receipt_result(receipt, ARCHIVE_PREVIEW)
    if result.get('success') is not True:
        raise ValueError(result.get('reason') or 'Activation preview rejected.')
    p = result.get('readback')
    if not isinstance(p, dict) or len(json.dumps(p, allow_nan=False)) > 32768:
        raise ValueError('Incomplete or oversized activation preview.')
    parse_arguments(ARCHIVE_APPLY, [str(p.get('limit')), p.get('version'), 'activate_v3'])
    validate_archive_descriptor(p.get('segment')); validate_archive_original(p.get('original'))
    if (p.get('schema_version') != 'aurora_input_recovery_activation_preview_v1'
            or type(p.get('limit')) is not int or p['limit'] != limit
            or p.get('target_schema') != ARCHIVE_SCHEMA or p.get('source_schema') != p['original']['source_schema']
            or not all(is_digest(p.get(k)) for k in ('version','source_version','target_sha256'))
            or any(type(p.get(k)) is not int or p[k] < 0 for k in
                   ('before_active','after_active','selected_count','retained_rows','actual_slots_freed','hypothetical_slots_freed','target_bytes'))
            or not 1 <= p['target_bytes'] <= MAX_BYTES or not 1 <= p['selected_count'] <= limit
            or p['selected_count'] != p['segment']['record_count'] or p['actual_slots_freed'] != 0
            or p['hypothetical_slots_freed'] != p['selected_count']
            or p['before_active'] - p['after_active'] != p['selected_count']
            or p.get('required_acknowledgement') != 'activate_v3'):
        raise ValueError('Activation preview identity, bounds or counts do not match the request.')
    return copy.deepcopy(p)


def archive_activation_text(p):
    return (f"ACTIVATION PREVIEW · {p['selected_count']} compacted identities\n"
            f"Active index: {p['before_active']} → {p['after_active']} · retained messages unchanged: {p['retained_rows']}\n"
            f"Format: {p['source_schema']} → {p['target_schema']}\n{ARCHIVE_NOTICE}\n\n"
            'For later launches configure AURORA_INPUT_RECOVERY=durable and AURORA_INPUT_RECOVERY_ARCHIVES=verified. '
            'Session settings do not save startup preferences. V3 cannot be downgraded by switching support off.\n\n'
            f"Original preserved: {p['original']['filename']} ({p['original']['bytes']} bytes)\n"
            f"Verified segment: {p['segment']['filename']} ({p['segment']['bytes']} bytes)\n"
            f"Target digest: {p['target_sha256']} ({p['target_bytes']} bytes)\n"
            f"Exact preview version: {p['version']}\nSource version: {p['source_version']}\n\n"
            'Preview writes nothing. Apply rechecks versions, evidence, capacity and cancellation. '
            'Originals and unreferenced artifacts are never deleted or activated automatically.')


def reconciliation_preview(receipt, row):
    """Bind a successful bounded preview to the selected exact attempt, not display text."""
    results = receipt.get('memory_command_results') or []
    matches = [r for r in results if isinstance(r, dict) and r.get('command') == 'PREVIEW_INPUT_RECONCILIATION']
    if (receipt.get('terminal') is False or len(matches) != 1
            or matches[0].get('schema_version') != RESULT_SCHEMA or matches[0].get('success') is not True):
        raise ValueError((matches[0].get('reason') if matches else None) or receipt.get('reason') or 'Repair preview not confirmed.')
    preview = matches[0].get('readback')
    if not isinstance(preview, dict) or len(json.dumps(preview, allow_nan=False)) > 32768 or not row:
        raise ValueError('Incomplete or oversized repair preview.')
    parse_arguments('RECONCILE_INPUT_DELIVERY', [preview.get('entry_id'), preview.get('version'), preview.get('evidence_version')])
    before, after = preview.get('before') or {}, preview.get('after') or {}
    if (row.get('phase') not in REPAIR_PHASES
            or any(preview.get(key) != row.get(key) for key in ('entry_id', 'version', 'identity', 'turn_id'))
            or any(before.get(key) != row.get(key) for key in ('phase', 'sequence', 'request_started', 'attempt'))
            or type(before.get('sequence')) is not int or type(before.get('attempt')) is not int
            or type(before.get('request_started')) is not bool
            or after.get('phase') not in TERMINAL_PHASES or type(after.get('sequence')) is not int
            or type(after.get('request_started')) is not bool
            or after['sequence'] < before['sequence']
            or before['request_started'] and not after['request_started']
            or after['phase'] == 'responded' and not after['request_started']
            or after['phase'] == 'not_sent' and after['request_started']):
        raise ValueError('Repair preview does not match the selected attempt/frontier.')
    evidence, coverage = preview.get('evidence'), preview.get('coverage')
    if not isinstance(evidence, dict) or not isinstance(coverage, dict):
        raise ValueError('Repair evidence and coverage are required.')
    if evidence.get('kind') == 'undispatched_owner_release':
        if (before != dict(phase='claimed', sequence=0, request_started=False, attempt=row['attempt'])
                or after != dict(phase='not_sent', sequence=0, request_started=False) or preview['turn_id']
                or not evidence.get('store_epoch') or coverage.get('source') != 'current_runtime_owner'
                or coverage.get('dispatch_entered') is not False or coverage.get('survives_restart') is not False):
            raise ValueError('Owner-release evidence is incomplete.')
    elif not evidence.get('kind') and evidence.get('file_identity'):
        if (not preview['turn_id'] or after['sequence'] <= before['sequence']
                or type(evidence.get('receipt_count')) is not int or not 1 <= evidence['receipt_count'] <= 64
                or any(type(coverage.get(k)) is not int or coverage[k] < 0
                       for k in ('bytes_read', 'records_scanned', 'scan_start', 'scan_end'))
                or type(coverage.get('prefix_omitted')) is not bool):
            raise ValueError('Delivery-receipt coverage is incomplete.')
    else:
        raise ValueError('Unknown repair evidence source; inspect using the command tools.')
    return copy.deepcopy(preview)


def reconciliation_text(preview):
    """Explain the frozen evidence before the longer retained-message details."""
    evidence, coverage = preview['evidence'], preview['coverage']
    owner = evidence.get('kind') == 'undispatched_owner_release'
    source = ('Current owner release before dispatch (session only; lost on restart)' if owner
              else 'Local delivery receipt chain (not action-success evidence)')
    coverage_text = ('Dispatch was not entered. Proof belongs to this runtime session only.' if owner else
                     f"{evidence['receipt_count']} matched receipts; {coverage['records_scanned']} records / "
                     f"{coverage['bytes_read']} bytes inspected. Earlier prefix omitted: {coverage['prefix_omitted']}.")
    return (f"REPAIR PREVIEW · {preview['before']['phase']} → {preview['after']['phase']}\n"
            f"Evidence: {source}\n{delivery_state_text(preview['after'])}\n{REPAIR_NOTICE}\n\nCoverage: {coverage_text}\n"
            f"Sequence: {preview['before']['sequence']} → {preview['after']['sequence']} · "
            f"Request started: {preview['before']['request_started']} → {preview['after']['request_started']}\n"
            f"Frozen evidence version: {preview['evidence_version']}\n"
            f"Exact coverage fields: {json.dumps(coverage, ensure_ascii=False, sort_keys=True)}\n\n")


def delivery_state_text(row):
    """Describe delivery evidence without upgrading it to command/task completion."""
    phase = row.get('phase')
    if phase == 'responded':
        return ('Response received; command completion is not established by this input record. '
                'Inspect the turn\'s command receipts in Activity. This input cannot be retried.')
    if phase == 'not_sent':
        return 'Request not sent. A retry is a separate action using current context and settings.'
    if phase == 'cancelled':
        return ('Cancelled locally; remote cancellation and effects are unconfirmed.' if row.get('request_started')
                else 'Cancelled before a request started.')
    if phase in {'held', 'uncertain'}:
        return 'Delivery unresolved. Inspect exact evidence before repair or retry; nothing replays automatically.'
    if phase == 'failed':
        return 'Request failed; a successful reply and any command effects are not confirmed here.'
    return 'Delivery is not yet confirmed. This record does not establish command completion.'


def readiness_text(state, fresh):
    """Keep missing/old evidence distinct from a currently usable store."""
    if state.get('schema_version') != 'aurora_input_recovery_readiness_v1':
        return 'Recovery readiness unknown: this export has no readiness evidence.', None
    prefix = '' if fresh else 'Historical export; runtime unavailable or state stale. '
    counts = {key: state.get(key) if type(state.get(key)) is int else 'unknown' for key in ('held', 'uncertain', 'active')}
    text = (f"{prefix}Effective recovery: {state.get('effective_mode', 'unknown')} · "
            f"startup: {state.get('startup_mode', 'unknown')} ({state.get('startup_source', 'unknown')}) · "
            f"store: {state.get('store_state', 'unknown')} · last write: {state.get('last_write', 'unknown')}. "
            f"Held {counts['held']} · uncertain {counts['uncertain']} · active {counts['active']}. ")
    diagnostic = state.get('diagnostic') or {}
    version = diagnostic.get('version')
    if is_digest(version):
        text += (f"Last diagnostic: {diagnostic.get('operation', 'unknown')} / {diagnostic.get('error_type', 'unknown')} "
                 f"({'seen' if diagnostic.get('acknowledged') else 'unacknowledged'}). Seeing it does not repair or authorize retry. ")
    else:
        version = None
    text += 'No automatic replay. Open store does not guarantee future writes.'
    return text, version if fresh and not diagnostic.get('acknowledged') else None


def recovery_actions(row):
    """Presentation hints only; runtime admission checks every action again."""
    eligible = bool(row) and row.get('phase') in PHASES - ACTIVE - {'responded'}
    return dict(cancel=eligible, retry=eligible and row['phase'] != 'queued',
                acknowledgement=bool(row) and (row.get('request_started') is True or row.get('phase') == 'uncertain'))


def recovery_command(name, row, acknowledge=False):
    args = [row['entry_id'], row['version']]
    if name == 'RETRY_INPUT' and acknowledge:
        args.append('allow_uncertain')
    parse_arguments(name, args)
    return name + '(' + ','.join(args) + ')'


def recovery_page(receipt):
    """Accept a complete, correlated SHOW readback, not success inferred from activity."""
    results = receipt.get('memory_command_results') or []
    result = next((r for r in results if r.get('command') == 'SHOW_INPUT_RECOVERY'), None)
    if not result or result.get('schema_version') != RESULT_SCHEMA or result.get('success') is not True:
        raise ValueError((result or {}).get('reason') or receipt.get('reason') or 'No successful recovery readback.')
    page = result.get('readback') or {}
    if any(type(page.get(k)) is not int or page[k] < 0 for k in ('total', 'offset', 'omitted_before', 'omitted')):
        raise ValueError('Incomplete recovery pagination.')
    entries = page.get('entries')
    if not isinstance(entries, list) or len(entries) > PAGE_SIZE:
        raise ValueError('Invalid recovery page size.')
    keys = set()
    for row in entries:
        parse_arguments('CANCEL_QUEUED_INPUT', [row.get('entry_id'), row.get('version')])
        if (row['entry_id'] in keys or identity_key(row.get('original_identity')) != row['entry_id']
                or row.get('phase') not in PHASES or not isinstance(row.get('text'), str)
                or len(row['text']) > 64000 or type(row.get('attempt')) is not int or row['attempt'] < 1
                or type(row.get('request_started')) is not bool):
            raise ValueError('Invalid recovery row.')
        identity_key(row.get('identity'))
        keys.add(row['entry_id'])
    if page['omitted_before'] + len(entries) + page['omitted'] != page['total']:
        raise ValueError('Inconsistent recovery pagination.')
    return copy.deepcopy(page)


class RecoveryReceiptClient:
    """Bounded incremental polling, no background worker or automatic resend."""
    def __init__(self, root, send, *, clock=time.monotonic):
        self.paths, self.root, self.send, self.clock = control_plane_paths(root), root, send, clock
        self.pending = None

    def start(self, command, *, receipt_timeout=20):
        if type(receipt_timeout) not in (int,float) or not 0 < receipt_timeout <= 150:
            raise ValueError('Receipt timeout must be within 0..150 seconds.')
        if self.pending:
            raise ValueError('Wait for the current recovery receipt.')
        positions = journal_offsets(self.root)
        cursors = {}
        for key in positions:
            try:
                stat = self.paths[key].stat()
                file_id = f'{stat.st_dev}:{stat.st_ino}'
            except FileNotFoundError:
                file_id = ''
            cursors[key] = dict(offset=positions[key], file_identity=file_id, discarding_record=False)
        record = self.send(command)
        identity = extract_request_identity(record)
        identity_key(identity)
        self.pending = dict(identity=identity, cursors=cursors, deadline=self.clock()+receipt_timeout)
        return record

    def poll(self):
        pending = self.pending
        if not pending:
            return None
        try:
            for key, cursor in pending['cursors'].items():
                batch = read_jsonl_batch(self.paths[key], **cursor, max_records=64,
                                        max_record_bytes=8*1024*1024, max_bytes=8*1024*1024+1)
                cursor.update(offset=batch['next_offset'], file_identity=batch['file_identity'],
                              discarding_record=batch['discarding_record'])
                for entry in batch['entries']:
                    row = entry['record'] or {}
                    if extract_request_identity(row) != pending['identity']:
                        continue
                    if ((key == 'command_log' and row.get('event') == 'command_result' and row.get('terminal', True))
                            or (key == 'bridge_log' and row.get('event') == 'message_rejected')):
                        self.pending = None
                        return row
            if self.clock() >= pending['deadline']:
                self.pending = None
                return dict(terminal=False, reason='Receipt timed out; outcome unknown. Refresh before another action. No automatic retry.')
        except Exception:
            self.pending = None
            return dict(terminal=False, reason='Receipt unavailable; outcome unknown. Refresh before another action. No automatic retry.')
        return None


class RecoveryPane(ttk.Frame):
    """Manual paged inspection inside Outbox; no direct read/write of recovery JSON."""
    def __init__(self, parent, app, root):
        super().__init__(parent, padding=12)
        scale = ui_scale(self)
        self.app = app
        self.client = RecoveryReceiptClient(root, app.send_raw)
        self.page, self.rows, self.valid = None, {}, False
        self.offset, self.operation, self.last_receipt = 0, '', None
        self._after, self._selected_version, self._mode = None, None, None
        self._diagnostic_version = None
        self._repair, self._preview_row = None, None
        self.archive_window = None
        self.viewport = FocusViewport(self, padding=0)
        self.viewport.pack(fill='both', expand=True)
        body = self.viewport.inner
        body.columnconfigure(0, weight=1)
        body.rowconfigure(2, weight=1)
        body.rowconfigure(4, weight=2)
        self.summary = tk.StringVar(value='Select Refresh to inspect runtime-owned recovery records.')
        self.status = tk.StringVar(value=NOTICE)
        self.acknowledge = tk.BooleanVar(value=False)
        for row_index, variable in ((0, self.summary), (6, self.status)):
            label = ttk.Label(body, textvariable=variable, wraplength=550)
            label.grid(row=row_index, column=0, sticky='ew', pady=(0, 8))
            label.bind('<Configure>', lambda e, label=label: label.configure(wraplength=max(100, e.width)))
        actions = FlowBar(body)
        actions.grid(row=1, column=0, sticky='ew', pady=(0, 8))
        self.reload = actions.add(ttk.Button(actions, text='Refresh records', command=self.load))
        self.refresh_status = actions.add(ttk.Button(actions, text='Refresh status', command=lambda:
            self.submit('SHOW_INPUT_RECOVERY_STATUS', 'SHOW_INPUT_RECOVERY_STATUS()')))
        self.ack_diagnostic = actions.add(ttk.Button(actions, text='Acknowledge diagnostic', command=self.acknowledge_diagnostic))
        self.previous = actions.add(ttk.Button(actions, text='Previous page', command=lambda: self.load(max(0,self.offset-PAGE_SIZE))))
        self.next = actions.add(ttk.Button(actions, text='Next page', command=lambda: self.load(self.offset+PAGE_SIZE)))
        actions.add(ttk.Button(actions, text='Recovery settings', command=self.settings))
        self.archives = actions.add(ttk.Button(actions, text='Recovery archives…', command=self.open_archives))
        area = ttk.Frame(body)
        area.grid(row=2, column=0, sticky='nsew')
        self.tree = ttk.Treeview(area, columns=('phase','attempt','text'), show='headings', selectmode='browse', height=4, style='Outbox.Treeview')
        for key, title, width in (('phase','Input delivery',150),('attempt','Attempt',65),('text','Message',300)):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=round(width*scale), minwidth=round(45*scale), stretch=key=='text')
        scroll = ttk.Scrollbar(area, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', self.select)
        self.tree.bind('<Return>', lambda e: (self.inspect_selected(), 'break')[1])
        controls = FlowBar(body)
        controls.grid(row=3, column=0, sticky='ew', pady=8)
        self.inspect = controls.add(ttk.Button(controls, text='Inspect selected', command=self.inspect_selected))
        self.cancel = controls.add(ttk.Button(controls, text='Cancel queued input', command=lambda: self.act('CANCEL_QUEUED_INPUT')))
        self.retry = controls.add(ttk.Button(controls, text='Queue selected retry', command=lambda: self.act('RETRY_INPUT')))
        self.preview_repair = controls.add(ttk.Button(controls, text='Preview repair', command=self.preview_selected_repair))
        self.apply_repair = controls.add(ttk.Button(controls, text='Apply repair', command=self.apply_selected_repair))
        area = ttk.Frame(body)
        area.grid(row=4, column=0, sticky='nsew')
        self.details = tk.Text(area, height=9, width=30, wrap='word', bg='#151f30', fg='#e1e9f5', font=('Segoe UI', 10), state='disabled', padx=10, pady=8)
        scroll = ttk.Scrollbar(area, command=self.details.yview)
        self.details.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.details.pack(fill='both', expand=True)
        self.details.bind('<Tab>', lambda e: (self.details.tk_focusNext().focus_set(), 'break')[1])
        self.details.bind('<Shift-Tab>', lambda e: (self.details.tk_focusPrev().focus_set(), 'break')[1])
        self.ack = ttk.Checkbutton(body, text='I inspected the prior request;\nretry may duplicate effects', variable=self.acknowledge, command=self.update_controls)
        self.ack.grid(row=5, column=0, sticky='w', pady=8)
        self.bind('<Destroy>', self.closed, add='+')
        self.update_controls()

    def settings(self):
        self.app.switchboard.focus_setting('conversation.input_recovery')
        self.app.deiconify()
        self.app.lift()
        self.status.set('Revealed Durable input recovery in The Switchboard. Pause inference and empty the queue before changing mode. Default legacy; durable stores full input text locally. Edit, preview and apply there.')

    def open_archives(self):
        if self.archive_window is None or not self.archive_window.winfo_exists():
            self.archive_window = RecoveryArchiveWindow(self)
        self.archive_window.deiconify()
        self.archive_window.lift()
        return self.archive_window

    def runtime_fresh(self):
        try:
            status, _ = self.app._get_control_panel_settings_snapshot()
            age = (status.get('state') or {}).get('age_seconds')
            fresh = bool((status.get('runtime') or {}).get('running')) and age is not None and 0 <= age <= 10
        except Exception:
            fresh = False
        return fresh

    def readiness(self):
        return ((self.app.state_cache or {}).get('conversation_io') or {}).get('input_recovery_readiness') or {}

    def availability(self):
        mode = ((self.app.state_cache or {}).get('modes') or {}).get('input_recovery', 'unknown')
        state = self.readiness()
        opened = state.get('records_available') is True if state.get('schema_version') == 'aurora_input_recovery_readiness_v1' else True
        return self.runtime_fresh() and mode == 'durable' and opened, mode

    def acknowledge_diagnostic(self):
        # Submit the version actually displayed; a newer fault must reject this command.
        if self._diagnostic_version:
            return self.submit('ACK_INPUT_RECOVERY_DIAGNOSTIC',
                               f'ACK_INPUT_RECOVERY_DIAGNOSTIC({self._diagnostic_version})')

    def update_controls(self):
        available, mode = self.availability()
        if not available or mode != self._mode:
            self.valid = False
            self.acknowledge.set(False)
            self._repair, self._preview_row = None, None
        self._mode = mode
        ready = available and not self.client.pending
        fresh = self.runtime_fresh()
        explanation, self._diagnostic_version = readiness_text(self.readiness(), fresh)
        row = self.selected()
        actions = recovery_actions(row)
        enabled = dict(reload=ready, previous=ready and self.offset>0, inspect=bool(row),
                       refresh_status=fresh and not self.client.pending,
                       ack_diagnostic=bool(self._diagnostic_version) and not self.client.pending,
                       next=ready and self.valid and bool((self.page or {}).get('omitted')),
                       cancel=ready and self.valid and actions['cancel'],
                       preview_repair=ready and self.valid and bool(row) and row.get('phase') in REPAIR_PHASES,
                       apply_repair=ready and bool(self._repair) and bool(row) and
                           (row['entry_id'], row['version']) == (self._repair['entry_id'], self._repair['version']),
                       retry=ready and self.valid and actions['retry'] and (not actions['acknowledgement'] or self.acknowledge.get()),
                       ack=ready and self.valid and actions['retry'] and actions['acknowledgement'])
        for name, value in enabled.items():
            getattr(self,name).state(['!disabled'] if value else ['disabled'])
        if not available:
            summary = f'Recovery mode: {mode}. Records need a fresh runtime with an open durable store. Use Recovery settings while paused; inspect diagnostics if opening failed.'
        elif self.page:
            summary = (f"Durable recovery · {len(self.rows)} shown / {self.page['total']} retained · {self.page['omitted_before']} before / {self.page['omitted']} after · {self.page.get('compacted',0)} compacted (duplicate protection retained). "
                       + ('Frozen repair preview ready; inspect details before Apply repair.' if self._repair else
                          'Snapshot from the last Refresh; runtime rechecks versions.' if self.valid else 'Refresh required before another action.'))
        else:
            summary = 'Durable recovery enabled. Refresh to read held, uncertain and completed inputs. Nothing automatically retries.'
        summary = explanation + '\n' + summary
        if self.summary.get() != summary:
            self.summary.set(summary)
        self.render_details()

    def selected(self):
        selection = self.tree.selection()
        return self.rows.get(selection[0]) if selection else None

    def select(self, _event=None):
        row = self.selected()
        version = (row['entry_id'], row['version']) if row else None
        if version != self._selected_version:
            self.acknowledge.set(False)
            self._selected_version = version
            self._repair, self._preview_row = None, None
        self.update_controls()

    def render_details(self):
        row = self.selected()
        text = 'Select a retained input to inspect its exact text and original/retry identities.'
        if row:
            text = (f"{delivery_state_text(row)}\n\nInput delivery: {row['phase']} · Attempt {row['attempt']} · Request started: {row['request_started']}\n"
                    f"Turn: {row.get('turn_id') or 'not observed'}\nEntry: {row['entry_id']}\nVersion: {row['version']}\n")
            for title, key in (('Original input','original_identity'),('Current attempt','identity')):
                identity = row[key]
                text += f"\n{title}\nClient: {identity['client_id']}\nRequest: {identity['request_id']}\nMessage: {identity['message_id']}\n"
            text += '\nExact retained input\n' + row['text']
        if self._repair:
            text = reconciliation_text(self._repair) + text
        elif row and not self.valid:
            text = 'RETAINED SNAPSHOT · refresh records before another action.\n\n' + text
        if self.details.get('1.0','end-1c') != text:
            self.details.configure(state='normal')
            self.details.delete('1.0','end')
            self.details.insert('1.0',text)
            self.details.configure(state='disabled')

    def inspect_selected(self):
        """Reveal retained evidence without refreshing, retrying or changing consent."""
        self.update_controls()
        self.details.see('1.0')
        self.details.focus_set()
        self.viewport.reveal(self.details)

    def preview_selected_repair(self):
        self.update_controls()
        row = self.selected()
        if not self.valid or not row or row.get('phase') not in REPAIR_PHASES:
            self.status.set('Refresh and select an unresolved input. Preview requires exact evidence; a missing receipt is not proof.')
            return
        return self.submit('PREVIEW_INPUT_RECONCILIATION', recovery_command('PREVIEW_INPUT_RECONCILIATION', row), preview_row=row)

    def apply_selected_repair(self):
        self.update_controls()
        if self.apply_repair.instate(['disabled']):
            self.status.set('Refresh and preview this exact input before applying a repair.')
            return
        # Build only the supported command; never execute arbitrary returned apply_command text.
        preview = self._repair
        command = 'RECONCILE_INPUT_DELIVERY(' + ','.join(preview[k] for k in ('entry_id', 'version', 'evidence_version')) + ')'
        return self.submit('RECONCILE_INPUT_DELIVERY', command)

    def load(self, offset=None):
        offset = self.offset if offset is None else offset
        return self.submit('SHOW_INPUT_RECOVERY', f'SHOW_INPUT_RECOVERY({offset},{PAGE_SIZE})')

    def act(self, name):
        self.update_controls()
        row = self.selected()
        actions = recovery_actions(row)
        if not self.valid or not row or not actions['retry' if name=='RETRY_INPUT' else 'cancel']:
            self.status.set('Refresh and select an eligible input first. Active requests use Cancel work.')
            return
        if name=='RETRY_INPUT' and actions['acknowledgement'] and not self.acknowledge.get():
            self.status.set('Inspect the prior request and explicitly acknowledge possible duplicate effects before retrying.')
            return
        return self.submit(name, recovery_command(name,row,name=='RETRY_INPUT' and self.acknowledge.get()))

    def submit(self, operation, command, *, preview_row=None):
        available, _ = self.availability()
        if operation in {'SHOW_INPUT_RECOVERY_STATUS', 'ACK_INPUT_RECOVERY_DIAGNOSTIC'}:
            available = self.runtime_fresh()
        if not available or self.client.pending:
            self.status.set('A fresh durable runtime and no pending recovery request are required.')
            return
        self.valid = False
        self.acknowledge.set(False)
        self._repair, self._preview_row = None, copy.deepcopy(preview_row)
        try:
            self.client.start(command)
            self.operation = operation
            self.status.set('Queued control request; waiting for its exact receipt. ' + NOTICE)
            self._after = self.after(100, self.poll)
        except Exception as error:
            self._preview_row = None
            self.status.set(f'Submission unconfirmed ({type(error).__name__}); refresh before another action. No automatic retry.')
        self.update_controls()

    def poll(self):
        self._after = None
        receipt = self.client.poll()
        if receipt is None:
            if self.client.pending:
                self._after = self.after(150, self.poll)
            return
        self.last_receipt = receipt
        try:
            if self.operation == 'SHOW_INPUT_RECOVERY':
                page = recovery_page(receipt)
                self.page, self.offset = page, page['offset']
                self.rows = {row['entry_id']:row for row in page['entries']}
                old = set(self.tree.get_children())
                for key, row in self.rows.items():
                    values = (row['phase'], row['attempt'], ' '.join(row['text'].split())[:180])
                    self.tree.item(key,values=values) if key in old else self.tree.insert('','end',iid=key,values=values)
                for key in old-self.rows.keys():
                    self.tree.delete(key)
                if not self.tree.selection() and self.rows:
                    self.tree.selection_set(next(iter(self.rows)))
                self.valid = True
                self.status.set('Recovery snapshot received. ' + NOTICE)
                self.select()
            elif self.operation == 'PREVIEW_INPUT_RECONCILIATION':
                row = self.selected()
                if not self._preview_row or row != self._preview_row:
                    raise ValueError('Selection or runtime availability changed during preview; inspect again.')
                self._repair = reconciliation_preview(receipt, self._preview_row)
                self._preview_row = None
                self.status.set('Preview received; inspect the delivery change and evidence before Apply repair. Retry remains separate.')
                self.render_details()
                self.details.see('1.0')
            else:
                results = receipt.get('memory_command_results') or []
                result = next((r for r in results if r.get('command')==self.operation and r.get('schema_version')==RESULT_SCHEMA), {})
                if result.get('success') is not True:
                    raise ValueError(result.get('reason') or receipt.get('reason') or 'Action not confirmed.')
                if self.operation in {'SHOW_INPUT_RECOVERY_STATUS', 'ACK_INPUT_RECOVERY_DIAGNOSTIC'}:
                    state = result.get('readback') or result.get('after') or {}
                    explanation, _ = readiness_text(state, True)
                    self.status.set('Confirmed ' + self.operation + ': ' + explanation)
                elif self.operation == 'RECONCILE_INPUT_DELIVERY':
                    self.status.set(f"Confirmed bookkeeping repair: {(result.get('before') or {}).get('phase', 'unknown')} → "
                                    f"{(result.get('after') or {}).get('phase', 'unknown')}. Refresh records to inspect the new version. " + REPAIR_NOTICE)
                else:
                    row = result.get('after') or {}
                    self.status.set(f"Confirmed {self.operation}: {row.get('phase','unknown')}, attempt {row.get('attempt','unknown')}. "
                                    'Refresh to inspect the new version and retry identity. ' + NOTICE)
        except Exception as error:
            self.valid = False
            self._repair, self._preview_row = None, None
            self.status.set(str(error) + ' Refresh before another action; no automatic retry.')
        self.update_controls()

    def closed(self, event):
        if event.widget is self:
            if self._after is not None:
                self.after_cancel(self._after)
                self._after = None
            if self.archive_window is not None and self.archive_window.winfo_exists():
                self.archive_window.destroy()


class RecoveryArchiveWindow(tk.Toplevel):
    """Focused archive controls using only correlated runtime commands; no disk mutation."""
    def __init__(self, owner):
        super().__init__(owner)
        self.owner, self.app = owner, owner.app
        self.client = RecoveryReceiptClient(owner.client.root, self.app.send_raw)
        self.candidate, self.last_receipt, self.operation = None, None, ''
        self._request_key, self._limit_sent, self._after = None, None, None
        self._draft_revision = 0
        self.uncertain = False
        self.title('Aurora · Recovery archives')
        self.configure(bg='#0b1220')
        scale = ui_scale(self)
        geometry=fit_popout_window(self,round(820*scale),round(620*scale),parent=self.app,
                                   minimum=(round(440*scale),round(320*scale)))
        self.minsize(min(round(440*scale),geometry['width']),min(round(320*scale),geometry['height']))
        self.viewport=FocusViewport(self,padding=0)
        self.viewport.pack(fill='both',expand=True)
        body=self.viewport.inner
        body.columnconfigure(0, weight=1); body.rowconfigure(3, weight=1)
        self.summary = tk.StringVar()
        self.status = tk.StringVar(value='Preview first. Nothing changes until you acknowledge and apply an exact preview.')
        self.limit = tk.StringVar(value='1000'); self.acknowledge = tk.BooleanVar(value=False)
        for row, variable in ((0,self.summary),(5,self.status)):
            label=ttk.Label(body,textvariable=variable,wraplength=650,padding=10)
            label.grid(row=row,column=0,sticky='ew')
            bind_label_wrap(label,inset=20)
            if row==5:self.status_label=label
        actions=FlowBar(body);actions.grid(row=1,column=0,sticky='ew',padx=10)
        actions.add(ttk.Label(actions,text='Maximum identities'))
        self.limit_entry=actions.add(ttk.Spinbox(actions,from_=1,to=10000,textvariable=self.limit,width=7))
        self.preview_button=actions.add(ttk.Button(actions,text='Preview activation',command=self.preview))
        self.apply_button=actions.add(ttk.Button(actions,text='Apply preview',command=self.apply))
        tools=FlowBar(body);tools.grid(row=2,column=0,sticky='ew',padx=10,pady=8)
        self.inspect_button=tools.add(ttk.Button(tools,text='Read-only candidate',command=self.inspect))
        self.status_button=tools.add(ttk.Button(tools,text='Refresh status',command=self.refresh_status))
        tools.add(ttk.Button(tools,text='Archive support settings',command=self.settings))
        area=ttk.Frame(body);area.grid(row=3,column=0,sticky='nsew',padx=10)
        self.details=tk.Text(area,width=30,height=9,wrap='word',font='TkDefaultFont',bg='#151f30',fg='#e1e9f5',state='disabled',padx=10,pady=10)
        scroll=ttk.Scrollbar(area,command=self.details.yview);scroll.pack(side='right',fill='y')
        self.details.configure(yscrollcommand=scroll.set);self.details.pack(fill='both',expand=True)
        self.details.bind('<Tab>',lambda e:(self.details.tk_focusNext().focus_set(),'break')[1])
        self.details.bind('<Shift-Tab>',lambda e:(self.details.tk_focusPrev().focus_set(),'break')[1])
        acknowledgement=ttk.Frame(body)
        acknowledgement.grid(row=4,column=0,sticky='ew',padx=10,pady=8)
        self.ack=ttk.Checkbutton(acknowledgement,text='I reviewed this exact preview',
                               variable=self.acknowledge,command=self.update_controls)
        self.ack.pack(anchor='w')
        explanation=ttk.Label(acknowledgement,text='Including the startup requirement. Activate v3; preserve originals and duplicate protection.',wraplength=600)
        explanation.pack(fill='x',pady=(4,0));bind_label_wrap(explanation)
        self._limit_trace=self.limit.trace_add('write',self.limit_changed)
        self.bind('<Destroy>',self.closed,add='+')
        self.show_details(ARCHIVE_NOTICE+'\n\nUse Archive support settings to select verified support. '
            'The original read-only candidate remains available independently. No support setting is changed by opening this window. '
            'These are input-recovery identities, not transcript compression or chat-history restoration.')
        self.update_controls();self._after=self.after(150,self.poll)

    def context_key(self):
        state=self.owner.readiness();support=state.get('archive_support') or {}
        try:status,_=self.app._get_control_panel_settings_snapshot()
        except Exception:status={}
        return ((status.get('runtime') or {}).get('pid'),state.get('effective_mode'),state.get('store_state'),
                support.get('effective_mode'),support.get('store_enabled'),self._draft_revision)

    def available(self):
        durable,_=self.owner.availability()
        support=self.owner.readiness().get('archive_support') or {}
        return durable, bool(durable and support.get('activation_available') is True)

    def discard(self):
        self.candidate=None;self.acknowledge.set(False)

    def limit_changed(self,*_):
        self._draft_revision += 1
        self.discard()
        self.status.set('Limit changed; request a new preview before applying.')
        self.update_controls()

    def update_controls(self):
        durable,verified=self.available()
        if self.client.pending and self.operation==ARCHIVE_PREVIEW and not verified:
            self._request_key=None  # A recovered connection must not revive an old in-flight preview.
        if self.candidate and (not verified or self.context_key()!=self._request_key):
            self.discard();self.status.set('Runtime or support changed; retained details are historical. Preview again.')
        fresh=self.owner.runtime_fresh();idle=not self.client.pending
        for widget,enabled in ((self.preview_button,verified and idle and not self.uncertain),
                               (self.apply_button,verified and idle and bool(self.candidate) and self.acknowledge.get() and not self.uncertain),
                               (self.ack,verified and idle and bool(self.candidate) and not self.uncertain),
                               (self.inspect_button,durable and idle),(self.status_button,fresh and idle),
                               (self.limit_entry,idle)):
            widget.state(['!disabled'] if enabled else ['disabled'])
        state=self.owner.readiness();support=state.get('archive_support') or {}
        prefix='' if fresh else 'Historical or unavailable runtime. '
        summary=prefix+f"Recovery: {state.get('effective_mode','unknown')} · store: {state.get('store_state','unknown')}\n" \
            f"Archive support: {support.get('effective_mode','unknown')} · startup: {support.get('startup_mode','unknown')}\n"
        summary+=('Activation outcome UNKNOWN · activation frozen. Inspect/restart; do not retry this activation.' if self.uncertain else
                  'Verified support and a fresh durable store are needed for activation.' if not verified else
                  'Explicit preview → acknowledge → apply. Runtime rechecks permissions and idle work.')
        if self.summary.get()!=summary:self.summary.set(summary)

    def show_details(self,text):
        self.details.configure(state='normal');self.details.delete('1.0','end');self.details.insert('1.0',text)
        self.details.configure(state='disabled');self.details.see('1.0')

    def settings(self):
        self.app.switchboard.focus_setting('conversation.input_recovery_archives')
        self.app.deiconify();self.app.lift()
        self.status.set('Archive support is selected in The Switchboard. Preview/apply the setting there; return here for a separate activation preview.')

    def preview(self):
        self.update_controls()
        if self.preview_button.instate(['disabled']):return
        try:self._limit_sent=parse_arguments(ARCHIVE_PREVIEW,[self.limit.get()])['limit']
        except ValueError as error:self.discard();self.status.set(str(error));self.update_controls();return
        if self.limit.get()!=str(self._limit_sent):self.limit.set(str(self._limit_sent))
        self.submit(ARCHIVE_PREVIEW,f'{ARCHIVE_PREVIEW}({self._limit_sent})')

    def apply(self):
        self.update_controls()
        if self.apply_button.instate(['disabled']):return
        p=self.candidate
        command=f"{ARCHIVE_APPLY}({p['limit']},{p['version']},activate_v3)"
        self.submit(ARCHIVE_APPLY,command)

    def inspect(self):
        self.update_controls()
        if not self.inspect_button.instate(['disabled']):self.submit('PREVIEW_INPUT_RECOVERY_ARCHIVE','PREVIEW_INPUT_RECOVERY_ARCHIVE()')

    def refresh_status(self):
        self.update_controls()
        if not self.status_button.instate(['disabled']):self.submit('SHOW_INPUT_RECOVERY_STATUS','SHOW_INPUT_RECOVERY_STATUS()')

    def submit(self,operation,command):
        if self.client.pending:return
        self.discard();self.operation=operation;self._request_key=self.context_key()
        try:
            self.client.start(command)
            self.status.set('Waiting for this exact command receipt. Closing the window does not cancel it; no automatic retry.')
        except Exception as error:
            self.uncertain=operation==ARCHIVE_APPLY
            self.status.set(f'Submission unconfirmed ({type(error).__name__}). Inspect status; no automatic retry.')
        self.update_controls()

    def accept_receipt(self,receipt):
        self.last_receipt=receipt
        if self.operation==ARCHIVE_APPLY:self.uncertain=True
        try:
            result=archive_receipt_result(receipt,self.operation)
            if result.get('effect_status')=='failed_uncertain' or result.get('activation_state')=='unknown':
                self.uncertain=True
                raise ValueError('Commit outcome UNKNOWN. Stop/restart with verified support and inspect. Do not retry this activation.')
            if result.get('success') is not True:
                if self.operation==ARCHIVE_APPLY and result.get('effect_status')=='not_started':self.uncertain=False
                raise ValueError(result.get('reason') or 'Command rejected; preview again after resolving the cause.')
            if self.operation==ARCHIVE_PREVIEW:
                if not self.available()[1] or self.context_key()!=self._request_key or self.limit.get()!=str(self._limit_sent):
                    raise ValueError('Runtime, support or limit changed while waiting; preview again.')
                self.candidate=archive_activation_candidate(receipt,self._limit_sent)
                self.show_details(archive_activation_text(self.candidate))
                self.status.set('Read-only preview received. Inspect the original, format change and startup requirement, then acknowledge to enable Apply.')
            elif self.operation==ARCHIVE_APPLY:
                if result.get('activation_state')!='committed' or result.get('effect_status')!='applied' or result.get('changed') is not True:
                    self.uncertain=True;raise ValueError('Activation commitment is unconfirmed. Inspect status; no retry.')
                self.uncertain=False
                self.show_details('COMMITTED · '+ARCHIVE_NOTICE+'\n\n'+json.dumps(result.get('after'),indent=2,ensure_ascii=False))
                self.status.set('Activation committed. Originals and duplicate protection retained. A further activation requires a new preview.')
            else:
                warning='Prior activation outcome remains UNKNOWN; this read does not resolve it.\n\n' if self.uncertain else ''
                self.show_details(warning+'READ-ONLY RESULT · no activation performed by this query\n\n'+json.dumps(result.get('readback'),indent=2,ensure_ascii=False))
                self.status.set('Read-only result received. '+('Prior activation remains unconfirmed; inspect before closing/reopening.' if self.uncertain else 'No setting or store format changed.'))
        except Exception as error:
            if self.operation==ARCHIVE_APPLY and receipt.get('terminal') is False:self.uncertain=True
            self.discard();self.status.set(str(error)+' No automatic retry.')
            self.show_details(self.status.get()+'\n\nReceipt evidence\n'+json.dumps(receipt,indent=2,ensure_ascii=False))
        self.update_controls()

    def poll(self):
        self._after=None
        receipt=self.client.poll()
        if receipt is not None:self.accept_receipt(receipt)
        self.update_controls()
        self._after=self.after(200,self.poll)

    def closed(self,event):
        if event.widget is self:
            if self._after is not None:self.after_cancel(self._after);self._after=None
            self.limit.trace_remove('write',self._limit_trace)
            if self.owner.archive_window is self:self.owner.archive_window=None
