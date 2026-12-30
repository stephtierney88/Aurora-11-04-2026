"""Explicit Chat catalog navigation over correlated controller receipts only."""
from copy import deepcopy
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog
import uuid

from aurora_chat_operator import encode_request, SCHEMA
from aurora_panel_layout import FlowBar, bind_label_wrap, ui_scale
from aurora_recovery_panel import RecoveryReceiptClient


def chat_readback(receipt, action):
    """Accept this exact action's successful terminal result; no last-result guess."""
    rows=receipt.get('memory_command_results',[])
    matches=[r for r in rows if isinstance(r,dict) and r.get('command')=='CHAT_WORKSPACE'] if isinstance(rows,list) else []
    if receipt.get('terminal') is not True or len(matches)!=1:
        raise ValueError('Outcome unconfirmed. Refresh status; no automatic retry.')
    row=matches[0]
    if row.get('schema_version')!='aurora_memory_command_result_v1' or row.get('action')!=action or row.get('success') is not True:
        raise ValueError(row.get('reason') or 'Chat action did not succeed. Refresh status before another action.')
    value=row.get('readback')
    if not isinstance(value,dict) or len(json.dumps(value,allow_nan=False))>1024*1024:
        raise ValueError('Missing or oversized Chat readback.')
    return deepcopy(value)


