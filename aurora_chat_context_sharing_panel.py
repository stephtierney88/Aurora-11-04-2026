"""Operator review of selected reference text using the existing Chat receipt client."""
from copy import deepcopy
import tkinter as tk
from tkinter import ttk
import uuid

from aurora_chat_catalog import ID
from aurora_chat_context import context_reference
from aurora_chat_context_sharing import SCHEMA, checked_copy_plan
from aurora_chat_history import event_identity
from aurora_input_recovery import is_digest
from aurora_panel_layout import FlowBar, bind_label_wrap


def _caption(row):
    label = ' '.join(row['label'].split())
    return label + ('…' if row['label_truncated'] else '')


def _chat_name(row):
    return row['metadata']['title'] + ' · ' + row['chat_id'][-8:]


def _check_page(value, scope, source_id):
    for key, chat in (('source',source_id),('destination',scope['chat_id'])):
        page = value[key]
        if (page['scope'] != dict(scope,chat_id=chat) or not is_digest(page['version'])
                or type(page['revision']) is not int or page['revision'] < 0
                or type(page['members']) is not list or len(page['members']) > 8):
            raise ValueError('The reference page belongs to a different Chat or revision.')
        if page['revision']:
            if context_reference(page['reference'])['version'] != page['version']:
                raise ValueError('Reference version mismatch.')
        elif page['members'] or page['reference'] is not None:
            raise ValueError('An empty Chat cannot have saved references.')
        for i,row in enumerate(page['members']):
            if (type(row.get('index')) is not int or row['index'] != i or not is_digest(row['sha256'])
                    or type(row['label']) is not str or type(row['label_truncated']) is not bool
                    or type(row['characters']) is not int or not 1 <= row['characters'] <= 8000):
                raise ValueError('Invalid saved reference metadata.')
    for row in value['source']['members']:
        slots = row['local_matches']
        if (type(slots) is not list or len(slots)>8 or
                any(type(i) is not int or not 0<=i<len(value['destination']['members']) for i in slots)):
            raise ValueError('Invalid local reference mapping.')


def _review_text(value, page):
    """Describe the recipient impact in ordinary language. Keep raw bodies separate."""
    lines = [f"Source revision {value['source_revision']}   →   Destination revision {value['destination_revision']}",
             f"References   {value['reference_count_before']} → {value['reference_count_after']} of 8",
             f"Saved context   {value['saved_bytes_before']:,} → {value['saved_bytes_after']:,} bytes "
             f"({value['saved_bytes_delta']:+,}) of {value['saved_byte_limit']:,}",
             f"History needs {value['history_bytes_required']:,} bytes. "
             f"{value['history_bytes_available']:,} bytes and {value['history_events_available']} records remain.",
             'Local instructions stay unchanged. Sizes describe saved text. Token use depends on your next request.', '']
    names = dict(append='Add',replace='Replace local text',already_present='Already saved',
                 conflict='Choose Keep local or Replace',ambiguous_label='Resolve duplicate labels first')
    for row in value['changes']:
        member=page['source']['members'][row['source_index']]
        before=''
        if row['action'] in ('replace','conflict'):
            local=page['destination']['members'][row['target_index']]
            before=f"{local['characters']:,} → "
        lines.append(f"{names[row['action']]}   ·   {_caption(member)}   ·   {before}{member['characters']:,} characters")
    for i in value['excluded']:
        lines.append('Skip   ·   '+_caption(page['source']['members'][i]))
    reasons=dict(label_conflict='Resolve each label conflict in Choose references, then preview again.',
                 reference_limit='Choose fewer references. A Chat can hold up to eight.',
                 byte_limit='Choose less text. The saved configuration limit is 16 KiB.',
                 already_present='All selected references are already saved. Nothing to copy.',
                 history_capacity='This Chat has too little history space. No records will be removed.')
    if value['issues']:lines.extend(['']+[reasons[x] for x in value['issues']])
    lines.extend(['', 'Source Chat   '+page['source']['scope']['chat_id'],
                  'Destination Chat   '+page['destination']['scope']['chat_id'],
                  'Source version   '+page['source']['version'],
                  'Destination version   '+page['destination']['version'],
                  'Review   '+value['review_sha256']])
    return '\n'.join(lines)


