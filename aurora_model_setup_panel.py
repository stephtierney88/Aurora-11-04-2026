"""Main-panel read-only model setup; all local IO stays off the Tk thread."""
from concurrent.futures import ThreadPoolExecutor
import threading
import tkinter as tk
from tkinter import filedialog, ttk

from aurora_model_setup import ModelSetupError, registration_choices, preview_model_setup, model_setup_text
from aurora_panel_layout import FlowBar, FocusViewport, fit_popout_window
from aurora_transcript_detail import TranscriptDetail


def _setup_operation(kind, options, auth, cancel):
    # Only immutable fields/auth/event cross this boundary, never a Tk object.
    def check():
        if cancel.is_set():
            raise InterruptedError('Local read cancelled')
    try:
        value = (registration_choices(auth, check=check) if kind == 'accounts'
                 else preview_model_setup(auth=auth, check=check, **options))
        return dict(ok=True, value=value)
    except ModelSetupError as error:
        return dict(ok=False, message=str(error))
    except Exception:
        return dict(ok=False, message='Local read could not complete. Check the manifest, identifiers and sign-in separately; no setup was applied.')


class ModelSetupPane(ttk.Frame):
    def __init__(self, parent, *, auth=None):
        super().__init__(parent, padding=12)
        self.auth = auth
        self.pending = None
        self.generation = 0
        self.cancel = threading.Event()
        self.closed = False
        self.result = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='aurora-model-setup')
        self.fields = {key: tk.StringVar() for key in ('path', 'model', 'registration_alias', 'session_alias', 'account_id')}
        self.status = tk.StringVar(value='Preview only. Select your manifest and registration; nothing starts automatically.')
        self.binding_status = tk.StringVar(value='Current binding: no binding controls opened from this setup.')
        ttk.Label(self, text='Model setup', font=('Segoe UI', 16, 'bold')).pack(anchor='w')
        self._label('Choose the subscription registration for one agent. This does not change the main chat account. '
                    'Credentials remain in Aurora sign-in storage. No model request is sent here.')
        for key, label in [('path', 'Agent manifest file'), ('model', 'Model identifier'),
                           ('registration_alias', 'Registration alias (local name)'),
                           ('session_alias', 'Session alias (local name)')]:
            self._label(label)
            row = ttk.Frame(self); row.pack(fill='x', pady=(2, 6))
            entry = ttk.Entry(row, textvariable=self.fields[key]); entry.pack(side='left', fill='x', expand=True)
            if key == 'path':
                ttk.Button(row, text='Choose…', command=self.choose).pack(side='right', padx=(6, 0))
        self._label('Subscription registration · explicitly select after loading')
        row = FlowBar(self); row.pack(fill='x', pady=6)
        self.account = ttk.Combobox(row, textvariable=self.fields['account_id'], state='readonly', width=24)
        row.add(self.account)
        self.load_button = ttk.Button(row, text='Load local registrations', command=self.load_accounts); row.add(self.load_button)
        bar = FlowBar(self); bar.pack(fill='x', pady=6)
        self.preview_button = ttk.Button(bar, text='Preview setup', command=self.preview); bar.add(self.preview_button)
        self.bind_button = ttk.Button(bar, text='Binding controls…', command=self.open_binding); bar.add(self.bind_button)
        self.cancel_button = ttk.Button(bar, text='Cancel read', command=self.cancel_read); bar.add(self.cancel_button)
        self._label(variable=self.status)
        self._label(variable=self.binding_status)
        self._label('Preview evidence below is a saved declaration, not the current binding or job state.')
        self.detail = TranscriptDetail(self, readable_formatter=model_setup_text)
        self.detail.pack(fill='both', expand=True, pady=(8, 0)); self.detail.show({})
        self.traces = [(var, var.trace_add('write', self.changed)) for var in self.fields.values()]
        self.bind('<Destroy>', lambda e: self.close() if e.widget is self else None, add='+')
        self._after = self.after(80, self.poll)
        self.controls()

    def _label(self, text=None, variable=None):
        label = ttk.Label(self, text=text, textvariable=variable, justify='left')
        label.pack(fill='x', pady=(2, 0))
        label.bind('<Configure>', lambda e: label.configure(wraplength=max(120, e.width-8)))
        return label

    def choose(self):
        path = filedialog.askopenfilename(parent=self.winfo_toplevel(), title='Choose agent manifest',
            filetypes=[('JSON', '*.json'), ('All files', '*')])
        if path:
            self.fields['path'].set(path)

    def changed(self, *_):
        self.generation += 1
        self.cancel.set()
        self.result = None
        self.detail.show({})
        self.status.set('Selection changed. Preview setup again; existing bindings are unchanged.')
        self.refresh_binding_status()
        self.controls()

    def refresh_binding_status(self):
        """Mirror the child UI authority without account, file or provider IO."""
        window = getattr(self.winfo_toplevel(), '_model_binding_window', None)
        pane = getattr(window, 'pane', None)
        if pane is None:
            text = 'Current binding: no binding controls opened from this setup.'
        elif pane.closed:
            text = 'Current binding: controls closed; release requested. Reopen controls to review a new binding.'
        else:
            selected = {key: value.get() for key, value in self.fields.items()}
            scope = ('Matches current selection.' if pane.options == selected else
                     'Controls use the earlier selection; form edits do not update these controls.')
            text = (f"Binding controls · {pane.options['model']} · registration {pane.options['account_id']}\n"
                    f'{pane.status.get()} {scope}')
        if self.binding_status.get() != text:
            self.binding_status.set(text)

    def controls(self):
        idle = self.pending is None and not self.closed
        self.load_button.configure(state='normal' if idle else 'disabled')
        self.preview_button.configure(state='normal' if idle and all(v.get() for v in self.fields.values()) else 'disabled')
        self.cancel_button.configure(state='normal' if self.pending is not None and not self.cancel.is_set() else 'disabled')
        self.bind_button.configure(state='normal' if idle and self.result else 'disabled')

    def open_binding(self):
        if self.pending is not None or self.result is None or self.closed:
            return
        from aurora_model_binding_panel import open_model_binding
        try:
            window = open_model_binding(self.winfo_toplevel(), options={k:v.get() for k,v in self.fields.items()}, auth=self.auth)
            self.refresh_binding_status()
            return window
        except ValueError:
            self.status.set('Close the previous binding view before changing model or registration.')

    def launch(self, kind):
        if self.closed or self.pending is not None:
            return
        self.cancel = threading.Event()
        self.request_generation = self.generation
        self.kind = kind
        options = {k: v.get() for k, v in self.fields.items()}
        self.result = None; self.detail.show({})
        self.pending = self.executor.submit(_setup_operation, kind, options, self.auth, self.cancel)
        self.status.set('Reading selected local metadata… no sign-in, account switch or provider request.')
        self.controls()

    def load_accounts(self):
        # Reload clears the selection: never choose the globally active/first row.
        if self.closed or self.pending is not None:
            return
        self.fields['account_id'].set(''); self.account.configure(values=())
        self.launch('accounts')

    def preview(self):
        if all(v.get() for v in self.fields.values()):
            self.launch('preview')

    def cancel_read(self):
        self.cancel.set()
        self.status.set('Cancelling local read; existing bindings are unchanged.')
        self.controls()

    def poll(self):
        if self.closed:
            return
        if self.pending is not None and self.pending.done():
            result = self.pending.result(); self.pending = None
            if self.cancel.is_set() or self.request_generation != self.generation:
                self.status.set('Read discarded after cancellation or changed selection. Reload or preview again.')
            elif not result['ok']:
                self.status.set(result['message'])
            elif self.kind == 'accounts':
                rows = result['value']
                self.account.configure(values=[r['id'] for r in rows if r['connected'] and r['plan_enabled']])
                self.status.set('Select a registration explicitly. Provider access is not checked.' if self.account['values'] else
                                'No locally connected direct-use registration found. Use the main Sign in controls, then reload.')
            else:
                self.result = result['value']; self.detail.show(self.result)
                self.status.set('Preview ready · declaration snapshot only. Current binding is shown separately.')
        self.refresh_binding_status()
        self.controls()
        self._after = self.after(80, self.poll)

    def close(self):
        if self.closed:
            return
        self.closed = True; self.cancel.set()
        self.after_cancel(self._after)
        for var, trace in self.traces:
            var.trace_remove('write', trace)
        # Drain any bounded local read without retaining the pane in a worker.
        self.cleanup_future = self.executor.submit(lambda: None)
        self.executor.shutdown(wait=False)


def open_model_setup(app, *, auth=None):
    existing = getattr(app, '_model_setup_window', None)
    if existing is not None and existing.winfo_exists():
        if existing.pane.auth is not auth:
            raise ValueError('Close the current setup before selecting another authentication authority.')
        existing.lift(); return existing
    window = tk.Toplevel(app); window.title('Aurora · Model setup (preview only)')
    fit_popout_window(window, 820, 760, app)
    viewport = FocusViewport(window, padding=0); viewport.pack(fill='both', expand=True)
    pane = ModelSetupPane(viewport.inner, auth=auth); pane.pack(fill='both', expand=True)
    window.pane = pane; window.viewport = viewport; app._model_setup_window = window
    window.bind('<Escape>', lambda e: window.destroy())
    def wheel(event):
        if viewport.contains(event.widget) and not isinstance(event.widget, tk.Text) and event.delta:
            viewport.canvas.yview_scroll(-int(event.delta/120) or (-1 if event.delta>0 else 1), 'units')
            return 'break'
    window.bind('<MouseWheel>', wheel, add='+')
    return window
