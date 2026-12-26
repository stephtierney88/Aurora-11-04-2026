"""Selected-message card inspector using the existing command/receipt authority."""
from copy import deepcopy
import json
import time
import uuid
import tkinter as tk
from tkinter import ttk, messagebox

from aurora_conversation_cards import CARD_VIEWS, MISSING_VIEWS, card_preview, field_read_command
from aurora_conversation_card_read import CardFieldReader
from aurora_control_plane import journal_offsets, wait_for_command_receipt
from aurora_message_card_publication import ANNOTATION_FIELDS, encode_publication_command, validate_patch
from aurora_panel_layout import FlowBar, FocusViewport, fit_popout_window, ui_scale


class MetadataPublication:
    """One freeze then one typed patch; missing/uncertain receipts never auto-replay."""
    def __init__(self, row, metadata, *, root, send, receipt_reader=wait_for_command_receipt, clock=time.monotonic):
        validate_patch(metadata)
        if not field_read_command(row):
            raise ValueError('Select an exact exported message revision.')
        if row.get('retained') is not True or row.get('historical_revision') or row.get('event'):
            raise ValueError('Historical rows are read-only.')
        self.row, self.metadata = deepcopy(row), deepcopy(metadata)
        self.root, self.send, self.reader, self.clock = root, send, receipt_reader, clock
        self.publication_id = 'gui-'+uuid.uuid4().hex
        self.phase, self.done, self.status = 'new', False, 'Not submitted.'
        self.requests, self.result = [], None
        self.success_text = 'Annotations saved. Refresh the conversation and reopen this message for its new revision.'

    def _send(self, command, phase):
        self.phase = phase
        self.result = None  # Freeze success must not look like publication success.
        self.offsets = journal_offsets(self.root)
        self.request = self.send(command)
        if not isinstance(self.request,dict) or not self.request.get('request_id'):
            raise ValueError('No request identity returned')
        self.requests.append(dict(phase=phase, **self.request))
        self.deadline = self.clock()+20
        self.status = 'Waiting for '+phase+' receipt. No automatic retry.'

    def start(self):
        if self.phase != 'new' or self.done:
            return
        try:
            self._send(f"FREEZE_MESSAGE_CARD({self.row['message_id']},{self.row['card']['revision']},message)", 'freeze')
        except Exception as error:
            self.done, self.status = True, f'Submission unconfirmed: {error}. Inspect before retrying.'

    def poll(self):
        if self.done or self.phase == 'new':
            return
        try:
            receipt = self.reader(self.root, self.request['request_id'], client_id=self.request.get('client_id',''),
                                  offsets=self.offsets, timeout_seconds=0)
            if not receipt.get('terminal'):
                if self.clock() >= self.deadline:
                    self.done, self.status = True, 'Receipt timed out; outcome unknown. Inspect before retrying.'
                return
            results = [item for item in receipt.get('history_command_results', [])
                       if item.get('command') == ('FREEZE_MESSAGE_CARD' if self.phase=='freeze' else 'PUBLISH_MESSAGE_CARD')]
            if len(results)!=1:
                raise ValueError('Missing or ambiguous command result')
            result = results[0]
            self.result = deepcopy(result)
            if result.get('success') is not True or result.get('effect_status') != 'observed':
                self.done, self.status = True, 'Not confirmed: '+str(result.get('reason') or result.get('effect_status','unknown'))
                return
            if self.phase == 'freeze':
                frozen = result.get('readback', {})
                if frozen.get('source_revision') != self.row['card']['revision'] or frozen.get('scope')!='message':
                    raise ValueError('Freeze receipt does not match the selected source revision')
                self._send(encode_publication_command(frozen['freeze_id'], self.publication_id,
                           self.metadata), 'publish')
            else:
                if (result.get('message_id') != self.row['message_id']
                        or result.get('before_revision') != self.row['card']['revision']):
                    raise ValueError('Publication receipt does not match the selected source revision')
                self.done = True
                self.status = ('Historical duplicate receipt; current state not revalidated.' if result.get('duplicate_suppressed')
                               else self.success_text)
        except Exception as error:
            self.done, self.status = True, f'Outcome unconfirmed: {error}. No automatic retry.'

    def cancel(self):
        """Stop local continuation; an already submitted command can still finish."""
        if not self.done:
            self.done = True
            self.status = ('Stopped waiting. No further command will be sent from this editor. '
                           'A submitted command may still finish; inspect its receipt before retrying.')


