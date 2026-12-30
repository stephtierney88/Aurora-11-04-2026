"""Bounded selected-Chat chronology and hash-bound original reads via receipts."""
from copy import deepcopy
import json
import tkinter as tk
from tkinter import ttk

from aurora_panel_layout import FlowBar,bind_label_wrap

PAGE=30
CHUNK=2048
MESSAGES={'chat_input_original','chat_response_original'}
LABELS={'chat_input_original':'User input','chat_response_original':'Recorded reply',
        'chat_turn_delivery':'Delivery evidence','chat_context_revision':'Saved context','chat_history_scope':'History scope'}


def checked_page(value,scope,after):
    """Validate page identity/coverage without importing any original body."""
    rows=value.get('entries');total=value.get('total_events');next_after=value.get('next_after')
    if value.get('scope')!=scope or type(rows) is not list or len(rows)>PAGE or type(total) is not int or total<0:
        raise ValueError('History page scope or coverage is invalid.')
    if any(row.get('scope')!=scope or row.get('sequence')!=after+i+1 or not isinstance(row.get('event_id'),str)
           or not isinstance(row.get('event_hash'),str) or not isinstance(row.get('kind'),str) for i,row in enumerate(rows)):
        raise ValueError('History page contains a foreign or out-of-order reference.')
    end=after+len(rows)
    if (rows and end>total) or next_after!=(end if rows and end<total else None):
        raise ValueError('History continuation does not match this page.')
    if type(value.get('turns')) is not list or len(value['turns'])>PAGE:raise ValueError('Unbounded turn metadata.')
    return deepcopy(value)


