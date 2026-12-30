"""Local shelf editor. Changes become visible only through a separate review."""
from copy import deepcopy
import tkinter as tk
from tkinter import ttk

from aurora_chat_project_shelves import MAX_MEMBERS, MAX_ITEMS, checked_plan
from aurora_chat_project_views import caption, item_label


class ShelfEditor:
    """The dialog owns transport, pending receipts and lifetime. This draft owns no storage."""
    def __init__(self, window, current=None):
        self.w=window
        self.base=current
        self.name=tk.StringVar(master=window)
        self.chat_page=None
        self.source=None
        self.chat=window.key[1]
        self.source_chat=self.chat
        self.pins=[]
        self.members=[]
        self.index=None
        if current:
            plan=current['plan']
            self.name.set(plan['name'])
            self.members=list(plan['members'])
            names={i['index']:item_label(i) for i in current['items']}
            self.pins=[(deepcopy(item),names[i]) for i,item in enumerate(plan['items'])]

    def plan(self, withdraw=False):
        last=self.base['shelf'] if self.base else {}
        return checked_plan(dict(shelf_id=last.get('shelf_id'),expected_version=last.get('version'),
            name=self.name.get().strip(),members=[] if withdraw else self.members,
            items=[] if withdraw else [item for item,_ in self.pins],withdraw=withdraw),self.chat)

    def render(self):
        w=self.w
        w.page('draft','Edit shelf' if self.base else 'New shelf',
               'Changes stay local until you review and publish. Closing discards this shelf draft.')
        w.label('Shelf name')
        self.entry=ttk.Entry(w.body,textvariable=self.name)
        self.entry.pack(fill='x',pady=(2,6))
        w.field(self.entry)
        bar=w.bar()
        self.members_button=w.button(bar,f'Members ({len(self.members)})…',self.show_members)
        self.add_button=w.button(bar,'Add references…',self.sources,lambda:len(self.pins)<MAX_ITEMS)
        w.label('Saved references   ·   '+str(len(self.pins))+' of 8')
        self.tree=w.tree(5,lambda _:self.edit_item())
        for pos,(item,label) in enumerate(self.pins):
            self.tree.insert('','end',iid=str(pos),text=
                f"{item['priority']}   {label}   ·   {w.name(item['source_chat_id'])}   ·   {len(item['exclude'])} excluded")
        if self.pins:w.select(self.tree,min(self.index or 0,len(self.pins)-1))
        bar=w.bar()
        chosen=lambda:bool(self.tree.selection())
        self.edit_button=w.button(bar,'Priority / exclusions…',self.edit_item,chosen)
        self.remove_button=w.button(bar,'Remove item',self.remove,chosen)
        self.review_button=w.button(bar,'Review shelf…',self.review)
        self.discard_button=w.button(bar,'Discard draft',self.cancel)
        w.finish(self.entry if not self.name.get() else self.tree)

    def cancel(self):
        self.w.draft=None
        if self.base:self.w.details(self.base)
        else:self.w.index()

    def remove(self):
        if not self.tree.selection():return
        self.index=int(self.tree.selection()[0])
        self.pins.pop(self.index)
        self.render()

    def edit_item(self):
        if not self.tree.selection() or not self.w.ready():return
        self.index=int(self.tree.selection()[0])
        self.item_options()

    def item_options(self):
        w=self.w
        item,label=self.pins[self.index]
        w.page('options','Reference settings','Higher priority appears first. Only excluded members lose access to this item.')
        w.label(label+'   ·   '+w.name(item['source_chat_id']))
        w.label('Priority from 0 to 9')
        self.rank=ttk.Combobox(w.body,values=list(range(10)),state='readonly',width=8)
        self.rank.set(str(item['priority']))
        self.rank.pack(anchor='w',pady=4)
        self.rank.bind('<<ComboboxSelected>>',lambda _e:self.set_priority())
        w.field(self.rank,'readonly')
        w.label('Member access' if self.members else 'Only the curator is a member. Add members from Edit shelf.')
        self.audience=w.tree(6,lambda _:self.exclude())
        for chat in self.members:
            self.audience.insert('','end',iid=chat,text=self.permission(chat))
        if self.members:w.select(self.audience,self.members[0])
        bar=w.bar()
        self.exclude_button=w.button(bar,'Exclude / allow',self.exclude,lambda:bool(self.audience.selection()))
        self.done_button=w.button(bar,'Done',self.finish_options)
        w.finish(self.rank)

    def set_priority(self):
        self.pins[self.index][0]['priority']=int(self.rank.get())

    def finish_options(self):
        self.set_priority()
        self.render()

    def permission(self,chat):
        deny=chat in self.pins[self.index][0]['exclude']
        return ('Excluded   ' if deny else 'Allowed   ')+self.w.name(chat)

    def exclude(self):
        if not self.audience.selection() or not self.w.ready():return
        chat=self.audience.selection()[0]
        excluded=self.pins[self.index][0]['exclude']
        if chat in excluded:excluded.remove(chat)
        else:excluded.append(chat)
        self.audience.item(chat,text=self.permission(chat))
        self.w.status.set(self.permission(chat)+'   ·   Draft only.')

    def show_members(self):
        if self.chat_page is None:self.w.list_page('project_chats')
        else:self.member_page(self.chat_page)

    def member_status(self,key):
        return ('Curator' if key==self.chat else 'Member' if key in self.members else 'Add')+'   ·   '+self.w.name(key)

    def member_page(self,page):
        self.chat_page=page
        w=self.w
        w.page('members','Choose member Chats',
            'The curator always has access. Removing a member clears its exclusions. Remove its source items first.')
        w.names.update({r['chat_id']:r['title'] for r in page['entries']})
        self.people=w.tree(7,lambda _:self.toggle_member())
        for row in page['entries']:
            key=row['chat_id']
            self.people.insert('','end',iid=key,text=self.member_status(key))
        w.select(self.people,next((c for c in self.people.get_children() if c!=self.chat),self.chat))
        bar=w.bar()
        self.toggle_button=w.button(bar,'Add / remove member',self.toggle_member,
            lambda:bool(self.people.selection()) and self.people.selection()[0]!=self.chat)
        self.done_button=w.button(bar,'Done',self.render)
        w.pager('project_chats',page)
        w.finish(self.people)

    def toggle_member(self):
        if not self.people.selection() or not self.w.ready():return
        key=self.people.selection()[0]
        if key==self.chat:return
        if key in self.members:
            if any(item['source_chat_id']==key for item,_ in self.pins):
                self.w.status.set('Remove references from this Chat before removing it as a member.')
                return
            self.members.remove(key)
            for item,_ in self.pins:
                if key in item['exclude']:item['exclude'].remove(key)
            if key==self.source_chat:
                self.source_chat=self.chat
                self.source=None
        elif len(self.members)<MAX_MEMBERS:self.members.append(key)
        else:
            self.w.status.set('Already at 16 members. Remove one first.')
            return
        self.people.item(key,text=self.member_status(key))
        self.w.status.set(f'{len(self.members)} of 16 member Chats plus the curator. Draft only.')

    def sources(self):
        w=self.w
        w.page('sources','Pin saved references','Load an exact saved version. Unsaved drafts and source instructions stay out.')
        self.ids=[self.chat,*self.members]
        w.label('Reference source')
        self.combo=ttk.Combobox(w.body,state='readonly',values=[w.name(x) for x in self.ids])
        self.combo.current(self.ids.index(self.source_chat))
        self.combo.pack(fill='x',pady=4)
        w.field(self.combo,'readonly')
        self.combo.bind('<<ComboboxSelected>>',self.source_changed)
        self.load_button=w.button(w.bar(),'Load references',self.load)
        self.refs=w.tree(6,lambda _:self.pin())
        self.ref_labels()
        bar=w.bar()
        ready=lambda:bool(self.source and self.refs.selection())
        self.read_button=w.button(bar,'Read text',self.read,ready)
        self.pin_button=w.button(bar,'Add to draft',self.pin,ready)
        self.done_button=w.button(bar,'Done',self.render)
        w.finish(self.refs if self.source else self.combo)

    def source_changed(self,_event=None):
        self.source_chat=self.ids[self.combo.current()]
        self.source=None
        self.ref_labels()
        self.w.status.set('Load saved references from the selected member.')
        self.w.controls()

    def load(self):
        if self.source_chat!=self.ids[self.combo.current()]:self.source_changed()
        self.w.send('project_sources',source_chat_id=self.source_chat)

    def ref_labels(self):
        self.refs.delete(*self.refs.get_children())
        if self.source:
            for row in self.source['members']:
                self.refs.insert('','end',iid=str(row['index']),
                    text=f"{caption(row['label'])}   ·   {row['characters']:,} characters")
            self.w.select(self.refs,0)

    def loaded(self,source):
        if source['scope']['chat_id']!=self.ids[self.combo.current()]:
            raise ValueError('Source changed during loading.')
        self.source=source
        self.ref_labels()
        self.w.status.set(f"Revision {source['revision']}   ·   Select a reference to read or add."
            if source['members'] else 'No saved references. Save reference text in that Chat first.')
        self.refs.focus_set()

    def read(self):
        if not self.source or not self.refs.selection():return
        i=int(self.refs.selection()[0])
        self.w.read('read_project_source',dict(source_chat_id=self.source_chat,
            context_reference=self.source['reference'],reference_index=i),
            self.source['scope'],self.source['members'][i],self.sources)

    def pin(self):
        if not self.source or not self.refs.selection() or not self.w.ready():return
        i=int(self.refs.selection()[0])
        row=self.source['members'][i]
        for item,_ in self.pins:
            if item['source_chat_id']!=self.source_chat:continue
            if item['source_reference']!=self.source['reference']:
                self.w.status.set('Remove old pins from this source first. Keep one exact version per Chat.')
                return
            if item['reference_index']==i:
                self.w.status.set('This reference is already in the draft.')
                return
        if len(self.pins)>=MAX_ITEMS:
            self.w.status.set('Eight items already selected. Remove an item before adding another.')
            return
        self.pins.append((dict(source_chat_id=self.source_chat,source_reference=deepcopy(self.source['reference']),
                               reference_index=i,priority=5,exclude=[]),caption(row['label'])))
        self.index=len(self.pins)-1
        self.w.status.set(f"Added {caption(row['label'],32)}   ·   {len(self.pins)} of 8. Done returns to the draft.")

    def review(self,withdraw=False):
        try:plan=self.plan(withdraw)
        except ValueError as exc:
            self.w.status.set(str(exc))
            return
        self.w.preview('preview_project_shelf',shelf_plan=plan)
