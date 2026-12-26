"""Opt-in controls over injected prepared context and an existing bound route owner.

No default credentials, owner creation, source discovery or automatic model call.
The caller must supply the exact preparation and explicit initial job identities.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import tkinter as tk
from tkinter import ttk

from aurora_model_job import parse_model_job, SCHEMA
from aurora_model_job_review import ReviewedModelJob, model_job_review_text, model_job_input_text
from aurora_panel_layout import FlowBar, FocusViewport, fit_popout_window
from aurora_transcript_detail import TranscriptDetail


def _model_job_operation(function, *args):
    """Worker receives a controller, never a Tk pane or callback."""
    try:
        return dict(ok=True, value=function(*args))
    except Exception as error:
        # Do not expose arbitrary auth/transport exception strings.
        return dict(ok=False, error_type=type(error).__name__)


class ModelJobInputDetail(TranscriptDetail):
    """Readable sections, unchanged wire text and the existing raw JSON view."""
    def __init__(self, parent):
        super().__init__(parent, readable_formatter=model_job_input_text)
        self.picker.configure(values=('Readable', 'Verbatim input', 'Raw JSON'), width=18)

    def render(self):
        if self.mode.get() != 'Verbatim input':
            return super().render()
        self.text.configure(state='normal'); self.text.delete('1.0', 'end')
        self.text.insert('1.0', self.value.get('text', '')); self.text.configure(state='disabled')


class ModelJobPane(ttk.Frame):
    def __init__(self, parent, *, routes, context_store, prepared_context, raw_job):
        spec = parse_model_job(raw_job)
        if spec['prepared_sha256'] != prepared_context.sha256:
            raise ValueError('Initial job and selected preparation differ.')
        super().__init__(parent, padding=12)
        self.controller = ReviewedModelJob(routes, context_store, prepared_context)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='aurora-model-job-ui')
        self.pending = None
        self.closed = False
        self.close_requested = False
        self.on_closed = None
        self.generation = 0
        self.review_sha256 = None
        self.suppress_output = False
        self.cleanup_future = None
        self.fields = {}
        self.inputs = []
        self.status = tk.StringVar(value='Nothing submitted. Review the exact input and job, then Preview.')
        ttk.Label(self, text='One model job', font=('Segoe UI',16,'bold')).pack(anchor='w')
        self._label('Run sends one request on the existing subscription binding. No tools, automatic retry or billing fallback.')
        context = prepared_context.evidence()
        self._label('Frozen model: '+context['model']+' · Source: '+context['source']['handle']['source_id'])
        self._label('Changing the selected source/model requires a new preparation. This window never signs in or selects a new account.')
        form = FlowBar(self)
        form.pack(fill='x', pady=6)
        for key, label in [('job_id','Job ID'),('sender_id','Sender ID'),('agent_id','Agent ID'),
                           ('task_id','Task ID'),('request_id','Request ID'),('expected_revision','Route revision'),
                           ('timeout_seconds','Timeout seconds'),('max_receipt_bytes','Receipt byte limit'),
                           ('catalogue_policy','Catalogue policy')]:
            frame = ttk.Frame(form, padding=(0,0,10,6))
            ttk.Label(frame,text=label).pack(anchor='w')
            var = self.fields[key] = tk.StringVar(value=str(spec[key]))
            if key == 'catalogue_policy':
                entry = ttk.Combobox(frame,textvariable=var,values=('legacy','bounded'),state='readonly',width=22)
            else:
                entry = ttk.Entry(frame,textvariable=var,width=24)
            entry.pack(fill='x');self.inputs.append(entry);form.add(frame)
        bar = FlowBar(self);bar.pack(fill='x',pady=6)
        self.preview_button = ttk.Button(bar,text='Preview job',command=self.preview);bar.add(self.preview_button)
        self.run_button = ttk.Button(bar,text='Run reviewed job',command=self.run);bar.add(self.run_button)
        self.cancel_button = ttk.Button(bar,text='Cancel work',command=self.cancel);bar.add(self.cancel_button)
        self._label(variable=self.status)
        book = self.notebook = ttk.Notebook(self);book.pack(fill='both',expand=True,pady=(6,0))
        self.detail = TranscriptDetail(book,readable_formatter=model_job_review_text)
        self.input_detail = ModelJobInputDetail(book)
        self.output_detail = TranscriptDetail(book,readable_formatter=lambda v:v.get('text','No answer available.'))
        for pane,label in [(self.detail,'Review / receipt'),(self.input_detail,'Exact input'),(self.output_detail,'Answer')]:
            book.add(pane,text=label)
        self.detail.show({});self.input_detail.show(dict(text=prepared_context.input_text));self.output_detail.show({})
        self.traces = [(var,var.trace_add('write',lambda *_:self.changed())) for var in self.fields.values()]
        self.bind('<Destroy>',lambda event:self.close() if event.widget is self else None,add='+')
        self.after_id = self.after(60,self.poll)
        self.controls()

    def _label(self,text=None,variable=None):
        label=ttk.Label(self,text=text,textvariable=variable);label.pack(fill='x',pady=3)
        label.bind('<Configure>',lambda event:label.configure(wraplength=max(120,event.width-8)))
        return label

    def changed(self):
        if self.closed:return
        self.generation += 1;self.review_sha256 = None;self.controller.invalidate()
        self.output_detail.show({})
        self.status.set('Draft changed; previous evidence does not authorize Run. Preview again after pending work drains.')
        self.controls()

    def raw_job(self):
        value={key:var.get() for key,var in self.fields.items()}
        for key in ('expected_revision','max_receipt_bytes'):value[key]=int(value[key])
        value['timeout_seconds']=float(value['timeout_seconds'])
        value.update(schema=SCHEMA,prepared_sha256=self.controller.prepared.sha256)
        raw=json.dumps(value,allow_nan=False).encode('utf-8')
        parse_model_job(raw)
        return raw

    def controls(self):
        idle=not self.closed and not self.close_requested and self.pending is None
        for widget in self.inputs:
            widget.configure(state=('readonly' if isinstance(widget,ttk.Combobox) else 'normal') if idle else 'disabled')
        self.preview_button.configure(state='normal' if idle else 'disabled')
        self.run_button.configure(state='normal' if idle and self.review_sha256 else 'disabled')
        self.cancel_button.configure(state='normal' if not self.closed and (self.pending is not None or self.review_sha256) else 'disabled')

    def launch(self,kind,function,*args):
        if self.closed or self.close_requested or self.pending is not None:return
        self.pending_kind=kind;self.pending_generation=self.generation
        self.pending=self.executor.submit(_model_job_operation,function,*args)
        self.status.set('Checking frozen source and local route metadata; no provider call.' if kind=='preview' else
                        'Running one explicit request. Cancel remains available; no automatic retry.')
        self.controls()

    def preview(self):
        if self.closed or self.close_requested or self.pending is not None:return
        self.changed()
        try:raw=self.raw_job()
        except (ValueError,TypeError,UnicodeError):
            self.detail.show(dict(error_type='Invalid job fields'))
            self.status.set('Invalid fields. Check IDs, revision, finite timeout and receipt limit; nothing submitted.')
            return
        self.launch('preview',self.controller.preview,raw)

    def run(self):
        if self.closed or self.close_requested or self.pending is not None or not self.review_sha256:return
        token=self.review_sha256;self.review_sha256=None;self.suppress_output=False;self.output_detail.show({})
        self.launch('run',self.controller.run,token)

    def cancel(self):
        if self.closed or (self.pending is None and not self.review_sha256):return
        self.review_sha256=None;self.controller.cancel()
        if self.pending is not None and self.pending_kind=='run':self.suppress_output=True
        if self.pending is None:
            self.status.set('Review discarded. Run is disabled; Preview again to review a job.')
        elif self.pending_kind=='preview':
            self.status.set('Preview cancellation requested. Waiting for local review to drain; nothing was submitted by preview.')
        else:
            self.status.set('Cancellation requested. Waiting for owned work to drain; remote completion may remain uncertain.')
        self.controls()

    def poll(self):
        if self.closed:return
        if self.pending is not None and self.pending.done():
            result=self.pending.result();self.pending=None
            if self.pending_generation==self.generation and not self.close_requested:
                if result['ok']:
                    value=result['value']
                    if self.pending_kind=='preview':
                        # Cancel may arrive after publication but before this poll.
                        current=self.controller.snapshot()['review']
                        if current and current['review_sha256']==value['review_sha256']:
                            self.review_sha256=value['review_sha256'];self.detail.show(value)
                            self.status.set('Preview ready. Inspect Exact input and route/budgets before Run; access is not yet verified.')
                        else:self.status.set('Preview cancelled or invalidated; nothing submitted.')
                    else:
                        self.detail.show(value['summary'])
                        self.output_detail.show(dict(text=value['output_text']) if value['output_text'] is not None and not self.suppress_output else {})
                        self.status.set('Recorded outcome: '+value['summary']['status']+'. '+
                            ('Answer hidden after cancellation. ' if self.suppress_output else '')+'No automatic retry or context insertion.')
                else:
                    self.review_sha256=None;self.detail.show(result);self.output_detail.show({})
                    self.status.set('Operation failed: '+result['error_type']+'. Inspect evidence; no automatic retry.')
        if self.close_requested and self.pending is None:
            callback=self.on_closed
            self.close()
            if callback:callback()
            return
        self.controls();self.after_id=self.after(80,self.poll)

    def request_close(self,callback):
        if self.closed:return
        self.close_requested=True;self.on_closed=callback;self.controller.close();self.review_sha256=None
        self.status.set('Closing after owned work drains. Shared route owner remains available.')
        self.controls()

    def close(self):
        if self.closed:return
        self.closed=True;self.controller.close()
        try:
            self.status.set('Job view closed; owned work is cancelling/draining. Existing receipts remain; no automatic retry.')
            self.controls()
        except tk.TclError:pass  # Parent destruction may have removed controls already.
        try:self.after_cancel(self.after_id)
        except tk.TclError:pass
        for var,trace in self.traces:var.trace_remove('write',trace)
        self.cleanup_future=self.executor.submit(self.controller.close)
        self.executor.shutdown(wait=False)


def open_model_job(app, *, routes, context_store, prepared_context, raw_job):
    """Explicit injected window; opening does not discover, prepare or submit."""
    identity=(id(routes),id(context_store),prepared_context.sha256,bytes(raw_job))
    existing=getattr(app,'_model_job_window',None)
    if existing is not None and existing.winfo_exists():
        if existing.job_identity!=identity:
            raise ValueError('Close the existing model-job window before selecting different inputs.')
        existing.lift();return existing
    # Validate the initial job before creating any widget or executor.
    spec=parse_model_job(raw_job)
    if spec['prepared_sha256']!=prepared_context.sha256:raise ValueError('Preparation differs from initial job.')
    window=tk.Toplevel(app);window.title('Aurora · One model job')
    fit_popout_window(window,880,780,app)
    viewport=FocusViewport(window,padding=0);viewport.pack(fill='both',expand=True)
    pane=ModelJobPane(viewport.inner,routes=routes,context_store=context_store,prepared_context=prepared_context,raw_job=raw_job)
    pane.pack(fill='both',expand=True);window.pane=pane;window.viewport=viewport;window.job_identity=identity
    app._model_job_window=window
    window.protocol('WM_DELETE_WINDOW',lambda:pane.request_close(window.destroy))
    window.bind('<Escape>',lambda event:pane.request_close(window.destroy))
    def wheel(event):
        if viewport.contains(event.widget) and not isinstance(event.widget,tk.Text) and event.delta:
            viewport.canvas.yview_scroll(-int(event.delta/120) or (-1 if event.delta>0 else 1),'units');return 'break'
    window.bind('<MouseWheel>',wheel,add='+')
    return window
