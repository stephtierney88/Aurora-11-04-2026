"""Operator-only project shelf browsing, curation and adoption with exact receipts."""
from copy import deepcopy
import tkinter as tk
from tkinter import ttk
from uuid import uuid4

from aurora_chat_project_editor import ShelfEditor
from aurora_chat_project_views import (caption, checked_detail, checked_header, checked_metadata,
    checked_page, checked_review, checked_save, checked_text, item_label, review_text)
from aurora_chat_project_references import LISTS
from aurora_panel_layout import FlowBar, FocusViewport, bind_label_wrap


PREVIEW={'preview_project_shelf':'save_project_shelf','preview_project_copy':'apply_project_copy'}
INSPECT={'save_project_shelf':'inspect_project_shelf_save','apply_project_copy':'inspect_project_copy'}


class ProjectShelvesWindow(tk.Toplevel):
    """One Chat and controller. Lost publication and adoption requests stay with the original Chat."""
    def __init__(self,editor):
        super().__init__(editor)
        self.editor,self.host=editor,editor.host
        self.key,self.scope=editor.key,editor.scope()
        self.owner={k:self.scope[k] for k in ('session_id','owner_id')}
        self.target=dict(catalog_id=self.key[0],chat_id=self.key[1])
        self.names={k:r['metadata']['title'] for k,r in self.host.rows.items() if r.get('metadata')}
        self.closed=self.retired=False
        self.issued=self.listing=self.detail=self.draft=self.review=self.reading=None
        self.chosen={}
        self.title('Project shelves')
        self.geometry('720x590')
        self.minsize(400,410)
        self.transient(self.host.winfo_toplevel())
        self.protocol('WM_DELETE_WINDOW',self.destroy)
        self.bind('<Escape>',lambda _:self.destroy())
        self.status=tk.StringVar(master=self)
        self.label('Chat   ·   '+self.name(self.key[1]),self,style='Muted.TLabel')
        self.footer=self.bar(self,side='bottom')
        self.inspect_button=self.footer.add(ttk.Button(self.footer,text='Inspect prior request',command=self.inspect))
        self.close_button=self.footer.add(ttk.Button(self.footer,text='Close',command=self.destroy))
        notice=ttk.Label(self,textvariable=self.status,justify='left')
        notice.pack(side='bottom',fill='x',padx=12,pady=(6,2))
        bind_label_wrap(notice)
        self.viewport=FocusViewport(self,padding=8)
        self.viewport.pack(fill='both',expand=True)
        self.body=ttk.Frame(self.viewport.inner)
        self.body.pack(fill='both',expand=True)
        self.index()
        if self.attempt():
            self.status.set('Check the previous request before making another change. Nothing is retried.')
            self.inspect_button.focus_set()

    def name(self,chat):
        return caption(self.names.get(chat,'Chat'),34)+'  ·  '+chat[-8:]

    def attempt(self):
        return self.editor.view(self.key).get('project_attempt')

    def current(self):
        return bool(not self.closed and not self.retired and self.editor.key==self.key
                    and self.editor.projects_available() and self.scope==self.editor.scope())

    def ready(self):
        return self.current() and not self.host.pending and self.issued is None and not self.attempt()

    def controls(self):
        if self.closed:return
        if not self.current() and not self.retired:
            self.retired=True
            self.status.set('Return to the original Chat and inspect the prior request.'
                            if self.attempt() else 'Chat or controller changed. Close and reopen Project shelves.')
            self.body.pack_forget()
            self.close_button.focus_set()
        idle=self.ready()
        self.footer.set_visible(self.inspect_button,bool(self.attempt()))
        allow=self.current() and not self.host.pending and self.issued is None and self.attempt()
        self.inspect_button.configure(state='normal' if allow else 'disabled')
        for widget,mode,enable in self.fields:
            widget.configure(state=mode if idle and enable() else 'disabled')

    def page(self,stage,title,message):
        self.stage=stage
        self.fields=[]
        for child in self.body.winfo_children():child.destroy()
        self.label(title,style='Header.TLabel')
        self.status.set(message)
        self.viewport.reveal_top()

    def label(self,text,parent=None,**kwargs):
        widget=ttk.Label(parent or self.body,text=text,justify='left',**kwargs)
        widget.pack(fill='x',padx=6,pady=4)
        bind_label_wrap(widget)
        return widget

    def field(self,widget,mode='normal',enable=lambda:True):
        self.fields.append((widget,mode,enable))
        return widget

    def bar(self,parent=None,side='top'):
        bar=FlowBar(parent or self.body)
        bar.pack(side=side,fill='x',padx=5,pady=4)
        return bar

    def button(self,bar,text,cmd,enable=lambda:True):
        return self.field(bar.add(ttk.Button(bar,text=text,command=cmd)),enable=enable)

    def tree(self,height,enter):
        box=ttk.Frame(self.body)
        box.pack(fill='both',expand=True,padx=5,pady=4)
        table=ttk.Treeview(box,show='tree',selectmode='browse',height=height)
        table.column('#0',width=290,minwidth=50,stretch=True)
        scroll=ttk.Scrollbar(box,command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        table.pack(side='left',fill='both',expand=True)
        table.bind('<<TreeviewSelect>>',lambda _:self.controls())
        table.bind('<Return>',lambda e:(enter(e) if self.ready() else None,'break')[1])
        table.bind('<Double-Button-1>',lambda e:(enter(e) if self.ready() and table.identify_row(e.y) else None,'break')[1])
        return table

    @staticmethod
    def select(tree,key):
        if tree.exists(str(key)):
            tree.selection_set(str(key));tree.focus(str(key));tree.see(str(key))

    def report(self,text):
        box=self.editor.textbox(self.body,9)
        box.insert('1.0',text)
        box.configure(state='disabled')
        return box

    def finish(self,widget):
        self.controls()
        if self.current():widget.focus_set()

    def pager(self,action,page):
        bar=self.bar()
        offset=page['offset']
        end=offset+len(page['entries'])
        self.previous=self.button(bar,'Previous',lambda:self.list_page(action,max(0,offset-20),page['version']),
                                  lambda:offset>0)
        self.more=self.button(bar,'Next',lambda:self.list_page(action,page['next_offset'],page['version']),
                              lambda:page['next_offset'] is not None)
        bar.add(ttk.Label(bar,text=f"{offset+1 if end else 0}–{end} of {page['total']}"))

    def send(self,action,**fields):
        if (not self.current() or self.host.pending or self.issued or
                (self.attempt() and action not in (*INSPECT,*INSPECT.values()))):return
        args=dict(chat_id=self.key[1],**fields)
        self.issued=(action,deepcopy(args))
        self.status.set('Waiting for confirmation. No automatic repeats.' if action in INSPECT
                        else 'Checking the exact saved records…')
        if not self.host.submit(action,_key=self.key,_scope=self.scope,_callback=self.receive,**args):
            self.issued=None
            self.status.set('Request unconfirmed. Refresh Chat status and inspect any prior request.')
        self.controls()

    def index(self):
        self.draft=self.review=self.reading=None
        self.chosen={}
        self.page('index','Project shelves','Each shelf is shared with specific Chats. Nothing here sends a message.')
        top=self.bar()
        self.refresh=self.button(top,'Refresh shelves',lambda:self.list_page('project_shelves'))
        self.new_button=self.button(top,'New shelf…',self.new)
        self.shelves=self.tree(7,lambda _:self.open_shelf())
        if self.listing:
            for row in self.listing['entries']:
                badge='You curate' if row['is_curator'] else 'Shared'
                label=(f"{row['visible_count']} items" if row['status']=='active' else row['status'])
                self.shelves.insert('','end',iid=row['shelf_id'],text=f"{caption(row['name'])}   ·   {badge}   ·   {label}")
            if self.listing['entries']:
                key=self.detail['shelf']['shelf_id'] if self.detail else None
                self.select(self.shelves,key if key and self.shelves.exists(key) else self.shelves.get_children()[0])
        self.open_button=self.button(self.bar(),'Open shelf',self.open_shelf,lambda:bool(self.shelves.selection()))
        if self.listing:
            self.pager('project_shelves',self.listing)
            if not self.listing['total']:
                self.status.set('No projects available here. Choose New shelf to share saved text with another Chat.')
        else:self.status.set('Refresh shelves to see what this Chat can use, or create a new shelf.')
        self.finish(self.shelves if self.shelves.get_children() else self.refresh)

    def list_page(self,action,offset=0,version=None):
        self.send(action,offset=offset,limit=20,version=version)

    def open_shelf(self):
        if not self.ready() or not self.shelves.selection():return
        key=self.shelves.selection()[0]
        row=next(r for r in self.listing['entries'] if r['shelf_id']==key)
        if row['status']=='pending':
            self.status.set('Publication unconfirmed. Sharing is paused. Preserve request '+row['pending_request'])
            return
        self.send('project_shelf',shelf_id=key,version=row['version'])

    def new(self):
        self.detail=None
        self.draft=ShelfEditor(self)
        self.draft.render()

    def edit(self):
        if not self.ready() or not self.detail or not self.detail['shelf']['is_curator']:return
        self.draft=ShelfEditor(self,self.detail)
        self.draft.render()

    def withdraw_shelf(self):
        if not self.ready() or self.detail['shelf']['status']!='active':return
        self.draft=ShelfEditor(self,self.detail)
        self.draft.review(withdraw=True)

    def details(self,view):
        if view is not self.detail:self.chosen={}
        self.detail=view
        self.review=self.reading=self.draft=None
        self.names.update(view['titles'])
        self.items={r['index']:r for r in view['items']}
        shelf=view['shelf']
        self.page('detail',caption(shelf['name'],80)+'   ·   revision '+str(shelf['revision']),
                  'Read an item, include it, then review your copy. Your local instructions stay here.')
        bar=self.bar()
        self.back=self.button(bar,'Shelves',self.index)
        if shelf['is_curator']:
            self.edit_button=self.button(bar,'Edit shelf…',self.edit)
            self.withdraw_button=self.button(bar,'Withdraw…',self.withdraw_shelf,lambda:shelf['status']=='active')
        self.label(f"Curator   {self.name(shelf['curator_id'])}    ·    {view['excluded_count']} excluded")
        self.tree_items=self.tree(5,lambda _:self.read_item())
        self.tree_items.bind('<<TreeviewSelect>>',lambda _:self.describe(),add='+')
        self.tree_items.bind('<space>',lambda _:(self.include_item(),'break')[1])
        for i,row in self.items.items():
            self.tree_items.insert('','end',iid=str(i),text=self.row_text(i))
        self.info=self.label('')
        bar=self.bar()
        self.read_button=self.button(bar,'Read reference',self.read_item,self.available)
        self.local_button=self.button(bar,'Read local',lambda:self.read_item(True),self.one_match)
        self.include_button=self.button(bar,'Include / skip',self.include_item,self.available)
        self.replace_button=self.button(bar,'Allow / undo replacement',lambda:self.include_item(True),self.one_match)
        self.review_button=self.button(bar,'Review copy…',self.review_copy,lambda:bool(self.chosen and view['destination']))
        if self.items:
            self.select(self.tree_items,next(iter(self.items)))
            self.describe()
        elif shelf['status']=='withdrawn':
            self.status.set('Withdrawn. Previously saved copies stay in their Chats. Edit to publish a new selection.')
        else:self.status.set('No references are available to this Chat in this publication.')
        if view['destination'] is None:
            self.status.set('Local history is unavailable. You can still withdraw the shelf.')
        self.finish(self.tree_items if self.items else self.back)

    def selected(self):
        choice=self.tree_items.selection()
        return self.items.get(int(choice[0])) if choice else None

    def available(self):
        return (self.selected() or {}).get('status')=='available'

    def one_match(self):
        return self.available() and len(self.selected().get('local_matches',()))==1

    def row_text(self,i):
        row=self.items[i]
        marker={True:'Replace',False:'Include',None:'—'}[self.chosen.get(i)]
        return f"{marker}    {row['priority']}    {item_label(row)}"

    def describe(self):
        row=self.selected()
        if not row:return
        local=row.get('local_matches',[])
        collision='   ·   '+str(len(local))+' local label match(es)' if local else ''
        self.info.configure(text=item_label(row)+'\n'+self.name(row['source_chat_id'])+
            f"   ·   slot {row['reference_index']+1}   ·   priority {row['priority']}"+collision)

    def include_item(self,replace=False):
        if not self.ready() or not self.available() or (replace and not self.one_match()):return
        i=self.selected()['index']
        if replace:self.chosen[i]=not self.chosen.get(i,False)
        elif i in self.chosen:self.chosen.pop(i)
        else:self.chosen[i]=False
        self.tree_items.item(str(i),text=self.row_text(i))
        self.status.set(f"{len(self.chosen)} selected in the order you chose. Review copy to check local changes.")
        self.controls()

    def pointer(self):
        return {k:self.detail['shelf'][k] for k in ('shelf_id','version')}

    def read_item(self,local=False):
        if not self.ready() or not self.available() or (local and not self.one_match()):return
        row=self.selected()
        if local:
            target=self.detail['destination']
            i=row['local_matches'][0]
            meta,source,ref=target['members'][i],self.target,target['reference']
        else:
            i=row['index']
            meta,source,ref=row['member'],dict(self.target,chat_id=row['source_chat_id']),row['source_reference']
        chosen=self.selected()['index']
        def back():
            self.details(self.detail)
            self.select(self.tree_items,chosen)
        self.read('read_project_reference',dict(self.pointer(),context_reference=ref,
            side='destination' if local else 'source',reference_index=i),source,meta,back)

    def read(self,action,fields,scope,member,back):
        self.reading=dict(action=action,fields=deepcopy(fields),scope=scope,member=member,back=back)
        self.send(action,**fields,offset=0,limit=2048)

    def text_page(self,value):
        row=self.reading
        self.page('read','Local reference' if value['side']=='destination' else 'Saved reference',
                  'Only the requested excerpt is shown. No reference has been copied.')
        self.label(self.name(value['member_scope']['chat_id'])+
            f"    ·    {value['offset']+1}–{value['offset']+len(value['text'])} of {value['member']['characters']}")
        self.text=self.report(value['member']['label']+'\n\n'+value['text'])
        bar=self.bar()
        self.back=self.button(bar,'Back',row['back'])
        def part(offset):self.send(row['action'],**row['fields'],offset=offset,limit=2048)
        self.previous=self.button(bar,'Previous',lambda:part(max(0,value['offset']-2048)),lambda:value['offset']>0)
        self.more=self.button(bar,'Next',lambda:part(value['next_offset']),lambda:value['next_offset'] is not None)
        self.finish(self.text)

    def copy_plan(self):
        return dict(shelf_id=self.detail['shelf']['shelf_id'],shelf_version=self.detail['shelf']['version'],
                    target_version=self.detail['destination']['version'],include=list(self.chosen),
                    replace=[i for i,replace in self.chosen.items() if replace])

    def review_copy(self):
        if self.ready() and self.chosen and self.detail['destination']:
            self.preview('preview_project_copy',project_copy_plan=self.copy_plan())

    def preview(self,action,**fields):
        if not self.ready():return
        self.review=None
        self.send(action,request_id='gui-project-'+uuid4().hex,**fields)

    def review_page(self,action,value):
        self.review=value
        copy=action=='preview_project_copy'
        withdraw=not copy and value['plan']['withdraw']
        allowed=value['copy_available' if copy else 'save_available']
        title='Copy into this Chat' if copy else 'Withdraw shelf' if withdraw else 'Publish shelf'
        self.page('review','Review   ·   '+title,'Nothing has been saved yet. Check the changes before confirming.'
                  if allowed else 'Nothing saved. Go back to adjust the selection.')
        self.text=self.report(review_text(value,self.detail,self.name))
        bar=self.bar()
        self.back=self.button(bar,'Back',self.back_from_review)
        self.confirm=self.button(bar,title,self.commit,lambda:allowed and self.review is value)
        self.finish(self.text)

    def back_from_review(self):
        self.review=None
        if self.draft:self.draft.render()
        else:self.details(self.detail)

    def commit(self):
        if not self.ready() or self.stage!='review' or not self.review:return
        r=self.review
        if 'shelf_id' in r:
            if not r['save_available'] or r['plan']!=self.draft.plan(r['plan']['withdraw']):return
            action='save_project_shelf'
            attempt=dict(action=action,version=r['version'],revision=r['revision'])
            fields=dict(shelf_plan=r['plan'])
        else:
            if not r['copy_available'] or r['plan']!=self.copy_plan():return
            action='apply_project_copy'
            attempt=dict(action=action,changes=deepcopy(r['changes']),revision=r['destination_revision']+1)
            fields=dict(project_copy_plan=r['plan'])
        fields.update(request_id=r['request_id'],review_sha256=r['review_sha256'])
        attempt['fields']=deepcopy(fields)
        state=self.editor.view(self.key)
        state['project_attempt']=attempt
        if action=='apply_project_copy':state['reviewed']=None
        self.review=None
        self.send(action,**fields)
        if self.editor.key==self.key:self.editor.render()

    def inspect(self):
        if self.attempt():
            self.send(INSPECT[self.attempt()['action']],**self.attempt()['fields'])

    def saved(self,action,fields,value):
        state=self.editor.view(self.key)
        attempt=self.attempt()
        if not attempt or action not in (attempt['action'],INSPECT[attempt['action']]):
            raise ValueError('Unexpected project operation.')
        checked_save(value,fields,attempt)
        result=value['save_status']
        copying=attempt['action']=='apply_project_copy'
        if result=='confirmed':
            if copying:
                message=f"Copied into saved revision {value['revision']}. Your draft is unchanged. Inspect the saved version before Send."
                state.update(reviewed=None,base=None)
            elif value['receipt']['status']=='shelf_withdrawn':
                message='Shelf withdrawn. Earlier copies remain in their Chats.'
            else:
                message=f"Shelf published as revision {value['receipt']['revision']}. Nothing was copied or sent."
            state['project_receipt']=deepcopy(value)
        elif action in INSPECT.values() and result in ('not_recorded','not_admitted'):
            message='No save was recorded. Review again if you still want to make this change.'
        elif action=='inspect_project_shelf_save' and result=='pending':
            message='Publication is unresolved. This shelf is suspended. Preserve this request and inspect the catalog.'
        else:raise ValueError('Different project operation. No repeat was attempted.')
        state.update(project_attempt=None,notice=message)
        if self.editor.key==self.key:self.editor.render()
        if not self.current():return
        self.listing=self.detail=self.review=self.draft=None
        self.chosen={}
        self.page('receipt','Project receipt',message)
        self.text=self.report(f"{message}\n\nRequest   {fields['request_id']}\nChat   {self.key[1]}\n"
                              f"Result   {result}\nNo automatic retry or message.")
        self.refresh=self.button(self.bar(),'Refresh shelves',lambda:self.list_page('project_shelves'))
        self.finish(self.refresh)

    def receive(self,request,value):
        action,fields=request['action'],request['fields']
        if (request['key']!=self.key or request['scope']!=self.scope or
                self.issued!=(action,fields) or fields['chat_id']!=self.key[1]):
            raise ValueError('The project shelf request changed.')
        checked_header(value,action,self.target)
        self.issued=None
        if action in INSPECT or action in INSPECT.values():
            self.saved(action,fields,value)
            return
        if not self.current():return
        if action in LISTS:
            page=checked_page(value,action,fields)
            if action=='project_shelves':
                self.listing=page
                self.detail=None
                self.index()
            else:self.draft.member_page(page)
        elif action=='project_sources':
            source=checked_metadata(value['source'],dict(self.target,chat_id=fields['source_chat_id']))
            self.draft.loaded(source)
        elif action=='project_shelf':
            self.details(checked_detail(value,fields))
        elif action in ('read_project_reference','read_project_source'):
            checked_text(value,fields,self.reading)
            self.text_page(value)
        elif action in PREVIEW:
            checked_review(value,fields,self.detail,self.owner)
            self.review_page(action,value)
        else:raise ValueError('Unknown project response.')
        self.controls()

    def failed(self,request):
        if request.get('callback')!=self.receive:return
        self.issued=self.review=None
        state=self.editor.view(self.key)
        if state.get('project_attempt'):
            state['notice']='Unconfirmed project action. Refresh status and inspect the prior project request.'
            if self.editor.key==self.key:self.editor.render()

    def destroy(self):
        if self.closed:return
        self.closed=True
        if self.editor.project_window is self:self.editor.project_window=None
        super().destroy()
