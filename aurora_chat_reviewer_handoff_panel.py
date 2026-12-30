"""Review an exact accepted answer excerpt before an explicit parent context save."""
from copy import deepcopy
from tkinter import ttk

from aurora_chat_context import context_reference
from aurora_chat_history import event_identity
from aurora_chat_reviewer_handoff import SCHEMA, handoff_id, handoff_label, handoff_selection
from aurora_chat_reviewer_material_panel import enable, label, write
from aurora_input_recovery import is_digest
from aurora_panel_layout import FlowBar


def _review_text(view, text):
    lines=[f"Parent Chat   ·   {view['scope']['chat_id'][-8:]}   ·   saved revision {view['target_revision']}",
           view['reference_label'],f"References after save   {view['reference_count_after']} of 8",
           f"Saved context   {view['saved_bytes_before']:,} → {view['saved_bytes_after']:,} bytes",
           'Only the excerpt below will be added as reference data. No message will be sent.']
    reasons=dict(label_conflict='A local reference already has this label. Resolve it in Saved context.',
                 byte_limit='The 16 KiB saved context limit would be exceeded. Select a shorter excerpt.',
                 reference_limit='All eight reference slots are full. Review Saved context first.',
                 history_capacity='Parent history is full. No records will be removed.')
    lines.extend(reasons[issue] for issue in view['issues'])
    lines.extend(['','Selected text',text,'','Final answer   '+view['result_reference']['final']['event_id'],
                  'Handoff   '+view['request_id']])
    return '\n'.join(lines)


