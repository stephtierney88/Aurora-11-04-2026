"""Explicit direct-tool window; IO/work/draining stays off Tk's event thread."""
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import filedialog,messagebox,ttk

from aurora_direct_session import ReviewedDirectSession,DirectSessionError,direct_session_text
from aurora_panel_layout import FlowBar,FocusViewport,fit_popout_window
from aurora_transcript_detail import TranscriptDetail


def _direct_operation(function,*args,**kwargs):
    try:return dict(ok=True,value=function(*args,**kwargs))
    except DirectSessionError as error:return dict(ok=False,message=str(error))
    except Exception:
        return dict(ok=False,message='Operation could not complete. Check file schemas, selected policy and receipt-folder ownership. Existing evidence is preserved; no automatic retry.')


class DirectToolsPane(ttk.Frame):
    def __init__(self,parent,*,reserved_roots=()):
        super().__init__(parent,padding=12)
        self.service=ReviewedDirectSession(reserved_roots=reserved_roots)
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='aurora-direct-panel')
        self.pending=None;self.closed=False;self.reviewed=None;self.active=False;self.has_result=False
        self.output=None;self.generation=0
        self.fields={k:tk.StringVar() for k in ('binding','state_root','request')}
        self.disk_only=tk.BooleanVar(value=False)
        self.status=tk.StringVar(value='No session. Choose files and review; nothing starts automatically.')
        self.scope=tk.StringVar(value='Effective policy: none · model access: not connected')
        ttk.Label(self,text='Direct file / Python tools',font=('Segoe UI',16,'bold')).pack(anchor='w')
        self._label('Review → Open session → Run reviewed request. These tools use files/process pipes, not typing. '
                    'Selected programs are not sandboxed. Closing requests cancellation; receipts remain.')
        self.entries={};self.choices={}
        for key,label in [('binding','Operator policy JSON'),('state_root','Dedicated receipt folder'),('request','Request JSON')]:
            self._label(label)
            row=ttk.Frame(self);row.pack(fill='x',pady=(2,6))
            entry=ttk.Entry(row,textvariable=self.fields[key]);entry.pack(side='left',fill='x',expand=True)
            button=ttk.Button(row,text='Choose…',command=lambda k=key:self.choose(k));button.pack(side='right',padx=(6,0))
            self.entries[key]=entry;self.choices[key]=button
        self.disk_toggle=ttk.Checkbutton(self,text='Authorize disk-only writes',variable=self.disk_only)
        self.disk_toggle.pack(anchor='w',pady=4)
        self._label('Off: writes require editor-state verification. On: explicitly allow disk writes without saving editor buffers.')
        self._label(variable=self.scope)
        bar=FlowBar(self);bar.pack(fill='x',pady=6)
        self.buttons={}
        for key,label,command in [('review','Review selection',self.review),('open','Open session',self.open),
            ('run','Run reviewed request',self.run),('cancel','Cancel work',self.cancel),
            ('inspect','Inspect last receipt',self.inspect),('release','Close session',self.release)]:
            button=ttk.Button(bar,text=label,command=command);bar.add(button);self.buttons[key]=button
        self._label(variable=self.status)
        pages=FlowBar(self);pages.pack(fill='x',pady=4)
        self.last_result=ttk.Button(pages,text='Show last result',command=lambda:self.launch('result',self.service.result_view));pages.add(self.last_result)
        self.previous=ttk.Button(pages,text='Previous output',command=lambda:self.page(-1));pages.add(self.previous)
        self.next=ttk.Button(pages,text='Next output',command=lambda:self.page(1));pages.add(self.next)
        self.detail=TranscriptDetail(self,readable_formatter=direct_session_text)
        self.detail.pack(fill='both',expand=True,pady=(6,0));self.detail.show({})
        self.traces=[(v,v.trace_add('write',self.changed)) for v in (*self.fields.values(),self.disk_only)]
        self.bind('<Destroy>',lambda e:self.close() if e.widget is self else None,add='+')
        self._after=self.after(60,self.poll);self.controls()

    def _label(self,text=None,variable=None):
        label=ttk.Label(self,text=text,textvariable=variable,justify='left');label.pack(fill='x',pady=(2,0))
        label.bind('<Configure>',lambda e:label.configure(wraplength=max(120,e.width-8)))

    def choose(self,key):
        if self.closed or self.pending is not None:return
        path=(filedialog.askdirectory(parent=self.winfo_toplevel(),title='Choose dedicated receipt folder') if key=='state_root'
              else filedialog.askopenfilename(parent=self.winfo_toplevel(),title='Choose '+key+' JSON',filetypes=[('JSON','*.json'),('All files','*')]))
        if path:self.fields[key].set(path)

    def changed(self,*_):
        self.generation+=1;self.service.invalidate();self.reviewed=None
        self.status.set('Selection changed. Review again.'+(' The open policy stays unchanged until Close session.' if self.active else ' No session is open.'))
        self.controls()

    def controls(self):
        idle=self.pending is None and not self.closed
        for key in self.entries:
            enabled=idle and (not self.active or key=='request')
            for widget in (self.entries[key],self.choices[key]):widget.configure(state='normal' if enabled else 'disabled')
        self.disk_toggle.configure(state='normal' if idle and not self.active else 'disabled')
        enabled=dict(review=idle and all(v.get() for v in self.fields.values()),
            open=idle and not self.active and self.reviewed is not None,
            run=idle and self.active and self.reviewed is not None,
            cancel=self.pending is not None and not self.service.cancel.is_set(),
            inspect=idle and self.active and self.has_result,release=idle and self.active)
        for key,button in self.buttons.items():button.configure(state='normal' if enabled[key] else 'disabled')
        self.last_result.configure(state='normal' if idle and self.active and self.has_result else 'disabled')
        self.previous.configure(state='normal' if idle and self.output and self.output['offset']>0 else 'disabled')
        self.next.configure(state='normal' if idle and self.output and self.output['remaining_bytes']>0 else 'disabled')

    def launch(self,kind,function,*args):
        if self.closed or self.pending is not None:return
        self.kind=kind;self.request_generation=self.generation
        self.pending=self.executor.submit(_direct_operation,function,*args,generation=self.service.ticket())
        self.status.set({'run':'Executing reviewed request… Cancel work remains available.',
                         'open':'Opening selected session… no request is executed.'}.get(kind,'Reading selected local evidence…'))
        self.controls()

    def review(self):
        options={k:v.get() for k,v in self.fields.items()};options['disk_only_writes']=self.disk_only.get()
        self.launch('review',self.service.review,options)

    def open(self):
        if self.reviewed:self.launch('open',self.service.open,self.reviewed['selection_sha256'])

    def run(self):
        if self.reviewed:
            selected=self.reviewed['selection_sha256'];self.reviewed=None
            self.launch('run',self.service.run,selected)

    def inspect(self):self.launch('inspect',self.service.inspect)
    def release(self):self.launch('release',self.service.release)

    def cancel(self):
        self.service.invalidate();self.reviewed=None
        self.status.set('Cancellation requested; waiting for cleanup and receipt evidence.');self.controls()

    def page(self,direction):
        if self.output:
            offset=max(0,self.output['offset']-8192) if direction<0 else self.output['end']
            self.launch('page',self.service.output_page,self.output['sha256'],offset)

    def poll(self):
        if self.closed:return
        if self.pending is not None and self.pending.done():
            response=self.pending.result();self.pending=None
            state=self.service.state();self.active=state['open']
            policy=state['policy']
            self.scope.set((f"Effective: {policy['binding']['agent_id']} · {policy['binding']['mode']} · {policy['binding']['workspace_root']}"
                            if policy else 'Effective policy: none')+' · model access: not connected')
            if not response['ok']:
                self.reviewed=None;self.status.set(response['message'])
            else:
                value=response['value']
                if self.kind=='review' and self.request_generation==self.generation:self.reviewed=value
                if self.kind in ('run','result'):self.has_result=True;self.output=value['output']
                if self.kind=='page':self.output=value['output']
                if self.kind=='release':self.reviewed=None;self.output=None;self.has_result=False
                self.detail.show(value)
                self.status.set({'review':'Review ready. Open session selects policy; Run is separate.',
                    'open':'Session open. No request executed. Run the reviewed request when ready.',
                    'run':'Result below. Check durable status and delivery; review again before another run. Duplicates never execute again.',
                    'release':'Session closed. Historical receipts retained; output is no longer held.',
                    'inspect':'Historical evidence only; no replay or output restoration.',
                    'result':'Retained result from this session; no execution or source read.',
                    'page':'Retained output page; this does not read the source again.'}[self.kind])
        self.controls();self._after=self.after(60,self.poll)

    def close(self):
        if self.closed:return
        self.closed=True;self.service.request_close();self.after_cancel(self._after)
        for variable,trace in self.traces:variable.trace_remove('write',trace)
        # Queue behind the active worker; callback captures the service, never Tk.
        self.cleanup_future=self.executor.submit(self.service.close)
        self.executor.shutdown(wait=False)


