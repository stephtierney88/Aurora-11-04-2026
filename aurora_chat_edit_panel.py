"""Selected saved-proposal review; all source/effect work stays behind operator receipts."""
from copy import deepcopy
import json
import time
import tkinter as tk
from tkinter import ttk

from aurora_panel_layout import FlowBar,bind_label_wrap

PARTS={'Diff':'diff','Before':'before','After':'after','Saved proposal':'original'}


def edit_outcome_text(view):
    labels={'proposed':'Proposal saved; no file write is implied.',
        'candidate_staged':'Candidate saved; generation completion is unconfirmed.',
        'not_recorded':'No edit generation recorded. Review the frozen target and limits before Generate.',
        'unresolved':'Generation unresolved; inspect evidence without replay.',
        'failed':'Generation failed; no completed proposal.', 'cancelled':'Generation cancelled; inspect saved evidence.'}
    return labels.get(view.get('status'),'Unknown proposal outcome; inspect exact evidence.')


class EditProposalReview(tk.Toplevel):
    """A current local view, never a second admission or a restorable Apply permission."""
    def __init__(self,composer,row,view,*,clock=time.monotonic):
        super().__init__(composer);self.c=composer;self.key=composer.key;self.scope=composer.scope()
        self.row=deepcopy(row);self.view=deepcopy(view);self.reference=deepcopy(view['candidate_reference'])
        self.clock=clock;self.closed=False;self.retired=False;self.review=None;self.consumed=False
        self.epoch=0;self.issued=None;self.deadline=0;self.next_offset=None;self.operation=None;self._timer=None
        self.title('Review proposed file edit');self.transient(composer.winfo_toplevel());self.geometry('760x660');self.minsize(420,480)
        frame=ttk.Frame(self,padding=10);frame.pack(fill='both',expand=True)
        target=view['edit_selection']['target_id'];source=next(s for s in view['selection']['manifest']['entries'] if s['source_id']==target)
        self.target=source['path']
        label=ttk.Label(frame,text='Proposed edit: '+self.target+'\nChat: '+self.key[1],justify='left');label.pack(fill='x');bind_label_wrap(label)
        self.disk=tk.BooleanVar(value=False)
        self.disk_check=ttk.Checkbutton(frame,text='Disk only — unsaved editor buffers are not checked',variable=self.disk,command=self.changed)
        self.disk_check.pack(anchor='w',pady=5)
        label=ttk.Label(frame,text='Preview checks the current file. Apply uses a verified original backup and writes in place. The selected direct service must already allow disk-only writes.',justify='left')
        label.pack(fill='x');bind_label_wrap(label)
        bar=FlowBar(frame);bar.pack(fill='x',pady=5)
        self.preview_button=bar.add(ttk.Button(bar,text='Preview current file',command=self.preview))
        self.apply_button=bar.add(ttk.Button(bar,text='Apply reviewed edit',command=self.apply))
        self.discard_button=bar.add(ttk.Button(bar,text='Discard preview',command=self.discard))
        self.status_button=bar.add(ttk.Button(bar,text='Inspect application',command=self.status))
        self.sync_button=bar.add(ttk.Button(bar,text='Sync saved receipt',command=self.sync))
        self.cancel_button=bar.add(ttk.Button(bar,text='Cancel this Apply',command=self.cancel))
        bar.add(ttk.Button(bar,text='Close',command=self.destroy))
        self.message=tk.StringVar(value=edit_outcome_text(view)+' Preview and Apply are separate actions.')
        label=ttk.Label(frame,textvariable=self.message,justify='left');label.pack(fill='x');bind_label_wrap(label)
        tabs=ttk.Notebook(frame);tabs.pack(fill='both',expand=True,pady=5);self.tabs=tabs
        change=ttk.Frame(tabs,padding=5);details=ttk.Frame(tabs,padding=5);tabs.add(change,text='Change');tabs.add(details,text='Exact evidence')
        bar=FlowBar(change);bar.pack(fill='x');self.part=tk.StringVar(value='Diff')
        self.part_box=bar.add(ttk.Combobox(bar,textvariable=self.part,values=tuple(PARTS),state='readonly',width=18))
        self.part_box.bind('<<ComboboxSelected>>',self.part_changed)
        self.read_button=bar.add(ttk.Button(bar,text='Read selected',command=lambda:self.read(0)))
        self.more_button=bar.add(ttk.Button(bar,text='Next excerpt',command=lambda:self.read(self.next_offset)))
        self.output=self.text_box(change);self.details=self.text_box(details)
        self.coverage=tk.StringVar(value='Choose Saved proposal to inspect retained text without reading the source file.')
        label=ttk.Label(change,textvariable=self.coverage,justify='left');label.pack(fill='x');bind_label_wrap(label)
        self.application=None;self.set_details(view)
        self.bind('<Escape>',lambda _e:self.destroy());self.bind('<Destroy>',self.on_destroy,add='+')
        self.controls();self._timer=self.after(250,self.tick)

    def text_box(self,parent):
        box=ttk.Frame(parent);box.pack(fill='both',expand=True)
        text=tk.Text(box,width=30,height=8,wrap='word',state='disabled',takefocus=True)
        scroll=ttk.Scrollbar(box,command=text.yview);scroll.pack(side='right',fill='y');text.pack(fill='both',expand=True)
        text.configure(yscrollcommand=scroll.set)
        text.bind('<Tab>',lambda e:self.c.host.advance(e,False));text.bind('<Shift-Tab>',lambda e:self.c.host.advance(e,True))
        return text

    @staticmethod
    def put(widget,text):
        widget.configure(state='normal');widget.delete('1.0','end');widget.insert('1.0',text);widget.configure(state='disabled')

    def set_details(self,value):self.put(self.details,json.dumps(value,indent=2,ensure_ascii=False))

    def current(self):
        return (not self.closed and not self.retired and self.c.key==self.key
            and self.c.owner_identity()==(self.scope['session_id'],self.scope['owner_id'])
            and not (self.c.host.owner or {}).get('owner_faulted'))

    def invalidate(self):
        self.epoch+=1;self.review=None;self.next_offset=None;self.deadline=0
        self.coverage.set('Preview permission cleared. Saved proposal evidence remains available.')
        self.put(self.output,'')

    def changed(self):
        self.invalidate();self.message.set('Editor choice changed. Preview again before Apply.');self.controls()

    def part_changed(self,_event=None):
        self.epoch+=1;self.next_offset=None;self.put(self.output,'');self.coverage.set('Read the selected representation explicitly.');self.controls()

    def controls(self):
        if self.closed:return
        current=self.current()
        if not current and not self.retired:
            self.retired=True;self.invalidate();self.message.set('Chat/controller changed. This review is retired; reopen from the selected input.')
        idle=current and not self.c.host.pending
        valid=bool(self.review and self.clock()<self.deadline)
        pending=self.operation is not None and self.c.active==self.operation
        for widget,yes in ((self.preview_button,idle and self.view['proposal_complete']),
            (self.apply_button,idle and valid and not self.consumed and self.review['application_available']),
            (self.discard_button,idle and self.review is not None),
            (self.status_button,idle),(self.sync_button,idle and self.application and self.application.get('chat_publication_gap') and self.application.get('application_reference')),
            (self.read_button,idle and (self.part.get()=='Saved proposal' or valid)),
            (self.more_button,idle and self.next_offset is not None and (self.part.get()=='Saved proposal' or valid)),
            (self.disk_check,idle and not pending),(self.cancel_button,pending and not self.c.cancel_pending)):
            widget.configure(state='normal' if yes else 'disabled')

    def tick(self):
        self._timer=None
        if self.closed:return
        if self.review and self.clock()>=self.deadline:
            self.invalidate();self.message.set('Preview expired. Inspect application evidence or make a fresh review; nothing is retried.')
        self.controls();self._timer=self.after(250,self.tick)

    def submit(self,action,**fields):
        if not self.current() or self.c.host.pending:return False
        self.issued=(action,self.epoch,self.part.get(),self.clock())
        accepted=self.c.host.submit(action,_scope=self.scope,_callback=self.receive,_key=self.key,chat_id=self.key[1],**fields)
        self.controls();return accepted

    def preview(self):
        if not self.current() or self.c.host.pending or not self.view['proposal_complete']:return
        self.invalidate();self.consumed=False
        if self.submit('preview_edit',candidate_reference=self.reference,editor_policy='disk_only_authorized' if self.disk.get() else 'unknown'):
            self.message.set('Checking the exact current file. No write or model request.')

    def apply(self):
        if not self.current() or self.c.host.pending or not self.review or self.consumed or self.clock()>=self.deadline or not self.review['application_available']:return
        p=self.review;self.consumed=True
        self.operation=dict(scope=deepcopy(self.scope),key=self.key,entry_id=self.row['entry_id'],preview_id=p['preview_id'])
        self.c.active=self.operation
        if self.submit('apply_edit',preview_id=p['preview_id'],review_sha256=p['review_sha256']):
            self.message.set('Apply submitted once. Wait for its receipt; closing this window does not undo or cancel it.')
        else:
            if self.c.active==self.operation:self.c.active=None
            self.message.set('Apply submission unconfirmed. Inspect application; do not resend.')
        self.controls();self.c.controls()

    def discard(self):
        if self.review and self.current() and not self.c.host.pending:
            preview_id=self.review['preview_id'];self.invalidate()
            if self.submit('discard_edit_preview',preview_id=preview_id):self.message.set('Discarding this preview; saved proposal/effect evidence is retained.')

    def status(self):self.submit('edit_application_status',candidate_reference=self.reference)
    def sync(self):
        if self.application and self.application.get('chat_publication_gap') and self.application.get('application_reference'):
            self.submit('sync_edit_application',candidate_reference=self.reference)
    def cancel(self):
        if self.operation is not None and self.c.active==self.operation:self.c.cancel_run();self.controls()

    def read(self,offset):
        if offset is None or not self.current() or self.c.host.pending:return
        if self.part.get()=='Saved proposal':self.submit('read_original',**self.reference,offset=offset,limit=2048)
        elif self.review and self.clock()<self.deadline:self.submit('read_edit_preview',preview_id=self.review['preview_id'],section=PARTS[self.part.get()],offset=offset,limit=2048)

    def show_application(self,value):
        if value.get('scope')!={'catalog_id':self.key[0],'chat_id':self.key[1]} or value.get('candidate_reference')!=self.reference or value.get('application_id')!=self.view['candidate']['application_id']:
            raise ValueError('Application receipt does not match this saved proposal.')
        if value.get('status') not in ('applied','not_attempted','not_dispatched','uncertain'):raise ValueError('Unknown application outcome.')
        self.application=deepcopy(value);self.set_details(value)
        labels={'applied':'Applied — verified historical direct receipt. The file may have changed since.',
            'not_attempted':'No application reservation recorded. A fresh review is required to Apply.',
            'not_dispatched':'Recorded as not dispatched. Nothing is automatically retried.',
            'uncertain':'Application uncertain. Preserve the backup and inspect evidence; no automatic retry or undo.'}
        message=labels[value['status']]
        if value.get('chat_publication_gap'):message+=' Chat result link is missing; Sync only publishes verified receipt metadata.'
        backup=value.get('backup')
        if backup:message+=' Original backup: '+str(backup.get('path'))
        self.message.set(message)
        if value['status']!='not_attempted':self.consumed=True

    def receive(self,request,value):
        action=request['action'];fields=request['fields']
        if action=='apply_edit' and self.c.active==self.operation:self.c.active=None
        if not self.current():return
        if not self.issued or action!=self.issued[0] or self.epoch!=self.issued[1]:
            self.message.set('View changed while awaiting the receipt. Inspect again explicitly; no action is replayed.');return
        if action=='preview_edit':
            if value.get('preview_available') is False:self.show_application(value);self.controls();return
            expected=self.view['candidate']
            if (value.get('scope')!={'catalog_id':self.key[0],'chat_id':self.key[1]} or value.get('candidate_reference')!=self.reference
                    or value.get('application_id')!=expected['application_id'] or value.get('editor_policy')!=fields['editor_policy']
                    or any(value.get(k)!=expected[k] for k in ('before_sha256','after_sha256','before_bytes','after_bytes'))
                    or value.get('single_use') is not True or value.get('write_dispatched') is not False
                    or value.get('expires_after_seconds')!=300):raise ValueError('Preview differs from the selected candidate.')
            self.review=deepcopy(value);self.deadline=self.issued[3]+300;self.set_details(value)
            reason={'ready':'Review before/after/diff, then Apply deliberately.', 'no_change':'No change; Apply is disabled.',
                'choose_disk_only_for_this_review':'Choose Disk only and Preview again to enable Apply.',
                'effective_direct_disk_only_required':'The selected direct service has disk-only writes disabled. This window does not change that policy.'}
            self.message.set(reason.get(value.get('application_reason'),'Apply unavailable; inspect exact evidence.'))
        elif action in ('apply_edit','edit_application_status','sync_edit_application'):self.show_application(value)
        elif action=='discard_edit_preview':
            if value.get('preview_id')!=fields['preview_id'] or value.get('discarded') is not True:raise ValueError('Discard identity changed.')
            self.message.set('Preview discarded. Saved proposal and application evidence remain.')
        elif action in ('read_original','read_edit_preview'):
            keys=('event_id','event_hash','offset') if action=='read_original' else ('preview_id','section','offset')
            if any(value.get(k)!=fields[k] for k in keys):raise ValueError('Excerpt identity changed.')
            if action=='read_original' and value.get('scope')!={'catalog_id':self.key[0],'chat_id':self.key[1]}:raise ValueError('Foreign original.')
            if action=='read_edit_preview' and (not self.review or value.get('review_sha256')!=self.review['review_sha256'] or value.get('reread_source') is not False):raise ValueError('Preview excerpt changed.')
            text=value['text'];end=value['offset']+len(text)
            if len(text)>2048 or value['total_chars']<end or value['omitted_after']!=value['total_chars']-end:raise ValueError('Invalid excerpt bounds.')
            self.put(self.output,text);self.next_offset=end if value['omitted_after'] else None
            self.coverage.set(f"{self.part.get()} · characters {value['offset']}–{end}/{value['total_chars']} · {value['omitted_after']} remaining. Saved/cached text; no source reread.")
        self.controls()

    def failed(self,request):
        if request.get('callback')!=self.receive:return
        if request['action']=='apply_edit' and self.c.active==self.operation:self.c.active=None
        if self.closed:return
        self.invalidate();self.consumed=True
        self.message.set('Receipt unconfirmed. Refresh controller status and inspect the saved application. Do not infer success or resend.')
        self.controls()

    def on_destroy(self,event):
        if event.widget is not self:return
        self.closed=True;self.review=None;self.retired=True
        if self._timer is not None:self.after_cancel(self._timer);self._timer=None
