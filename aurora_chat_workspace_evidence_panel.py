"""Bounded saved call originals; no source file access, execution or inclusion."""
from copy import deepcopy
import tkinter as tk
from tkinter import ttk
from aurora_panel_layout import FlowBar,bind_label_wrap

PARTS={'Response':'response_reference','Call':'call_reference','Result':'result_reference'}

class WorkspaceCallOriginals(tk.Toplevel):
    def __init__(self,composer,row,view):
        super().__init__(composer);self.c=composer;self.scope=composer.scope();self.key=composer.key;self.closed=False
        self.entry=row['entry_id'];self.calls={r['call_id']:deepcopy(r) for r in view['call_evidence']};self.offset=0;self.next_offset=None;self.shown=None
        self.title('Saved workspace call originals');self.transient(composer.winfo_toplevel());self.geometry('660x500');self.minsize(400,350)
        frame=ttk.Frame(self,padding=10);frame.pack(fill='both',expand=True)
        self.choice=tk.StringVar(value=next(iter(self.calls),''));self.part=tk.StringVar(value='Result');bar=FlowBar(frame);bar.pack(fill='x')
        self.call_box=bar.add(ttk.Combobox(bar,textvariable=self.choice,values=tuple(self.calls),state='readonly',width=22))
        self.part_box=bar.add(ttk.Combobox(bar,textvariable=self.part,values=tuple(PARTS),state='readonly',width=12))
        self.call_box.bind('<<ComboboxSelected>>',lambda _e:self.changed());self.part_box.bind('<<ComboboxSelected>>',lambda _e:self.changed())
        bar=FlowBar(frame);bar.pack(fill='x',pady=5)
        self.read_button=bar.add(ttk.Button(bar,text='Inspect saved original',command=lambda:self.read(0)))
        self.more_button=bar.add(ttk.Button(bar,text='Next excerpt',command=lambda:self.read(self.next_offset)))
        bar.add(ttk.Button(bar,text='Close',command=self.destroy))
        self.message=tk.StringVar();label=ttk.Label(frame,textvariable=self.message,justify='left');label.pack(fill='x');bind_label_wrap(label)
        box=ttk.Frame(frame);box.pack(fill='both',expand=True)
        self.output=tk.Text(box,wrap='word',width=35,state='disabled');self.output.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(box,command=self.output.yview);scroll.pack(side='right',fill='y');self.output.configure(yscrollcommand=scroll.set)
        self.output.bind('<Tab>',lambda e:composer.host.advance(e,False));self.output.bind('<Shift-Tab>',lambda e:composer.host.advance(e,True))
        self.bind('<Escape>',lambda _e:self.destroy());self.bind('<Destroy>',self.on_destroy,add='+');self.changed()
    def current(self):return not self.closed and self.c.key==self.key and self.c.owner_identity()==(self.scope['session_id'],self.scope['owner_id'])
    def reference(self):return self.calls.get(self.choice.get(),{}).get(PARTS[self.part.get()])
    def changed(self):
        self.next_offset=None;self.shown=None;ref=self.reference();self.more_button.configure(state='disabled');self.read_button.configure(state='normal' if ref else 'disabled')
        self.message.set('Saved '+self.part.get().lower()+': '+ref['event_id']+'\nInspection reads only saved history; no file reread or context inclusion.' if ref else 'No saved result: publication gap. Nothing can be reconstructed here.')
        self.output.configure(state='normal');self.output.delete('1.0','end');self.output.configure(state='disabled')
    def read(self,offset):
        if not self.current() or self.c.host.pending or self.reference() is None or offset is None:return
        ref=self.reference();self.shown=(self.choice.get(),self.part.get())
        self.c.host.submit('read_original',_scope=self.scope,_callback=self.receive,_key=self.key,chat_id=self.key[1],**ref,offset=offset,limit=2048)
    def receive(self,request,value):
        if not self.current() or self.shown!=(self.choice.get(),self.part.get()):return
        fields=request['fields'];ref=self.reference()
        if value.get('scope')!={'catalog_id':self.key[0],'chat_id':self.key[1]} or any(value.get(k)!=fields[k] for k in ('event_id','event_hash','offset')) or any(fields[k]!=ref[k] for k in ref):raise ValueError('Saved original identity changed.')
        self.output.configure(state='normal');self.output.delete('1.0','end');self.output.insert('1.0',value['text']);self.output.configure(state='disabled')
        end=value['offset']+len(value['text']);self.next_offset=end if value['omitted_after'] else None
        self.message.set(f"{self.choice.get()} · {self.part.get()} · characters {value['offset']}–{end}/{value['total_chars']}\n{ref['event_id']} · {ref['event_hash']}\nSaved history only; nothing rerun or included.")
        self.more_button.configure(state='normal' if self.next_offset is not None else 'disabled')
    def failed(self,request):
        if not self.closed and request.get('callback')==self.receive:self.next_offset=None;self.more_button.configure(state='disabled');self.message.set('Saved original unavailable or unconfirmed. No reconstruction or automatic retry.')
    def on_destroy(self,event):
        if event.widget is self:self.closed=True
