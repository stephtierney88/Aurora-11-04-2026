"""Confirmed owner inspection and one explicit decision on a recovered Chat input."""
from copy import deepcopy
import tkinter as tk
from tkinter import ttk

from aurora_chat_inputs import RECEIPT_SCHEMA
from aurora_chat_recovery_overview import TARGET_SCHEMA, owner_target
from aurora_input_recovery import identity_key, is_digest
from aurora_panel_layout import FlowBar, bind_label_wrap


def _receipt(row,scope,entry):
    if (type(row) is not dict or row.get('schema')!=RECEIPT_SCHEMA or row.get('scope')!=scope
            or row.get('entry_id')!=entry or not is_digest(row.get('version'))
            or identity_key(row['original_identity'])!=entry or not identity_key(row['identity'])
            or type(row.get('attempt')) is not int or row['attempt']<1
            or row.get('execution_authorized') is not False or row.get('replay_attempted') is not False
            or type(row.get('request_started')) is not bool or type(row.get('in_session_queue')) is not bool):
        raise ValueError('Input receipt does not match the selected recovery entry.')
    return row


def _decision_receipt(value,scope,prior,action):
    row=_receipt(value,scope,prior['entry_id'])
    stable=('original_identity','plan_sha256','route_intent','context_reference','reader_task',
            'workspace_task','workspace_edit_task','text_chars')
    if row['version']==prior['version'] or any(row.get(k)!=prior.get(k) for k in stable):
        raise ValueError('The input or frozen selection changed during the decision.')
    if action=='retry_input':
        if (row['action']!='retried' or row['phase']!='queued' or row['attempt']!=prior['attempt']+1
                or row['identity']==prior['identity'] or row['request_started'] or not row['in_session_queue']
                or row['turn_id'] or row['sequence']!=0):
            raise ValueError('Requeue is unconfirmed. Inspect the original queue before another action.')
    elif (row['action']!='cancelled' or row['phase']!='cancelled' or row['in_session_queue']
          or any(row[k]!=prior[k] for k in ('attempt','identity','request_started','turn_id','sequence'))):
        raise ValueError('Local cancellation is unconfirmed. Inspect the original queue.')
    return row


