"""Explicit revision-bound GUI field reads through existing command receipts.

No source file is opened, no pages are prefetched, and no history is replaced.
"""
from copy import deepcopy
import json
import time
import tkinter as tk
from tkinter import ttk

from aurora_control_plane import journal_offsets, wait_for_command_receipt
from aurora_conversation_cards import field_read_command
from aurora_message_card_reads import FIELDS, LIST_FIELDS, MAX_MESSAGE_BYTES, parse_arguments
from aurora_panel_layout import FlowBar, FocusViewport, fit_popout_window, ui_scale


def read_command(row, field, offset=0, limit=512):
    """Use exactly the selected retained revision; never discover/fall back to latest."""
    if (row.get('retained') is not True or row.get('historical_revision') or row.get('event')
            or not field_read_command(row,field)):
        raise ValueError('Exact field reads require a retained message revision; historical snapshots remain inspectable locally.')
    args=[row['message_id'],row['card']['revision'],field,str(offset),str(limit)]
    parse_arguments(args)
    return 'READ_MESSAGE_CARD('+','.join(args)+')'


class CardFieldRead:
    """One explicit bounded read, exact request/result checks, no automatic retry."""
    def __init__(self,row,field,*,root,send,offset=0,limit=512,receipt_reader=wait_for_command_receipt,clock=time.monotonic):
        self.command=read_command(row,field,offset,limit)
        self.row,self.field,self.offset,self.limit=deepcopy(row),field,offset,limit
        self.root,self.send,self.reader,self.clock=root,send,receipt_reader,clock
        self.started,self.done,self.page=False,False,None
        self.status='Not submitted.'

    def start(self):
        if self.started or self.done:return
        self.started=True
        try:
            self.offsets=journal_offsets(self.root)
            self.request=self.send(self.command)
            if not isinstance(self.request,dict) or not self.request.get('request_id'):
                raise ValueError('No request identity returned')
            self.deadline=self.clock()+20
            self.status='Waiting for exact field receipt. No automatic retry.'
        except Exception as error:
            self.done=True;self.status='Read submission unconfirmed: '+str(error)

    def _validate(self,page):
        if not isinstance(page,dict) or len(json.dumps(page,ensure_ascii=True))>8192:
            raise ValueError('Invalid or oversized field receipt')
        expected=dict(message_id=self.row['message_id'],revision=self.row['card']['revision'],field=self.field,
                      units='list entries' if self.field in LIST_FIELDS else 'Unicode characters',
                      source_mutated=False,context_replacement=False,external_targets_opened=0)
        if any(page.get(k)!=v for k,v in expected.items()):raise ValueError('Field receipt identity or scope mismatch')
        status,value,coverage=page.get('field_status'),page.get('value'),page.get('coverage')
        if status in ('missing','unsupported_stored_type','non_text_or_unavailable'):
            if value is not None or coverage is not None:raise ValueError('Unavailable field has unexpected content')
            return
        if status not in ('present','empty') or not isinstance(value,list if self.field in LIST_FIELDS else str):
            raise ValueError('Invalid field status or value')
        if not isinstance(coverage,dict):raise ValueError('Missing coverage')
        total,returned,before,after=(coverage.get(k) for k in ('total','returned','omitted_before','omitted_after'))
        if any(type(v) is not int or v<0 for v in (total,returned,before,after)):
            raise ValueError('Invalid coverage counts')
        if (total>MAX_MESSAGE_BYTES or returned>self.limit or before!=self.offset or before+returned+after!=total
                or (after and returned==0) or coverage.get('next_offset')!=(before+returned if after else None)
                or coverage.get('complete_field')!=(before==0 and after==0)):
            raise ValueError('Field page coverage mismatch')
        if not page.get('content_redacted') and len(value)!=returned:raise ValueError('Field page length mismatch')

    def poll(self):
        if self.done or not self.started:return
        try:
            receipt=self.reader(self.root,self.request['request_id'],client_id=self.request.get('client_id',''),
                                offsets=self.offsets,timeout_seconds=0)
            if not receipt.get('terminal'):
                if self.clock()>=self.deadline:self.done=True;self.status='Read timed out; no page received. Retry only deliberately.'
                return
            results=[r for r in receipt.get('history_command_results',[]) if r.get('command')=='READ_MESSAGE_CARD']
            if len(results)!=1:raise ValueError('Missing or ambiguous field result')
            result=results[0]
            if result.get('success') is not True or result.get('effect_status')!='observed':
                raise ValueError(result.get('reason','Read not confirmed'))
            page=result.get('readback');self._validate(page)
            self.page=deepcopy(page);self.done=True
            self.status='Exact retained field received; originals and request projection unchanged.'
        except Exception as error:
            self.done=True;self.page=None;self.status='Read unavailable: '+str(error)+'. No automatic retry.'

    def cancel(self):
        if not self.done:
            self.done=True;self.page=None
            self.status='Stopped waiting. A queued read may finish; its late result will not replace this view.'