class ReviewerHandoff:
    """Use only the review window's existing receipt path. Stop has its own client."""
    def __init__(self,window,parent):
        self.window=window
        self.key=(window.source_scope['catalog_id'],window.parent_id)
        self.editor=window.host.context_editor
        self.preview=None
        self.page=None
        self.text=None
        self.intent=None
        self.bar=FlowBar(parent)
        self.bar.pack(fill='x',pady=3)
        self.preview_button=self.bar.add(ttk.Button(self.bar,text='Preview for parent',command=self.prepare))
        self.save_button=self.bar.add(ttk.Button(self.bar,text='Save to parent',command=self.save))
        self.inspect_button=self.bar.add(ttk.Button(self.bar,text='Inspect handoff',command=self.inspect))
        label(parent,text='Highlight text in an answer or use the displayed page. Preview it before saving a reference to the parent Chat.')

    def state(self):
        return self.editor.view(self.key)

    def _ready(self):
        w=self.window
        return w.current() and not w.pending and not w.stopping and w.host.available()

    def _can_save(self):
        w=self.window
        state=self.state()
        return bool(self.preview and self.preview['save_available'] and self._ready()
                    and self.page is w.answer and w.selected and self.editor.key==self.key
                    and self.intent['handoff']['worker_id']==w.selected['worker_id']
                    and self.intent['version']==w.selected['version']
                    and not w.host.pending and not state.get('attempt')
                    and not state.get('copy_attempt') and not state.get('handoff_attempt')
                    and not self.editor.project_copy_pending(self.key))

    def controls(self,idle):
        w=self.window
        if self.page is not w.answer:
            self.preview=self.page=self.text=self.intent=None
        pending=self.state().get('handoff_attempt')
        enable(self.preview_button,idle and w.answer and not pending and self.page is None)
        enable(self.save_button,idle and self._can_save())
        enable(self.inspect_button,idle and (pending or w.answer))

    def _selected(self):
        w=self.window
        if not w.answer or not w.selected or w.answer['worker_id']!=w.selected['worker_id']:
            raise ValueError('Read an accepted answer first.')
        if w.output.get('1.0','end-1c')!=w.answer['text']:
            raise ValueError('Read the original answer again before changing the selection.')
        span=w.output.tag_ranges('sel')
        if span:
            if len(span)!=2:raise ValueError('Select a single continuous excerpt.')
            start=len(w.output.get('1.0',span[0]))
            text=w.output.get(span[0],span[1])
            # The Tk selection can include its own final sentinel newline.
            text=text[:len(w.answer['text'])-start]
        else:
            start=0
            text=w.answer['text']
        item=handoff_selection(w.answer,start,len(text))
        if text!=w.answer['text'][start:start+len(text)]:
            raise ValueError('The selected text changed. Read the answer again.')
        return item,text

    def prepare(self):
        if not self._ready() or self.state().get('handoff_attempt') or self.page is not None:return
        try:item,self.text=self._selected()
        except ValueError as error:
            self.window.status.set(str(error))
            return
        self.page=self.window.answer
        self.intent=dict(handoff=item,version=self.window.selected['version'])
        if not self.window.submit('preview_reviewer_handoff',**self.intent):
            self.page=self.intent=self.text=None

    def save(self):
        if not self._can_save():return
        if self.window.output.get('1.0','end-1c')!=_review_text(self.preview,self.text):
            self.window.status.set('Preview changed. Read the answer again before saving.')
            self.preview=None
            self.window.controls()
            return
        attempt=dict(self.intent,review_sha256=self.preview['review_sha256'])
        self.state()['handoff_attempt']=deepcopy(attempt)
        self.preview=None
        self.editor.controls()
        self.window.submit('save_reviewer_handoff',**attempt)

    def inspect(self):
        if not self._ready():return
        attempt=self.state().get('handoff_attempt')
        try:
            item=(attempt or self.intent or {}).get('handoff')
            if item is None:item,_=self._selected()
        except ValueError as error:
            self.window.status.set(str(error))
            return
        self.window.submit('inspect_reviewer_handoff',handoff=item)

    def failed(self,request):
        selected=self.window.selected
        if selected and selected['worker_id']!=request['fields']['handoff']['worker_id']:
            self.window.status.set('The prior handoff was not confirmed. Inspect it in the original review.')
            return
        self.preview=self.page=self.intent=self.text=None
        self.window.answer=None
        if self.state().get('handoff_attempt'):
            self.window.status.set('Save unconfirmed. Use Inspect handoff before another save. Nothing was retried.')
        else:
            self.window.status.set('The reviewer or parent changed. Check status and read the linked answer again.')
        write(self.window.output,'No new answer was requested. The original receipts remain available.')

    def receive(self,request,value):
        w=self.window
        action=request['action']
        fields=request['fields']
        item=fields['handoff']
        rid=handoff_id(w.source_scope,item)
        state=self.state()
        if action=='preview_reviewer_handoff' and (not w.selected or w.selected['worker_id']!=item['worker_id']
                                                    or self.page is not w.answer):
            w.status.set('An earlier preview returned after selection changed. No reference was saved.')
            return
        if (value.get('schema')!=SCHEMA or value.get('scope')!=w.source_scope
                or value.get('handoff')!=item or value.get('request_id')!=rid
                or any(value.get(k) is not False for k in ('instructions_changed','parent_injection',
                    'runtime_activation','queue_changed','replay_attempted'))):
            raise ValueError('The handoff receipt belongs to another selection.')
        if value['save_status']=='confirmed':
            receipt=value['receipt']
            ref=context_reference(value['reference'])
            saved=state.get('handoff_attempt')
            if (receipt.get('scope')!=w.source_scope or receipt.get('runtime_activation') is not False
                    or receipt.get('kind')!='chat_context_revision'
                    or receipt.get('event_id')!=event_identity(w.source_scope,'context',rid)
                    or receipt.get('event_id')!=ref['event_id'] or receipt.get('event_hash')!=ref['event_hash']
                    or receipt.get('context_version')!=ref['version']
                    or value['result_reference']['final']!=item['final']
                    or (action=='save_reviewer_handoff' and saved!=fields)
                    or (saved and (saved['handoff']!=item or saved['review_sha256']!=value['review_sha256']
                                   or saved['version']!=value['version']))):
                raise ValueError('Check the original parent handoff receipt.')
            message=(f"{handoff_label(item)} saved in parent revision {receipt['context_revision']}. "
                     "Use Inspect selected before choosing a snapshot. No message sent.")
            state.update(handoff_attempt=None,handoff_receipt=deepcopy(value),reviewed=None,base=None,notice=message)
            if self.editor.key==self.key:self.editor.render()
            self.preview=None
            w.status.set(message)
            if w.selected and w.selected['worker_id']==item['worker_id']:
                w.answer=None
                write(w.output,message+'\n\nHandoff   '+rid+'\nSaved event   '+ref['event_id'])
            return
        if value['save_status']!='not_recorded':raise ValueError('Unknown handoff disposition.')
        if action=='inspect_reviewer_handoff':
            if state.get('handoff_attempt') and state['handoff_attempt']['handoff']==item:
                state['handoff_attempt']=None
                if self.editor.key==self.key:self.editor.render()
            self.preview=self.intent=self.page=self.text=None
            w.status.set('No saved handoff for this excerpt. Read and preview again. No retry was sent.')
            return
        if (action!='preview_reviewer_handoff' or self.intent!=fields or self.page is not w.answer
                or not w.answer or not w.selected or w.selected['version']!=fields['version']
                or self._selected()!=(item,self.text)
                or value['result_reference']!=w.selected['result_reference']
                or value['version']!=fields['version'] or not is_digest(value['review_sha256'])
                or value['reference_label']!=handoff_label(item)
                or value['save_available'] is not (not value['issues'])):
            raise ValueError('Review or parent selection changed.')
        self.preview=deepcopy(value)
        write(w.output,_review_text(value,self.text))
        if self.editor.key!=self.key:w.status.set('Select the original parent in Chats to enable Save to parent.')
        elif value['issues']:w.status.set('Nothing saved. Review the capacity or label conflict below.')
        elif not self._can_save():w.status.set('Finish any pending parent save or inspection before continuing.')
        else:w.status.set('Check the excerpt below. Save to parent adds only this reference.')
        w.reviews.reveal(w.output)
        w.output.focus_set()
