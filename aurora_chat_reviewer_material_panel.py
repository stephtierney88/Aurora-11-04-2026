"""Explicit saved version and exact original range picker. No direct file or model access."""
from copy import deepcopy
import tkinter as tk
from tkinter import ttk

from aurora_chat_context import context_reference
from aurora_chat_history_panel import checked_page, PAGE, CHUNK
from aurora_chat_worker_material import TEXT_KINDS
from aurora_panel_layout import FlowBar, FocusViewport, bind_label_wrap

KIND = {'chat_input_original':'User message', 'chat_response_original':'Reply',
        'chat_reader_final':'Reader answer', 'chat_workspace_final':'Workspace answer',
        'chat_context_revision':'Saved context'}


def label(parent, **kwargs):
    widget = ttk.Label(parent, justify='left', **kwargs)
    widget.pack(fill='x', pady=3)
    bind_label_wrap(widget)
    return widget


def textbox(parent, lines, *, writable=False):
    box = ttk.Frame(parent)
    box.pack(fill='both', expand=True, pady=4)
    text = tk.Text(box, width=16, height=lines, wrap='word', padx=9, pady=6, undo=writable,
                   bg='#101b2d', fg='#e2e8f0', insertbackground='#f8fafc', takefocus=True,
                   state='normal' if writable else 'disabled', exportselection=False)
    text.pack(side='left', fill='both', expand=True)
    scroll = ttk.Scrollbar(box, command=text.yview)
    scroll.pack(side='right', fill='y')
    text.configure(yscrollcommand=scroll.set)
    def move(reverse):
        (text.tk_focusPrev() if reverse else text.tk_focusNext()).focus_set()
        return 'break'
    text.bind('<Tab>', lambda _:move(False))
    text.bind('<Shift-Tab>', lambda _:move(True))
    return text


def write(widget, text):
    widget.configure(state='normal')
    widget.delete('1.0','end')
    widget.insert('1.0',text)
    widget.configure(state='disabled')
    widget.yview_moveto(0)


def table(parent, columns, height=4):
    box = ttk.Frame(parent)
    box.pack(fill='x', pady=5)
    box.columnconfigure(0,weight=1)
    tree = ttk.Treeview(box, columns=[c[0] for c in columns], height=height,
                        show='headings', selectmode='browse', takefocus=True)
    for name, heading, width in columns:
        tree.heading(name,text=heading)
        tree.column(name,width=width,minwidth=min(width,64),stretch=True)
    tree.grid(row=0,column=0,sticky='nsew')
    vert = ttk.Scrollbar(box,command=tree.yview)
    vert.grid(row=0,column=1,sticky='ns')
    horiz = ttk.Scrollbar(box,orient='horizontal',command=tree.xview)
    horiz.grid(row=1,column=0,sticky='ew')
    tree.configure(yscrollcommand=vert.set,xscrollcommand=horiz.set)
    return tree


def enable(widget, value):
    widget.state(['!disabled'] if value else ['disabled'])


def exact_excerpt(value, *, scope, event, offset, limit=CHUNK):
    text = value.get('text')
    size = value.get('total_chars')
    if (value.get('scope') != scope or value.get('event_id') != event['event_id']
            or value.get('event_hash') != event['event_hash'] or value.get('offset') != offset
            or type(text) is not str or type(size) is not int or not 0 <= offset <= size
            or len(text) != min(size-offset,limit) or value.get('omitted_before') != offset
            or value.get('omitted_after') != size-offset-len(text)
            or value.get('included_in_model_context') is not False):
        raise ValueError('The excerpt does not match the selected original. Refresh before choosing text.')
    return deepcopy(value)


