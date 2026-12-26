"""Explicit GUI client of ScratchStore; no independent deletion or replay authority."""
from concurrent.futures import ThreadPoolExecutor
import json
import re
import threading
import time
import tkinter as tk
from tkinter import ttk

from aurora_panel_layout import FlowBar, FocusViewport, fit_popout_window
from aurora_worker_scratch import ScratchStore

PREVIEW_SECONDS = 60


def eligibility(view):
    if view.get('phase') == 'cleaned' and not view.get('reasons'): return 'Already cleaned'
    if view.get('can_remove'): return 'Eligible for preview'
    return 'Blocked'


class ScratchRecoveryPane(ttk.Frame):
    def __init__(self, master, *, root=None):
        super().__init__(master, padding=12)
        self.store = ScratchStore(root)
        self.cancel = threading.Event()
        self.reader = ScratchStore(self.store.root, cancel_event=self.cancel)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='aurora-scratch-inspect')
        self.pending = None; self.request = None; self.closing = False
        self.rows = {}; self.generation = 0; self.candidate = None; self.expires = 0
        self.confirmed = tk.BooleanVar(value=False)
        self.status = tk.StringVar(value='No records loaded. Refresh records to inspect this location.')
        self.operation_status = tk.StringVar(value='Temporary browser files only. Ownership records remain; no task is restarted.')
        ttk.Label(self, text='Worker storage recovery', font=('Segoe UI',16,'bold')).pack(anchor='w')
        self.label('Location: '+str(self.store.root))
        bar=FlowBar(self);bar.pack(fill='x',pady=6)
        self.refresh_button=ttk.Button(bar,text='Refresh records',command=self.refresh)
        self.preview_button=ttk.Button(bar,text='Preview selected',command=self.preview)
        self.apply_button=ttk.Button(bar,text='Apply cleanup',command=self.apply)
        for button in (self.refresh_button,self.preview_button,self.apply_button):bar.add(button)
        self.ack=ttk.Checkbutton(self,text='I reviewed the selected path',variable=self.confirmed,command=self.controls)
        self.ack.pack(anchor='w',pady=(0,4))
        self.label(variable=self.status);self.label(variable=self.operation_status)
        table=ttk.Frame(self);table.pack(fill='x',pady=8)
        self.tree=ttk.Treeview(table,columns=('phase','eligibility'),height=5,selectmode='browse')
        for column,title,width in [('#0','Record',120),('phase','Phase',120),('eligibility','Last inspection',145)]:
            self.tree.heading(column,text=title);self.tree.column(column,width=width,minwidth=70,stretch=True)
        scroll=ttk.Scrollbar(table,command=self.tree.yview);self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');self.tree.pack(fill='x',expand=True)
        self.tree.bind('<<TreeviewSelect>>',self.selection_changed)
        self.label('Selected evidence · full identity, path, version and blocked reasons')
        box=ttk.Frame(self);box.pack(fill='both',expand=True)
        self.detail=tk.Text(box,height=13,width=32,wrap='word',state='disabled')
        scrollbar=ttk.Scrollbar(box,command=self.detail.yview);self.detail.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right',fill='y');self.detail.pack(fill='both',expand=True)
        self.detail.bind('<Tab>',lambda event:self.focus_next(False))
        self.detail.bind('<Shift-Tab>',lambda event:self.focus_next(True))
        self.detail.bind('<ISO_Left_Tab>',lambda event:self.focus_next(True))
        self.bind('<Destroy>',lambda event:self.close() if event.widget is self else None,add='+')
        self._after=self.after(100,self.poll);self.controls()

    def label(self, text=None, variable=None):
        widget=ttk.Label(self,text=text,textvariable=variable)
        widget.pack(fill='x',pady=2)
        widget.bind('<Configure>',lambda event:widget.configure(wraplength=max(120,event.width-8)))
        return widget

    def focus_next(self, backwards):
        (self.detail.tk_focusPrev() if backwards else self.detail.tk_focusNext()).focus_set()
        return 'break'

    def selected(self):
        rows=self.tree.selection()
        return rows[0] if rows else None

    def show(self, value):
        self.detail.configure(state='normal');self.detail.delete('1.0','end')
        self.detail.insert('1.0',json.dumps(value,indent=2,ensure_ascii=False));self.detail.configure(state='disabled')

    def invalidate(self):
        self.candidate=None;self.confirmed.set(False);self.expires=0

    def selection_changed(self, event=None):
        self.generation+=1;self.invalidate()
        record_id=self.selected()
        if record_id in self.rows:
            self.show(self.rows[record_id])
            self.status.set('Listed snapshot only. Preview selected to check current ownership; selection never enables cleanup.')
        self.controls()

    def controls(self):
        busy=self.pending is not None or self.closing
        usable=self.candidate is not None and self.candidate['id']==self.selected() and time.monotonic()<self.expires
        self.refresh_button.configure(state='disabled' if busy else 'normal')
        self.preview_button.configure(state='normal' if not busy and self.selected() in self.rows else 'disabled')
        self.ack.configure(state='normal' if usable and not busy else 'disabled')
        self.apply_button.configure(state='normal' if usable and self.confirmed.get() and not busy else 'disabled')

    def submit(self, op, record_id=None, version=None):
        if self.pending is not None or self.closing:return
        self.invalidate()
        self.request=(op,record_id,self.generation)
        self.status.set('Reading owned storage…' if op!='apply' else 'Cleanup in progress for '+record_id+'. Closing does not undo an operation already started.')
        self.pending=self.executor.submit(self.work,op,record_id,version);self.controls()

    def work(self, op, record_id, version):
        if self.cancel.is_set():raise RuntimeError('Window closed before work started')
        if op=='list':return self.reader.list_records(limit=30)
        if op=='preview':return self.reader.preview(record_id)
        # Once explicit cleanup starts it finishes through the shared service.
        # Closing the viewer never substitutes a destructive cancellation path.
        return self.store.recover(record_id,version)

    def refresh(self):self.submit('list')
    def preview(self):
        if self.selected() in self.rows:self.submit('preview',self.selected())

    def apply(self):
        candidate=self.candidate
        if (not candidate or candidate['id']!=self.selected() or not self.confirmed.get()
                or time.monotonic()>=self.expires or self.pending is not None or self.closing):
            self.invalidate();self.controls();return
        self.submit('apply',candidate['id'],candidate['version'])

    def poll(self):
        if self.closing:return
        if self.candidate is not None and time.monotonic()>=self.expires:
            self.invalidate();self.status.set('Preview expired. Preview selected again before cleanup.')
        if self.pending is not None and self.pending.done():
            op,record_id,generation=self.request
            try:
                result=self.pending.result()
                if op=='list':
                    self.rows={row['id']:row for row in result['records']}
                    self.tree.delete(*self.tree.get_children())
                    for key,row in self.rows.items():self.tree.insert('','end',iid=key,text=key[:12],values=(row.get('phase','unknown'),eligibility(row)))
                    self.status.set(f"{len(self.rows)} recorded entries. "+('More omitted by inspection bounds; use the CLI with an exact ID.' if result['omitted'] else 'Select a row, then Preview selected.'))
                    if not self.rows:self.show({'records':[],'note':'No tracked records here. Legacy storage is not adopted or swept.'})
                elif op=='preview':
                    if generation!=self.generation or record_id!=self.selected():
                        self.status.set('Selection changed while reading; returned preview discarded. Preview the current selection.')
                    else:
                        if (result.get('id')!=record_id or result.get('path')!=str(self.store.paths(record_id)[1])
                                or not re.fullmatch('[0-9a-f]{64}',str(result.get('version','')))
                                or type(result.get('can_remove')) is not bool or result.get('task_replay') is not False
                                or result.get('action')!='remove_owned_scratch_only'):
                            raise ValueError('Preview identity or contract mismatch')
                        self.show(result)
                        if result['can_remove'] and result['phase']!='cleaned':
                            self.candidate=result;self.expires=time.monotonic()+PREVIEW_SECONDS
                            self.status.set('Eligible snapshot. Review the exact path below, check the acknowledgement, then Apply cleanup. Expires in 60s; Apply rechecks.')
                        else:
                            reasons=result.get('reasons',[])
                            self.status.set('Already cleaned; nothing to remove.' if result['phase']=='cleaned' and not reasons else
                                            'Cleanup blocked: '+('; '.join(reasons) or result.get('error','ownership unavailable')).replace('_',' '))
                else:
                    self.show(result)
                    self.operation_status.set('Confirmed '+result['status']+' · record '+record_id+'. Ownership record retained; no task restarted.')
                    self.status.set('Result belongs to the submitted record. Refresh records to update the list.')
                    if record_id in self.rows:self.tree.item(record_id,values=('cleaned','Confirmed receipt'))
            except Exception as error:
                self.invalidate()
                self.status.set('Could not confirm '+op+': '+str(error)+'. Preview again; no automatic retry.')
                if op=='apply':self.operation_status.set('Cleanup not confirmed for '+record_id+'. Inspect retained phase/evidence before retrying.')
            finally:self.pending=None;self.request=None
        self.controls();self._after=self.after(100,self.poll)

    def close(self):
        if self.closing:return
        self.closing=True;self.cancel.set();self.invalidate();self.after_cancel(self._after)
        self.executor.shutdown(wait=False,cancel_futures=True)


def open_scratch_recovery(app, *, root=None):
    existing=getattr(app,'_scratch_recovery_window',None)
    if existing is not None and existing.winfo_exists():existing.lift();return existing
    window=tk.Toplevel(app);app._scratch_recovery_window=window
    window.title('Aurora · Worker storage recovery')
    fit_popout_window(window,780,680,app)
    viewport=FocusViewport(window,padding=0);viewport.pack(fill='both',expand=True)
    pane=ScratchRecoveryPane(viewport.inner,root=root);pane.pack(fill='both',expand=True)
    window.pane=pane;window.viewport=viewport
    def wheel(event):
        if viewport.contains(event.widget) and not isinstance(event.widget,(tk.Text,ttk.Treeview)) and event.delta:
            viewport.canvas.yview_scroll(-int(event.delta/120) or (-1 if event.delta>0 else 1),'units');return 'break'
    window.bind('<MouseWheel>',wheel,add='+');window.bind('<Escape>',lambda event:window.destroy())
    return window
