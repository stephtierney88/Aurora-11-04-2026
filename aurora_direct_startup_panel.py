"""Operator-only startup review pane; file validation runs off Tk."""
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import ttk,filedialog,messagebox

from aurora_direct_startup import review_startup,startup_review_text
from aurora_panel_layout import FlowBar,FocusViewport,fit_popout_window


def _review(options,reserved):
    try:return dict(selection=review_startup(options,reserved_roots=reserved))
    except Exception:
        return dict(error='Selection could not be reviewed. Check the policy JSON, existing dedicated receipt folder and ownership. No selection changed.')


class RuntimeDirectStartupPane(ttk.Frame):
    def __init__(self,parent,*,get_selected,set_selected,get_runtime,reserved_roots=()):
        super().__init__(parent,padding=12)
        self.get_selected=get_selected;self.set_selected=set_selected;self.get_runtime=get_runtime
        self.reserved=tuple(reserved_roots);self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='aurora-startup-review')
        self.pending=None;self.reviewed=None;self.closed=False;self.generation=0
        self.fields={k:tk.StringVar() for k in ('binding_path','state_root')};self.disk_only=tk.BooleanVar(value=False)
        self.status=tk.StringVar(value='Choose policy and receipt folder, then Review. This does not start Aurora.')
        self.selected=tk.StringVar();self.effective=tk.StringVar()
        ttk.Label(self,text='Runtime direct tools',font=('Segoe UI',16,'bold')).pack(anchor='w')
        self.label('Review → Use for new starts → Activate runtime. The primary Activate button starts paused. '
            'Existing runtimes and standalone Direct Tools sessions stay unchanged. Programs are not sandboxed.')
        self.entries={};self.choices={}
        for key,label in [('binding_path','Operator policy JSON'),('state_root','Dedicated receipt folder')]:
            self.label(label);row=ttk.Frame(self);row.pack(fill='x',pady=4)
            self.entries[key]=ttk.Entry(row,textvariable=self.fields[key]);self.entries[key].pack(side='left',fill='x',expand=True)
            self.choices[key]=ttk.Button(row,text='Choose…',command=lambda k=key:self.choose(k));self.choices[key].pack(side='right',padx=(6,0))
        self.toggle=ttk.Checkbutton(self,text='Authorize disk-only writes',variable=self.disk_only);self.toggle.pack(anchor='w',pady=4)
        self.label('Off by default. On explicitly allows disk writes without verifying unsaved editor buffers.')
        bar=FlowBar(self);bar.pack(fill='x',pady=6);self.buttons={}
        for key,label,action in [('review','Review selection',self.review),('apply','Use for new starts',self.apply),('clear','Clear startup selection',self.clear)]:
            button=ttk.Button(bar,text=label,command=action);bar.add(button);self.buttons[key]=button
        self.label(variable=self.status);self.label(variable=self.selected);self.label(variable=self.effective)
        box=ttk.Frame(self);box.pack(fill='both',expand=True,pady=(8,0))
        box.columnconfigure(0,weight=1);box.rowconfigure(0,weight=1)
        self.detail=tk.Text(box,wrap='word',width=1,height=16,state='disabled');self.detail.grid(row=0,column=0,sticky='nsew')
        self.detail_scroll=ttk.Scrollbar(box,orient='vertical',command=self.detail.yview)
        self.detail_scroll.grid(row=0,column=1,sticky='ns');self.detail.configure(yscrollcommand=self.detail_scroll.set)
        chosen=self.get_selected()
        if chosen:
            view=chosen.preview()
            for key,var in self.fields.items():var.set(view[key])
            self.disk_only.set(view['disk_only_writes'])
            self.detail.configure(state='normal');self.detail.insert('1.0',startup_review_text(chosen));self.detail.configure(state='disabled')
        self.traces=[(v,v.trace_add('write',self.changed)) for v in (*self.fields.values(),self.disk_only)]
        self.bind('<Destroy>',lambda e:self.close() if e.widget is self else None,add='+')
        self._after=self.after(60,self.poll);self.refresh()

    def label(self,text=None,variable=None):
        label=ttk.Label(self,text=text,textvariable=variable,justify='left');label.pack(fill='x',pady=(2,0))
        label.bind('<Configure>',lambda e:label.configure(wraplength=max(120,e.width-8)))

    def choose(self,key):
        if self.pending is not None or self.closed:return
        path=(filedialog.askdirectory(parent=self.winfo_toplevel(),title='Choose receipt folder') if key=='state_root'
            else filedialog.askopenfilename(parent=self.winfo_toplevel(),title='Choose operator policy',filetypes=[('JSON','*.json'),('All files','*')]))
        if path:self.fields[key].set(path)

    def changed(self,*_):
        self.generation+=1;self.reviewed=None
        self.status.set('Draft changed. Review again; the previously selected startup policy is unchanged.')
        self.refresh()

    def review(self):self.launch('review')
    def apply(self):
        if self.reviewed is not None:self.launch('apply')

    def launch(self,kind):
        if self.pending is not None or self.closed:return
        self.kind=kind;self.ticket_generation=self.generation;self.expected=self.reviewed.ticket if self.reviewed else None
        options={k:v.get() for k,v in self.fields.items()};options['disk_only_writes']=self.disk_only.get()
        self.pending=self.executor.submit(_review,options,self.reserved)
        self.status.set('Checking current files and receipt-folder identity…');self.refresh()

    def clear(self):
        if self.closed:return
        self.generation+=1;self.reviewed=None;self.set_selected(None)
        self.status.set('Startup selection cleared. Current runtime unchanged; future launches default to direct tools off.')
        self.refresh()

    def refresh(self):
        if self.closed:return
        idle=self.pending is None
        self.buttons['review'].configure(state='normal' if idle else 'disabled')
        self.buttons['apply'].configure(state='normal' if idle and self.reviewed else 'disabled')
        self.buttons['clear'].configure(state='normal')
        for widget in (*self.entries.values(),*self.choices.values(),self.toggle):widget.configure(state='normal' if idle else 'disabled')
        chosen=self.get_selected()
        if chosen:
            b=chosen.preview()['binding'];self.selected.set(f"For new starts: {b['agent_id']} / {b['binding_id']} · mode {b['mode']} · this panel only")
        else:self.selected.set('For new starts: no selection · direct tools off')
        state=self.get_runtime() or {};runtime=state.get('direct_tools')
        if not isinstance(runtime,dict):self.effective.set('Last exported runtime policy: unknown. Use SHOW_DIRECT_TOOLS after startup to verify.')
        else:
            self.effective.set(f"Last exported runtime policy (may be stale): {'enabled' if runtime.get('enabled') else 'off'} · "
                f"agent {runtime.get('agent_id','—')} · controller {runtime.get('controller_pid','—')} · "
                f"review match: {bool(chosen and runtime.get('startup_review_sha256')==chosen.preview()['review_sha256'])}")

    def poll(self):
        if self.closed:return
        if self.pending is not None and self.pending.done():
            response=self.pending.result();self.pending=None
            if self.ticket_generation!=self.generation:self.status.set('Outdated review discarded. Startup selection unchanged.')
            elif 'error' in response:self.reviewed=None;self.status.set(response['error'])
            else:
                selection=response['selection']
                if self.kind=='apply' and selection.ticket!=self.expected:
                    self.reviewed=None;self.status.set('Policy or receipt folder changed since review. Review again; startup selection unchanged.')
                else:
                    self.reviewed=selection
                    if self.kind=='apply':self.set_selected(selection)
                    self.status.set('Selected for new starts. Use Activate runtime; verify SHOW_DIRECT_TOOLS before enabling inference.' if self.kind=='apply'
                        else 'Review ready. Use for new starts is a separate choice; no runtime started.')
                    self.detail.configure(state='normal');self.detail.delete('1.0','end');self.detail.insert('1.0',startup_review_text(selection));self.detail.configure(state='disabled')
        self.refresh();self._after=self.after(100,self.poll)

    def close(self):
        if self.closed:return
        self.closed=True;self.generation+=1;self.after_cancel(self._after)
        for variable,trace in self.traces:variable.trace_remove('write',trace)
        if self.pending is not None:self.pending.cancel()
        self.executor.shutdown(wait=False,cancel_futures=True)