def open_direct_tools(app,*,reserved_roots=()):
    existing=getattr(app,'_direct_tools_window',None)
    if existing is not None and existing.winfo_exists():existing.lift();return existing
    if existing is not None and hasattr(existing.pane,'cleanup_future') and not existing.pane.cleanup_future.done():
        messagebox.showinfo('Direct tools closing','Previous direct session is still draining. Wait before reopening.',parent=app)
        return None
    if existing is not None and hasattr(existing.pane,'cleanup_future'):
        try:existing.pane.cleanup_future.result()
        except Exception:
            messagebox.showerror('Direct tools cleanup','Previous session cleanup could not be confirmed. Inspect its receipt folder and owned work before reopening.',parent=app)
            return None
    window=tk.Toplevel(app);window.title('Aurora · Direct file / Python tools')
    fit_popout_window(window,860,780,app)
    viewport=FocusViewport(window,padding=0);viewport.pack(fill='both',expand=True)
    pane=DirectToolsPane(viewport.inner,reserved_roots=reserved_roots);pane.pack(fill='both',expand=True)
    window.pane=pane;window.viewport=viewport;app._direct_tools_window=window
    window.bind('<Escape>',lambda _e:window.destroy())
    def wheel(event):
        if viewport.contains(event.widget) and not isinstance(event.widget,tk.Text) and event.delta:
            viewport.canvas.yview_scroll(-int(event.delta/120) or (-1 if event.delta>0 else 1),'units');return 'break'
    window.bind('<MouseWheel>',wheel,add='+')
    return window
