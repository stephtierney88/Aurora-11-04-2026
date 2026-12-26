"""Explicit local registration binding; no model invocation or worker launch."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from aurora_model_setup import ReviewedModelSetup, ModelSetupError, model_binding_text
from aurora_panel_layout import FlowBar, FocusViewport, fit_popout_window
from aurora_transcript_detail import TranscriptDetail


def _binding_operation(function, *args):
    try:
        return dict(ok=True, value=function(*args))
    except ModelSetupError as error:
        return dict(ok=False, message=str(error))
    except Exception:
        return dict(ok=False, message='Local binding could not complete. Inspect the selected folder and sign-in, then review again. No model request was sent.')


def _drain_binding_children(service, futures):
    try:
        for future in futures:future.result()
    finally:
        service.close()
    return service.snapshot()


class ModelBindingPane(ttk.Frame):
    def __init__(self, parent, *, options, auth=None, reserved_roots=()):
        super().__init__(parent, padding=12)
        self.options = deepcopy(options)
        self.service = ReviewedModelSetup(auth=auth, reserved_roots=reserved_roots)
        self.pending = None; self.closed = False; self.result = None
        self.job_preparations=[]
        self.generation = 0
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='aurora-model-binding')
        self.parent_path = tk.StringVar()
        self.status = tk.StringVar(value='No binding. Choose a dedicated metadata parent and review.')
        ttk.Label(self, text='Bind subscription registration', font=('Segoe UI',16,'bold')).pack(anchor='w')
        self._label('Selected model: '+options['model']+' · registration: '+options['account_id'])
        self._label('This creates a local binding for this window only. It does not sign in, start an agent or send a model request. Closing releases the binding; receipts remain.')
        self._label('To use saved context: Context → source choices → Read saved range → Prepare model job. Review and Run remain separate.')
        self._label('Metadata parent · receipts use its provider-admission subfolder')
        row=ttk.Frame(self); row.pack(fill='x',pady=6)
        self.entry=ttk.Entry(row,textvariable=self.parent_path); self.entry.pack(side='left',fill='x',expand=True)
        self.choose_button=ttk.Button(row,text='Choose…',command=self.choose); self.choose_button.pack(side='right',padx=6)
        bar=FlowBar(self);bar.pack(fill='x',pady=6)
        self.review_button=ttk.Button(bar,text='Review binding',command=self.review);bar.add(self.review_button)
        self.apply_button=ttk.Button(bar,text='Bind registration',command=self.apply);bar.add(self.apply_button)
        self.cancel_button=ttk.Button(bar,text='Cancel setup',command=self.cancel);bar.add(self.cancel_button)
        self.stop_button=ttk.Button(bar,text='Release binding',command=self.stop);bar.add(self.stop_button)
        self._label(variable=self.status)
        self.detail=TranscriptDetail(self,readable_formatter=model_binding_text)
        self.detail.pack(fill='both',expand=True,pady=(8,0));self.detail.show({})
        self.trace=self.parent_path.trace_add('write',self.changed)
        self.bind('<Destroy>',lambda e:self.close() if e.widget is self else None,add='+')
        self._after=self.after(80,self.poll);self.controls()

    def _label(self,text=None,variable=None):
        label=ttk.Label(self,text=text,textvariable=variable,justify='left');label.pack(fill='x',pady=(2,0))
        label.bind('<Configure>',lambda e:label.configure(wraplength=max(120,e.width-8)))

    def choose(self):
        path=filedialog.askdirectory(parent=self.winfo_toplevel(),title='Choose dedicated metadata parent')
        if path:self.parent_path.set(path)

    def changed(self,*_):
        self.generation+=1;self.service.invalidate();self.result=None;self.detail.show({})
        self.status.set('Location changed. Review again before binding.');self.controls()

    def controls(self):
        idle=self.pending is None and not self.closed and not self.service.closed
        bound=self.service.owner is not None
        self.entry.configure(state='normal' if idle and not bound else 'disabled')
        self.choose_button.configure(state='normal' if idle and not bound else 'disabled')
        self.review_button.configure(state='normal' if idle and not bound and self.parent_path.get() else 'disabled')
        self.apply_button.configure(state='normal' if idle and not bound and self.result and 'review_sha256' in self.result else 'disabled')
        self.cancel_button.configure(state='normal' if self.pending is not None and not self.service.cancel.is_set() else 'disabled')
        self.stop_button.configure(state='normal' if bound and not self.service.closed else 'disabled')

    def launch(self,kind,function,*args):
        if self.closed or self.pending is not None:return
        self.kind=kind;self.request_generation=self.generation
        self.pending=self.executor.submit(_binding_operation,function,*args)
        self.result=None
        self.status.set('Reviewing local setup…' if kind=='review' else 'Binding selected local registration… no inference.')
        self.controls()

    def review(self):
        self.launch('review',self.service.inspect,self.options,self.parent_path.get())

    def apply(self):
        if self.result and 'review_sha256' in self.result:
            self.launch('apply',self.service.apply,self.result['review_sha256'])

    def cancel(self):
        self.service.invalidate();self.generation+=1;self.result=None
        if self.service.owner is not None:self.service.close()
        self.status.set('Cancelling local setup; pending work drains before release.');self.controls()

    def stop(self):
        self.close_job_views()
        self.service.close();self.result=self.service.snapshot();self.detail.show(self.result)
        self.status.set('Binding released; receipts preserved.' if self.result['owner']['closed'] else
                        'Binding release requested; child jobs cancel and drain. Receipts preserved.');self.controls()

    def close_job_views(self):
        futures=[]
        for pane in self.job_preparations:
            pane.close()
            if pane.cleanup_future is not None:futures.append(pane.cleanup_future)
        return futures

    def poll(self):
        if self.closed:return
        if self.service.closed and self.service.owner is not None:
            snapshot=self.service.snapshot()
            if snapshot!=self.result:self.result=snapshot;self.detail.show(self.result)
            self.status.set('Binding released; receipts preserved.' if self.result['owner']['closed'] else
                            'Binding closing; waiting for owned model calls to drain.')
        if self.pending is not None and self.pending.done():
            outcome=self.pending.result();self.pending=None
            if self.request_generation!=self.generation or self.service.cancel.is_set():
                if self.service.owner is not None:self.service.close()
                self.status.set('Setup cancelled or changed. Any candidate binding was released; no model request.')
            elif not outcome['ok']:
                self.status.set(outcome['message'])
            else:
                self.result=outcome['value'];self.detail.show(self.result)
                self.status.set('Review ready. Bind is a separate local action.' if self.kind=='review' else
                                'Registration bound locally. Model access unverified; job launch is a separate action.')
        self.controls();self._after=self.after(80,self.poll)

    def close(self):
        if self.closed:return
        self.closed=True;futures=self.close_job_views();self.service.close();self.after_cancel(self._after)
        self.parent_path.trace_remove('write',self.trace)
        self.cleanup_future=self.executor.submit(_drain_binding_children,self.service,futures)
        self.executor.shutdown(wait=False)


def open_model_binding(app, *, options, auth=None, reserved_roots=()):
    existing=getattr(app,'_model_binding_window',None)
    if existing is not None and existing.winfo_exists():
        if existing.pane.options!=options or existing._auth_selection is not auth:
            raise ValueError('Close the previous binding view before changing selections.')
        existing.lift();return existing
    window=tk.Toplevel(app);window.title('Aurora · Local model binding')
    fit_popout_window(window,820,740,app)
    viewport=FocusViewport(window,padding=0);viewport.pack(fill='both',expand=True)
    # Protect this checkout even when called outside the main Control Panel.
    roots=tuple(dict.fromkeys((str(Path(__file__).resolve().parent),*map(str,reserved_roots))))
    pane=ModelBindingPane(viewport.inner,options=options,auth=auth,reserved_roots=roots)
    pane.pack(fill='both',expand=True);window.pane=pane;window.viewport=viewport
    window._auth_selection=auth
    app._model_binding_window=window
    window.bind('<Escape>',lambda e:window.destroy())
    def wheel(event):
        if viewport.contains(event.widget) and not isinstance(event.widget,tk.Text) and event.delta:
            viewport.canvas.yview_scroll(-int(event.delta/120) or (-1 if event.delta>0 else 1),'units')
            return 'break'
    window.bind('<MouseWheel>',wheel,add='+')
    return window