class CardFieldReader(tk.Toplevel):
    """One page at a time, bounded by the existing READ_MESSAGE_CARD service."""
    def __init__(self,parent,row,*,root,send,field='original',receipt_reader=wait_for_command_receipt):
        super().__init__(parent)
        self.row,self.root_path,self.send,self.reader=deepcopy(row),root,send,receipt_reader
        self.job,self._after,self.page=None,None,None
        self.title('Aurora · Exact message field')
        scale=ui_scale(parent);self.minsize(round(360*scale),round(300*scale))
        viewport=FocusViewport(self,background='#0b1320',padding=12);viewport.pack(fill='both',expand=True)
        body=viewport.inner
        self.field=tk.StringVar(self,value=field if field in FIELDS else 'original')
        self.limit=tk.StringVar(self,value='512')
        self.status=tk.StringVar(self,value='Read one retained message field at this snapshot revision. Nothing is sent until Read field.')
        heading=ttk.Label(body,text='Exact field · '+row['message_id'],wraplength=500);heading.pack(fill='x')
        heading.bind('<Configure>',lambda e:heading.configure(wraplength=max(100,e.width)))
        controls=FlowBar(body);controls.pack(fill='x',pady=8)
        self.field_select=controls.add(ttk.Combobox(controls,textvariable=self.field,values=FIELDS,state='readonly',width=15,style='CardView.TCombobox'))
        self.field_select.bind('<<ComboboxSelected>>',lambda _e:self.field_changed())
        controls.add(ttk.Label(controls,text='Page size'))
        self.limit_select=controls.add(ttk.Combobox(controls,textvariable=self.limit,state='readonly',width=6,style='CardView.TCombobox'))
        self.read_button=controls.add(ttk.Button(controls,text='Read field',command=self.read))
        self.next_button=controls.add(ttk.Button(controls,text='Next page',command=self.next_page))
        self.cancel_button=controls.add(ttk.Button(controls,text='Stop waiting',command=self.cancel))
        area=ttk.Frame(body);area.pack(fill='both',expand=True)
        self.text=tk.Text(area,height=15,width=28,wrap='word',bg='#151f30',fg='#e1e9f5',font=('Segoe UI',11),padx=10,pady=8)
        scroll=ttk.Scrollbar(area,command=self.text.yview);scroll.pack(side='right',fill='y')
        self.text.configure(yscrollcommand=scroll.set,state='disabled');self.text.pack(fill='both',expand=True)
        self.text.bind('<Tab>',lambda e:(e.widget.tk_focusNext().focus_set(),'break')[1])
        self.text.bind('<Shift-Tab>',lambda e:(e.widget.tk_focusPrev().focus_set(),'break')[1])
        label=ttk.Label(body,textvariable=self.status,wraplength=500,justify='left');label.pack(fill='x',pady=8)
        label.bind('<Configure>',lambda e:label.configure(wraplength=max(100,e.width)))
        ttk.Button(body,text='Close',command=self.destroy).pack(anchor='e')
        self.bind('<Escape>',lambda _e:self.destroy());self.bind('<Destroy>',self.closed,add='+')
        self.field_changed();fit_popout_window(self,round(700*scale),round(620*scale),parent)

    def field_changed(self):
        structured=self.field.get() in LIST_FIELDS
        self.limit_select.configure(values=(1,4,8,16) if structured else (128,512,1024,2048))
        self.limit.set('1' if structured else '512');self.page=None
        self.status.set('Selected '+self.field.get()+'. Nothing is sent until Read field; earlier pages are not reused.')
        self.write('Select Read field for '+self.field.get()+'. File/section pages contain pointers, not their target contents.')
        self.controls()

    def write(self,text):
        self.text.configure(state='normal');self.text.delete('1.0','end');self.text.insert('1.0',text);self.text.configure(state='disabled')

    def controls(self):
        pending=self.job is not None and not self.job.done
        for widget in (self.field_select,self.limit_select,self.read_button):widget.state(['disabled'] if pending else ['!disabled'])
        self.cancel_button.state(['!disabled'] if pending else ['disabled'])
        more=self.page and self.page.get('coverage') and self.page['coverage']['next_offset'] is not None
        self.next_button.state(['!disabled'] if more and not pending else ['disabled'])

    def read(self,offset=0):
        if self.job is not None and not self.job.done:return
        self.page=None
        try:
            self.job=CardFieldRead(self.row,self.field.get(),root=self.root_path,send=self.send,
                                  offset=offset,limit=int(self.limit.get()),receipt_reader=self.reader)
            self.job.start();self.write('Waiting for '+self.field.get()+' at offset '+str(offset)+'.')
            self.poll()
        except (ValueError,TypeError) as error:self.status.set(str(error));self.controls()

    def next_page(self):
        if self.page and self.page.get('coverage') and self.page['coverage']['next_offset'] is not None:
            self.read(self.page['coverage']['next_offset'])

    def poll(self):
        if self._after is not None:self.after_cancel(self._after)
        self._after=None;self.job.poll();self.status.set(self.job.status)
        if self.job.done:
            self.page=self.job.page
            if self.page:
                page=self.page;value=page['value'];coverage=page.get('coverage')
                description=f"{page['field']} · {page['field_status']} · revision {page['revision']}\n"
                if coverage:
                    description+=f"{coverage['returned']} of {coverage['total']} {page['units']}; {coverage['omitted_before']} before, {coverage['omitted_after']} after.\n"
                if page.get('content_redacted'):description+='Content redacted; coverage counts stored units before redaction.\n'
                description+='\n'+(value if isinstance(value,str) else json.dumps(value,ensure_ascii=False,indent=2))
                self.write(description)
            else:self.write(self.job.status+'\nIf capacity was exceeded, choose a smaller page size and explicitly Read field again.')
        else:self._after=self.after(250,self.poll)
        self.controls()

    def cancel(self):
        if self._after is not None:self.after_cancel(self._after);self._after=None
        if self.job:self.job.cancel();self.status.set(self.job.status)
        self.page=None;self.controls()

    def closed(self,event):
        if event.widget is self:
            if self._after is not None:self.after_cancel(self._after);self._after=None
            if self.job:self.job.cancel()