class ChatHistoryPane(ttk.Frame):
    def __init__(self,parent,host):
        super().__init__(parent);self.host=host;self.key=None;self.states={}
        self._location=None
        self.mode=tk.StringVar(value='Messages');self.status=tk.StringVar(value='Select a Chat, then Refresh history. Bodies load only on explicit Read original.')
        bar=FlowBar(self);bar.pack(fill='x',pady=5)
        self.refresh_button=bar.add(ttk.Button(bar,text='Refresh history',command=lambda:self.load(0)))
        self.previous=bar.add(ttk.Button(bar,text='Previous events',command=lambda:self.load(max(0,self.view()['after']-PAGE))))
        self.next=bar.add(ttk.Button(bar,text='Next events',command=lambda:self.load(self.view()['page']['next_after'])))
        self.mode_box=bar.add(ttk.Combobox(bar,textvariable=self.mode,values=('Messages','All evidence'),state='readonly',width=14))
        self.mode_box.bind('<<ComboboxSelected>>',self.filter_changed)
        label=ttk.Label(self,textvariable=self.status,justify='left');label.pack(fill='x');bind_label_wrap(label)
        notice=ttk.Label(self,text='Recorded originals only; queued-only inputs may be absent. Inspect queue for those. Reading never attaches content or establishes command completion.',style='Muted.TLabel',justify='left')
        notice.pack(fill='x',pady=4);bind_label_wrap(notice)
        box=ttk.Frame(self);box.pack(fill='x')
        self.tree=ttk.Treeview(box,columns=('seq','kind','phase'),show='headings',height=8,selectmode='browse')
        for name,title,width in (('seq','#',45),('kind','Recorded item',170),('phase','Delivery snapshot',150)):
            self.tree.heading(name,text=title);self.tree.column(name,width=width,stretch=name!='seq')
        self.tree.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(box,command=self.tree.yview);scroll.pack(side='right',fill='y');self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind('<<TreeviewSelect>>',self.select);self.tree.bind('<Return>',lambda _e:self.read_original(0))
        actions=FlowBar(self);actions.pack(fill='x',pady=5)
        self.read_button=actions.add(ttk.Button(actions,text='Read original',command=lambda:self.read_original(0)))
        self.prev_body=actions.add(ttk.Button(actions,text='Previous excerpt',command=lambda:self.read_original(max(0,self.view()['offset']-CHUNK))))
        self.next_body=actions.add(ttk.Button(actions,text='Next excerpt',command=lambda:self.read_original(self.view()['next_body'])))
        self.metadata=actions.add(ttk.Button(actions,text='Show reference metadata',command=self.show_metadata))
        output=ttk.Frame(self);output.pack(fill='both',expand=True)
        self.text=tk.Text(output,width=40,height=14,wrap='word',state='disabled',takefocus=True,bg='#101b2d',fg='#dce6f7')
        self.text.pack(side='left',fill='both',expand=True)
        scrollbar=ttk.Scrollbar(output,command=self.text.yview);scrollbar.pack(side='right',fill='y');self.text.configure(yscrollcommand=scrollbar.set)
        self.text.bind('<Tab>',lambda e:host.advance(e,False));self.text.bind('<Shift-Tab>',lambda e:host.advance(e,True))
        self.controls()

    def view(self,key=None):
        return self.states.setdefault(key or self.key,dict(page=None,after=0,owner=None,selected=None,body='',loaded=False,offset=0,next_body=None,notice=''))

    def current(self):
        owner=self.host.owner or {}
        return bool(self.key and self.view()['owner']==(owner.get('session_id'),owner.get('owner_id')) and owner.get('owner_id'))

    def selected(self):
        if not self.key or not self.view()['page']:return None
        return next((r for r in self.view()['page']['entries'] if r['event_id']==self.view()['selected']),None)

    def switch(self):
        owner=self.host.owner or {};chat=self.host.selected
        key=(owner.get('catalog_id'),chat) if owner.get('catalog_id') and chat in self.host.rows else None
        if key!=self.key:
            if self._location:
                self.view()['notice']='Selection changed. Locate the event again from the original Chat.'
                self._location=None
            self.key=key;self.render()
        else:self.controls()

    def filter_changed(self,_event=None):
        if self.key and self.view().pop('located',None):
            self.view()['notice']='History filter applied.'
        self.render()

    def controls(self):
        bound=bool(self.key and self.host.owner and self.host.owner.get('owner_id'));idle=not self.host.pending
        state=self.view() if self.key else {};page=state.get('page');row=self.selected()
        for button,yes in ((self.refresh_button,bound and idle),
                (self.previous,bound and idle and self.current() and page and state['after']>0),
                (self.next,bound and idle and self.current() and page and page['next_after'] is not None),
                (self.read_button,bound and idle and self.current() and row),
                (self.prev_body,bound and idle and self.current() and row and state.get('offset',0)>0),
                (self.next_body,bound and idle and self.current() and row and state.get('next_body') is not None),
                (self.metadata,row)):
            button.configure(state='normal' if yes else 'disabled')

    def scope(self):
        owner=self.host.owner
        return dict(session_id=owner['session_id'],owner_id=owner['owner_id'],chat_id=self.key[1])

    def load(self,after):
        if not self.key or self.host.pending or not self.host.owner:return
        self.view()['notice']='Waiting for an exact history page; previous view is historical.';self.render()
        self.host.submit('history',_scope=self.scope(),_callback=self.receive,_key=self.key,chat_id=self.key[1],after=after,limit=PAGE)

    def locate(self,link):
        """Request one aligned metadata page. Reading the body remains a separate action."""
        if not self.key or self.host.pending or not self.host.owner:return False
        after=((link['sequence']-1)//PAGE)*PAGE
        scope=self.scope()
        self._location=(self.key,scope,deepcopy(link),after)
        self.view().update(selected=None,located=None,body='',loaded=False,offset=0,next_body=None,
                           notice='Locating the exact event. No original text requested.')
        self.render()
        if self.host.submit('history',_scope=scope,_callback=self.receive_location,_key=self.key,
                            chat_id=self.key[1],after=after,limit=PAGE):return True
        self._location=None
        self.view()['notice']='Unable to locate the event. Refresh the controller and try again.'
        self.render()
        return False

    def receive_location(self,request,value):
        if not self._location:return  # A Chat switch retired this jump, even after switching back.
        key,scope,link,after=self._location
        self._location=None
        if (self.key!=key or not self.host.owner or self.scope()!=scope
                or request['action']!='history' or request['key']!=key or request['scope']!=scope
                or request['fields']!=dict(chat_id=key[1],after=after,limit=PAGE)):
            raise ValueError('History location belongs to another selection.')
        page=checked_page(value,dict(catalog_id=key[0],chat_id=key[1]),after)
        index=link['sequence']-after-1
        if (not 0<=index<len(page['entries']) or
                any(page['entries'][index].get(k)!=v for k,v in link.items())):
            raise ValueError('Linked event is missing or has changed. No other event was substituted.')
        self._accept_page(request,page,located=link['event_id'])
        self.tree.see(link['event_id']);self.tree.focus(link['event_id'])

    def _accept_page(self,request,page,*,located=None):
        key=request['key'];state=self.view(key)
        changed=state['page'] and state['page']['head_hash']!=page['head_hash']
        notice='History advanced since the previous page; originals retain their exact references.' if changed else ''
        if located:notice='Linked event selected. Use Read original for its text.'
        state.update(page=page,after=request['fields']['after'],owner=(request['scope']['session_id'],request['scope']['owner_id']),
            selected=located,located=located,body='',loaded=False,offset=0,next_body=None,notice=notice)
        if self.key==key:self.render()

    def receive(self,request,value):
        key=request['key'];state=self.view(key);scope={'catalog_id':key[0],'chat_id':key[1]};fields=request['fields']
        if request['action']=='history':
            page=checked_page(value,scope,fields['after'])
            return self._accept_page(request,page)
        else:
            if state['selected']!=fields['event_id']:
                state['notice']='Selection changed during the read. Read the current selection explicitly.'
            else:
                if value.get('scope')!=scope or any(value.get(k)!=fields[k] for k in ('event_id','event_hash','offset')):
                    raise ValueError('Original does not match the selected reference.')
                text=value.get('text');total=value.get('total_chars');offset=fields['offset'];omitted=value.get('omitted_after')
                if (type(text) is not str or len(text)>CHUNK or type(total) is not int or total<offset+len(text)
                        or value.get('omitted_before')!=offset or omitted!=total-offset-len(text) or value.get('included_in_model_context') is not False):
                    raise ValueError('Original excerpt coverage is invalid.')
                state.update(body=text,loaded=True,offset=offset,next_body=offset+len(text) if omitted else None,
                    notice=f'Original characters {offset}–{offset+len(text)} of {total}; {omitted} remaining. Not included in model context.')
        if self.key==key:self.render()

    def failed(self,request):
        if request.get('callback') not in (self.receive,self.receive_location):return
        if request.get('callback')==self.receive_location:self._location=None
        state=self.view(request['key']);state['owner']=None;state['body']='';state['loaded']=False;state['next_body']=None
        state['notice']='Original/page unavailable or unconfirmed. No fallback body was substituted. Refresh status and history.'
        if self.key==request['key']:self.render()

    def render(self):
        self.tree.delete(*self.tree.get_children());state=self.view() if self.key else None;page=state['page'] if state else None
        if page:
            turns={r['inference_request_id']:r for r in page['turns']};visible=[];linked=False
            for row in page['entries']:
                if self.mode.get()=='Messages' and row['kind'] not in MESSAGES:
                    if state.get('located')!=row['event_id']:continue
                    linked=True
                turn=turns.get(row.get('inference_request_id'),{})
                phase=row.get('phase') or turn.get('phase') or ('not in bounded turn summary' if row['kind']=='chat_response_original' else '')
                visible.append(row['event_id']);self.tree.insert('','end',iid=row['event_id'],values=(row['sequence'],LABELS.get(row['kind'],row['kind']),phase))
            if state['selected'] not in visible:state.update(selected=None,body='',loaded=False,offset=0,next_body=None)
            if state['selected']:self.tree.selection_set(state['selected'])
            prefix='Historical page; Refresh history before reading. ' if not self.current() else ''
            if linked:prefix+='Showing one linked event alongside messages. '
            self.status.set(prefix+state['notice']+f" Events {state['after']+1 if page['entries'] else 0}–{state['after']+len(page['entries'])} of {page['total_events']}; {len(visible)} shown, {len(page['entries'])-len(visible)} filtered on this page. Recent turn summary: {page['total_turns']} total, {page['turns_omitted']} omitted.")
        else:self.status.set((state and state['notice']) or 'Select a Chat, then Refresh history. No originals have been loaded into this viewer.')
        self.write(self.detail_text());self.controls()

    def select(self,_event=None):
        if not self.key:return
        selection=next(iter(self.tree.selection()),None);state=self.view()
        if selection!=state['selected']:
            state.update(selected=selection,body='',loaded=False,offset=0,next_body=None,notice='Original not loaded. Read original for this exact reference.')
            self.render();return
        self.write(self.detail_text());self.controls()

    def detail_text(self):
        row=self.selected()
        if not row:return 'No selected original. Pages contain recorded events only; missing queued-only inputs are not missing replies.'
        state=self.view();lines=[LABELS.get(row['kind'],row['kind']),f"Event #{row['sequence']} · {row['event_id']}",
            'Hash: '+row['event_hash'],'Historical evidence; command/task completion is not established.']
        if row.get('input_event_id'):lines.append('Input original: '+row['input_event_id'])
        if row.get('inference_request_id'):lines.append('Turn: '+row['inference_request_id'])
        lines+=['',(state['body'] or '(Empty excerpt)') if state['loaded'] else '(Original not loaded)']
        return '\n'.join(lines)

    def read_original(self,offset):
        row=self.selected()
        if not row or not self.current() or self.host.pending:return
        self.host.submit('read_original',_scope=self.scope(),_callback=self.receive,_key=self.key,
            chat_id=self.key[1],event_id=row['event_id'],event_hash=row['event_hash'],offset=offset,limit=CHUNK)
        return 'break'

    def show_metadata(self):
        row=self.selected()
        if row:self.write(json.dumps(row,ensure_ascii=False,indent=2))

    def write(self,text):
        self.text.configure(state='normal');self.text.delete('1.0','end');self.text.insert('1.0',text);self.text.configure(state='disabled')
