"""Presentation-only open workspace; relocate existing widgets, never copy settings state."""
import tkinter as tk
from tkinter import ttk

from aurora_panel_layout import FlowBar, ScrollablePane, ui_scale, bind_label_wrap

DESTINATIONS = (('Conversation', 'Conversation', 'chat'), ('Chats', 'Chats', 'chats'), ('Context', 'Context', 'files'),
                ('Switchboard', 'The Switchboard', 'switches'), ('Activity', 'Dashboard', 'activity'),
                ('All tools', 'All tools', 'tools'))


def layout_name(value):
    return value if value in {'open', 'legacy'} else 'open'


def tool_names(names, query=''):
    """Stable directory projection; all specialist destinations remain reachable."""
    return [name for name in names if name != 'All tools' and query.casefold() in name.casefold()]


class OpenWorkspace:
    def __init__(self, app, shell):
        self.app, self.shell = app, shell
        self.enabled = False
        self.inspector_kind = None
        self.horizon_preview = None
        self._after = None
        self._responsive = None
        self._legacy_settings = app.ui_preferences.get('legacy_settings_mode',app.ui_preferences.get('settings_mode', 'hidden'))
        self._legacy_agent_expanded = app.agent_controls.expanded
        self.scale = ui_scale(app)
        self.icons = {}
        self.agent_button=app.runtime_actions.add(ttk.Button(app.runtime_actions,text='Agent controls',command=lambda:self.show_inspector('Agent')))
        self.rail = FlowBar(shell)
        self.buttons = {}
        for label, destination, icon in DESTINATIONS:
            button = ttk.Button(self.rail, text=label, image=self.icon(icon), compound='left',
                style='Nav.TButton', command=lambda target=destination: self.navigate(target))
            self.rail.add(button)
            self.buttons[destination] = button
        self.inspector = ttk.Frame(app.content_panes, width=round(420*self.scale))
        heading = FlowBar(self.inspector); heading.pack(fill='x', padx=10, pady=8)
        self.inspector_title = tk.StringVar(value='Inspector')
        heading.add(ttk.Label(heading, textvariable=self.inspector_title, style='CardTitle.TLabel'))
        self.close_button=heading.add(ttk.Button(heading, text='Close ×', command=self.close_inspector))
        self.inspector_body = ttk.Frame(self.inspector)
        self.inspector_body.pack(fill='both', expand=True)
        self.scroll = ScrollablePane(self.inspector_body, background='#0b1320', fit_width=True)
        self.message_page = ttk.Frame(self.scroll.inner)
        self.message_status = tk.StringVar(value='Select a retained message in the conversation.')
        status = ttk.Label(self.message_page, textvariable=self.message_status, wraplength=320, justify='left')
        status.pack(fill='x', pady=8)
        status.bind('<Configure>', lambda e: status.configure(wraplength=max(100,e.width)))
        for label, callback in (('Edit / pin…',app.edit_conversation_message),
                                ('Card / references…',app.inspect_conversation_card),
                                ('Protection / placement…',app.edit_conversation_policy),
                                ('Show surrounding messages',app.conversation_navigator.show_surrounding)):
            ttk.Button(self.message_page, text=label, command=callback).pack(fill='x', pady=5)
        self.context_page = app._new_work_page('Context')
        ttk.Label(self.context_page, text='Context', style='Header.TLabel').pack(anchor='w', pady=(0,8))
        context_bar = FlowBar(self.context_page); context_bar.pack(fill='x', pady=(0,8))
        summary = app.switchboard.summary_panel
        for label, callback in (('Source tools',lambda:self.show_inspector('Sources')), ('Reference trees…',summary.reference_tree_dialog),
                                ('Context accounting…',summary.accounting_dialog), ('Search context…',summary.search_dialog),
                                ('Horizon preview…',lambda:self.show_inspector('Horizons'))):
            context_bar.add(ttk.Button(context_bar, text=label, command=callback))
        self.context_hint = ttk.Label(self.context_page, text='Legacy layout keeps Summary View in the Switchboard.', style='Muted.TLabel')
        self.context_hint.pack(anchor='w')
        self.context_host = ttk.Frame(self.context_page); self.context_host.pack(fill='both', expand=True)
        summary.tree.bind('<ButtonRelease-1>', lambda _e:self.show_source_details() if self.enabled and app._get_active_tab_name()=='Context' else None, add='+')
        from aurora_chat_workspace_panel import ChatWorkspacePane
        self.chats_page=app._new_work_page('Chats')
        self.chats=ChatWorkspacePane(self.chats_page,app)
        self.chats.pack(fill='both',expand=True)
        self.tools_page = app._new_work_page('All tools')
        ttk.Label(self.tools_page, text='All tools', style='Header.TLabel').pack(anchor='w', pady=(0,8))
        self.tool_query = tk.StringVar()
        self.tool_search = ttk.Entry(self.tools_page, textvariable=self.tool_query)
        self.tool_search.pack(fill='x', pady=(0,12))
        ttk.Label(self.tools_page, text='Find a view by name. All existing tools remain available.', style='Muted.TLabel').pack(anchor='w')
        self.directory = FlowBar(self.tools_page); self.directory.pack(fill='x', pady=12)
        self.directory_buttons = []
        self.tool_query.trace_add('write',lambda *_:self.filter_directory())
        for name in tool_names(app.page_views):
            button = self.directory.add(ttk.Button(self.directory, text=name, command=lambda target=name:app.show_tab(target)))
            self.directory_buttons.append((name,button))
        self.empty_directory = ttk.Label(self.tools_page, text='No matching view. Clear the search to show every tool.', style='Muted.TLabel')
        self.conversation_bar = FlowBar(app.page_views['Conversation'].inner)
        self.conversation_context=ttk.Label(app.page_views['Conversation'].inner,textvariable=app.conversation_context_var,style='Muted.TLabel')
        bind_label_wrap(self.conversation_context)
        for label, callback in (('Context',lambda:app.show_tab('Context')),
                                ('Message',lambda:self.show_inspector('Message')), ('View',lambda:self.show_inspector('View')),
                                ('Mini viewer',self.toggle_mini), ('Popout chat ↗',app.open_conversation_popout),
                                ('Latest',lambda:app.conversation_text.see('end'))):
            self.conversation_bar.add(ttk.Button(self.conversation_bar, text=label, command=callback))
        app.conversation_navigator.text.bind('<ButtonRelease-1>',lambda _e:self.refresh_message(),add='+')
        shell.bind('<Configure>',self.schedule_layout,add='+')
        shell.bind('<Destroy>',self.closed,add='+')
        app.bind('<Escape>',self.escape_inspector,add='+')

    def icon(self, name):
        """Small local emblems, with visible text labels and no external assets."""
        if name in self.icons:return self.icons[name]
        try:
            from PIL import Image, ImageDraw, ImageTk
            size=round(26*self.scale); image=Image.new('RGBA',(32,32)); draw=ImageDraw.Draw(image)
            color='#80bbf5'
            if name=='chat':
                draw.rounded_rectangle((3,5,29,24),radius=4,outline=color,width=2)
                draw.line((9,24,9,29,16,24),fill=color,width=2)
                draw.line((8,11,24,11),fill=color,width=2);draw.line((8,17,20,17),fill=color,width=2)
            elif name=='chats':
                # Clear the foreground interior so rear strokes do not show through.
                draw.rounded_rectangle((1,2,14,15),radius=3,outline=color,width=2)
                draw.line((4,15,4,19,9,15),fill=color,width=2)
                draw.rounded_rectangle((18,2,31,15),radius=3,outline=color,width=2)
                draw.line((28,15,28,19,23,15),fill=color,width=2)
                draw.polygon(((7,10),(25,10),(25,25),(17,25),(11,30),(11,25),(7,25)),fill=(0,0,0,0),outline=color,width=2)
                draw.line((11,15,21,15),fill=color,width=2)
                draw.line((11,20,19,20),fill=color,width=2)
            elif name=='switches':
                for y,x in ((7,11),(16,23),(25,15)):
                    draw.line((3,y,29,y),fill=color,width=2);draw.ellipse((x-3,y-3,x+3,y+3),fill=color)
            elif name=='files':
                draw.rounded_rectangle((6,3,26,29),radius=2,outline=color,width=2)
                for y in (10,16,22):draw.line((11,y,22,y),fill=color,width=2)
            elif name=='activity':
                draw.line((3,22,10,22,15,9,21,25,26,15,30,15),fill=color,width=2)
            else:
                for x in (4,19):
                    for y in (4,19):draw.rounded_rectangle((x,y,x+9,y+9),radius=2,outline=color,width=2)
            self.icons[name]=ImageTk.PhotoImage(image.resize((size,size)),master=self.app)
            return self.icons[name]
        except ImportError:
            return ''

    def filter_directory(self):
        visible=set(tool_names(self.app.page_views,self.tool_query.get()))
        # FlowBar owns wrapping; its item list is the visible directory, not the registry.
        for name,button in self.directory_buttons:
            self.directory.set_visible(button,name in visible)
        self.empty_directory.pack(anchor='w') if not visible else self.empty_directory.pack_forget()

    def set_layout(self, value, *, remember=True):
        value=layout_name(value); enabled=value=='open'; app=self.app
        if enabled==self.enabled and hasattr(self,'_activated'):
            return
        self._activated=True
        if not self.enabled:
            self._legacy_settings=app.settings_mode
            app.ui_preferences['legacy_settings_mode']=app.settings_mode
            self._legacy_agent_expanded=app.agent_controls.expanded
        self.close_inspector()
        app.agent_controls.pack_forget()
        self.enabled=enabled
        app.workspace_layout_var.set(value)
        if remember:app.ui_preferences['workspace_layout']=value
        nav=app.conversation_navigator
        app.agent_controls.set_workspace_mode(enabled)
        app.runtime_actions.set_visible(self.agent_button,enabled)
        app.settings_expand_button.master.set_visible(app.settings_expand_button,not enabled)
        app.switchboard.summary_panel.set_workspace_mode(enabled, self.context_host)
        if enabled:
            app.legacy_navigation.pack_forget()
            app.conversation_tools.grid_forget(); app.conversation_context_status.grid_forget()
            self.conversation_bar.grid(row=2,column=0,sticky='ew',pady=(4,10))
            self.conversation_context.grid(row=1,column=0,sticky='ew',pady=4)
            nav.move_filters(None)
            self.context_hint.pack_forget()
            self.rebuild_panes()
        else:
            self.rail.pack_forget(); self.conversation_bar.grid_forget();self.conversation_context.grid_forget()
            app.legacy_navigation.pack(fill='x',pady=(4,6),before=app.content_panes)
            app.agent_controls.pack(fill='x',pady=(0,4),before=app.content_panes)
            app.agent_controls.set_expanded(self._legacy_agent_expanded,remember=False)
            frame=app.page_views['Conversation'].inner
            app.conversation_tools.grid(in_=frame,row=2,column=0,sticky='ew',pady=(0,8))
            app.conversation_context_status.grid(in_=frame,row=1,column=0,sticky='ew',pady=(4,8))
            nav.move_filters(nav.main)
            self.context_hint.pack(anchor='w',before=self.context_host)
            app._apply_settings_mode(self._legacy_settings)
            for widget in (app.conversation_context_status,app.conversation_tools):widget._aurora_scroll_owner=app.page_views['Conversation']
        nav.set_workspace_mode(enabled)
        self._responsive=None
        self.schedule_layout();self.sync_navigation()

    def hide_contents(self):
        app=self.app
        if self.horizon_preview is not None:
            self.horizon_preview.set_active(False);self.horizon_preview.pack_forget()
        app.agent_controls.pack_forget()
        app.settings_view.pack_forget()
        app.conversation_tools.pack_forget()
        app.conversation_context_status.pack_forget()
        app.conversation_navigator.move_filters(None)
        app.switchboard.summary_panel.move_workspace_tools(None)
        self.message_page.pack_forget();self.scroll.pack_forget()

    def close_inspector(self):
        if not self.enabled:return
        self.hide_contents();self.inspector_kind=None
        self.rebuild_panes()
        page=self.app.page_views.get(self.app._get_active_tab_name())
        if page is not None:page.canvas.focus_set()

    def escape_inspector(self, event):
        if self.enabled and self.inspector_kind and event.widget.winfo_toplevel() is self.app:
            self.close_inspector();return 'break'

    def show_inspector(self, kind):
        if not self.enabled:
            self.set_layout('open')
        if kind not in {'Agent','View','Message','Sources','Settings','Horizons'}:raise ValueError('Unknown inspector')
        if kind in {'View','Message'}:self.app.show_tab('Conversation')
        if kind=='Sources':self.app.show_tab('Context')
        self.hide_contents();self.inspector_kind=kind;self.inspector_title.set(kind)
        app=self.app
        if kind=='Agent':
            app.agent_controls.pack(in_=self.inspector_body,fill='both',expand=True)
        elif kind=='Horizons':
            from aurora_horizon_preview_panel import HorizonPreviewPane
            if self.horizon_preview is None:self.horizon_preview=HorizonPreviewPane(self.inspector_body,app)
            self.horizon_preview.pack(fill='both',expand=True);self.horizon_preview.set_active(True)
        elif kind=='Settings':
            # A former Panedwindow child must first leave that geometry manager.
            if str(app.settings_view) in app.content_panes.panes():app.content_panes.forget(app.settings_view)
            app.settings_view.pack(in_=self.inspector_body,fill='both',expand=True)
        else:
            self.scroll.pack(fill='both',expand=True)
            if kind=='View':
                app.conversation_context_status._aurora_scroll_owner=self.scroll
                app.conversation_tools._aurora_scroll_owner=self.scroll
                app.conversation_context_status.pack(in_=self.scroll.inner,fill='x',pady=8)
                app.conversation_tools.pack(in_=self.scroll.inner,fill='x',pady=8)
                app.conversation_navigator.move_filters(self.scroll.inner)
            elif kind=='Message':
                self.message_page.pack(fill='x');self.refresh_message()
            else:app.switchboard.summary_panel.move_workspace_tools(self.scroll.inner)
        self.rebuild_panes();self.schedule_layout();self.close_button.focus_set()

    def show_source_details(self):
        self.app.switchboard.summary_panel.choose_tool_group('Files')
        self.show_inspector('Sources')

    def rebuild_panes(self):
        app=self.app
        if not self.enabled:return
        for pane in app.content_panes.panes():app.content_panes.forget(pane)
        if not (self.inspector_kind and getattr(self,'_narrow',False)):app.content_panes.add(app.workspace_frame,weight=4)
        if self.inspector_kind:app.content_panes.add(self.inspector,weight=2)
        app.settings_mode='docked' if self.inspector_kind=='Settings' else 'hidden'
        app.settings_toggle_button.configure(text='Hide settings' if self.inspector_kind=='Settings' else 'Advanced settings')
        app.settings_expand_button.configure(text='Full settings in inspector')

    def refresh_message(self):
        row=self.app.conversation_navigator.selected_message()
        if not row:self.message_status.set('Select a message in the conversation.');return
        self.message_status.set(f"{row.get('role','unknown')} · {row.get('model') or row.get('created_by') or 'unknown author'}\n{row.get('message_id','')}\n"+str(row.get('text',''))[:500])

    def toggle_mini(self):
        nav=self.app.conversation_navigator
        visible=not nav.preferences.get('workspace_mini_visible',False)
        if not visible and nav.popout is not None:nav.dock('right')
        nav.preferences['workspace_mini_visible']=visible
        if nav.preferences['workspace_mini_visible'] and nav.collapsed:
            nav.collapsed=False;nav._build_mini(nav if nav.popout is None else nav.popout)
        nav.set_workspace_mode(True)

    def sync_navigation(self):
        active=self.app._get_active_tab_name()
        for name,button in self.buttons.items():button.configure(style='SelectedNav.TButton' if name==active else 'Nav.TButton')
        if self.enabled and ((getattr(self,'_narrow',False) and active!=getattr(self,'_last_view',active)) or
                             (self.inspector_kind in {'View','Message'} and active!='Conversation') or
                             (self.inspector_kind=='Sources' and active!='Context')):
            self.close_inspector()
        self._last_view=active

    def navigate(self, destination):
        if getattr(self,'_narrow',False):self.close_inspector()
        self.app.show_tab(destination)

    def schedule_layout(self, _event=None):
        if self._after is None and not self.app._closing:self._after=self.app.after(60,self.layout)

    def layout(self):
        self._after=None
        if not self.enabled:return
        width=self.shell.winfo_width();horizontal=width<round(1050*self.scale)
        narrow=50<width<round(800*self.scale)
        state=(horizontal,narrow,bool(self.inspector_kind))
        if state!=self._responsive:
            self._responsive=state;self._narrow=narrow;self.rail.pack_forget()
            if horizontal:self.rail.pack(fill='x',before=self.app.content_panes,pady=(0,8))
            else:
                self.rail.configure(width=max(round(160*self.scale),max(button.winfo_reqwidth() for button in self.buttons.values())+12))
                self.rail.pack(side='left',fill='y',before=self.app.content_panes,padx=(0,14))
            self.rebuild_panes()
            if self.inspector_kind and not narrow:
                extent=self.app.content_panes.winfo_width()
                if extent>100:self.app.content_panes.sashpos(0,round(extent*.66))

    def closed(self, event):
        if event.widget is self.shell and self._after is not None:
            self.app.after_cancel(self._after);self._after=None
