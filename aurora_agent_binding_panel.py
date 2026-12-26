"""Optional one-agent offline binding controls; existing lab Start is unchanged."""
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import filedialog, ttk

from aurora_agent_binding_review import ReviewedOfflineBinding, binding_review_text, binding_status_text
from aurora_panel_layout import FlowBar, FocusViewport, fit_popout_window
from aurora_transcript_detail import TranscriptDetail


class AgentBindingPane(ttk.Frame):
    def __init__(self, parent, *, reserved_roots=()):
        super().__init__(parent,padding=12)
        self.controller=ReviewedOfflineBinding(reserved_roots=reserved_roots)
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='aurora-binding-ui')
        self.stop_executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='aurora-binding-stop')
        self.pending=None;self.stop_pending=None;self.generation=0;self.reviewed=False
        self.active=False;self.stopping=False;self.closed=False;self.close_requested=False;self.on_closed=None
        self.last_error=None
        self.path=tk.StringVar();self.parent_path=tk.StringVar();self.human_text=tk.StringVar(value='Human fixture text')
        self.status=tk.StringVar(value='Choose an offline manifest and a metadata parent folder. Review before Start.')
        ttk.Label(self,text='Bind an offline agent',font=('Segoe UI',16,'bold')).pack(anchor='w')
        self._label('Fixed synthetic worker only · no AI, website, billing or host mouse/keyboard input.')
        self.inputs=[]
        for label,var,callback in [('Manifest JSON',self.path,self.choose_manifest),('Metadata parent folder',self.parent_path,self.choose_parent)]:
            ttk.Label(self,text=label).pack(anchor='w',pady=(8,0))
            row=ttk.Frame(self);row.pack(fill='x')
            entry=ttk.Entry(row,textvariable=var);entry.pack(side='left',fill='x',expand=True)
            button=ttk.Button(row,text='Choose…',command=callback);button.pack(side='right',padx=(6,0))
            self.inputs += [entry,button]
        self._label('The selected parent will contain agent-registry and worker-admission. Private state comes from the manifest.')
        bar=FlowBar(self);bar.pack(fill='x',pady=8);self.buttons={}
        for key,label,callback in [('review','Review setup',self.review),('start','Start reviewed agent',self.start),
                ('watch','Watch',lambda:self.action('watch')),('take','Take control',lambda:self.action('take_control')),
                ('release','Release to agent',lambda:self.action('release')),('stop','Stop / cancel',self.stop)]:
            self.buttons[key]=ttk.Button(bar,text=label,command=callback);bar.add(self.buttons[key])
        self._label(variable=self.status)
        actions=FlowBar(self);actions.pack(fill='x',pady=8)
        self.step=ttk.Button(actions,text='Agent step +1',command=lambda:self.action('act',actor='agent',payload={'action':'increment'}));actions.add(self.step)
        self.text_entry=ttk.Entry(actions,textvariable=self.human_text,width=24);actions.add(self.text_entry)
        self.set_text=ttk.Button(actions,text='Set human text',command=lambda:self.action('act',payload={'action':'set_text','text':self.human_text.get()}));actions.add(self.set_text)
        self.detail=TranscriptDetail(self,readable_formatter=binding_review_text);self.detail.pack(fill='both',expand=True);self.detail.show({})
        self.traces=[(v,v.trace_add('write',lambda *_:self.changed())) for v in (self.path,self.parent_path)]
        self.bind('<Destroy>',lambda e:self.close() if e.widget is self else None,add='+')
        self.after_id=self.after(70,self.poll);self.controls()

    def _label(self,text=None,variable=None):
        label=ttk.Label(self,text=text,textvariable=variable);label.pack(fill='x',pady=3)
        label.bind('<Configure>',lambda e:label.configure(wraplength=max(120,e.width-8)))
        return label

    def choose_manifest(self):
        path=filedialog.askopenfilename(parent=self.winfo_toplevel(),title='Choose offline agent manifest',filetypes=[('JSON','*.json')])
        if path:self.path.set(path)

    def choose_parent(self):
        path=filedialog.askdirectory(parent=self.winfo_toplevel(),title='Choose parent for agent registry and receipts')
        if path:self.parent_path.set(path)

    def changed(self):
        self.generation+=1;self.reviewed=False;self.controller.invalidate()
        self.status.set('Selection changed. '+('Previous evidence is historical; ' if self.detail.value else '')+'Review setup before Start.');self.controls()

    def controls(self):
        idle=self.pending is None and self.stop_pending is None and not self.stopping and not self.closed and not self.close_requested
        setup=idle and not self.active
        for widget in self.inputs:widget.configure(state='normal' if setup else 'disabled')
        conditions=dict(review=setup and bool(self.path.get() and self.parent_path.get()),start=setup and self.reviewed,
            watch=idle and self.active,take=idle and self.active,release=idle and self.active,
            stop=not self.closed and self.stop_pending is None and (self.active or self.pending is not None or self.stopping or self.close_requested))
        for key,widget in self.buttons.items():widget.configure(state='normal' if conditions[key] else 'disabled')
        for widget in (self.step,self.text_entry,self.set_text):widget.configure(state='normal' if idle and self.active else 'disabled')

    @staticmethod
    def _run(function,*args,**kwargs):
        try:return dict(ok=True,value=function(*args,**kwargs))
        except Exception as error:return dict(ok=False,error=str(error),error_type=type(error).__name__)

    def launch(self,kind,function,*args,**kwargs):
        if self.pending is not None or self.stop_pending is not None or self.closed or self.close_requested:return
        self.pending_kind=kind;self.pending_generation=self.generation
        self.pending=self.executor.submit(self._run,function,*args,**kwargs)
        self.status.set({'review':'Reviewing selected source and paths… nothing starts.','start':'Verifying source, ownership and offline startup…'}.get(kind,'Waiting for correlated offline receipt…'))
        self.controls()

    def review(self):
        if self.active or not self.path.get() or not self.parent_path.get():return
        self.last_error=None
        self.reviewed=False;self.launch('review',self.controller.inspect,self.path.get(),self.parent_path.get())

    def start(self):
        if not self.reviewed:return
        self.reviewed=False;self.launch('start',self.controller.start)

    def action(self,op,**kwargs):
        if self.active:self.launch('action',self.controller.action,op,**kwargs)

    def stop(self):
        if self.closed or self.stop_pending is not None:return
        self.generation+=1;self.reviewed=False;self.stopping=True;self.controller.invalidate()
        self.stop_pending=self.stop_executor.submit(self._run,self.controller.stop)
        self.status.set('Stopping owned worker / cancelling startup. Pending outcomes may remain uncertain.');self.controls()

    def poll(self):
        if self.closed:return
        if self.pending is not None and self.pending.done():
            result=self.pending.result();self.pending=None
            if self.pending_generation==self.generation:
                if result['ok']:
                    value=result['value'];self.detail.show(value)
                    if self.pending_kind=='review':self.reviewed=True;self.status.set('Review ready. Start creates/reopens owned storage and launches one offline worker.')
                    else:
                        self.active=not value['closed'];self.status.set(binding_status_text(value))
                else:
                    self.last_error=result['error']
                    self.status.set('Operation failed: '+self.last_error+' Previous evidence is historical; inspect or Stop.')
                    if self.pending_kind=='start':self.stop()
            elif self.stopping and self.stop_pending is None:self.stop()
        if self.stop_pending is not None and self.stop_pending.done():
            result=self.stop_pending.result();self.stop_pending=None
            if result['ok']:
                value=result['value'];self.detail.show(value);self.active=not value['closed']
                if self.pending is None and value['closed']:
                    self.stopping=False;self.status.set(('Previous operation failed: '+self.last_error+' ' if self.last_error else '')+
                        'Stopped. Evidence retained. Review setup for a fresh start; no task replay.')
                    if self.close_requested and self.on_closed:self.on_closed();return
                else:self.status.set('Stop pending: ownership is retained until calls and cleanup finish. Retry cleanup if needed.')
            else:self.status.set('Cleanup incomplete: '+result['error']+' Use Stop / cancel to retry; ownership is retained.')
        self.controls();self.after_id=self.after(80,self.poll)

    def request_close(self,callback):
        self.close_requested=True;self.on_closed=callback;self.stop()

    def close(self):
        if self.closed:return
        self.closed=True;self.controller.invalidate()
        try:self.after_cancel(self.after_id)
        except tk.TclError:pass
        for var,trace in self.traces:var.trace_remove('write',trace)
        self.stop_executor.submit(self._run,self.controller.stop)
        self.cleanup_future=self.executor.submit(self._run,self.controller.close)
        self.executor.shutdown(wait=False);self.stop_executor.shutdown(wait=False)