class ReferenceCopyWindow(tk.Toplevel):
    """One destination, explicit browsing and one approval bound to one preview."""
    def __init__(self, editor):
        super().__init__(editor)
        self.editor=editor
        self.host=editor.host
        self.key=editor.key
        self.scope=editor.scope()
        self.destination=dict(catalog_id=self.key[0],chat_id=self.key[1])
        self.closed=False
        self.retired=False
        self.issued=None
        self.page=None
        self.review=None
        self.chosen={}
        self.next_read=None
        self.source_ids=[]
        self.offset=0
        self.total=0
        self.title('Copy saved references')
        self.transient(self.host.winfo_toplevel())
        self.geometry('760x650')
        self.minsize(440,530)
        self.protocol('WM_DELETE_WINDOW',self.destroy)
        self.bind('<Escape>',lambda _event:self.destroy())
        root=ttk.Frame(self,padding=10)
        root.pack(fill='both',expand=True)
        destination=_chat_name(self.host.rows[self.key[1]])
        self._label(root,'Copy into   '+destination,style='Header.TLabel')
        self._label(root,'Copies saved reference text only. Your draft, instructions and queued messages stay unchanged.')
        self.status=tk.StringVar(value='Choose another Chat, then Load references.')
        controls=FlowBar(root)
        controls.pack(side='bottom',fill='x',pady=(5,0))
        self.inspect_button=self._button(controls,'Inspect prior copy',self.inspect)
        self.close_button=self._button(controls,'Close',self.destroy)
        note=ttk.Label(root,textvariable=self.status,justify='left')
        note.pack(side='bottom',fill='x',pady=(6,0))
        bind_label_wrap(note)
        self.tabs=ttk.Notebook(root)
        self.tabs.pack(fill='both',expand=True,pady=(6,0))
        self.pick=ttk.Frame(self.tabs,padding=6)
        self.read_tab=ttk.Frame(self.tabs,padding=6)
        self.confirm=ttk.Frame(self.tabs,padding=6)
        for tab,title in ((self.pick,'Choose references'),(self.read_tab,'Read text'),(self.confirm,'Review and save')):
            self.tabs.add(tab,text=title)
        self._label(self.pick,'Source Chat')
        self.source=ttk.Combobox(self.pick,state='readonly')
        self.source.pack(fill='x')
        self.source.bind('<<ComboboxSelected>>',self.changed_source)
        nav=FlowBar(self.pick);nav.pack(fill='x',pady=3)
        self.previous=self._button(nav,'Previous Chats',lambda:self.list_page(self.offset-30))
        self.next=self._button(nav,'More Chats',lambda:self.list_page(self.offset+30))
        self.load_button=self._button(nav,'Load references',self.load)
        bottom=FlowBar(self.pick);bottom.pack(side='bottom',fill='x',pady=3)
        self.include=self._button(bottom,'Include',self.toggle)
        self.replace=self._button(bottom,'Replace local',self.allow_replace)
        self.read_source=self._button(bottom,'Read source',lambda:self.read('source'))
        self.read_local=self._button(bottom,'Read local',lambda:self.read('destination'))
        self.preview_button=self._button(bottom,'Preview copy',self.preview)
        self.tree=ttk.Treeview(self.pick,columns=('choice','name','size'),height=4,show='headings',selectmode='browse')
        for name,title,width in (('choice','Decision',122),('name','Reference',224),('size','Chars',70)):
            self.tree.heading(name,text=title)
            self.tree.column(name,width=width,minwidth=55,stretch=name=='name')
        scroll=ttk.Scrollbar(self.pick,command=self.tree.yview)
        scroll.pack(side='right',fill='y')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill='both',expand=True)
        self.tree.bind('<<TreeviewSelect>>',lambda _event:self.controls())
        self.tree.bind('<space>',lambda _event:(self.toggle(),'break')[1])
        self.tree.bind('<Return>',lambda _event:(self.read('source'),'break')[1])
        self.read_heading=tk.StringVar(value='Choose a reference and use Read source or Read local.')
        heading=ttk.Label(self.read_tab,textvariable=self.read_heading,justify='left')
        heading.pack(fill='x');bind_label_wrap(heading)
        reading=FlowBar(self.read_tab);reading.pack(side='bottom',fill='x')
        self._button(reading,'Back to choices',self.back)
        self.more=self._button(reading,'Next excerpt',self.read_more)
        self.text=self._textbox(self.read_tab)
        saving=FlowBar(self.confirm);saving.pack(side='bottom',fill='x')
        self._button(saving,'Back to choices',self.back)
        self.save_button=self._button(saving,'Copy to saved context',self.save)
        self.report=self._textbox(self.confirm)
        self._sources(list(self.host.rows.values()),self.host.offset,self.host.total)
        if self.attempt():
            self.status.set('An earlier copy is unconfirmed. Inspect prior copy before any new save.')
        self.controls()

    @staticmethod
    def _label(parent,text,**kw):
        label=ttk.Label(parent,text=text,justify='left',**kw)
        label.pack(fill='x',pady=2);bind_label_wrap(label)

    @staticmethod
    def _button(bar,label,command):
        return bar.add(ttk.Button(bar,text=label,command=command))

    @staticmethod
    def _textbox(parent):
        text=tk.Text(parent,wrap='word',state='disabled',width=30,height=4,padx=8,pady=8)
        scroll=ttk.Scrollbar(parent,command=text.yview)
        scroll.pack(side='right',fill='y')
        text.configure(yscrollcommand=scroll.set)
        text.pack(fill='both',expand=True)
        return text

    @staticmethod
    def _put(widget,value):
        widget.configure(state='normal')
        widget.delete('1.0','end');widget.insert('1.0',value);widget.see('1.0')
        widget.configure(state='disabled')

    def current(self):
        return bool(not self.closed and not self.retired and self.editor.key==self.key
                    and self.editor.copy_available() and self.scope==self.editor.scope())

    def attempt(self):
        return self.editor.view(self.key).get('copy_attempt')

    def _index(self):
        selection=self.tree.selection()
        return int(selection[0]) if self.page and selection else None

    def source_id(self):
        pos=self.source.current()
        return self.source_ids[pos] if 0<=pos<len(self.source_ids) else None

    def _local(self,index):
        matches=self.page['source']['members'][index]['local_matches']
        return matches[0] if len(matches)==1 else None

    def controls(self):
        if self.closed:return
        if not self.current():
            self.retired=True
            self.status.set('Refresh Chat status. Open the original Chat and Inspect prior copy. No automatic retry.'
                            if self.attempt() else 'The destination or controller changed. Close and reopen this review.')
        idle=self.current() and not self.host.pending
        ready=idle and not self.attempt()
        index=self._index()
        local=self._local(index) if index is not None else None
        self.include.configure(text='Skip' if index in self.chosen else 'Include')
        self.replace.configure(text='Keep local' if self.chosen.get(index)=='replace' else 'Replace local')
        self.source.configure(state='readonly' if ready else 'disabled')
        for widget,enabled in (
            (self.previous,ready and self.offset>0),(self.next,ready and self.offset+30<self.total),
            (self.load_button,ready and self.source_id()),(self.include,ready and index is not None),
            (self.replace,ready and local is not None),(self.read_source,ready and index is not None),
            (self.read_local,ready and local is not None),(self.preview_button,ready and self.chosen),
            (self.more,ready and self.next_read),(self.save_button,ready and self.review and self.review['copy_available']),
            (self.inspect_button,idle and self.attempt())):
            widget.configure(state='normal' if enabled else 'disabled')

    def _sources(self,rows,offset,total):
        choices=[r for r in rows if r['chat_id']!=self.key[1] and r['status']=='created'
                 and not r.get('managed_reviewer') and r.get('metadata')]
        if any(not ID.fullmatch(r['chat_id']) or 'worker_id' in r['metadata'] for r in choices):
            raise ValueError('Invalid source Chat list.')
        self.offset,self.total=offset,total
        self.source_ids=[r['chat_id'] for r in choices]
        self.source.configure(values=[_chat_name(r) for r in choices])
        self.source.set('')
        if len(choices)==1:self.source.current(0)
        self.changed_source()

    def changed_source(self,_event=None):
        self.page=self.review=self.next_read=None
        self.chosen.clear()
        self.tree.delete(*self.tree.get_children())
        self._put(self.text,'');self._put(self.report,'')
        self.read_heading.set('Read a reference from the chosen Chat.')
        if self.source_ids:self.status.set('Choose a source and Load references. Nothing is selected for copying.')
        elif self.total>30:self.status.set('No other ordinary Chat here. Try another page of Chats.')
        else:self.status.set('Create a second ordinary Chat and save a text reference there first.')
        self.controls()

    def _send(self,action,**fields):
        if not self.current() or self.host.pending:return False
        if action!='list':fields['chat_id']=self.key[1]
        self.issued=(action,deepcopy(fields))
        ok=self.host.submit(action,_scope=self.scope,_callback=self.receive,_key=self.key,**fields)
        if not ok:
            self.issued=None
            self.status.set('No confirmed result. Refresh Chat status and inspect any prior copy.')
        self.controls()
        return ok

    def list_page(self,offset):
        if not self.attempt() and 0<=offset<self.total:
            self._send('list',offset=offset,limit=30)

    def load(self):
        if self.current() and not self.host.pending and self.source_id() and not self.attempt():
            self.changed_source()
            self._send('shared_references',source_chat_id=self.source_id())

    def _draw(self):
        selected=self.tree.selection()
        for row in self.page['source']['members']:
            index=row['index']
            state=self.chosen.get(index,'skip')
            if state=='skip':choice='Skip'
            else:choice=str(list(self.chosen).index(index)+1)+(' · Replace' if state=='replace' else ' · Include')
            if row['local_matches'] and state!='replace':choice+=' · local'
            values=(choice,_caption(row),f"{row['characters']:,}")
            if self.tree.exists(str(index)):self.tree.item(str(index),values=values)
            else:self.tree.insert('','end',iid=str(index),values=values)
        if not selected and self.tree.get_children():
            self.tree.selection_set('0');self.tree.focus('0')
        self.controls()

    def choose(self,replace=False):
        if not self.current() or self.host.pending or self.attempt():return
        index=self._index()
        if index is None or replace and self._local(index) is None:return
        if index in self.chosen and (not replace or self.chosen[index]=='replace'):
            del self.chosen[index]
        else:self.chosen[index]='replace' if replace else 'include'
        self.review=None
        self._put(self.report,'Choices changed. Preview again before saving.')
        self._draw()
        self.status.set('References append in the order chosen. Skip and include again to move one to the end.')

    def toggle(self):self.choose()
    def allow_replace(self):self.choose(replace=True)
    def back(self):self.tabs.select(self.pick);self.tree.focus_set()

    def read(self,side):
        index=self._index()
        if index is None:return
        if side=='destination':index=self._local(index)
        if index is not None:self._read(side,index,0)

    def _read(self,side,index,offset):
        if not self.current() or self.host.pending or self.attempt() or not self.page:return
        self._send('read_shared_reference',source_chat_id=self.source_id(),side=side,
            context_reference=self.page[side]['reference'],reference_index=index,offset=offset,limit=2048)

    def read_more(self):
        if self.next_read:self._read(*self.next_read)

    def _plan(self):
        return checked_copy_plan(dict(source_chat_id=self.source_id(),
            source_reference=self.page['source']['reference'],target_version=self.page['destination']['version'],
            include=list(self.chosen),replace=[k for k,v in self.chosen.items() if v=='replace']),self.key[1])

    def preview(self):
        if not self.current() or self.host.pending or self.attempt() or not self.page or not self.chosen:return
        self.review=None
        self._send('preview_context_copy',copy_plan=self._plan(),request_id='copy-'+uuid.uuid4().hex)

    def save(self):
        if (not self.current() or self.host.pending or self.attempt() or not self.review
                or not self.review['copy_available'] or self.review['plan']!=self._plan()):return
        fields=dict(copy_plan=self._plan(),review_sha256=self.review['review_sha256'],
                    request_id=self.review['request_id'])
        self.editor.view(self.key)['copy_attempt']=deepcopy(fields)
        self.review=None
        self.status.set('Waiting for the exact save receipt. No message is being sent.')
        self._send('apply_context_copy',**fields)

    def inspect(self):
        if self.attempt():self._send('inspect_context_copy',**self.attempt())

    def _saved(self,action,fields,value):
        state=self.editor.view(self.key)
        attempt=state.get('copy_attempt')
        if (not attempt or fields!=dict(attempt,chat_id=self.key[1])
                or value.get('request_id')!=attempt['request_id']
                or value.get('review_sha256')!=attempt['review_sha256'] or value.get('plan')!=attempt['copy_plan']):
            raise ValueError('Receipt does not describe this reference copy.')
        if value.get('save_status')=='confirmed':
            receipt=value['receipt']
            saved=context_reference(value['reference'])
            if (receipt.get('scope')!=self.destination or receipt.get('kind')!='chat_context_revision'
                    or receipt.get('runtime_activation') is not False
                    or receipt.get('event_id')!=event_identity(self.destination,'context',attempt['request_id'])
                    or receipt.get('event_id')!=saved['event_id'] or receipt.get('event_hash')!=saved['event_hash']
                    or receipt.get('context_version')!=saved['version']
                    or receipt.get('context_revision')!=value['revision']):
                raise ValueError('The saved reference version does not match its receipt.')
            message=(f"Copy saved as revision {value['revision']}. Draft retained. "
                     "Load saved context to review it. Use Inspect selected before sending the new version.")
            state.update(copy_attempt=None,copy_receipt=deepcopy(value),reviewed=None,base=None,notice=message)
        elif action=='inspect_context_copy' and value.get('save_status')=='not_recorded':
            message='No copy was recorded. Reload references and preview again before saving.'
            state.update(copy_attempt=None,notice=message)
        else:
            raise ValueError('A different operation has this ID. No repeat was attempted.')
        if self.editor.key==self.key:self.editor.render()
        if self.current():
            self.changed_source()
            self.status.set(message)
            self._put(self.report,message+'\n\nRequest   '+attempt['request_id'])
            self.tabs.select(self.confirm)

    def receive(self,request,value):
        action=request['action'];fields=request['fields']
        if (request['scope']!=self.scope or request['key']!=self.key or
                self.issued!=(action,fields)):
            raise ValueError('The reference request changed.')
        self.issued=None
        if action=='list':
            if not self.current():return
            if (value['catalog_id']!=self.key[0] or value['offset']!=fields['offset']
                    or len(value['entries'])>30 or not 0<=value['total']<=128):
                raise ValueError('Source Chat page changed.')
            self._sources(value['entries'],value['offset'],value['total'])
            return
        if (value.get('schema')!=SCHEMA or value.get('scope')!=self.destination
                or value.get('runtime_activation') is not False or value.get('queue_changed') is not False
                or value.get('selected_for_send') is not False):
            raise ValueError('Reference result scope or side effects differ.')
        if action in ('apply_context_copy','inspect_context_copy'):
            self._saved(action,fields,value)
            return
        if not self.current():return
        if action=='shared_references':
            if self.source_id()!=fields['source_chat_id']:return
            _check_page(value,self.destination,self.source_id())
            self.page=value
            self._draw()
            members=value['source']['members']
            self.status.set('Choose a row. Space includes or skips it. Enter reads source text. “Local” means a label matches.' if members
                            else 'No saved reference text here. Instructions are private to the source Chat.')
        elif action=='read_shared_reference':
            side=fields['side'];index=fields['reference_index'];offset=fields['offset']
            if not self.page or self.source_id()!=fields['source_chat_id']:return
            page=self.page[side];member=page['members'][index]
            text=value['text'];end=offset+len(text);total=member['characters']
            if (value['side']!=side or value['member_scope']!=page['scope']
                    or value['reference']!=page['reference'] or value['offset']!=offset
                    or value['member']['index']!=index or value['member']['sha256']!=member['sha256']
                    or type(text) is not str or len(text)!=min(total-offset,fields['limit'])
                    or value['next_offset']!=(end if end<total else None)):
                raise ValueError('Reference excerpt scope or range changed.')
            self.next_read=(side,index,end) if end<total else None
            self._put(self.text,text)
            self.read_heading.set(f"{side.title()}   ·   {_caption(value['member'])}   ·   {offset+1}–{end} of {total}")
            self.status.set('Reading leaves your choices unchanged.')
            self.tabs.select(self.read_tab)
        elif action=='preview_context_copy':
            if not self.page or not self.chosen or self._plan()!=fields['copy_plan']:return
            if (value['plan']!=fields['copy_plan'] or value['request_id']!=fields['request_id']
                    or value['source_revision']!=self.page['source']['revision']
                    or value['destination_reference']!=self.page['destination']['reference']
                    or value['destination_revision']!=self.page['destination']['revision']
                    or value['instructions_changed'] is not False or not is_digest(value['review_sha256'])
                    or value['copy_available'] is not (not value['issues'])
                    or [c['source_index'] for c in value['changes']]!=list(self.chosen)
                    or any(c['sha256']!=self.page['source']['members'][c['source_index']]['sha256']
                           for c in value['changes'])):
                raise ValueError('Reference preview does not match the selected versions.')
            self._put(self.report,_review_text(value,self.page))
            self.review=value
            self.status.set('Check what will change, then copy to saved context. No prompt will be sent.'
                            if value['copy_available'] else 'Nothing saved. Check the review and adjust your choices.')
            self.tabs.select(self.confirm)
        self.controls()

    def failed(self,request):
        if request.get('callback')!=self.receive or self.closed:return
        self.issued=None
        self.review=None
        if self.attempt():
            self.editor.view(self.key)['notice']='Copy unconfirmed. Refresh Chat status and inspect the prior copy.'
            if self.editor.key==self.key:self.editor.render()
        self.status.set('Could not confirm this request. Refresh Chat status. Inspect any prior copy before saving again.')

    def destroy(self):
        if self.closed:return
        self.closed=True
        if self.editor.copy_window is self:self.editor.copy_window=None
        super().destroy()