class RecoveryTargetFrame(ttk.Frame):
    """The overview remains an observation until Open is chosen on this page."""
    def __init__(self,window):
        super().__init__(window,padding=12)
        self.window=window
        self.host=window.host
        self.item=deepcopy(window.selected())
        self.kind=self.item['kind']
        page=window.page
        index=int(window.table.selection()[0])
        self.fields=dict(chat_id=window.key[1],offset=page['offset']+index,
                         version=page['version'],target=owner_target(self.item),acknowledge_open=True)
        self.cold=not page['queue']['input_owner_open']
        self.issued=self.row=self.action=None
        self.stage='review'
        self.ack=tk.BooleanVar(value=False)
        self.title=tk.StringVar()
        self.note=tk.StringVar()
        for var in (self.title,self.note):
            label=ttk.Label(self,textvariable=var,justify='left')
            label.pack(fill='x',pady=4);bind_label_wrap(label)
        self.footer=ttk.Frame(self)
        self.footer.pack(side='bottom',fill='x')
        self.warning=ttk.Checkbutton(self.footer,text='I accept the risk of sending this input twice.',
                                     variable=self.ack,command=self.controls)
        self.bar=FlowBar(self.footer);self.bar.pack(fill='x',pady=4)
        self.back=self.bar.add(ttk.Button(self.bar,text='Back',command=self.leave))
        self.open_button=self.bar.add(ttk.Button(self.bar,command=self.acquire))
        self.retry=self.bar.add(ttk.Button(self.bar,text='Queue new attempt…',command=lambda:self.choose('retry_input')))
        self.cancel=self.bar.add(ttk.Button(self.bar,text='Cancel input locally…',command=lambda:self.choose('cancel_input')))
        self.confirm=self.bar.add(ttk.Button(self.bar,command=self.commit))
        self.details=tk.Text(self,height=6,width=25,wrap='word',takefocus=True,state='disabled',padx=6,pady=6)
        scroll=ttk.Scrollbar(self,command=self.details.yview)
        scroll.pack(side='right',fill='y')
        self.details.configure(yscrollcommand=scroll.set)
        self.details.pack(fill='both',expand=True)
        self.details.bind('<Tab>',lambda e:(self.back.focus_set(),'break')[1])
        self.details.bind('<Shift-Tab>',lambda e:(self.back.focus_set(),'break')[1])
        if self.kind=='reviewer':
            self.title.set('Inspect this reviewer?')
            self.note.set('This can open the child queue. Waiting work becomes held and an interrupted request becomes uncertain. Other reviewers stay untouched.')
            self.open_button.configure(text='Open reviewer')
        else:
            self.title.set('Inspect this saved edit?' if self.kind=='edit' else 'Inspect this input?')
            self.note.set(('Opening this Chat’s queue affects all its saved inputs. Waiting inputs become held. Interrupted claims become uncertain.'
                           if self.cold else 'This queue is already open. Inspecting keeps the current queue order.')
                          + (' The file will not be opened or changed.' if self.kind=='edit' else ' No message will be sent.'))
            self.open_button.configure(text='Open edit controls' if self.kind=='edit' else 'Open queue and inspect')
        self.write('Chat '+window.key[1]+'\nSelected '+self.kind+' '+self.fields['target']['record_id']+
            '\nObserved state '+self.item['status'].replace('_',' ')+
            ('\nChild '+self.item['child_id'] if self.kind=='reviewer' else '\nAttempt '+str(self.item['attempt']))+
            '\n\nNo automatic retry, approval or repair.')
        self.controls()
        self.back.focus_set()

    def write(self,text):
        self.details.configure(state='normal')
        self.details.delete('1.0','end');self.details.insert('1.0',text)
        self.details.configure(state='disabled')

    def current(self):
        return self.window.current() and self.window.target_frame is self and self.host.composer.key==self.window.key

    def needs_ack(self):
        return bool(self.row and (self.row['phase']=='uncertain' or self.row['request_started']
            or self.item.get('conflict') in ('submission_gap','response_unacknowledged')))

    def available(self,action):
        if not self.row or self.item['status'] in ('delivery_conflict','queue_gap'):return False
        phase=self.row['phase']
        if action=='retry_input':return phase in ('held','uncertain','cancelled','failed','not_sent')
        return action=='cancel_input' and phase in ('queued','held','uncertain','failed','not_sent')

    def controls(self):
        if not self.window.current():
            self.stage='retired'
            uncertain=self.action if self.action and self.issued else None
            self.title.set({'retry_input':'New attempt unconfirmed.', 'cancel_input':'Local cancellation unconfirmed.'}.get(
                uncertain,'This selection has expired.'))
            self.note.set('Close this window and refresh Chat status. Check saved evidence before any further action.')
            self.write(('Original Chat '+self.window.key[1]+'\nInput '+self.fields['target']['record_id']+
                '\n\nThis action may already have taken effect. Inspect the original queue before deciding.')
                if uncertain and self.host.selected==self.window.key[1] and not self.host.owner else '')
        idle=self.current() and self.issued is None and not self.host.pending
        for button,stage in ((self.open_button,'review'),(self.cancel,'opened'),(self.retry,'opened'),(self.confirm,'confirm')):
            self.bar.set_visible(button,self.stage==stage)
            enabled=idle and self.stage==stage
            if button==self.cancel:enabled=enabled and self.available('cancel_input')
            if button==self.retry:enabled=enabled and self.available('retry_input')
            if button==self.confirm and self.action=='retry_input' and self.needs_ack():enabled=enabled and self.ack.get()
            button.configure(state='normal' if enabled else 'disabled')
        self.back.configure(state='disabled' if self.issued and self.stage!='retired' else 'normal',
                            text='Back' if self.stage in ('review','confirm') else 'Close')
        if self.stage=='confirm' and self.action=='retry_input' and self.needs_ack():
            self.warning.pack(before=self.bar,anchor='w',pady=4)
        else:self.warning.pack_forget()

    def leave(self):
        if self.stage=='retired':self.window.destroy();return
        if self.issued:return
        if self.stage=='confirm':
            self.show_input()
        elif self.stage=='review':
            self.window.target_frame=None
            self.destroy();self.window.main.pack(fill='both',expand=True)
            self.window.controls();self.window.table.focus_set()
        else:self.window.destroy()

    def submit(self,action,fields):
        if self.issued or self.host.pending or not self.current():return
        self.issued=(action,deepcopy(fields))
        self.note.set('Waiting for the exact receipt. No automatic retries.')
        if not self.host.submit(action,_scope=self.window.owner,_key=self.window.key,_callback=self.receive,**fields):
            self.issued=None
            self.stage='retired'
            self.note.set('Refresh Chat status and inspect the original entry before trying again.')
        self.controls()

    def acquire(self):
        if self.stage!='review' or not self.current() or self.issued:return
        if self.kind=='reviewer':
            other=self.host.reviewer_views.get(self.window.key[1])
            if other and (other.pending or other.stopping):
                self.note.set('A review is busy. Finish or stop it from its original window first.');return
        if self.kind=='edit':
            prior=self.host.composer.edit_review
            if prior and not prior.closed:
                self.note.set('Close the existing edit review first. Its preview has been left intact.');return
        self.submit('open_recovery_target',self.fields)

    def show_input(self):
        self.stage='opened';self.action=None;self.ack.set(False)
        row=self.row
        self.title.set('Input '+row['phase'].replace('_',' ')+' · attempt '+str(row['attempt']))
        note='A new attempt only joins the queue. Run selected is separate. Local cancellation cannot undo remote work.'
        if not any(self.available(a) for a in ('retry_input','cancel_input')):
            note='Inspect the selected input in Message / results. No action is available from this recovery page.'
        self.note.set(note)
        self.write('Chat '+self.window.key[1]+'\nInput '+row['entry_id']+'\nRoute '+row['route_intent']['mode']+
            '\nFrozen message length '+str(row['text_chars'])+' characters'+
            '\nSubmission recorded '+('yes' if row['request_started'] else 'no')+
            '\nPrevious state '+self.item['status'].replace('_',' ')+
            '\n\n'+self.window.hint.get())
        self.controls();self.back.focus_set()

    def choose(self,action):
        if self.stage!='opened' or not self.current() or self.issued or self.host.pending or not self.available(action):return
        self.action=action;self.stage='confirm';self.ack.set(False)
        if action=='retry_input':
            self.title.set('Queue one new attempt?')
            self.note.set('The frozen message, context and route stay the same. Nothing runs until a separate Run.'
                + (' The earlier request may already have reached the provider.' if self.needs_ack() else ''))
            self.confirm.configure(text='Confirm queue')
        else:
            self.title.set('Cancel this input locally?')
            self.note.set('This removes the input from the local queue. It cannot recall a request or undo any earlier effect.')
            self.confirm.configure(text='Confirm local cancel')
        self.controls();self.back.focus_set()

    def commit(self):
        if (self.stage!='confirm' or not self.current() or self.host.pending or self.issued
                or not self.available(self.action)):return
        fields=dict(chat_id=self.window.key[1],entry_id=self.row['entry_id'],version=self.row['version'])
        if self.action=='retry_input':
            if self.needs_ack() and not self.ack.get():return
            fields['allow_uncertain']=self.needs_ack() and self.ack.get()
        self.host.composer.chat_state()['rows_owner']=None
        self.submit(self.action,fields)

    def receive(self,request,value):
        if not self.current():return
        if (self.issued!=(request['action'],request['fields']) or request['key']!=self.window.key
                or request['scope']!=self.window.owner):
            raise ValueError('Wrong recovery operation receipt.')
        scope=self.window.scope
        action=request['action']
        composer=self.host.composer
        if action!='open_recovery_target':
            self.row=_decision_receipt(value,scope,self.row,action)
            text=('One new attempt queued. Nothing sent. Review the input before Run.' if action=='retry_input'
                  else 'Input cancelled locally. Remote cancellation is unconfirmed.')
            composer.show_recovered(self.row,text)
            self.issued=None
            self.stage='done';self.ack.set(False)
            self.title.set('Attempt '+str(self.row['attempt'])+' · '+self.row['phase'])
            self.note.set(text)
            self.write('Chat '+self.window.key[1]+'\nInput '+self.row['entry_id']+
                       '\nVersion '+self.row['version'])
            self.controls();self.back.focus_set()
            return
        if (value.get('schema')!=TARGET_SCHEMA or value.get('scope')!=scope
                or any(value.get(k)!=self.fields[k] for k in ('target','version','offset'))
                or value.get('queue_id')!=self.item.get('child_id',scope['chat_id'])
                or type(value.get('was_open')) is not bool or type(value.get('is_open')) is not bool
                or any(value.get(k) is not False for k in ('execution_authorized','replay_attempted','model_request','direct_service_checked'))):
            raise ValueError('Recovery selection changed. Inspect the original Chat.')
        if self.kind=='reviewer':
            reviewer=self.host.open_reviewers()
            if not reviewer:raise ValueError('Reviewer controls unavailable. Refresh the original Chat.')
            reviewer.show_recovered(value['reviewer'],self.item)
            self.window.destroy()
            return
        row=_receipt(value['input'],scope,self.item['entry_id'])
        if (not value['is_open'] or value['was_open']==self.cold or row['action']!='inspect'
                or row['attempt']!=self.item['attempt'] or (self.kind=='input' and
                (row['phase']!=self.item['on_reopen' if self.cold else 'recorded_phase']
                or row['request_started']!=self.item['request_started']))):
            raise ValueError('Unexpected owner, input phase or attempt. Refresh the overview.')
        if self.kind=='edit':
            edit=value['edit']
            if (edit.get('candidate_reference')!=self.item['candidate']
                    or (edit.get('candidate') or {}).get('application_id')!=self.item['application_id']
                    or edit.get('input_version')!=row['version'] or edit.get('entry_id')!=row['entry_id']
                    or edit.get('scope')!=scope or edit.get('write_dispatched') is not False
                    or edit.get('application_available') is not False):
                raise ValueError('The edit receipt did not match the selected application.')
            composer.show_recovered(row,'Exact saved edit selected. Inspect application for direct status.',edit=edit)
            self.window.destroy()
            return
        self.row=deepcopy(row)
        composer.show_recovered(row,'Exact input selected. Inspect queue for the full list.')
        self.issued=None
        self.show_input()