def open_agent_binding(app, *, reserved_roots=()):
    reserved_roots=tuple(str(path) for path in reserved_roots)
    existing=getattr(app,'_agent_binding_window',None)
    if existing is not None and existing.winfo_exists():
        if existing.pane.controller.reserved!=reserved_roots:
            raise ValueError('Reserved locations changed. Close the existing binding window before reviewing again.')
        existing.lift();return existing
    window=tk.Toplevel(app);app._agent_binding_window=window
    window.title('Aurora · Bind offline agent');fit_popout_window(window,820,760,app)
    viewport=FocusViewport(window,padding=0);viewport.pack(fill='both',expand=True)
    pane=AgentBindingPane(viewport.inner,reserved_roots=reserved_roots);pane.pack(fill='both',expand=True)
    window.pane=pane;window.viewport=viewport
    window.protocol('WM_DELETE_WINDOW',lambda:pane.request_close(window.destroy))
    window.bind('<Escape>',lambda e:pane.request_close(window.destroy))
    def wheel(event):
        if viewport.contains(event.widget) and not isinstance(event.widget,tk.Text) and event.delta:
            viewport.canvas.yview_scroll(-int(event.delta/120) or (-1 if event.delta>0 else 1),'units');return 'break'
    window.bind('<MouseWheel>',wheel,add='+')
    return window
