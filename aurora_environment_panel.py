"""Explicit, offline worker ownership lab. No live adapter or runtime commands."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import threading
import tkinter as tk
from tkinter import ttk
import uuid

from aurora_environment_worker import EnvironmentWorkerClient, WorkerCancelled
from aurora_panel_layout import FlowBar, FocusViewport, fit_popout_window


def admission_message(receipt):
    """Explain a coordinator result without implying replay or fresh observation."""
    if receipt.get('status') == 'request_conflict':
        return 'Request identity conflict. Nothing dispatched; review the original identity.'
    if receipt.get('duplicate_suppressed'):
        return ('Historical result only; duplicate suppressed. Current surface was not replaced.'
                if receipt.get('terminal') else
                'Earlier outcome remains uncertain; duplicate suppressed. No automatic retry.')
    if receipt.get('status') == 'not_dispatched':
        return 'This attempt was not dispatched. Review capacity and current state before a new request.'
    if not receipt.get('terminal'):
        return 'Outcome uncertain. Stop and inspect the evidence; no automatic retry or rollback.'
    if receipt.get('observation_is_historical'):
        return 'Historical worker result; no new action or fresh observation is implied.'
    return str(receipt.get('status', 'unknown')) + ': correlated durable receipt. No automatic actions.'


class EnvironmentLabPane(ttk.Frame):
    def __init__(self, master, *, recovery_root=None, admission_root=None):
        super().__init__(master, padding=12)
        self.client = None
        self.pending = None
        self.cancel_pending = None
        self.cancel_event = threading.Event()
        self.pending_op = None
        self.closing = False
        self.state = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='aurora-lab-rpc')
        self.cancel_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='aurora-lab-cancel')
        self.status = tk.StringVar(value='Stopped. Start creates one disposable worker using the selected backend.')
        self.identity = tk.StringVar(value='No worker · no billing · no native input')
        self.surface = tk.StringVar(value='No surface loaded')
        self.text = tk.StringVar(value='A human changed this private surface.')
        self.backend = tk.StringVar(value='synthetic')
        self.scratch_policy = tk.StringVar(value='legacy')
        self.recovery_root = recovery_root
        self.admission_root = Path(admission_root) if admission_root is not None else (
            Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'Aurora' / 'worker-admission-lab-v1')
        self.admission_owner = None
        self.owner_snapshot = None
        self.active_admission = 'legacy'
        self.task_id = None
        self.admission = tk.StringVar(value='legacy')
        self.admission_status = tk.StringVar()
        self.admission_path = tk.StringVar(value=str(self.admission_root))
        self.storage_status = tk.StringVar(value='Synthetic mode uses no browser storage. Legacy remains the default.')
        self.photo = None
        ttk.Label(self, text='Worker ownership lab', font=('Segoe UI', 16, 'bold')).pack(anchor='w')
        hint = ttk.Label(self, text='Offline lab: choose a synthetic surface or a real private Chromium fixture. '
                         'No website, account, model or host mouse/keyboard automation. Browser mode needs optional dependencies.')
        hint.pack(fill='x', pady=(4, 8))
        hint.bind('<Configure>', lambda event: hint.configure(wraplength=max(180, event.width-8)))
        self.manifest_button = ttk.Button(self, text='Agent setup preview… (read only)', command=self.open_manifest_preview)
        self.manifest_button.pack(anchor='w', pady=(0,8))
        self.binding_button = ttk.Button(self, text='Bind offline agent… (reviewed start)', command=self.open_binding)
        self.binding_button.pack(anchor='w', pady=(0,8))
        self.history_button = ttk.Button(self, text='Saved job history… (read only)', command=self.open_job_history)
        self.history_button.pack(anchor='w', pady=(0,8))
        ttk.Label(self, text='Backend · applies to the next explicit Start').pack(anchor='w')
        self.backend_select = ttk.Combobox(self, textvariable=self.backend,
            values=['synthetic', 'browser_fixture'], state='readonly')
        self.backend_select.pack(anchor='w', pady=(4, 8))
        self.backend_select.bind('<<ComboboxSelected>>', lambda event: self.controls())
        ttk.Label(self, text='Browser storage · next explicit Start only').pack(anchor='w')
        storage = FlowBar(self); storage.pack(fill='x', pady=(4, 0))
        self.scratch_select = ttk.Combobox(storage, textvariable=self.scratch_policy,
            values=['legacy','tracked'], state='disabled', width=14)
        storage.add(self.scratch_select)
        self.scratch_select.bind('<<ComboboxSelected>>', lambda event: self.controls())
        self.recovery_button = ttk.Button(storage, text='Storage recovery…', command=self.open_recovery)
        storage.add(self.recovery_button)
        storage_hint = ttk.Label(self, textvariable=self.storage_status)
        storage_hint.pack(fill='x', pady=(2,8))
        storage_hint.bind('<Configure>', lambda event: storage_hint.configure(wraplength=max(180,event.width-8)))
        admission_bar = FlowBar(self); admission_bar.pack(fill='x', pady=(0,4))
        admission_bar.add(ttk.Label(admission_bar, text='Action receipts · next Start'))
        self.admission_select = ttk.Combobox(admission_bar, textvariable=self.admission,
            values=['legacy','durable'], state='readonly', width=12)
        admission_bar.add(self.admission_select)
        self.admission_select.bind('<<ComboboxSelected>>', lambda event: self.controls())
        admission_hint = ttk.Label(self, textvariable=self.admission_status)
        admission_hint.pack(fill='x', pady=(0,4))
        admission_hint.bind('<Configure>', lambda event: admission_hint.configure(wraplength=max(180,event.width-8)))
        self.admission_path_bar = ttk.Frame(self)
        self.path_entry = ttk.Entry(self.admission_path_bar, textvariable=self.admission_path, state='readonly')
        self.path_entry.pack(side='left', fill='x', expand=True)
        self.copy_path = ttk.Button(self.admission_path_bar, text='Copy evidence path', command=self.copy_admission_path)
        self.copy_path.pack(side='right', padx=(6,0))
        controls = FlowBar(self)
        self.main_controls = controls
        controls.pack(fill='x')
        self.buttons = {}
        for label, op in [('Start lab', 'start'), ('Watch', 'watch'), ('Take control', 'take_control'),
                          ('Release to agent', 'release'), ('Stop', 'stop')]:
            button = ttk.Button(controls, text=label, command=lambda op=op: self.run(op))
            controls.add(button)
            self.buttons[op] = button
        for variable in (self.status, self.identity):
            label = ttk.Label(self, textvariable=variable)
            label.pack(fill='x', pady=(6, 0))
            label.bind('<Configure>', lambda event, label=label: label.configure(wraplength=max(180, event.width-8)))
        view = ttk.LabelFrame(self, text='Private lab surface · Watch does not take control', padding=12)
        view.pack(fill='x', pady=10)
        label = ttk.Label(view, textvariable=self.surface, font=('Segoe UI', 12))
        label.pack(fill='x')
        label.bind('<Configure>', lambda event: label.configure(wraplength=max(180, event.width-8)))
        self.picture = ttk.Label(view)
        self.picture.bind('<Configure>', lambda event: self.render_image())
        self.step = ttk.Button(view, text='Agent test step (+1)', command=lambda: self.run('act', actor='agent', payload={'action': 'increment'}))
        self.step.pack(anchor='w', pady=(10, 0))
        self.picture_hint = ttk.Label(view, text='Read-only snapshot · use the controls above or Human controls below.')
        self.picture_hint.bind('<Configure>', lambda event: self.picture_hint.configure(wraplength=max(180, event.width-8)))
        human = ttk.LabelFrame(self, text='Human controls · available after Take control', padding=8)
        human.pack(fill='x')
        self.entry = ttk.Entry(human, textvariable=self.text)
        self.entry.pack(fill='x')
        self.edit = ttk.Button(human, text='Write to private surface', command=lambda: self.run('act', payload={'action': 'set_text', 'text': self.text.get()}))
        self.edit.pack(anchor='w', pady=(6, 0))
        ttk.Label(self, text='Last receipt (historical evidence)').pack(anchor='w', pady=(10, 4))
        box = ttk.Frame(self)
        box.pack(fill='both', expand=True)
        self.receipt = tk.Text(box, height=7, width=35, wrap='word', state='disabled')
        scroll = ttk.Scrollbar(box, command=self.receipt.yview)
        self.receipt.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y'); self.receipt.pack(fill='both', expand=True)
        self.bind('<Destroy>', self._destroyed, add='+')
        self._after = self.after(80, self.poll)
        self.controls()

    def controls(self):
        busy = self.pending is not None or self.cancel_pending is not None
        active = self.client is not None and not self.client.closed and self.client.process.poll() is None
        owner = (self.state or {}).get('owner')
        faulted = bool(self.owner_snapshot and self.owner_snapshot.get('faulted') and self.active_admission == 'durable')
        def enable(widget, condition):
            widget.configure(state='normal' if condition and not busy else 'disabled')
        enable(self.buttons['start'], not active)
        enable(self.buttons['watch'], active and not faulted)
        self.buttons['stop'].configure(text='Cancel pending work' if busy else 'Stop',
            state='normal' if (active or busy) and self.cancel_pending is None and not self.closing else 'disabled')
        enable(self.buttons['take_control'], active and not faulted and owner == 'agent')
        enable(self.buttons['release'], active and not faulted and owner == 'human')
        enable(self.step, active and not faulted and owner == 'agent')
        enable(self.entry, active and not faulted and owner == 'human')
        enable(self.edit, active and not faulted and owner == 'human')
        self.backend_select.configure(state='disabled' if active or busy else 'readonly')
        self.admission_select.configure(state='disabled' if active or busy else 'readonly')
        effective = self.active_admission if active or busy else self.admission.get()
        if effective == 'durable':
            self.admission_path_bar.pack(fill='x', pady=(0,8), before=self.main_controls)
            info = self.owner_snapshot or {}
            counts = info.get('journal', {})
            self.admission_status.set('Durable journal faulted. Stop, inspect evidence, then Start explicitly.' if faulted else
                'Durable: duplicate evidence survives restart; tasks are never restored or replayed. '
                + (f"Reserved {counts.get('reserved_count',0)} · uncertain {counts.get('uncertain_count',0)}. " if info else '')
                + ('Owner closed; evidence retained.' if info.get('closed') else ''))
        else:
            self.admission_path_bar.pack_forget()
            self.admission_status.set('Legacy: duplicate receipts last this worker session only. No durable journal is opened.')
        browser = self.backend.get() == 'browser_fixture'
        self.scratch_select.configure(state='readonly' if browser and not active and not busy else 'disabled')
        if active and self.client.backend == 'browser_fixture':
            policy = self.client.scratch_policy
            record_id = getattr(self.client.scratch, 'record_id', None)
            self.storage_status.set('Active browser storage: '+policy+(' · record '+record_id if record_id else ' · no recovery record'))
        elif browser:
            self.storage_status.set('Next Start: tracked ownership records; cleanup needs explicit review after a crash.'
                if self.scratch_policy.get() == 'tracked' else 'Next Start: legacy temporary storage; no recovery record after a crash.')
        else:
            self.storage_status.set('Synthetic mode uses no browser storage. Legacy remains the default.')

    def open_recovery(self):
        try:
            from aurora_worker_scratch_panel import open_scratch_recovery
        except ImportError:
            self.status.set('Storage recovery needs requirements-worker-browser.txt installed in this Python environment. No worker started.')
            return None
        return open_scratch_recovery(self.winfo_toplevel(), root=self.recovery_root)

    def open_manifest_preview(self):
        from aurora_agent_manifest_panel import open_agent_manifest_preview
        return open_agent_manifest_preview(self.winfo_toplevel(), reserved_roots=(str(Path(__file__).resolve().parent), str(self.admission_root)))

    def open_binding(self):
        from aurora_agent_binding_panel import open_agent_binding
        return open_agent_binding(self.winfo_toplevel(), reserved_roots=(str(Path(__file__).resolve().parent), str(self.admission_root)))

    def open_job_history(self):
        from aurora_job_history_panel import open_job_history
        return open_job_history(self.winfo_toplevel())

    def copy_admission_path(self):
        self.clipboard_clear()
        self.clipboard_append(str(self.admission_root))

    def _close_admission(self):
        if self.admission_owner is not None:
            if not self.admission_owner.close():
                raise RuntimeError('Admission owner is still draining. Wait for owned work to finish.')
            self.owner_snapshot = self.admission_owner.summary()
            self.admission_owner = None

    def _work(self, op, actor, payload):
        if op == 'start':
            if self.client:
                self.client.close()
            self._close_admission()
            self.owner_snapshot = None
            self.active_admission = payload.get('admission', 'legacy')
            if self.active_admission not in {'legacy','durable'}:
                raise ValueError('Unknown action receipt mode. Choose legacy or durable.')
            self.task_id = 'lab-task-' + uuid.uuid4().hex
            try:
                if self.active_admission == 'durable':
                    from aurora_worker_admission_owner import WorkerAdmissionOwner
                    try:self.admission_owner = WorkerAdmissionOwner(self.admission_root)
                    except OSError as error:
                        raise RuntimeError('Durable evidence directory is busy or unavailable. Close its other lab owner or inspect access, then Start explicitly.') from error
                    self.owner_snapshot = self.admission_owner.summary()
                if self.cancel_event.is_set():raise WorkerCancelled('Lab startup cancelled')
                self.client = EnvironmentWorkerClient(backend=payload['backend'], cancel_event=self.cancel_event,
                    scratch_policy=payload['scratch_policy'], recovery_root=self.recovery_root if payload['scratch_policy']=='tracked' else None)
            except BaseException:
                self._close_admission()
                raise
            return dict(status='ready', reason='explicit_start', state=self.client.state)
        if self.admission_owner is not None:
            # Stop is out-of-band cleanup, available even when admission storage faults.
            if op == 'stop':
                result = self.client.abort()
                self._close_admission()
                return result
            try:
                receipt = self.admission_owner.submit(self.client, self.client.envelope(op, actor=actor, payload=payload),
                    agent_id='lab-agent', task_id=self.task_id)
                return dict(status=receipt['status'], reason=admission_message(receipt), admission_receipt=receipt,
                            state=deepcopy(self.client.state))
            finally:
                self.owner_snapshot = self.admission_owner.summary()
                if self.cancel_event.is_set() or self.client.closed:self._close_admission()
        result = self.client.request(op, actor=actor, payload=payload)
        if op == 'stop':
            self.client.close()
        return result

    def run(self, op, *, actor='human', payload=None):
        if op == 'stop' and self.pending is not None and not self.closing:
            if self.cancel_pending is None:
                self.cancel_event.set()
                self.status.set('Cancelling owned worker… unfinished effects may be uncertain; no automatic retry.')
                self.cancel_pending = self.cancel_executor.submit(self._interrupt, self.pending, self.pending_op)
                self.controls()
            return
        if self.pending is not None or self.closing:
            return
        if op == 'start':
            self.cancel_event = threading.Event()
            payload = {'backend': self.backend.get(),
                       'admission': self.admission.get(),
                       'scratch_policy': self.scratch_policy.get() if self.backend.get()=='browser_fixture' else 'legacy'}
        self.status.set('Waiting for worker receipt…')
        self.pending_op = op
        self.pending = self.executor.submit(self._work, op, actor, payload)
        self.controls()

    def _interrupt(self, pending, op):
        if op == 'start':
            # Constructor observes the event and cleans its partially started child.
            try: pending.result(timeout=25)
            except WorkerCancelled: pass
            if self.client is None or self.client.closed:
                return dict(authority='controller', status='cancelled', reason='startup_cancelled',
                            state=self.state, observation_is_historical=True, cleanup='complete')
        result = self.client.abort()
        if pending.done():self._close_admission()
        return result

    def poll(self):
        if self.closing:
            return
        if self.pending is not None and self.pending.done() and (self.cancel_pending is None or self.cancel_pending.done()):
            try:
                result = self.cancel_pending.result() if self.cancel_pending else self.pending.result()
                self.state = result['state']
                s = self.state
                if s is not None:
                    prefix = 'Last observed · ' if result.get('authority') == 'controller' else ''
                    self.identity.set(prefix + f"{s['kind']} · {s['environment_id']} · epoch {s['epoch'][:10]} · lease {s['lease']} · owner {s['owner']} · PID {self.client.pid}")
                    self.surface.set(f"Counter: {s['counter']}\n{s['text']}")
                self.render_image()
                self.status.set(f"Stopped: {result['status']}. Last observation is historical; no retry or rollback is implied."
                                if result.get('authority') == 'controller' else
                                'Stopped. Displayed surface and receipt are historical; Start creates a new lab.'
                                if s and s['stopped'] else
                                result['reason'] if 'admission_receipt' in result else
                                f"{result['status']}: {result['reason']}. No automatic actions. Idle limit 120s; lifetime 15min.")
                self.receipt.configure(state='normal')
                self.receipt.delete('1.0', 'end')
                self.receipt.insert('1.0', json.dumps(result, indent=2, ensure_ascii=False))
                self.receipt.configure(state='disabled')
            except Exception as error:
                self.status.set(f'{error} Last displayed surface is historical; start a new lab explicitly.')
            self.pending = None
            self.cancel_pending = None
            self.pending_op = None
        if self.client and not self.client.closed and self.client.process.poll() is not None:
            self.client.close()
            self._close_admission()
            self.status.set('Worker exited. Surface is historical; no automatic restart or replay.')
        self.controls()
        self._after = self.after(100, self.poll)

    def render_image(self):
        if not self.client or not self.client.last_image or self.client.image_frame_id != (self.state or {}).get('frame_id'):
            self.picture.pack_forget()
            self.picture_hint.pack_forget()
            self.photo = None
            self._render_key = None
            return
        width = max(120, min(640, self.winfo_width() - 60))
        key = (self.client.image_frame_id, width)
        if key == getattr(self, '_render_key', None): return
        from PIL import Image, ImageTk
        with Image.open(io.BytesIO(self.client.last_image)) as original:
            if original.size != (640, 360):
                raise ValueError('Unexpected browser frame dimensions')
            self.photo = ImageTk.PhotoImage(original.resize((width, round(width*360/640))), master=self)
        self.picture.configure(image=self.photo)
        self.picture_hint.pack(fill='x', after=self.step, pady=(8, 0))
        self.picture.pack(fill='x', after=self.picture_hint, pady=8)
        self._render_key = key

    def _cleanup(self):
        try:
            if self.client:self.client.close()
        finally:self._close_admission()

    def close(self):
        if self.closing:
            return
        self.closing = True
        if self.pending is not None:
            self.cancel_event.set()
            if self.cancel_pending is None:
                # Closing must break blocked pipe I/O, not queue behind it.
                self.cancel_pending = self.cancel_executor.submit(self._interrupt, self.pending, self.pending_op)
        self.after_cancel(self._after)
        # Serialized after any startup/request; closing during startup cannot orphan it.
        self.cleanup_future = self.executor.submit(self._cleanup)
        self.executor.shutdown(wait=False)
        self.cancel_executor.shutdown(wait=False)

    def _destroyed(self, event):
        if event.widget is self:
            self.close()


def open_environment_lab(app, *, recovery_root=None, admission_root=None):
    existing = getattr(app, '_environment_lab_window', None)
    if existing is not None and existing.winfo_exists():
        existing.lift()
        return existing
    window = tk.Toplevel(app)
    app._environment_lab_window = window
    window.title('Aurora · Worker ownership lab (offline fixtures)')
    fit_popout_window(window, 720, 650, app)
    viewport = FocusViewport(window, padding=0)
    viewport.pack(fill='both', expand=True)
    pane = EnvironmentLabPane(viewport.inner, recovery_root=recovery_root, admission_root=admission_root)
    pane.pack(fill='both', expand=True)
    window.pane = pane
    window.viewport = viewport
    def scroll_lab(event):
        # Bind only this detached window; leave the receipt's own wheel behavior.
        if viewport.contains(event.widget) and not isinstance(event.widget, (tk.Text, ttk.Combobox)) and event.delta:
            viewport.canvas.yview_scroll(-int(event.delta / 120) or (-1 if event.delta > 0 else 1), 'units')
            return 'break'
    window.bind('<MouseWheel>', scroll_lab, add='+')
    window.bind('<Escape>', lambda event: window.destroy())
    return window
