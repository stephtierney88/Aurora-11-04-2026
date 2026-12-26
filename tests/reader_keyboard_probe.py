"""Bounded passive keyboard evidence for the synthetic saved-reader walkthrough."""
import hashlib
import json
import time


def observe_reader_keyboard(reader):
    """Observe before/after native keys without generating input or changing focus."""
    records=[];started=time.monotonic();tag='AuroraSyntheticKeyboardProbe'
    def snapshot(phase, key, state):
        if reader.closed or len(records)>=240:return
        focus=reader.focus_get()
        roles={str(reader.detail.text):'content',str(reader.detail.picker):'view-picker',
            str(reader.source_choices_button):'source-choices'}
        text=reader.detail.text.get('1.0','end-1c')
        record=dict(phase=phase,key=key,state=state,seconds=round(time.monotonic()-started,3),
            focused=str(focus),role=roles.get(str(focus),'other'),
            widget_class=focus.winfo_class() if focus else None,
            view=reader.detail.mode.get(),content_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest(),
            outer_view=list(reader.viewport.canvas.yview()),inner_view=list(reader.detail.text.yview()))
        if focus is not None and focus.winfo_exists():
            record['widget_text']=str(focus.cget('text')) if 'text' in focus.keys() else None
        records.append(record);print(json.dumps(dict(keyboard=record)),flush=True)
    def observe(event):
        key=event.keysym;state=event.state
        snapshot('before',key,state)
        reader.after_idle(lambda:snapshot('idle',key,state))
        reader.after(120,lambda:snapshot('settled',key,state))
    def install(widget):
        widget.bindtags((tag,)+widget.bindtags())
        for child in widget.winfo_children():install(child)
    install(reader)
    reader.bind_class(tag,'<KeyPress>',observe)
    return records