class PreferencePublication(MetadataPublication):
    """Compatibility entry for the existing saved-view action."""
    def __init__(self, row, view, **kwargs):
        if view not in ('Original','Description','Summary'):
            raise ValueError('Select a preferred view.')
        super().__init__(row, {'preferred_view':view.lower()}, **kwargs)
        self.view = view.lower()
        self.success_text = ('Preferred view saved. Choose Saved preference in Card display to follow it. '
                             'Reopen this earlier snapshot after the conversation refreshes.')


def annotation_patch(selected, texts, formats):
    """Build only explicitly selected fields; list text never drops blank entries."""
    patch = {}
    for field in ANNOTATION_FIELDS:
        if not selected.get(field):
            continue
        text = texts[field]
        if field == 'comment':
            patch[field] = text
        elif formats[field] == 'JSON list':
            patch[field] = json.loads(text)
        elif formats[field] == 'One per line':
            patch[field] = text.split('\n') if text else []
        else:
            raise ValueError('Choose a supported list format.')
    validate_patch(patch)
    return patch


class MessageAnnotationEditor(tk.Toplevel):
    """Local draft/preview and one exact shared publication; no new writer."""
    def __init__(self, parent, row, *, root, send, receipt_reader=wait_for_command_receipt):
        super().__init__(parent)
        self.row, self.root_path, self.send, self.reader = deepcopy(row), root, send, receipt_reader
        self.job, self.review, self._after = None, None, None
        self.detail_data, self.detail_kind = None, None
        self.raw = tk.BooleanVar(self,value=False)
        self.selected, self.inputs, self.formats, self.format_selectors = {}, {}, {}, {}
        self.clear_buttons = {}
        self.writable = (row.get('retained') is True and not row.get('historical_revision')
                         and not row.get('event') and bool(field_read_command(row)))
        self.title('Aurora · Message annotations')
        style=ttk.Style(self)
        for name in ('Annotation.TButton','Annotation.TCheckbutton'):
            style.configure(name,background='#18283c',foreground='#e1e9f5')
            style.map(name,background=[('disabled','#111b29'),('active','#254264'),('focus','#254264')],
                      foreground=[('disabled','#8997ac'),('active','#ffffff'),('focus','#ffffff')])
        scale = ui_scale(parent)
        self.minsize(round(360*scale), round(320*scale))
        self.viewport = FocusViewport(self, background='#0b1320', padding=12)
        self.viewport.pack(fill='both', expand=True)
        body = self.viewport.inner
        self.status = tk.StringVar(self, value=('Choose fields to replace, then Preview. Draft stays in this window only.'
            if self.writable else 'Read-only source. Select a retained message with an exact revision to edit.'))
        self.label(body, 'Message annotations · '+str(row.get('message_id', 'unknown')))
        self.label(body, 'Snapshot revision: '+str((row.get('card') or {}).get('revision') or 'unavailable'))
        self.label(body, 'Unchecked fields are preserved. Clear explicitly replaces one field with an empty value. '
                         'Original text, protection and display preference are unchanged.')
        fields = (row.get('card') or {}).get('fields', {})
        self.checks = {}
        for field in ANNOTATION_FIELDS:
            stored = fields.get(field, {'status':'missing'})
            selected = self.selected[field] = tk.BooleanVar(self, value=False)
            bar = FlowBar(body);bar.pack(fill='x', pady=(8,2))
            self.checks[field] = bar.add(ttk.Checkbutton(bar, text='Replace '+field, variable=selected,style='Annotation.TCheckbutton'))
            bar.add(ttk.Label(bar, text='Stored: '+stored['status'].replace('_',' ')))
            self.clear_buttons[field] = bar.add(ttk.Button(bar, text='Clear '+field,style='Annotation.TButton',command=lambda f=field:self.clear_field(f)))
            value = stored.get('value', '' if field=='comment' else [])
            if field != 'comment':
                # JSON mode preserves existing multiline strings exactly.
                complex_list = any('\n' in term or '\r' in term for term in value)
                mode = self.formats[field] = tk.StringVar(self, value='JSON list' if complex_list else 'One per line')
                selector = self.format_selectors[field] = bar.add(ttk.Combobox(bar, textvariable=mode,
                    values=('One per line','JSON list'), state='readonly', width=15, style='CardView.TCombobox'))
                value = json.dumps(value,ensure_ascii=False) if complex_list else '\n'.join(value)
                mode.trace_add('write', lambda *_:self.changed())
            editor = ttk.Frame(body);editor.pack(fill='x')
            text = self.inputs[field] = tk.Text(editor, height=3, width=28, wrap='word',
                bg='#151f30', fg='#e1e9f5', insertbackground='#e1e9f5', padx=8, pady=6, font=('Segoe UI',10))
            scroll = ttk.Scrollbar(editor, command=text.yview);scroll.pack(side='right', fill='y')
            text.configure(yscrollcommand=scroll.set);text.pack(fill='x',expand=True)
            text.insert('1.0', value);text.edit_modified(False)
            text.bind('<<Modified>>', self.text_changed)
            text.bind('<Tab>',lambda e:(e.widget.tk_focusNext().focus_set(),'break')[1])
            text.bind('<Shift-Tab>',lambda e:(e.widget.tk_focusPrev().focus_set(),'break')[1])
            selected.trace_add('write',lambda *_:self.changed())
        self.label(body, 'Comment: 2,000 characters. Tags / keywords: 12 entries each, 64 characters per entry. '
                         'Use JSON list for an entry containing a line break. Unavailable stored values are not assumed empty.')
        actions = FlowBar(body);actions.pack(fill='x',pady=8)
        self.preview_button = actions.add(ttk.Button(actions,text='Preview changes',style='Annotation.TButton',command=self.preview))
        self.apply_button = actions.add(ttk.Button(actions,text='Publish annotations',style='Annotation.TButton',command=self.apply))
        self.stop_button = actions.add(ttk.Button(actions,text='Stop waiting',style='Annotation.TButton',command=self.cancel))
        self.copy_button = actions.add(ttk.Button(actions,text='Copy draft',style='Annotation.TButton',command=self.copy_draft))
        self.read_button = actions.add(ttk.Button(actions,text='Read exact field…',style='Annotation.TButton',command=self.read_field))
        actions.add(ttk.Button(actions,text='Close',style='Annotation.TButton',command=self.request_close))
        actions.add(ttk.Checkbutton(actions,text='Raw details',variable=self.raw,style='Annotation.TCheckbutton',command=self.render_detail))
        self.label(body, 'Preview / receipt')
        area = ttk.Frame(body);area.pack(fill='x')
        self.detail = tk.Text(area,height=7,width=28,wrap='word',bg='#151f30',fg='#e1e9f5',font=('Consolas',10))
        scroll = ttk.Scrollbar(area,command=self.detail.yview);scroll.pack(side='right',fill='y')
        self.detail.configure(yscrollcommand=scroll.set,state='disabled');self.detail.pack(fill='x',expand=True)
        self.detail.bind('<Tab>',lambda e:(e.widget.tk_focusNext().focus_set(),'break')[1])
        self.detail.bind('<Shift-Tab>',lambda e:(e.widget.tk_focusPrev().focus_set(),'break')[1])
        self.label(body,variable=self.status)
        self.bind('<Escape>',lambda _e:self.request_close())
        self.bind('<MouseWheel>',self.wheel,add='+')
        self.protocol('WM_DELETE_WINDOW',self.request_close)
        self.bind('<Destroy>',self.closed,add='+')
        self.controls();fit_popout_window(self,round(680*scale),round(780*scale),parent)

    def label(self, parent, text='', variable=None):
        widget = ttk.Label(parent,text=text,textvariable=variable,wraplength=500,justify='left')
        widget.pack(fill='x',pady=3)
        widget.bind('<Configure>',lambda e:widget.configure(wraplength=max(100,e.width)))
        return widget

    def wheel(self,event):
        if isinstance(event.widget,(tk.Text,ttk.Combobox,ttk.Scrollbar)):
            return  # These controls keep their own scrolling/selection behavior.
        if self.viewport.contains(event.widget) or event.widget is self.viewport.canvas:
            if event.delta:
                steps = max(1, abs(int(event.delta)) // 120)
                self.viewport.canvas.yview_scroll(-steps if event.delta>0 else steps,'units')
                return 'break'

    def text_changed(self,event):
        if event.widget.edit_modified():
            event.widget.edit_modified(False);self.changed()

    def changed(self):
        self.review = None
        if self.job is None:
            self.status.set('Draft changed. Preview again before publishing; unchecked fields are preserved.')
            if hasattr(self,'detail'):
                self.detail_data=None;self.write('Preview no longer current. Choose Preview changes.')
        if hasattr(self,'apply_button'):self.controls()

    def controls(self):
        editable = self.writable and self.job is None
        pending = self.job is not None and not self.job.done
        for field,text in self.inputs.items():
            self.checks[field].state(['!disabled'] if editable else ['disabled'])
            self.clear_buttons[field].state(['!disabled'] if editable else ['disabled'])
            text.configure(state='normal' if editable and self.selected[field].get() else 'disabled')
            if field in self.format_selectors:
                self.format_selectors[field].configure(state='readonly' if editable and self.selected[field].get() else 'disabled')
        self.preview_button.state(['!disabled'] if editable else ['disabled'])
        self.apply_button.state(['!disabled'] if editable and self.review is not None else ['disabled'])
        self.stop_button.state(['!disabled'] if pending else ['disabled'])
        self.read_button.state(['!disabled'] if self.writable else ['disabled'])

    def patch(self):
        return annotation_patch({k:v.get() for k,v in self.selected.items()},
            {k:v.get('1.0','end-1c') for k,v in self.inputs.items()}, {k:v.get() for k,v in self.formats.items()})

    def clear_field(self,field):
        if self.job is not None or not self.writable:return
        self.selected[field].set(True)
        if field in self.formats:self.formats[field].set('One per line')
        self.inputs[field].delete('1.0','end');self.inputs[field].edit_modified(False);self.changed()
        self.status.set('Clear '+field+' selected. Preview and Publish are still required.')

    def write(self,text):
        self.detail.configure(state='normal');self.detail.delete('1.0','end');self.detail.insert('1.0',text);self.detail.configure(state='disabled')

    def render_detail(self):
        if self.detail_data is None:return
        if self.raw.get():
            self.write(json.dumps(self.detail_data,ensure_ascii=False,indent=2));return
        def show(value):
            if value == '' or value == []:return '(empty)'
            return value if isinstance(value,str) else json.dumps(value,ensure_ascii=False)
        if self.detail_kind == 'preview':
            parts=[]
            for field,change in self.detail_data.items():
                before=change['before'];state=before.get('status','missing').replace('_',' ')
                parts.append(field.title()+' — '+change['action']+'\nBefore ('+state+'): '+
                    (show(before['value']) if 'value' in before else '(not available in this snapshot)')+
                    '\nAfter: '+show(change['after']))
            self.write('\n\n'.join(parts))
        else:
            data=self.detail_data;result=data.get('result') or {}
            self.write(self.job.status+'\n\nMessage: '+data['message_id']+'\nSnapshot revision: '+data['revision']+
                '\nPublication: '+data['publication_id']+'\n'+
                '\n'.join(r['phase']+' request: '+str(r['request_id']) for r in data['requests'])+
                '\nEffect: '+str(result.get('effect_status','not confirmed'))+
                '\nChanged fields: '+', '.join(result.get('changed_fields',[]))+
                '\nResult revision: '+str(result.get('after_revision','not received')))

    def preview(self):
        if self.job is not None or not self.writable:return
        self.review = None
        try:
            patch = self.patch()
            fields = self.row['card']['fields']
            changes = {k:dict(before=fields.get(k,{'status':'missing'}),after=v,
                             action='clear' if not v else 'replace') for k,v in patch.items()}
            self.detail_data,self.detail_kind=changes,'preview';self.render_detail()
            self.review = deepcopy(patch)
            self.status.set('Preview only — no command sent. Publish will freeze this exact message, then apply only these fields.')
            self.update_idletasks();self.viewport.reveal(self.detail)
        except (ValueError,TypeError,KeyError) as error:
            self.status.set('Cannot preview: '+str(error)+'. Draft retained.')
        self.controls()

    def apply(self):
        if self.job is not None or not self.writable or self.review is None:return
        try:
            if self.patch()!=self.review:
                raise ValueError('Draft changed; preview it again')
            self.job = MetadataPublication(self.row,self.review,root=self.root_path,send=self.send,receipt_reader=self.reader)
            self.job.start();self.poll()
        except (ValueError,TypeError) as error:
            self.review=None;self.status.set(str(error)+'. Draft retained.');self.controls()

    def poll(self):
        if self._after is not None:self.after_cancel(self._after)
        self._after=None
        self.job.poll();self.status.set(self.job.status+' Draft retained; copy it before closing.')
        self.detail_data=dict(message_id=self.row['message_id'],revision=self.row['card']['revision'],
            publication_id=self.job.publication_id,requests=self.job.requests,result=self.job.result)
        self.detail_kind='receipt';self.render_detail()
        if not self.job.done:self._after=self.after(250,self.poll)
        self.controls()

    def cancel(self):
        if self._after is not None:self.after_cancel(self._after);self._after=None
        if self.job:self.job.cancel();self.status.set(self.job.status+' Draft retained.')
        if self.detail_kind=='receipt':self.render_detail()
        self.controls()

    def copy_draft(self):
        draft=dict(message_id=self.row.get('message_id'),revision=(self.row.get('card') or {}).get('revision'),
            selected={k:v.get() for k,v in self.selected.items()},texts={k:v.get('1.0','end-1c') for k,v in self.inputs.items()},
            formats={k:v.get() for k,v in self.formats.items()},publication_id=self.job.publication_id if self.job else None,
            requests=self.job.requests if self.job else [])
        self.clipboard_clear();self.clipboard_append(json.dumps(draft,ensure_ascii=False,indent=2))
        self.status.set('Copied draft and exact source/receipt identities. This is not an executable command or an automatic retry.')

    def read_field(self):
        previous=getattr(self,'field_reader',None)
        if previous is not None and previous.winfo_exists():previous.lift();return previous
        field=next((k for k,v in self.selected.items() if v.get()),'comment')
        self.field_reader=CardFieldReader(self,self.row,root=self.root_path,send=self.send,field=field,receipt_reader=self.reader)
        return self.field_reader

    def request_close(self):
        if any(v.get() for v in self.selected.values()) or self.job is not None:
            if not messagebox.askyesno('Close annotation draft?',
                    'The local draft will close. Use Copy draft to keep it. A submitted command may still finish. Close?',parent=self):return
        self.destroy()

    def closed(self,event):
        if event.widget is self:
            if self._after is not None:self.after_cancel(self._after);self._after=None
            if self.job:self.job.cancel()


class ConversationCardInspector(tk.Toplevel):
    """Inspect one snapshot; local overrides never become original message edits."""
    def __init__(self, app, row, *, navigator, root, send, receipt_reader=wait_for_command_receipt):
        super().__init__(app)
        self.row, self.navigator, self.root_path, self.send = deepcopy(row), navigator, root, send
        self.receipt_reader = receipt_reader
        self.submission, self._poll_after = None, None
        self.title('Aurora · Conversation card')
        scale = ui_scale(app)
        self.minsize(round(380*scale), round(320*scale))
        viewport = FocusViewport(self, background='#0b1320', padding=12)
        viewport.pack(fill='both',expand=True)
        body = viewport.inner
        self.view = tk.StringVar(self, value=navigator.card_overrides.get(row['message_id'],navigator.card_view.get()))
        self.missing_view=getattr(navigator,'card_missing_view',None) or tk.StringVar(self,value='Next available')
        self.status = tk.StringVar(self, value='Display only. Originals and model input are unchanged. Saved references are not freshly verified.')
        heading=ttk.Label(body,text='Message card snapshot · '+row['message_id'][:48],wraplength=500)
        heading.pack(fill='x');heading.bind('<Configure>',lambda e:heading.configure(wraplength=max(100,e.width)))
        style=ttk.Style(self)
        style.map('CardView.TCombobox',fieldbackground=[('readonly','#18283c')],foreground=[('readonly','#e1e9f5')])
        controls=FlowBar(body);controls.pack(fill='x',pady=6)
        chooser=ttk.Combobox(controls,values=CARD_VIEWS,textvariable=self.view,state='readonly',width=18,style='CardView.TCombobox')
        controls.add(chooser);chooser.bind('<<ComboboxSelected>>',lambda _e:self.render())
        controls.add(ttk.Label(controls,text='Missing field'))
        missing=ttk.Combobox(controls,values=tuple(MISSING_VIEWS),textvariable=self.missing_view,state='readonly',width=18,style='CardView.TCombobox')
        controls.add(missing);missing.bind('<<ComboboxSelected>>',lambda _e:self.render())
        self.show_button=controls.add(ttk.Button(controls,text='Use in this view',command=self.use_view))
        self.save_button=controls.add(ttk.Button(controls,text='Save preferred view',command=self.save))
        area=ttk.Frame(body);area.pack(fill='both',expand=True)
        self.text=tk.Text(area,height=9,width=28,wrap='word',bg='#151f30',fg='#e1e9f5',padx=10,pady=8,font=('Segoe UI',11))
        sy=ttk.Scrollbar(area,command=self.text.yview);sy.pack(side='right',fill='y')
        self.text.configure(yscrollcommand=sy.set);self.text.pack(fill='both',expand=True)
        self.text.tag_configure('card_notice',foreground='#ff8989')
        hint=ttk.Label(body,text='References · select to inspect; Enter or double-click expands a field.',wraplength=500)
        hint.pack(fill='x',pady=(8,3));hint.bind('<Configure>',lambda e:hint.configure(wraplength=max(100,e.width)))
        refs=ttk.Frame(body);refs.pack(fill='x')
        self.references=ttk.Treeview(refs,show='tree',height=5,selectmode='browse')
        rs=ttk.Scrollbar(refs,command=self.references.yview);rs.pack(side='right',fill='y')
        self.references.configure(yscrollcommand=rs.set);self.references.pack(fill='x',expand=True)
        self.references.bind('<<TreeviewSelect>>',self.inspect_reference)
        self.references.bind('<Return>',self.expand_reference)
        self.references.bind('<Double-1>',self.expand_reference)
        detail_area=ttk.Frame(body);detail_area.pack(fill='x',pady=5)
        self.detail=tk.Text(detail_area,height=5,width=28,wrap='word',bg='#151f30',fg='#e1e9f5',font=('Consolas',9))
        ds=ttk.Scrollbar(detail_area,command=self.detail.yview);ds.pack(side='right',fill='y')
        self.detail.configure(yscrollcommand=ds.set);self.detail.pack(fill='x',expand=True)
        for widget in (self.text,self.detail):
            widget.bind('<Tab>',lambda e:(e.widget.tk_focusNext().focus_set(),'break')[1])
            widget.bind('<Shift-Tab>',lambda e:(e.widget.tk_focusPrev().focus_set(),'break')[1])
        actions=FlowBar(body);actions.pack(fill='x')
        actions.add(ttk.Button(actions,text='Read exact field…',command=self.open_field_reader))
        actions.add(ttk.Button(actions,text='Annotations…',command=self.open_annotations))
        actions.add(ttk.Button(actions,text='Copy reference / read command',command=self.copy_detail))
        actions.add(ttk.Button(actions,text='Close',command=self.destroy))
        label=ttk.Label(body,textvariable=self.status,wraplength=500,justify='left');label.pack(fill='x',pady=5)
        label.bind('<Configure>',lambda e:label.configure(wraplength=max(100,e.width)))
        self.bind('<Escape>',lambda _e:self.destroy())
        self.bind('<Destroy>',self._closed,add='+')
        self.render()
        fit_popout_window(self,round(720*scale),round(750*scale),app)

    def _write(self, widget, text):
        widget.configure(state='normal');widget.delete('1.0','end');widget.insert('1.0',text);widget.configure(state='disabled')

    def render(self):
        preview=card_preview(self.row,self.view.get(),missing_view=MISSING_VIEWS[self.missing_view.get()])
        self._write(self.text,'\n'.join(preview['notices'])+('\n\n' if preview['notices'] else '')+preview['text'])
        if preview['notices']:
            self.text.tag_add('card_notice','1.0',f"1.0+{len(chr(10).join(preview['notices']))}c")
        self.links=preview['links']
        self.references.delete(*self.references.get_children())
        for index,item in enumerate(self.links):
            suffix=(' · '+item['reference']['availability']) if 'reference' in item else ''
            self.references.insert('','end',iid=str(index),text=item['label']+suffix)
        self._write(self.detail,f"Snapshot saved: {preview['saved']} · Showing: {preview['effective']}\n"
                    'Snapshot revision: '+str(preview['source_revision'])+'\n'
                    +(field_read_command(self.row,preview['requested'] if preview['effective']=='unavailable' else preview['effective']) or 'Exact bounded field read unavailable for this snapshot.'))
        can_save=(self.row.get('retained') is True and not self.row.get('historical_revision') and not self.row.get('event')
                  and bool(field_read_command(self.row)) and self.view.get()!='Saved preference' and self.submission is None)
        self.save_button.state(['!disabled'] if can_save else ['disabled'])

    def use_view(self):
        self.navigator.card_overrides[self.row['message_id']]=self.view.get()
        self.navigator.on_change()
        self.status.set('Temporary display override applied to this message. Use Original to opt out; Reset view clears overrides.')

    def inspect_reference(self,_event=None):
        chosen=self.references.selection()
        if chosen:
            item=self.links[int(chosen[0])]
            if item['kind']=='field':
                details=item['label']+' · Enter or double-click to inspect this field.'
            else:
                ref=item['reference']
                details=(ref['uri']+'\nRecorded availability: '+ref['availability']+'\nRevision: '+str(ref['revision'] or 'unknown')
                         +'\nRole: '+', '.join(item.get('roles',[item['kind']]))
                         +'\nEvidence: '+item.get('evidence','not declared'))
                if item.get('description'):details+='\n'+item['description']
            self._write(self.detail,details+'\nRecorded pointer only; target not opened or revalidated.')

    def expand_reference(self,_event=None):
        chosen=self.references.selection()
        if chosen:
            item=self.links[int(chosen[0])]
            if item['kind']=='field':
                self.view.set(item['field']);self.render()
            else:
                self.inspect_reference()
        return 'break'

    def copy_detail(self):
        self.clipboard_clear();self.clipboard_append(self.detail.get('1.0','end-1c'))
        self.status.set('Copied pointer / bounded read text. Nothing executed or included in a model request.')

    def open_field_reader(self):
        previous=getattr(self,'field_reader',None)
        if previous is not None and previous.winfo_exists():previous.lift();return previous
        field=card_preview(self.row,self.view.get(),missing_view=MISSING_VIEWS[self.missing_view.get()])['requested']
        self.field_reader=CardFieldReader(self,self.row,root=self.root_path,send=self.send,field=field,receipt_reader=self.receipt_reader)
        return self.field_reader

    def open_annotations(self):
        previous=getattr(self,'annotation_editor',None)
        if previous is not None and previous.winfo_exists():previous.lift();return previous
        self.annotation_editor=MessageAnnotationEditor(self,self.row,root=self.root_path,send=self.send,
                                                       receipt_reader=self.receipt_reader)
        return self.annotation_editor

    def save(self):
        if self.submission is not None:
            return
        self.submission=PreferencePublication(self.row,self.view.get(),root=self.root_path,send=self.send,receipt_reader=self.receipt_reader)
        self.save_button.state(['disabled']);self.submission.start();self.poll()

    def poll(self):
        if self._poll_after is not None:self.after_cancel(self._poll_after)
        self._poll_after=None
        self.submission.poll();self.status.set(self.submission.status)
        if not self.submission.done:self._poll_after=self.after(250,self.poll)

    def _closed(self,event):
        if event.widget is self and self._poll_after is not None:
            self.after_cancel(self._poll_after);self._poll_after=None