class ChatWorkspacePane(ttk.Frame):
    """UI selection is not a runtime Chat switch or authority to send model input."""
    def __init__(self,parent,app,*,root=None,client=None,cancel_client=None,console_client=None):
        super().__init__(parent)
        self.app=app;self.preferences=app.ui_preferences;self.scale=ui_scale(self)
        self.client=client or RecoveryReceiptClient(root or Path(__file__).resolve().parent,app.send_raw)
        self.owner=None;self.rows={};self.selected=None;self.plan=None;self.context=None;self.shelf_view=None
        self.recovery_view=None
        self.reviewer_views={}
        self.pending=None;self._after=None;self._closed=False;self.offset=0;self.total=0
        self.status=tk.StringVar(value='Refresh status to connect to the running controller. Nothing opens automatically.')
        self.location=tk.StringVar();self.title=tk.StringVar();self.mode=tk.StringVar(value=self.preferences.get('chat_browser_mode','Chats'))
        if self.mode.get() not in ('Chats','Files'):self.mode.set('Chats')
        self.collapsed=bool(self.preferences.get('chat_browser_collapsed',False))
        heading=FlowBar(self);heading.pack(fill='x',pady=(0,6))
        self.toggle=heading.add(ttk.Button(heading,command=self.toggle_sidebar))
        heading.add(ttk.Label(heading,text='Chats / Files',style='Header.TLabel'))
        self.refresh_button=heading.add(ttk.Button(heading,text='Refresh status',command=self.refresh))
        self.close_button=heading.add(ttk.Button(heading,text='Close catalog',command=lambda:self.submit('close')))
        label=ttk.Label(self,textvariable=self.status,justify='left');label.pack(fill='x');bind_label_wrap(label)
        path=ttk.Frame(self);path.pack(fill='x',pady=6);path.columnconfigure(1,weight=1)
        ttk.Label(path,text='Catalog folder').grid(row=0,column=0,padx=(0,6))
        self.path_entry=ttk.Entry(path,textvariable=self.location);self.path_entry.grid(row=0,column=1,sticky='ew')
        ttk.Button(path,text='Browse…',command=self.browse).grid(row=0,column=2,padx=4)
        self.open_button=ttk.Button(path,text='Open catalog',command=self.open_catalog);self.open_button.grid(row=1,column=1,sticky='w',pady=4)
        self.panes=ttk.Panedwindow(self,orient='horizontal');self.panes.pack(fill='both',expand=True,pady=6)
        self.sidebar=ttk.Frame(self.panes,width=round(270*self.scale));self.main=ttk.Frame(self.panes,padding=(10,0))
        self.panes.add(self.sidebar,weight=1);self.panes.add(self.main,weight=3)
        ttk.Label(self.sidebar,text='Pinned Chats',style='CardTitle.TLabel').pack(anchor='w')
        self.pins=ttk.Treeview(self.sidebar,show='tree',height=3,selectmode='browse');self.pins.pack(fill='x')
        self.pins.bind('<<TreeviewSelect>>',self.select_pin)
        modes=FlowBar(self.sidebar);modes.pack(fill='x',pady=5)
        for label in ('Chats','Files'):
            modes.add(ttk.Radiobutton(modes,text=label,variable=self.mode,value=label,command=self.render_tree))
        treebox=ttk.Frame(self.sidebar);treebox.pack(fill='both',expand=True)
        self.tree=ttk.Treeview(treebox,show='tree',height=10,selectmode='browse')
        self.tree.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(treebox,command=self.tree.yview);scroll.pack(side='right',fill='y');self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind('<<TreeviewSelect>>',self.select_tree)
        self.tree.bind('<Return>',lambda _e:self.inspect_selected())
        paging=FlowBar(self.sidebar);paging.pack(fill='x')
        self.previous=paging.add(ttk.Button(paging,text='Previous',command=lambda:self.list_page(max(0,self.offset-30))))
        self.next=paging.add(ttk.Button(paging,text='Next',command=lambda:self.list_page(self.offset+30)))
        self.page_text=tk.StringVar(value='No catalog selected');ttk.Label(self.sidebar,textvariable=self.page_text).pack(anchor='w')
        create=ttk.Frame(self.sidebar);create.pack(fill='x',pady=8)
        ttk.Label(create,text='New Chat title').pack(anchor='w')
        self.title_entry=ttk.Entry(create,textvariable=self.title);self.title_entry.pack(fill='x')
        self.create_button=ttk.Button(create,text='Create Chat',command=self.create_chat);self.create_button.pack(anchor='w',pady=4)
        self.selected_title=tk.StringVar(value='Select a Chat')
        title=ttk.Label(self.main,textvariable=self.selected_title,style='CardTitle.TLabel');title.pack(fill='x');bind_label_wrap(title)
        actions=FlowBar(self.main);actions.pack(fill='x',pady=6)
        self.inspect_button=actions.add(ttk.Button(actions,text='Inspect selected',command=self.inspect_selected))
        self.reviewers_button=actions.add(ttk.Button(actions,text='Reviewers…',command=self.open_reviewers))
        self.recovery_button=actions.add(ttk.Button(actions,text='Restart overview…',command=self.open_recovery))
        self.pin_button=actions.add(ttk.Button(actions,text='Pin / unpin',command=self.pin_selected))
        self.legacy_button=actions.add(ttk.Button(actions,text='Legacy conversation',command=lambda:app.show_tab('Conversation')))
        notice=ttk.Label(self.main,text='Actions target the selected Chat. The legacy conversation and its composer remain separate.',style='Muted.TLabel',justify='left')
        notice.pack(fill='x',pady=4);bind_label_wrap(notice)
        self.tabs=ttk.Notebook(self.main);self.tabs.pack(fill='both',expand=True)
        from aurora_chat_composer_panel import ChatComposerPane
        self.composer=ChatComposerPane(self.tabs,self,cancel_client=cancel_client);self.tabs.add(self.composer,text='Message / results')
        from aurora_chat_history_panel import ChatHistoryPane
        self.history=ChatHistoryPane(self.tabs,self);self.tabs.add(self.history,text='History / originals')
        from aurora_chat_preferences_panel import ChatPreferencesPane
        self.settings_editor=ChatPreferencesPane(self.tabs,self);self.tabs.add(self.settings_editor,text='Preferences')
        from aurora_chat_context_panel import ChatContextPane
        self.context_editor=ChatContextPane(self.tabs,self);self.tabs.add(self.context_editor,text='Saved context')
        from aurora_chat_console_views import ConsoleViewOwner
        self.console_views=ConsoleViewOwner(self.tabs,self,root=root,client=console_client)
        self.console_tab=self.console_views.tab;self.tabs.add(self.console_tab,text='Console')
        detailbox=ttk.Frame(self.tabs);self.tabs.add(detailbox,text='Details / references');self.detail_tab=detailbox
        self.detail=tk.Text(detailbox,wrap='word',height=20,width=45,bg='#101b2d',fg='#dce6f7',insertbackground='#dce6f7',takefocus=True)
        self.detail.pack(side='left',fill='both',expand=True)
        detail_scroll=ttk.Scrollbar(detailbox,command=self.detail.yview);detail_scroll.pack(side='right',fill='y');self.detail.configure(yscrollcommand=detail_scroll.set)
        self.detail.bind('<Tab>',lambda e:self.advance(e,False));self.detail.bind('<Shift-Tab>',lambda e:self.advance(e,True))
        self.panes.bind('<ButtonRelease-1>',self.remember_width)
        self.bind('<Destroy>',self.closed,add='+')
        self.apply_collapse();self.controls();self.render_detail()

    @staticmethod
    def advance(event,backward):
        (event.widget.tk_focusPrev() if backward else event.widget.tk_focusNext()).focus_set();return 'break'

    def available(self):
        try:
            state,_=self.app._get_control_panel_settings_snapshot();age=(state.get('state') or {}).get('age_seconds')
            return bool((state.get('runtime') or {}).get('running')) and age is not None and 0<=age<=10
        except Exception:return False

    def controls(self):
        idle=not self.pending;owned=bool(self.owner and self.owner.get('owner_id'));bound=owned and not self.owner.get('owner_faulted');selected=self.selected in self.rows
        for button,enabled in ((self.refresh_button,idle),(self.open_button,idle and self.owner and not owned),
                (self.close_button,idle and owned),(self.create_button,idle and bound),
                (self.inspect_button,idle and bound and selected),(self.pin_button,bound and selected),
                (self.previous,idle and bound and self.offset>0),(self.next,idle and bound and self.offset+30<self.total)):
            button.configure(state='normal' if enabled else 'disabled')
        if hasattr(self,'composer'):self.composer.controls()
        if hasattr(self,'history'):self.history.controls()
        if hasattr(self,'settings_editor'):self.settings_editor.controls()
        if hasattr(self,'context_editor'):self.context_editor.controls()
        if hasattr(self,'console'):self.console.controls()
        if self.shelf_view is not None:self.shelf_view.controls()
        self.recovery_button.configure(state='normal' if idle and self.recovery_available() else 'disabled')
        if self.recovery_view is not None:self.recovery_view.controls()
        self.reviewers_button.configure(state='normal' if self.reviewers_available() else 'disabled')
        for window in list(self.reviewer_views.values()):window.controls()

    def managed(self):
        return self.rows.get(self.selected,{}).get('managed_reviewer')

    def reviewers_available(self):
        row=self.rows.get(self.selected,{})
        return bool(not self._closed and self.owner and self.owner.get('owner_id') and
            not self.owner.get('owner_faulted') and 'temporary_reviewer_run' in self.owner.get('capabilities',[]) and
            (row.get('status')=='created' or self.managed()))

    def open_reviewers(self, *, client=None, stop_client=None):
        if not self.reviewers_available():return None
        from aurora_chat_reviewer_panel import ReviewerWindow
        managed=self.managed()
        parent=managed['parent_id'] if managed else self.selected
        window=self.reviewer_views.get(parent)
        if window is not None and not window.current():
            window.destroy()
            window=None
        if window is None:
            window=ReviewerWindow(self,parent,client=client,stop_client=stop_client)
            self.reviewer_views[parent]=window
        window.deiconify()
        window.lift()
        if managed and not window.pending:
            window.selected=window.answer=None
            window.tabs.select(window.reviews)
            window.submit('reviewer_status',worker_id=managed['worker_id'])
        return window

    def recovery_available(self):
        return bool(not self._closed and self.owner and self.owner.get('owner_id') and
            not self.owner.get('owner_faulted') and 'recovery_overview' in self.owner.get('capabilities',[]) and
            self.rows.get(self.selected,{}).get('status')=='created' and not self.managed())

    def open_recovery(self):
        if self.pending or not self.recovery_available():return None
        from aurora_chat_recovery_panel import ChatRecoveryWindow
        if self.recovery_view is not None and not self.recovery_view.current():self.recovery_view.destroy()
        if self.recovery_view is None:self.recovery_view=ChatRecoveryWindow(self)
        self.recovery_view.deiconify();self.recovery_view.lift()
        return self.recovery_view

    def context_preview_available(self):
        return bool(not self._closed and self.owner and not self.owner.get('owner_faulted')
            and self.owner.get('owner_id') and 'readonly_context_preview' in self.owner.get('capabilities',[])
            and self.selected in self.rows)

    def open_context_preview(self,mode='Available context'):
        if not self.context_preview_available():return None
        from aurora_chat_context_preview_panel import ContextShelfWindow
        if self.shelf_view is not None and not self.shelf_view.current():self.shelf_view.destroy()
        if self.shelf_view is None:self.shelf_view=ContextShelfWindow(self,mode)
        else:self.shelf_view.mode.set(mode)
        self.shelf_view.lift();return self.shelf_view

    def browse(self):
        value=filedialog.askdirectory(parent=self,title='Choose Chat catalog folder')
        if value:self.location.set(value)

    def refresh(self):self.submit('status')
    def open_catalog(self):self.submit('open',root=self.location.get().strip())
    def create_chat(self):self.submit('create',title=self.title.get(),request_id='gui-'+uuid.uuid4().hex)
    def list_page(self,offset=0):self.submit('list',offset=offset,limit=30)

    def submit(self,action,*,_scope=None,_callback=None,_key=None,**fields):
        if self._closed or self.pending:return False
        row=self.rows.get(fields.get('chat_id'),{})
        if row.get('managed_reviewer') and action not in ('inputs','context','read_original','history','reader_status','responses',
                                                         'inspect_context_save','inspect_preferences_save','preferences'):
            self.status.set('This temporary Chat is read-only here. Open Reviewers for its frozen plan and controls.')
            return False
        if not self.available():
            self.owner=None;self.status.set('Runtime unavailable or stale. Start a paused runtime, then Refresh status. No command queued.');self.controls();return False
        try:
            ids={} if action=='status' else dict(session_id=self.owner['session_id'])
            if action not in ('status','open'):ids['owner_id']=self.owner['owner_id']
            if _scope and any(ids[k]!=_scope[k] for k in ids):raise ValueError('Chat controller changed; refresh before sending.')
            command=encode_request(action,**ids,**fields)
        except Exception as error:
            self.status.set(str(error));return False
        self.pending=dict(action=action,fields=deepcopy(fields),ids=ids,scope=deepcopy(_scope),callback=_callback,key=_key)
        try:
            if action in ('run_reader','run_workspace','run_edit'):self.client.start(command,receipt_timeout=135)
            elif action in ('browse_workspace','discover_workspace','prepare_edit','preview_edit','apply_edit','project_shelf','preview_project_shelf',
                            'save_project_shelf','preview_project_copy','apply_project_copy'):self.client.start(command,receipt_timeout=45)
            elif action=='run':self.client.start(command,receipt_timeout=fields['timeout']+15)
            else:self.client.start(command)
            self.status.set('Waiting for '+action+' receipt.'+(' One exact input may be running.' if action in ('run','run_reader','run_workspace','run_edit') else ' No inference is started by this command.'))
            self._after=self.after(80,self.poll)
        except Exception as error:
            self.composer.failed(self.pending)
            self.history.failed(self.pending)
            self.settings_editor.failed(self.pending)
            self.context_editor.failed(self.pending)
            if self.shelf_view is not None:self.shelf_view.failed(self.pending,error)
            self.client.pending=None;self.pending=None;self.owner=None
            self.status.set('Submission unconfirmed. Refresh status before another action; no automatic retry.')
        self.controls();return self.pending is not None

    def poll(self):
        self._after=None
        if self._closed or not self.pending:return
        receipt=self.client.poll()
        if receipt is None:self._after=self.after(80,self.poll);return
        request=self.pending;self.pending=None
        try:
            value=chat_readback(receipt,request['action'])
            (request['callback'] or self.accept)(request,value)
            if request['callback'] and not self.pending:
                self.status.set(request['action'].replace('_',' ').capitalize()+' receipt received. Result stays with its original Chat.')
        except Exception as error:
            self.composer.failed(request)
            self.history.failed(request)
            self.settings_editor.failed(request)
            self.context_editor.failed(request)
            if self.shelf_view is not None:self.shelf_view.failed(request,error)
            self.owner=None;self.plan=None;self.context=None
            self.status.set(str(error)+' Displayed Chat rows are historical; Refresh status.');self.render_detail()
        self.controls()

    def accept(self,request,value):
        action=request['action'];fields=request['fields']
        if action in ('status','open','close'):
            if value.get('schema')!=SCHEMA or not value.get('session_id'):raise ValueError('Invalid controller identity.')
            previous=(self.owner or {}).get('owner_id');self.owner=value
            if previous!=value.get('owner_id'):
                self.rows={};self.selected=None;self.plan=None;self.context=None;self.offset=0;self.total=0;self.composer.switch();self.history.switch();self.settings_editor.switch();self.context_editor.switch();self.render_tree();self.render_detail()
            self.status.set('Controller connected. Choose a catalog folder.' if not value.get('owner_id') else 'Catalog selected: '+str(value['root']))
            if value.get('root') and not self.location.get().strip():self.location.set(value['root'])
            if value.get('owner_faulted'):
                self.rows={};self.selected=None;self.plan=None;self.context=None;self.offset=0;self.total=0
                self.composer.switch();self.history.switch();self.settings_editor.switch();self.context_editor.switch();self.render_tree();self.render_detail()
                self.status.set('Catalog owner faulted. Close catalog, then reopen to inspect durable evidence. Nothing is replayed.');return
            if value.get('owner_id'):self.list_page()
        elif action=='list':
            if value.get('catalog_id')!=self.owner['catalog_id'] or value.get('offset')!=fields['offset']:raise ValueError('Catalog page identity changed.')
            if not isinstance(value.get('entries'),list) or len(value['entries'])>30:raise ValueError('Invalid catalog page.')
            self.rows={row['chat_id']:row for row in value['entries']};self.offset=value['offset'];self.total=value['total']
            if self.selected not in self.rows:self.selected=None;self.plan=None;self.context=None
            self.composer.switch();self.history.switch();self.settings_editor.switch();self.context_editor.switch();self.render_tree();self.render_detail();self.status.set('Catalog page refreshed. Select a Chat, then Inspect selected.')
        elif action=='create':
            if value.get('decision')!='created' and not value.get('chat'):raise ValueError('Chat creation was not confirmed.')
            if self.title.get()==fields['title']:self.title.set('')
            self.status.set('Chat created; no input queued.');self.list_page(self.offset)
        elif action in ('plan','context'):
            if fields['chat_id']!=self.selected:
                self.status.set('Selection changed while reading. Inspect the current Chat; the old result was not applied.');return
            if action=='plan':
                if value.get('plan',{}).get('chat_id')!=self.selected:raise ValueError('Plan belongs to another Chat.')
                self.plan=value['plan'];self.submit('context',chat_id=self.selected)
            else:
                if value.get('scope',{}).get('chat_id')!=self.selected:raise ValueError('Context belongs to another Chat.')
                self.context=value;self.render_tree();self.status.set('Snapshot inspected. Reference text is operator supplied; files were not opened or attached.')
            self.render_detail()

    def inspect_selected(self):
        if self.selected in self.rows:
            if self.managed():return self.open_reviewers()
            if not self.rows[self.selected].get('metadata'):
                self.status.set('Chat setup is incomplete. Inspect the catalog receipts before continuing.')
                return
            self.tabs.select(self.detail_tab);self.submit('plan',chat_id=self.selected,request_overrides={})

    def pinned(self):
        catalog=(self.owner or {}).get('catalog_id','')
        saved=self.preferences.get('chat_browser_pins',{})
        return list(saved.get(catalog,[]))[:128] if isinstance(saved,dict) and isinstance(saved.get(catalog,[]),list) else []

    def pin_selected(self):
        if not self.owner or self.selected not in self.rows:return
        values=self.pinned()
        if self.selected in values:values.remove(self.selected)
        else:values=(values+[self.selected])[-128:]
        saved=self.preferences.get('chat_browser_pins',{})
        if not isinstance(saved,dict):saved={}
        saved[self.owner['catalog_id']]=values;self.preferences['chat_browser_pins']=saved;self.render_tree()

    def render_tree(self):
        self.preferences['chat_browser_mode']=self.mode.get()
        expanded={item for item in self.rows if self.tree.exists(item) and self.tree.item(item,'open')}
        self.tree.delete(*self.tree.get_children());self.pins.delete(*self.pins.get_children())
        for chat,row in self.rows.items():
            metadata=row.get('metadata') or {}
            title=metadata.get('title') or 'Unconfirmed · '+chat[-8:]
            parent=''
            if row.get('managed_reviewer'):
                title='Temporary · '+title
                target=row['managed_reviewer']['parent_id']
                if self.tree.exists(target):parent=target
            self.tree.insert(parent,'end',iid=chat,text=title,open=chat in expanded)
            if chat in self.pinned():self.pins.insert('','end',iid=chat,text=title)
            if self.mode.get()=='Files':
                for slot in metadata.get('slots',{}):self.tree.insert(chat,'end',iid=chat+'|slot|'+slot,text=slot+' · storage location')
                if chat==self.selected and self.context:
                    for index,ref in enumerate(self.context['config']['references']):
                        self.tree.insert(chat,'end',iid=chat+'|ref|'+str(index),text=ref['label']+' · saved text')
            else:self.tree.insert(chat,'end',iid=chat+'|info',text='Location / route / context')
        if self.selected in self.rows:
            self.tree.selection_set(self.selected)
            if self.managed():self.tree.see(self.selected)
        self.page_text.set(f'{self.offset+1 if self.rows else 0}–{self.offset+len(self.rows)} of {self.total} Chats; pins show this page')

    def select_pin(self,_event=None):
        selected=self.pins.selection()
        if selected and selected[0] in self.rows:self.tree.selection_set(selected[0]);self.tree.see(selected[0]);self.select_tree()

    def select_tree(self,_event=None):
        selected=self.tree.selection()
        if not selected:return
        item=selected[0];chat=item.split('|')[0]
        if chat not in self.rows:return
        if chat!=self.selected:self.plan=None;self.context=None
        self.selected=chat;self.composer.switch();self.history.switch();self.settings_editor.switch();self.context_editor.switch();self.render_detail(item);self.controls()
        if '|ref|' in item or '|slot|' in item:self.tabs.select(self.detail_tab)

    def render_detail(self,item=None):
        row=self.rows.get(self.selected);lines=['Select a Chat to inspect its location, effective route and saved reference text.']
        if row:
            meta=row.get('metadata') or {}
            self.selected_title.set(('Temporary · ' if self.managed() else '')+(meta.get('title') or 'Unconfirmed · '+self.selected[-8:]))
            lines=[meta.get('title') or self.selected,'Chat: '+self.selected,'Location: '+str(meta.get('root','unknown'))]
            if self.managed():
                lines+=['This child retains its original evidence. Use Reviewers for Run, Stop and answers.',
                        'Parent Chat '+self.managed()['parent_id']]
            if not self.owner:lines+=['Historical selection — Refresh status before use.']
            if self.plan:
                effective=self.plan['effective'];route=effective['auth.mode']
                lines += ['','Route snapshot: '+route['value']+' · '+route['source'],'Model: '+effective['model.text']['value'],
                          'Transport: '+effective['model.transport']['value'],'Account access / quota: not checked']
            else:lines+=['','Route and context: not inspected. Choose Inspect selected.']
            if self.context:
                cfg=self.context['config'];lines+=['',f"Saved context revision {self.context['revision']}",'Instructions:',cfg['instructions'] or '(empty)',
                    '',f"References: {len(cfg['references'])} · operator-supplied text, not external-file freshness"]
                for ref in cfg['references']:lines+=['',ref['label'],ref['text']]
            if item and '|slot|' in item:
                slot=item.split('|slot|',1)[1];lines+=['','Storage location: '+meta['slots'][slot]['path'],'This reserved directory is not an injected file shelf.']
            elif item and '|ref|' in item and self.context:
                ref=self.context['config']['references'][int(item.split('|ref|')[1])];lines=[ref['label'],ref['text'],'','Saved snapshot; not attached by inspection.']
        else:self.selected_title.set('Select a Chat')
        self.detail.configure(state='normal');self.detail.delete('1.0','end');self.detail.insert('1.0','\n'.join(lines));self.detail.configure(state='disabled')

    def remember_width(self,_event=None):
        if not self.collapsed and len(self.panes.panes())==2:
            self.preferences['chat_browser_width']=max(180,min(500,round(self.panes.sashpos(0)/self.scale)))

    def toggle_sidebar(self):
        self.remember_width();self.collapsed=not self.collapsed;self.preferences['chat_browser_collapsed']=self.collapsed;self.apply_collapse()

    def apply_collapse(self):
        if self.collapsed:
            if str(self.sidebar) in self.panes.panes():self.panes.forget(self.sidebar)
        elif str(self.sidebar) not in self.panes.panes():self.panes.insert(0,self.sidebar,weight=1)
        self.toggle.configure(text='▶ Expand sidebar' if self.collapsed else '◀ Collapse sidebar')
        width=self.preferences.get('chat_browser_width',270)
        if type(width) not in (int,float):width=270
        if not self.collapsed:self.sidebar.configure(width=round(max(180,min(500,width))*self.scale))

    def show_console(self):
        return self.console_views.focus()

    def destroy(self):
        for window in list(self.reviewer_views.values()):window.destroy()
        if self.context_editor.project_window is not None:self.context_editor.project_window.destroy()
        if self.context_editor.copy_window is not None:self.context_editor.copy_window.destroy()
        if self.shelf_view is not None:self.shelf_view.destroy()
        if self.recovery_view is not None:self.recovery_view.destroy()
        if hasattr(self,'console_views'):self.console_views.close()
        super().destroy()

    def closed(self,event):
        if event.widget is not self:return
        self._closed=True
        if self._after is not None:self.after_cancel(self._after);self._after=None
        self.client.pending=None;self.pending=None
        # A panel does not own the controller catalog or any active model run.