class MaterialPicker(FocusViewport):
    """Each use is explicit. Selection changes invalidate a pending excerpt, never retarget it."""
    def __init__(self, tabs, window):
        super().__init__(tabs,padding=10)
        self.review = window
        self.snapshot = None
        self.excerpts = []
        self.page = None
        self.after_seq = 0
        self.rows = {}
        self.original = None
        self.selected_id = None
        frame = self.inner
        label(frame,text='Only text you add here will accompany the objective. Saved instructions keep their System role.')
        choices = FlowBar(frame)
        choices.pack(fill='x',pady=4)
        self.latest_button = choices.add(ttk.Button(choices,text='Use latest saved context',command=self.latest))
        self.remove_snapshot = choices.add(ttk.Button(choices,text='Remove context',command=lambda:self.choose_snapshot(None)))
        label(frame,textvariable=window.selection)
        actions = FlowBar(frame)
        actions.pack(fill='x',pady=3)
        self.load_button = actions.add(ttk.Button(actions,text='Load history',command=lambda:self.load(0)))
        self.back = actions.add(ttk.Button(actions,text='Previous page',command=lambda:self.load(max(0,self.after_seq-PAGE))))
        self.more = actions.add(ttk.Button(actions,text='Next page',command=lambda:self.load(self.page['next_after'])))
        self.page_info = tk.StringVar(value='Message text and saved versions from the parent Chat only.')
        label(frame,textvariable=self.page_info)
        self.tree = table(frame,[('seq','Event',65),('kind','Original',176),('detail','Version',148)])
        self.tree.bind('<<TreeviewSelect>>', self.select)
        self.tree.bind('<Return>',lambda _:self.inspect())
        bar = FlowBar(frame)
        bar.pack(fill='x')
        self.read_button = bar.add(ttk.Button(bar,text='Inspect message',command=self.inspect))
        self.previous_text = bar.add(ttk.Button(bar,text='Earlier text',command=lambda:self.read(max(0,self.original['offset']-CHUNK))))
        self.next_text = bar.add(ttk.Button(bar,text='More text',command=lambda:self.read(self.original['offset']+CHUNK)))
        self.detail = tk.StringVar(value='Highlight a passage or add the whole displayed excerpt. Each excerpt can contain up to 2,048 characters.')
        label(frame,textvariable=self.detail)
        self.text = textbox(frame,6)
        controls = FlowBar(frame)
        controls.pack(fill='x')
        self.include = controls.add(ttk.Button(controls,text='Add excerpt',command=self.add))
        self.undo = controls.add(ttk.Button(controls,text='Remove last excerpt',command=self.remove))
        self.done = controls.add(ttk.Button(controls,text='Back to setup',command=window.show_setup))

    def controls(self, idle):
        row = self.rows.get(self.selected_id)
        original = self.original
        self.read_button.configure(text='Use saved version' if row and row['kind']=='chat_context_revision' else 'Inspect message')
        for button, ok in ((self.load_button,True),(self.latest_button,True),(self.remove_snapshot,self.snapshot),
                           (self.back,self.after_seq>0),(self.more,self.page and self.page['next_after']),
                           (self.read_button,row),(self.previous_text,original and original['omitted_before']),
                           (self.next_text,original and original['omitted_after']),
                           (self.include,original and len(self.excerpts)<8),(self.undo,self.excerpts)):
            enable(button,idle and ok)

    def clear(self):
        self.snapshot = None
        self.excerpts.clear()
        self.original = None
        self.selected_id = None
        self.tree.selection_remove(*self.tree.selection())
        write(self.text,'')
        self.update_selection()

    def update_selection(self):
        context = f"Saved context v{self.snapshot['revision']} including instructions" if self.snapshot else 'No saved context'
        count = len(self.excerpts)
        markers = ', '.join(f"#{e['sequence']} ({e['length']} chars)" for e in self.excerpts)
        self.review.selection.set(f'{context}  ·  {count} excerpt'+('' if count==1 else 's')+('  ·  '+markers if markers else ''))
        self.review.changed()

    def ranges(self):
        return [{k:v for k,v in item.items() if k!='sequence'} for item in self.excerpts]

    def latest(self):
        self.review.submit('context')

    def choose_snapshot(self, snapshot):
        self.snapshot = deepcopy(snapshot)
        self.update_selection()
        self.review.status.set('Saved context selected. Check the instruction count in Preview.' if snapshot else 'Saved context removed.')

    def load(self, offset):
        if offset is not None:self.review.submit('history', after=offset,limit=PAGE)

    def select(self, _event=None):
        selected = self.tree.selection()
        key = selected[0] if selected else None
        if key != self.selected_id:
            self.selected_id = key
            self.original = None
            write(self.text,'')
            self.detail.set('Choose Use saved version to copy this revision including instructions.' if
                self.rows.get(key,{}).get('kind')=='chat_context_revision' else 'Inspect a message before adding any text.')
        self.review.controls()

    def inspect(self):
        if self.review.created or self.review.pending:return
        row = self.rows.get(self.selected_id)
        if not row:return
        if row['kind']=='chat_context_revision':
            ref=context_reference(dict(event_id=row['event_id'], event_hash=row['event_hash'], version=row['context_version']))
            self.choose_snapshot(dict(reference=ref,revision=row['context_revision']))
        else:self.read(0)

    def read(self, offset):
        row = self.rows.get(self.selected_id)
        if row and row['kind'] in TEXT_KINDS:
            self.review.submit('read_original',event_id=row['event_id'],event_hash=row['event_hash'],offset=offset,limit=CHUNK)

    def add(self):
        value = self.original
        if not value or value['event_id']!=self.selected_id:return
        sel = self.text.tag_ranges('sel')
        start = len(self.text.get('1.0',sel[0])) if sel else 0
        end = min(len(self.text.get('1.0',sel[1])),len(value['text'])) if sel else len(value['text'])
        if not value['text'][start:end].strip():
            self.review.status.set('Select some nonempty text.')
            return
        row = dict(event_id=value['event_id'],event_hash=value['event_hash'],offset=value['offset']+start,
                   length=end-start, sequence=self.rows[self.selected_id]['sequence'])
        if row in self.excerpts:
            self.review.status.set('That exact passage is already selected.')
            return
        if len(self.excerpts)>=8:return
        self.excerpts.append(row)
        self.update_selection()
        self.review.status.set(f"Added {end-start} characters as reference text.")

    def remove(self):
        if self.excerpts:
            self.excerpts.pop()
            self.update_selection()

    def receive(self, action, fields, value):
        scope = self.review.source_scope
        if action=='context':
            if value.get('scope')!=scope or type(value.get('revision')) is not int:
                raise ValueError('The saved context belongs to a different Chat.')
            if value.get('reference') is None:
                raise ValueError('No saved context exists in this Chat. The selection is unchanged.')
            self.choose_snapshot(dict(reference=context_reference(value['reference']),revision=value['revision']))
            self.original=None
            config=value['config']
            write(self.text,'System instructions\n'+(config['instructions'] or '(empty)')+
                  '\n\nSaved references\n'+('\n'.join(ref['label'] for ref in config['references']) or '(none)'))
            self.detail.set('Saved context is selected, including all its references. Remove context to exclude it.')
        elif action=='history':
            page = checked_page(value,scope,fields['after'])
            self.page, self.after_seq = page, fields['after']
            self.rows = {v['event_id']:v for v in page['entries'] if v['kind'] in KIND}
            self.tree.delete(*self.tree.get_children())
            self.selected_id = self.original = None
            write(self.text,'')
            for key, item in self.rows.items():
                detail='v'+str(item['context_revision']) if item['kind']=='chat_context_revision' else item['event_hash'][:12]
                self.tree.insert('', 'end', iid=key, values=(item['sequence'],KIND[item['kind']],detail))
            self.page_info.set(f"Events {self.after_seq+1}–{self.after_seq+len(page['entries'])} of {page['total_events']} · {len(self.rows)} eligible")
            self.review.status.set('Choose an item to inspect or use.' if self.rows else 'No eligible messages on this page.')
        elif action=='read_original':
            if self.selected_id!=fields['event_id']:
                raise ValueError('Selection changed while reading. Inspect the current message again.')
            self.original = exact_excerpt(value, scope=scope, event=fields, offset=fields['offset'])
            write(self.text,self.original['text'])
            end = value['offset'] + len(value['text'])
            self.detail.set(f"Characters {value['offset']+1}–{end} of {value['total_chars']}. Highlight a passage or add all shown text.")
            self.review.status.set('Inspecting only. Use Add excerpt to include text.')
            self.reveal(self.include)