def open_runtime_direct_startup(app,*,reserved_roots=()):
    existing=getattr(app,'_runtime_direct_window',None)
    if existing is not None and existing.winfo_exists():existing.lift();return existing
    if existing is not None and existing.pane.pending is not None and not existing.pane.pending.done():
        messagebox.showinfo('Startup review closing','Previous file review is still finishing. Wait before reopening.',parent=app)
        return None
    window=tk.Toplevel(app);window.title('Aurora · Runtime direct-tool startup')
    fit_popout_window(window,840,750,app)
    viewport=FocusViewport(window,padding=0);viewport.pack(fill='both',expand=True)
    pane=RuntimeDirectStartupPane(viewport.inner,get_selected=lambda:getattr(app,'_runtime_direct_startup',None),
        set_selected=lambda selection:setattr(app,'_runtime_direct_startup',selection),get_runtime=lambda:getattr(app,'state_cache',{}),reserved_roots=reserved_roots)
    pane.pack(fill='both',expand=True);window.pane=pane;window.viewport=viewport;app._runtime_direct_window=window
    window.bind('<Escape>',lambda _e:window.destroy())
    def wheel(event):
        if viewport.contains(event.widget) and not isinstance(event.widget,tk.Text) and event.delta:
            viewport.canvas.yview_scroll(-int(event.delta/120) or (-1 if event.delta>0 else 1),'units');return 'break'
    window.bind('<MouseWheel>',wheel,add='+')
    return window
