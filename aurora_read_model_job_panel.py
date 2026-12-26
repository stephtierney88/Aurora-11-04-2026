"""Explicit saved excerpt -> preparation -> existing model-job review window."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import threading
import tkinter as tk
from tkinter import ttk

from aurora_agent_context import _integer
from aurora_agent_routes import MAX_INPUT_BYTES
from aurora_attachment_views import options_from_read
from aurora_execution_history import canonical
from aurora_model_job import parse_model_job, SCHEMA
from aurora_model_job_review import prepare_bound_read_model_job
from aurora_model_job_panel import open_model_job
from aurora_panel_layout import FlowBar, FocusViewport, fit_popout_window
from aurora_selective_read_panel import SelectiveReadDetail
from aurora_worker_admission import identifier


class ReadJobFormError(ValueError):
    def __init__(self,field,message):
        super().__init__(message);self.field=field


def parse_read_job_form(values,instruction):
    """Local form feedback using existing contracts; never authorizes a job."""
    fields=dict(values)
    for key in ('job_id','sender_id','task_id','request_id'):
        try:identifier(fields.get(key),key)
        except ValueError:
            raise ReadJobFormError(key,key.replace('_',' ').title()+
                ': use 1–100 letters/digits or . _ : -, starting with a letter/digit. IDs are not changed automatically.') from None
    if not isinstance(instruction,str) or not instruction.strip():
        raise ReadJobFormError('instruction','Enter what the model should do with this selected excerpt.')
    try:encoded=instruction.encode('utf-8')
    except UnicodeError:raise ReadJobFormError('instruction','Instruction requires valid Unicode.') from None
    if len(encoded)>8192:raise ReadJobFormError('instruction','Instruction exceeds the existing 8192-byte limit; shorten it.')
    limits={}
    for key,high in (('max_source_bytes',MAX_INPUT_BYTES),('max_request_bytes',MAX_INPUT_BYTES),('max_estimated_tokens',262144)):
        try:limits[key]=_integer(int(fields.pop(key)),1,high,key)
        except (TypeError,ValueError,KeyError):
            raise ReadJobFormError(key,key.replace('_',' ').title()+': enter an integer from 1 to '+str(high)+'.') from None
    for key,convert in (('timeout_seconds',float),('max_receipt_bytes',int)):
        try:fields[key]=convert(fields[key])
        except (TypeError,ValueError,KeyError):
            raise ReadJobFormError(key,key.replace('_',' ').title()+': enter a valid number.') from None
    # Static placeholders validate the form only; dispatch still requires the real binding.
    spec=dict(fields,schema=SCHEMA,prepared_sha256='0'*64,agent_id='form-preview',expected_revision=1)
    try:parse_model_job(canonical(spec))
    except (ValueError,TypeError) as error:
        message=str(error)
        for key in ('timeout_seconds','max_receipt_bytes'):
            if message.startswith(key+' '):raise ReadJobFormError(key,message) from None
        if fields.get('catalogue_policy') not in ('legacy','bounded'):
            raise ReadJobFormError('catalogue_policy','Select legacy or bounded catalogue policy.') from None
        raise ReadJobFormError('timeout_seconds','Check finite timeout and valid job fields.') from None
    return fields,limits


def _prepare_operation(binding, read, fields, instruction, limits, cancel):
    def check():
        if cancel.is_set():raise InterruptedError('Preparation cancelled')
    try:
        return dict(ok=True, value=prepare_bound_read_model_job(binding, read, fields,
                    instruction=instruction, check=check, **limits))
    except Exception as error:
        return dict(ok=False, error_type=type(error).__name__)


class ReadModelJobPane(ttk.Frame):
    def __init__(self,parent,*,binding,read_result):
        options_from_read(read_result)
        super().__init__(parent,padding=12)
        self.window=parent.winfo_toplevel()
        self.binding=binding;self.read_result=deepcopy(read_result);self.pending=None
        self.closed=False;self.result=None;self.generation=0;self.cancel=threading.Event()
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='aurora-read-model-job')
        self.status=tk.StringVar(value='Selected excerpt only. Enter explicit IDs and instruction, then Prepare. Nothing is sent.')
        self.fields={};self.widgets={}
        title=self._label('Prepare a model job');title.configure(font=('Segoe UI',14,'bold'))
        with binding.lock:route=deepcopy(binding.binding or {})
        self.target_text='Selected model: '+str(route.get('model','unknown'))+' · Agent: '+str(route.get('agent_id','unknown'))
        self.target_text+='\nSubscription binding: '+str(route.get('registration_alias','unknown'))+' · Route revision: '+str(route.get('revision','unknown'))
        self._label(self.target_text)
        selection=read_result['selection'];source=read_result['handle']
        self.source_text='Saved source: '+str(source['source_id'])+' · Characters '+str(selection['start'])+'–'+str(selection['end'])+' only'
        self._label(self.source_text)
        self._label('1 Prepare locally → 2 Inspect job → 3 Run one request. No automatic attachment or retry.')
        self.form_book=ttk.Notebook(self);self.form_book.pack(fill='x',pady=6)
        self.main_form=ttk.Frame(self.form_book,padding=6);self.limits_form=ttk.Frame(self.form_book,padding=6)
        self.form_book.add(self.main_form,text='Job and instruction');self.form_book.add(self.limits_form,text='Limits')
        forms={}
        for name,parent in (('job',self.main_form),('limits',self.limits_form)):
            forms[name]=FlowBar(parent);forms[name].pack(fill='x',pady=4)
        defaults={'job_id':'','sender_id':'','task_id':'','request_id':'','timeout_seconds':'30',
                  'max_receipt_bytes':'32768','catalogue_policy':'legacy','max_source_bytes':'8192',
                  'max_request_bytes':'16384','max_estimated_tokens':'4096'}
        for key,value in defaults.items():
            form=forms['job' if key in ('job_id','sender_id','task_id','request_id') else 'limits']
            group=ttk.Frame(form,padding=(0,0,8,6));ttk.Label(group,text=key.replace('_',' ').title()).pack(anchor='w')
            var=self.fields[key]=tk.StringVar(value=value)
            widget=(ttk.Combobox(group,textvariable=var,values=('legacy','bounded'),state='readonly',width=21)
                    if key=='catalogue_policy' else ttk.Entry(group,textvariable=var,width=22))
            self.widgets[key]=widget;widget.pack(fill='x');form.add(group)
        self._label('Job = this run; Sender = operator/controller; Task = objective; Request = duplicate-protection identity. Keep the same request ID when checking/retrying the same operation.',parent=self.main_form)
        self._label('Limits retain existing defaults. Token estimates are not billed usage or spending guarantees.',parent=self.limits_form)
        self._label('Instruction · Tab moves to controls; Ctrl+Tab inserts a tab.',parent=self.main_form)
        editor=ttk.Frame(self.main_form);editor.pack(fill='x',pady=4)
        editor.columnconfigure(0,weight=1)
        # Classic Text does not inherit ttk colors; follow the containing theme
        # while preserving its editable text and existing keyboard contract.
        style=ttk.Style(self)
        colors={key:value for key,value in (
            ('background',style.lookup('TEntry','fieldbackground')),
            ('foreground',style.lookup('TEntry','foreground')),
            ('insertbackground',style.lookup('TEntry','foreground')),
            ('selectbackground',style.lookup('TEntry','selectbackground')),
            ('selectforeground',style.lookup('TEntry','selectforeground')),
        ) if value}
        self.instruction=tk.Text(editor,height=4,wrap='word',**colors)
        self.instruction.grid(row=0,column=0,sticky='ew')
        self.instruction_scroll=ttk.Scrollbar(editor,command=self.instruction.yview,takefocus=False)
        self.instruction_scroll.grid(row=0,column=1,sticky='ns')
        self.instruction.configure(yscrollcommand=self.instruction_scroll.set)
        self.instruction.bind('<Tab>',lambda e:self.traverse_instruction(1))
        self.instruction.bind('<Shift-Tab>',lambda e:self.traverse_instruction(-1))
        self.instruction.bind('<ISO_Left_Tab>',lambda e:self.traverse_instruction(-1))
        self.instruction.bind('<Control-Tab>',self.insert_instruction_tab)
        self.instruction.bind('<<Modified>>',self.instruction_changed)
        bar=FlowBar(self);bar.pack(fill='x',pady=6)
        self.prepare_button=ttk.Button(bar,text='Prepare exact excerpt',command=self.prepare);bar.add(self.prepare_button)
        self.open_button=ttk.Button(bar,text='Open job review…',command=self.open_job);bar.add(self.open_button)
        self.cancel_button=ttk.Button(bar,text='Cancel preparation',command=self.cancel_work);bar.add(self.cancel_button)
        self._label(variable=self.status)
        self.detail=SelectiveReadDetail(self);self.detail.pack(fill='both',expand=True);self.detail.show(self.read_result)
        self.traces=[(v,v.trace_add('write',self.changed)) for v in self.fields.values()]
        self.bind('<Destroy>',lambda e:self.close() if e.widget is self else None,add='+')
        self.after_id=self.after(80,self.poll);self.controls()

    def _label(self,text=None,variable=None,*,parent=None):
        label=ttk.Label(parent or self,text=text,textvariable=variable,justify='left');label.pack(fill='x',pady=3)
        label.bind('<Configure>',lambda e:label.configure(wraplength=max(120,e.width-8)))
        return label

    def traverse_instruction(self,direction):
        target=self.instruction.tk_focusNext() if direction>0 else self.instruction.tk_focusPrev()
        target.focus_set();return 'break'

    def insert_instruction_tab(self,_event=None):
        self.instruction.insert('insert','\t');return 'break'

    def form_error(self,error):
        main=error.field in ('job_id','sender_id','task_id','request_id','instruction')
        self.form_book.select(self.main_form if main else self.limits_form)
        widget=self.instruction if error.field=='instruction' else self.widgets[error.field]
        widget.focus_set()
        self.status.set(str(error)+' Nothing sent.');self.controls()

    def instruction_changed(self,*_):
        if self.instruction.edit_modified():
            self.instruction.edit_modified(False);self.changed()

    def changed(self,*_):
        self.generation+=1;self.cancel.set();self.result=None
        self.status.set('Draft changed. Prepare again; any already opened job retains its separate reviewed input.')
        self.controls()

    def controls(self):
        active=not self.closed and not self.binding.closed
        idle=active and self.pending is None
        self.prepare_button.configure(state='normal' if idle else 'disabled')
        self.open_button.configure(state='normal' if idle and self.result else 'disabled')
        self.cancel_button.configure(state='normal' if self.pending is not None and not self.cancel.is_set() else 'disabled')

    def prepare(self):
        if self.closed or self.binding.closed or self.pending is not None:return
        self.result=None
        try:
            instruction=self.instruction.get('1.0','end-1c')
            fields,limits=parse_read_job_form({k:v.get() for k,v in self.fields.items()},instruction)
        except ReadJobFormError as error:
            self.form_error(error);return
        self.cancel=threading.Event();self.request_generation=self.generation
        self.pending=self.executor.submit(_prepare_operation,self.binding,deepcopy(self.read_result),fields,instruction,limits,self.cancel)
        self.status.set('Verifying this saved range and binding locally… no provider request.');self.controls()

    def open_job(self):
        if self.closed or self.binding.closed or self.pending is not None or not self.result:return
        store,prepared,raw=self.result
        try:
            window=open_model_job(self.winfo_toplevel(),routes=self.binding.owner.provider_routes,
                context_store=store,prepared_context=prepared,raw_job=raw)
            self.status.set('Job review opened. Inspect Exact input, Preview job, then explicitly Run.')
            return window
        except (ValueError,RuntimeError):
            self.status.set('Close the earlier job window or recheck the binding before opening a different job.')

    def cancel_work(self):
        self.cancel.set();self.generation+=1;self.result=None
        self.status.set('Preparation cancelled. An already opened job has its own Cancel control.');self.controls()

    def poll(self):
        if self.closed:return
        if self.pending is not None and self.pending.done():
            outcome=self.pending.result();self.pending=None
            if self.cancel.is_set() or self.request_generation!=self.generation or self.binding.closed:
                self.status.set('Preparation discarded after cancellation, edit or binding closure.')
            elif outcome['ok']:
                self.result=outcome['value'];self.status.set('Prepared exact excerpt. Open job review to inspect input; nothing sent.')
            else:self.status.set('Preparation rejected: '+outcome['error_type']+'. Recheck source/version, binding, IDs and limits; no automatic reload.')
        self.controls();self.after_id=self.after(80,self.poll)

    def close(self):
        if self.closed:return
        self.closed=True;self.cancel.set();self.after_cancel(self.after_id)
        try:
            self.status.set('Preparation closed; owned work is cancelling/draining. Close this view to select a new binding.')
            self.controls()
        except tk.TclError:pass  # Destruction may already have removed child widgets.
        for var,trace in self.traces:var.trace_remove('write',trace)
        window=getattr(self.window,'_model_job_window',None)
        # Keep the controller/store alive until its own thread has drained.
        future=None
        if window is not None:
            window.pane.close();future=window.pane.cleanup_future
        self.cleanup_future=self.executor.submit(lambda:future.result() if future else None)
        self.executor.shutdown(wait=False)


def open_read_model_job(binding_window, read_result):
    """Opening freezes already inspected content, never reads or sends a source."""
    options=options_from_read(read_result)
    pane=binding_window.pane;binding=pane.service
    if pane.closed or binding.closed or pane.pending is not None or binding.owner is None:
        raise ValueError('Select an active local registration binding first.')
    identity=(id(binding.owner),options)
    existing=getattr(binding_window,'_read_model_job_window',None)
    if existing is not None and existing.winfo_exists():
        if existing.selection_identity!=identity:raise ValueError('Close the earlier excerpt/job view before changing sources.')
        existing.lift();return existing
    window=tk.Toplevel(binding_window);window.title('Aurora · Prepare selected excerpt')
    fit_popout_window(window,900,800,binding_window)
    viewport=FocusViewport(window,padding=0);viewport.pack(fill='both',expand=True)
    child=ReadModelJobPane(viewport.inner,binding=binding,read_result=read_result);child.pack(fill='both',expand=True)
    window.pane=child;window.viewport=viewport;window.selection_identity=identity
    binding_window._read_model_job_window=window
    pane.job_preparations=[p for p in pane.job_preparations if not p.closed or not p.cleanup_future.done()]
    pane.job_preparations.append(child)
    window.bind('<Escape>',lambda e:window.destroy())
    def wheel(event):
        if viewport.contains(event.widget) and not isinstance(event.widget,tk.Text) and event.delta:
            viewport.canvas.yview_scroll(-int(event.delta/120) or (-1 if event.delta>0 else 1),'units')
            return 'break'
    window.bind('<MouseWheel>',wheel,add='+')
    return window


def open_read_model_job_for_app(app, read_result):
    """Use only the explicitly opened setup/binding; never pick a default account."""
    setup=getattr(app,'_model_setup_window',None)
    binding=getattr(setup,'_model_binding_window',None) if setup is not None and setup.winfo_exists() else None
    if binding is None or not binding.winfo_exists():
        raise ValueError('Open Agents → Model setup → Binding controls and bind a registration first.')
    return open_read_model_job(binding,read_result)
