"""Summary/source inspector. All writes and model requests go through command ingress."""
import json
import os
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog
from aurora_panel_layout import (CollapsibleSection, FlowBar, ScrollablePane,
                                 fit_popout_window, ui_scale, bind_label_wrap, wrap_packed_labels)
from aurora_summary_context import SummaryWorkspace, encode_command
from aurora_compaction_targets import TARGET_DEFAULTS, normalize_targets
from aurora_reference_graph import context_status_text


class SummaryPanel(CollapsibleSection):
    def __init__(self, parent, board):
        super().__init__(parent, 'Summary View and Pinned Controls Pane', expanded=True)
        self.board=board
        self.app=board.app
        self.rows={}
        self.signature=None
        self.tip=None
        self.compaction_options={}
        self.pending_request=None
        self.status=tk.StringVar(value='Inspect sources before changing what is injected.')
        self.context_size=tk.StringVar()
        ttk.Label(self.body,text='Files, short strings, protected messages and summary links. Reference only means full text is not injected.',
                  wraplength=850,style='Muted.TLabel').pack(fill='x',pady=4)
        ttk.Label(self.body,textvariable=self.context_size,wraplength=850,style='Muted.TLabel').pack(fill='x',pady=4)
        project=FlowBar(self.app); project.pack(in_=self.body,fill='x',pady=4)
        self.project_only=tk.BooleanVar(value=True)
        self.slot=tk.StringVar(value='Init')
        project.add(ttk.Checkbutton(project,text='Project candidate files only',variable=self.project_only,command=self.update_state))
        project.add(ttk.Label(project,text='Prompt slot:'))
        slot_picker=ttk.Combobox(project,textvariable=self.slot,values=('Init','System','Pinned','Handoff'),state='readonly',width=12)
        slot_picker.bind('<<ComboboxSelected>>',lambda _e:self.select_active_files())
        project.add(slot_picker)
        project.add(ttk.Button(project,text='Select active files',command=self.select_active_files))
        project.add(ttk.Button(project,text='Use selected files',command=self.apply_slot))
        project.add(ttk.Button(project,text='Clear slot',command=lambda:self.apply_slot(clear=True)))
        project.add(ttk.Button(project,text='Add loaded Init candidate',command=lambda:self.run('CONTEXT_SOURCE',op='capture_init')))
        self.slot_info=tk.StringVar()
        slot_status=ttk.Label(self.app,textvariable=self.slot_info,wraplength=850,style='Muted.TLabel');slot_status.pack(in_=self.body,fill='x',pady=4)
        instructions=ttk.Label(self.app,text='Ctrl/Shift-click to choose several files, then Use selected files. Row selection is a draft; bright active tags show what is used. Uncheck Project files to inspect generated strings and protected messages.',wraplength=850,style='Muted.TLabel');instructions.pack(in_=self.body,fill='x',pady=4)
        table=ttk.Frame(self.body); table.pack(fill='both',expand=True)
        self.tree=ttk.Treeview(table,columns=('destination','preview','about'),show='tree headings',height=8,selectmode='extended')
        self.tree.tag_configure('active',background='#173b44',foreground='#a4f5df')
        self.tree.heading('#0',text='Source / original link'); self.tree.column('#0',width=260,minwidth=140)
        self.tree.heading('destination',text='Where it enters'); self.tree.column('destination',width=180,minwidth=110)
        self.tree.heading('preview',text='First 50 characters'); self.tree.column('preview',width=380,minwidth=180)
        self.tree.heading('about',text='Description / keywords'); self.tree.column('about',width=260,minwidth=160)
        sy=ttk.Scrollbar(table,orient='vertical',command=self.tree.yview)
        sx=ttk.Scrollbar(self.body,orient='horizontal',command=self.tree.xview)
        self.tree.configure(yscrollcommand=sy.set,xscrollcommand=sx.set)
        sy.pack(side='right',fill='y'); self.tree.pack(fill='both',expand=True); sx.pack(fill='x')
        self.tree.bind('<Double-1>',lambda _e:self.open_selected())
        self.tree.bind('<Return>',lambda _e:self.open_selected())
        self.tree.bind('<<TreeviewSelect>>',lambda _e:self.show_details())
        self.tree.bind('<Motion>',self.hover); self.tree.bind('<Leave>',lambda _e:self.hide_tip())
        self.bind('<Destroy>',lambda e:self.hide_tip() if e.widget is self else None)
        self.empty_hint=tk.StringVar()
        empty_label=ttk.Label(self.body,textvariable=self.empty_hint,style='Muted.TLabel')
        empty_label.pack(fill='x',pady=4);bind_label_wrap(empty_label)
        self.details_border=tk.Frame(self.app,highlightthickness=2,highlightbackground='#445568')
        self.details_border.pack(in_=self.body,fill='x',pady=4)
        self.details=tk.StringVar(value='Select a candidate to inspect its file details.')
        ttk.Label(self.details_border,textvariable=self.details,wraplength=850,padding=8).pack(fill='x')
        bar=FlowBar(self.app); bar.pack(in_=self.body,fill='x',pady=4,before=project)
        self.tool_actions={}
        for label,command in [('Context accounting…',self.accounting_dialog),('Reference trees…',self.reference_tree_dialog),('Navigation card preview…',self.navigation_card_dialog),('Transcript archives…',self.transcript_dialog),('Adopt archive reference…',self.archive_adoption_dialog),('Search context…',self.search_dialog),('Open / edit',self.open_selected),('New text file',lambda:self.editor()),
                              ('New reference list',self.new_reference_list),
                              ('Copy reference',self.copy_reference),('Copy source path',self.copy_path),
                              ('Import file…',self.import_file),('Import Portal profile…',self.import_portal_profile),('Paste file path',self.paste_path),
                              ('Reference Summary',self.reference),('Aurora_Compaction',self.compact),
                              ('Compaction targets / preview',self.edit_compaction_targets),
                               ('Apply selected pair',self.apply_pair),
                              ('Summary instructions / model',self.configure_summary)]:
            self.tool_actions[label]=bar.add(ttk.Button(bar,text=label,command=command))
        self.candidate=tk.BooleanVar(value=False)
        self.candidate_control=bar.add(ttk.Checkbutton(bar,text='Candidate only (no history replacement)',variable=self.candidate))
        self.coordinated=tk.BooleanVar(value=False)
        self.coordinated_control=bar.add(ttk.Checkbutton(bar,text='Paired Handoff + summary (2 calls; explicit apply)',variable=self.coordinated))
        attach=FlowBar(self.app); attach.pack(in_=self.body,fill='x',pady=4)
        self.destination=tk.StringVar(value='reference')
        self.replace_original=tk.BooleanVar(value=False)
        attach.add(ttk.Label(attach,text='Selected file →'))
        attach.add(ttk.Combobox(attach,textvariable=self.destination,values=('reference','system','pinned','handoff','Add to Init','Replace Init','command:NAME','function:name'),width=22))
        attach.add(ttk.Button(attach,text='Attach / swap destination',command=self.attach))
        attach.add(ttk.Button(attach,text='Preview pointer / excerpt / full…',command=self.attachment_dialog))
        attach.add(ttk.Checkbutton(attach,text='Replace linked original at this destination',variable=self.replace_original))
        status_label=ttk.Label(self.app,textvariable=self.status,wraplength=900,style='Muted.TLabel');status_label.pack(in_=self.body,fill='x',pady=4)
        self.tool_group='Browse';self._tools_parent=None
        self.tool_nav=FlowBar(self.app);self.tool_group_buttons={}
        for group in ('Browse','Files','Attach','Prompt slots','Summaries','All controls'):
            self.tool_group_buttons[group]=self.tool_nav.add(ttk.Button(self.tool_nav,text=group,command=lambda name=group:self.choose_tool_group(name)))
        self.tool_hint=tk.StringVar()
        self.tool_hint_label=ttk.Label(self.app,textvariable=self.tool_hint,style='Muted.TLabel');bind_label_wrap(self.tool_hint_label)
        self.tool_bar=bar;self.tool_status=status_label
        self.tool_groups={
            'Browse':(bar,), 'Files':(self.details_border,bar),
            'Attach':(self.details_border,attach),
            'Prompt slots':(project,slot_status,instructions,self.details_border),
            'Summaries':(self.details_border,bar),
            'All controls':(bar,project,slot_status,instructions,self.details_border,attach)}
        self.workspace_tools=(self.tool_nav,self.tool_hint_label,bar,project,slot_status,instructions,self.details_border,attach,status_label)
        self.workspace_mode=False
        self._legacy_layout=None
        self.bind('<Destroy>',self._close_workspace_tools,add='+')
        for label in (slot_status,instructions,status_label):bind_label_wrap(label)
        wrap_packed_labels(self)
        wrap_packed_labels(self.details_border)
        try:
            from tkinterdnd2 import TkinterDnD, DND_FILES
            TkinterDnD._require(self.app)
            self.tree.drop_target_register(DND_FILES)
            self.tree.dnd_bind('<<Drop>>',self.drop)
            self.drop_enabled=True
        except (ImportError,tk.TclError,RuntimeError):
            self.drop_enabled=False
        self.update_state()

    def move_workspace_tools(self, parent):
        if not self.workspace_mode:return
        self._tools_parent=parent
        visible=self.visible_workspace_tools()
        for widget in self.workspace_tools:
            widget.pack_forget()
            widget._aurora_scroll_owner=getattr(parent,'_aurora_scroll_owner',None)
        self._filter_tool_actions()
        if parent is not None:
            for widget in visible:widget.pack(in_=parent,fill='x',pady=6)

    def visible_workspace_tools(self):
        return (self.tool_nav,self.tool_hint_label,*self.tool_groups[self.tool_group],self.tool_status)

    def choose_tool_group(self, group):
        if group not in self.tool_groups:raise ValueError('Unknown source tool group')
        self.tool_group=group
        if self.workspace_mode:
            self.move_workspace_tools(self._tools_parent)
            owner=getattr(self._tools_parent,'_aurora_scroll_owner',None)
            if owner is not None:owner.canvas.yview_moveto(0)

    def _filter_tool_actions(self):
        groups={
            'Browse':{'Context accounting…','Reference trees…','Navigation card preview…','Transcript archives…','Adopt archive reference…','Search context…'},
            'Files':{'Open / edit','New text file','New reference list','Copy reference','Copy source path','Import file…','Import Portal profile…','Paste file path'},
            'Summaries':{'Reference Summary','Aurora_Compaction','Compaction targets / preview','Apply selected pair','Summary instructions / model'}}
        visible=groups.get(self.tool_group,set())
        all_controls=not self.workspace_mode or self.tool_group=='All controls'
        for label,widget in self.tool_actions.items():self.tool_bar.set_visible(widget,all_controls or label in visible)
        for widget in (self.candidate_control,self.coordinated_control):self.tool_bar.set_visible(widget,all_controls or self.tool_group=='Summaries')
        hints={
            'Browse':'Inspect references, search sources or open saved transcript archives. Browsing does not attach material.',
            'Files':'Open or edit the selected source, or create/import reference material. Close Sources to choose a different row.',
            'Attach':'Preview what the selected source will contribute before applying. Existing full-text attach/swap controls remain available.',
            'Prompt slots':'Choose files for Init, System, Pinned or Handoff. Selection is a draft until Use selected files.',
            'Summaries':'Review targets and model instructions before requesting a summary. Generation can make model calls; preview does not.',
            'All controls':'Every existing source control, together. Grouped views change presentation only.'}
        self.tool_hint.set(hints[self.tool_group])
        for name,button in self.tool_group_buttons.items():button.configure(style='Accent.TButton' if name==self.tool_group else 'TButton')

    def set_workspace_mode(self, enabled, host):
        if self._legacy_layout is None:self._legacy_layout=[(widget,widget.pack_info()) for widget in self.body.pack_slaves()]
        if not self.workspace_mode:self._legacy_expanded=self.expanded
        self.workspace_mode=bool(enabled)
        self._tools_parent=None
        for widget in self.workspace_tools:widget.pack_forget()
        self._filter_tool_actions()
        self.pack_forget()
        if enabled:
            self.set_expanded(True,remember=False)
            self.heading.pack_forget();self.body.pack(fill='both',expand=True)
            self.pack(in_=host,fill='both',expand=True)
            self.tree.configure(height=14)
            self.board.context_workspace_link.pack(fill='x',pady=8,before=self.board.commands_section)
        else:
            self.board.context_workspace_link.pack_forget()
            self.body.pack(fill='x',expand=False)
            self.heading.pack(fill='x',pady=(6,4),before=self.body)
            self.pack(in_=self.board,fill='x',pady=8,before=self.board.commands_section)
            for widget,_ in self._legacy_layout:widget.pack_forget()
            for widget,options in self._legacy_layout:widget.pack(**options)
            for widget in self.workspace_tools:widget._aurora_scroll_owner=getattr(self.board.master,'_aurora_scroll_owner',None)
            self.tree.configure(height=8)
            self.set_expanded(getattr(self,'_legacy_expanded',True),remember=False)

    def _close_workspace_tools(self, event):
        if event.widget is self:
            for window in list(getattr(self,'navigation_card_windows',{}).values()):
                if window.winfo_exists():window.destroy()
            for widget in self.workspace_tools:
                if widget.winfo_exists():widget.destroy()

    def state(self):
        return (self.app.state_cache or {}).get('context_workspace') or {}

    def run(self,name,**options):
        try:
            command=name+'()' if not options else encode_command(name,**options)
            previous=self.board.pending
            self.board.run_text(command)
            if self.board.pending and self.board.pending!=previous:
                self.pending_request=self.board.pending
            self.status.set(self.board.command_status.get())
        except (ValueError,OSError) as error:
            self.status.set(str(error))

    def receive_receipt(self,result):
        """Keep failures/timeouts visible in the originating context dialogs."""
        attachment=getattr(self,'attachment_window',None)
        if attachment is not None and attachment.winfo_exists():attachment.receive_receipt(result)
        adoption=getattr(self,'archive_adoption_window',None)
        if adoption is not None and adoption.winfo_exists():adoption.receive_receipt(result)
        viewer=getattr(self,'reference_viewer',None)
        if viewer is not None:
            viewer.receive_receipt(result,result.get('history_command_results',[]))
        if result.get('request_id')!=self.pending_request:return
        self.pending_request=None
        effects=[row for row in result.get('history_command_results',[]) if row.get('command') in {'CONTEXT_SOURCE','REFERENCE_SUMMARY','AURORA_COMPACTION','COMPACT_CONTEXT'}]
        detail='\n'.join(self.result_details(row) for row in effects)
        self.status.set(f"Request {result['request_id']}: {result.get('status',result.get('outcome_status','unknown'))} · {result.get('reason','')}\n"+(detail or 'Inspect Dashboard for effect details. No automatic retry.'))
        window=getattr(self,'search_window',None)
        if window is not None and window.winfo_exists() and window.search_request==result['request_id']:
            window.search_request=None
            search=next((row['search'] for row in effects if row.get('success') and 'search' in row),None)
            window.receive_search(search)

    @staticmethod
    def result_details(result):
        selection=result.get('target_selection') or {}
        detail=(f"\nRead {selection['selected_count']} chat rows ({selection['selected_protected']} protected) + {len(selection['extra_sources'])} extra sources; {selection['replaceable_count']} replaceable; {selection['input_chars']} input characters." if selection else '')
        if selection and 'read_only_count' in selection:
            detail+=f"\nRead-only chat rows retained: {selection['read_only_count']}. Scope: {selection.get('options',{}).get('read_scope','selected')}. Exact ID previews are in the receipt; full selection is saved with a generated candidate."
        if selection and selection.get('options',{}).get('summary_retention')=='supersede_selected_generated':
            detail+=f"\nGenerated summaries eligible for supersession: {selection.get('supersession_count',0)}; retained after verification/protection checks: {selection.get('supersession_skipped_count',0)}. Eligibility is not proof of replacement."
        if 'superseded_summary_sources' in result:
            detail+=f"\nCommitted supersessions: {len(result['superseded_summary_sources'])}; archived originals remain available."
        if result.get('coordinated'):
            detail+='\nFrozen version: '+result.get('frozen_version','unknown')
            detail+='\nCandidates: '+', '.join(f'{role}: {identity}' for role,identity in result.get('candidate_ids',{}).items())
            detail+='\n'+result.get('scope','Two separate calls; no automatic application.')
        search=result.get('search')
        if search:
            detail+=f"\nSearch: {search['total_matches']} matches in inspected scope; coverage {'complete' if search['coverage']['complete'] else 'partial'}. No source attached."
        graph=result.get('graph_summary')
        if graph:
            detail+=f"\nReference graph: {graph['nodes']} nodes, {graph['edges']} links; coverage {'complete within bounds' if graph['coverage'] else 'partial'}."
        return f"{result.get('command','')}: {result.get('effect_status','unknown')} · {result.get('reason','')} · {result.get('source_id','')}"+detail

    def transcript_dialog(self):
        from aurora_transcript_panel import TranscriptBrowser
        return TranscriptBrowser.open(self)

    def navigation_card_dialog(self):
        from aurora_workspace_navigation import selected_workspace_sources
        from aurora_workspace_navigation_panel import WorkspaceNavigationDialog
        windows=getattr(self,'navigation_card_windows',None)
        if windows is None:self.navigation_card_windows=windows={}
        path=(Path(self.board.root)/'aurora_context'/'index.json').absolute();current=windows.get(path)
        if current is not None and current.winfo_exists():
            current.observe_source();current.deiconify();current.lift();return current
        try:selected_workspace_sources(self.rows,self.tree.selection(),self.state().get('version'))
        except ValueError as error:self.status.set(str(error));return
        window=WorkspaceNavigationDialog(self);windows[path]=window
        def forget(event):
            if event.widget is window and windows.get(path) is window:windows.pop(path,None)
        window.bind('<Destroy>',forget,add='+');return window

    def archive_adoption_dialog(self,path=''):
        current=getattr(self,'archive_adoption_window',None)
        if current is not None and current.winfo_exists():
            if path and not current.pending:current.path.set(str(path))
            current.deiconify();current.lift();return current
        from aurora_archive_adoption_panel import ArchiveAdoptionDialog
        self.archive_adoption_window=ArchiveAdoptionDialog(self,path);return self.archive_adoption_window

    def attachment_dialog(self,source_id='',read_options=None):
        if not source_id:
            row=self.selected() or {}
            source_id=row.get('id','') if row.get('kind')=='record' else ''
        current=getattr(self,'attachment_window',None)
        if current is not None and current.winfo_exists():
            if read_options is not None:current.use_read_options(read_options)
            elif source_id and not current.pending:
                current.read_evidence=None;current.source_id.set(source_id)
            current.deiconify();current.lift();return current
        from aurora_attachment_panel import AttachmentDialog
        self.attachment_window=AttachmentDialog(self,source_id,read_options=read_options);return self.attachment_window

    def inspect_attachment(self,target,source_id='',request_id=None):
        """Open existing exported views; never reload a frozen draft or execute work."""
        if target not in {'activity','sources'}:raise ValueError('Unknown attachment inspection target')
        tab='Dashboard' if target=='activity' else ('Context' if self.workspace_mode else 'The Switchboard')
        if not self.app.show_tab(tab):raise ValueError('The '+tab+' view is unavailable')
        def reveal(widget):
            # Main pages are ScrollablePane, not the popout-only FocusViewport.
            # Root coordinates also handle SummaryPanel packed into the Context host.
            self.app.update_idletasks();page=self.app.page_views[tab]
            offset=widget.winfo_rooty()-page.inner.winfo_rooty()
            page.canvas.yview_moveto(max(0,offset)/max(1,page.inner.winfo_height()))
        if target=='activity':
            tree=self.app.dashboard_events_tree
            match=next((key for key,row in self.app._dashboard_events_by_iid.items()
                        if request_id and row.get('request_id')==request_id and tree.exists(key)),None)
            tree.selection_set((match,) if match else ())
            if match:tree.focus(match);tree.see(match)
            self.app._show_dashboard_receipt();tree.focus_set()
            reveal(tree)
            note=('Selected the displayed receipt for '+request_id+'.' if match else
                  'Request '+str(request_id or '(none yet)')+' is not in the displayed Activity rows. The original receipt remains in this draft.')
        else:
            if not self.workspace_mode:self.board.jump(self)
            found=bool(source_id and self.tree.exists(source_id))
            if found:
                self.tree.selection_set(source_id);self.tree.focus(source_id);self.tree.see(source_id);self.show_details()
            reveal(self.tree);self.tree.focus_set()
            note=('Selected the source in the current exported workspace.' if found else
                  'The original source is absent from the displayed choices; check the project filter and exported state.')
            note+=' Choose sources, then Navigation card preview and Use current source selection to prepare a new read explicitly. Saved state does not prove receipt completion.'
        self.status.set(note);self.app.deiconify();self.app.lift()
        return note

    def dialog(self,title,width=850,height=620):
        """Work-area bounded editor with scrollable content and reserved actions."""
        window=tk.Toplevel(self); window.title(title); window.configure(bg='#0b1220')
        window.minsize(320,240)
        window.transient(self.app)
        scale=ui_scale(self)
        geometry=fit_popout_window(window,round(width*scale),round(height*scale),self.app)
        # Tk and Win32 coordinates differ for DPI-virtualized applications.
        # Positive-monitor placement can stay in Tk's own coordinate system;
        # preserve the shared absolute-placement path for negative monitors.
        if geometry['x']>=0 and geometry['y']>=0:
            def place_in_tk_coordinates():
                if window.winfo_exists():window.geometry(f"+{geometry['x']}+{geometry['y']}")
            window.after_idle(place_in_tk_coordinates)
        footer=ttk.Frame(window,padding=8); footer.pack(side='bottom',fill='x')
        buttons=FlowBar(footer); buttons.pack(fill='x')
        self.dialog_label(footer,text='Context workspace — latest result',style='Muted.TLabel')
        self.dialog_label(footer,textvariable=self.status,style='Muted.TLabel')
        pane=ScrollablePane(window,background='#0b1220',padding=10,fit_width=True)
        pane.pack(fill='both',expand=True)
        window.context_footer=footer; window.context_pane=pane
        return window,pane.inner,buttons

    @staticmethod
    def dialog_label(parent,**options):
        label=ttk.Label(parent,wraplength=400,**options)
        label.pack(fill='x',pady=4)
        bind_label_wrap(label)
        return label

    @staticmethod
    def text_editor(parent,height=12):
        frame=ttk.Frame(parent); frame.pack(fill='both',expand=True,pady=8)
        text=tk.Text(frame,wrap='word',undo=True,height=height,width=20,
                     bg='#131c2b',fg='#e9eef5',insertbackground='white')
        scroll=ttk.Scrollbar(frame,command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y'); text.pack(fill='both',expand=True)
        return text

    def selected(self):
        chosen=self.tree.selection()
        focus=self.tree.focus()
        return self.rows.get(focus if focus in chosen else chosen[0]) if chosen else None

    def active_ids(self):
        if self.slot.get()=='Init':return (self.state().get('init_selection') or {}).get('source_ids',[])
        return [row['id'] for row in self.state().get('records',[]) if row.get('destination')==self.slot.get().lower()]

    def select_active_files(self):
        self.update_state()
        identities=[identity for identity in self.active_ids() if self.tree.exists(identity)]
        self.tree.selection_set(identities)
        if identities:self.tree.focus(identities[0]); self.tree.see(identities[0])
        self.show_details()

    def apply_slot(self,clear=False):
        chosen=set(self.tree.selection())
        if not clear and (not chosen or any(self.rows[key]['kind']!='record' for key in chosen)):
            self.status.set('Choose candidate files first. To remove every active file, use Clear slot.'); return
        # Stable displayed order, independent of Ctrl-click order; backend preserves this order.
        identities=[] if clear else [key for key in self.tree.get_children() if key in chosen]
        state=self.state()
        if self.slot.get()=='Init':
            self.run('CONTEXT_SOURCE',op='init_set',source_ids=identities,expected_version=state.get('init_version',''))
        else:
            self.run('CONTEXT_SOURCE',op='set_slot',source_ids=identities,destination=self.slot.get().lower(),expected_version=state.get('version',''))

    def show_details(self):
        row=self.selected()
        if row:
            tags=row.get('active_tags',[])
            suffix=Path(row.get('original_path') or row.get('path') or '').suffix or ('string' if row['kind']=='builtin' else 'message')
            size=str(row['text_bytes'])+' bytes UTF-8' if 'text_bytes' in row else str(row.get('characters',len(row.get('text',''))))+' characters'
            self.details.set(f"{row['label']} · {suffix} · {size}\nAurora tags: {', '.join(tags) or 'Reference / candidate only'} · attachment view: {row.get('attachment_view',{}).get('mode','full')} · selected: {len(self.tree.selection())}\n{row.get('description','')}\n{row.get('scope','')}".strip())
            self.details_border.configure(highlightbackground='#71efd1' if tags else '#445568')
        else:
            self.details.set('Select a candidate to inspect its file details. Import or create files here once, then reuse them across prompt slots.')
            self.details_border.configure(highlightbackground='#445568')

    def copy_reference(self):
        row=self.selected()
        if not row:return
        if row['kind']=='record':
            value='aurora-context://'+row['id']
        elif row['kind']=='message':
            value=json.dumps(dict(kind='live_message',message_id=row['message']['message_id'],revision=row['message'].get('revision','')))
        else:
            self.status.set('Save this generated text as a sibling first for a stable reference.'); return
        self.clipboard_clear(); self.clipboard_append(value)
        self.status.set('Copied reference; original contents were not attached or loaded.')

    def copy_path(self):
        row=self.selected() or {}
        path=row.get('original_path') or row.get('path')
        if not path:self.status.set('No file path for this source; save/export a text file first.'); return
        self.clipboard_clear(); self.clipboard_append(str(path))
        self.status.set('Copied source path. A path can move/change; use the immutable reference for an exact version.')

    def record(self,row):
        if row.get('kind')=='record':
            return SummaryWorkspace(self.board.root/'aurora_context').read(row['id'])
        return row

    def update_state(self):
        state=self.app.state_cache or {}
        workspace=self.state()
        for window in list(getattr(self,'navigation_card_windows',{}).values()):
            if window.winfo_exists():window.observe_source()
        self.context_size.set(context_status_text(state))
        viewer=getattr(self,'reference_viewer',None)
        if viewer is not None:viewer.observe_version(workspace.get('version',''))
        init=state.get('init_context') or {}
        rows=[dict(id='init',kind='builtin',label='📄 Init · loaded text',destination='Loaded Init / system',
                   text=init.get('text',''),path=str(self.board.root/str(init['configured_file'])) if init.get('configured_file') else '',
                   scope=init.get('note','')+' Editing creates a sibling; use Add to Init or Replace Init explicitly.')]
        for key,part in ((state.get('prompt_materials') or {}).get('sections') or {}).items():
            rows.append(dict(id='part:'+key,kind='builtin',label=('📄 System prompt · generated' if key=='system' else '$String: '+key),
                             text=part.get('text',''),destination='Last prepared request',scope='Generated/prepared observation. Save a sibling to edit; original is read-only. Truncated: '+str(part.get('truncated','unknown'))))
        for row in (((state.get('conversation') or {}).get('current') or {}).get('rows') or []):
            if row.get('pinned') or row.get('exemption') in {'Special','Important'}:
                rows.append(dict(id='message:'+row['message_id'],kind='message',message=row,label='📌 '+row.get('exemption','Protected'),
                                 text=row.get('text',''),destination='Active protected history',scope='Live message. Save sibling preserves the original; Edit live uses its exact revision.'))
        rows += [dict(row,record_kind=row.get('kind','file'),kind='record',label='📄 '+row['label'],scope='Immutable source version. Saving creates a linked sibling. '+workspace.get('scope','')) for row in workspace.get('records',[])]
        init_selection=workspace.get('init_selection') or {}
        for row in rows:
            tags=[]
            if row['id'] in init_selection.get('source_ids',[]):tags.append('Init')
            if row.get('destination') in {'system','pinned','handoff'}:tags.append(row['destination'].title())
            row['active_tags']=tags
        if self.project_only.get():rows=[row for row in rows if row['kind']=='record' and (row['record_kind'] not in {'history','message'} or row['active_tags'])]
        self.empty_hint.set('' if rows else ('Waiting for context workspace data from the runtime.' if not workspace else
            'No project candidates in this view. Open Source tools to import or create a file, or turn off Project candidate files only to see other context.'))
        init_scope=init_selection.get('scope','Startup/manual Init; no verified candidate selection.')
        mode=init_selection.get('mode','')
        self.slot_info.set(('Init: '+init_scope+(' Additional files on top of previous text.' if mode=='add_to_existing' else '') if self.slot.get()=='Init' else self.slot.get()+': persistent extra prompt sources. One System/Pinned/Handoff destination per candidate; selecting another moves it.')+' Apply replaces this slot selection, in displayed file order; candidates remain available.')
        signature=json.dumps(rows,sort_keys=True)
        if signature!=self.signature:
            selected=self.tree.selection()
            old_y=self.tree.yview()
            self.rows={row['id']:row for row in rows}
            self.tree.delete(*self.tree.get_children())
            for row in rows:
                self.tree.insert('', 'end',iid=row['id'],text=row['label']+(f" · {row['reference_count']} refs" if row.get('reference_count') else ''),tags=('active',) if row['active_tags'] else (),values=(' + '.join(row['active_tags']) or row.get('destination','reference'),row.get('preview') or ' '.join(row.get('text','').split())[:50],(row.get('description','')+' · '+', '.join(row.get('keywords',[]))).strip(' ·')))
            self.tree.selection_set([key for key in selected if key in self.rows])
            if old_y:self.tree.yview_moveto(old_y[0])
            self.signature=signature
        last=workspace.get('last_result') or {}
        if last and getattr(self,'last_result',None)!=last:
            self.last_result=last
            self.status.set(self.result_details(last)+"\nReference links stay visible without injecting originals.")
            if last.get('source_id'):self.select_id(last['source_id'])
        self.show_details()

    def hover(self,event):
        identity=self.tree.identify_row(event.y)
        if getattr(self,'hover_id',None)==identity:return
        self.hide_tip(); self.hover_id=identity
        row=self.rows.get(identity)
        if not row:return
        self.tip=tk.Toplevel(self); self.tip.wm_overrideredirect(True)
        self.tip.geometry(f'+{event.x_root+14}+{event.y_root+18}')
        ttk.Label(self.tip,text=row.get('preview') or ' '.join(row.get('text','').split())[:50],padding=8,wraplength=360).pack()

    def hide_tip(self):
        if self.tip:
            try:self.tip.destroy()
            except tk.TclError:pass
        self.tip=None; self.hover_id=None

    def open_selected(self):
        self.hide_tip()
        row=self.selected()
        if not row:return
        try:self.editor(self.record(row),row)
        except (ValueError,OSError,KeyError) as error:self.status.set(str(error))

    def editor(self,record=None,row=None):
        record=record or {}; row=row or {}
        window,body,buttons=self.dialog('Context source · inspect / save sibling')
        title=tk.StringVar(value=record.get('label','New context file'))
        self.dialog_label(body,text='File title')
        ttk.Entry(body,textvariable=title).pack(fill='x',pady=4)
        description=tk.StringVar(value=record.get('description',''))
        keywords=tk.StringVar(value=', '.join(record.get('keywords',[])))
        self.dialog_label(body,text='Short description / comment — why this source matters (optional, 500 characters)')
        ttk.Entry(body,textvariable=description).pack(fill='x')
        self.dialog_label(body,text='Keywords, comma separated (optional, up to 12)')
        ttk.Entry(body,textvariable=keywords).pack(fill='x')
        if record.get('created_at'):
            self.dialog_label(body,text='Saved/imported: '+record['created_at']+' · last verified: unknown')
        self.dialog_label(body,text=row.get('scope','New file; reference only until explicitly attached.'))
        text=self.text_editor(body)
        text.insert('1.0',record.get('text',''))
        def copy_text():
            self.clipboard_clear(); self.clipboard_append(text.get('1.0','end-1c'))
        buttons.add(ttk.Button(buttons,text='Copy text',command=copy_text))
        buttons.add(ttk.Button(buttons,text='Save linked sibling',command=lambda:self.run('CONTEXT_SOURCE',op='create',text=text.get('1.0','end-1c'),label=title.get(),description=description.get(),keywords=[word.strip() for word in keywords.get().split(',') if word.strip()],source_id=record.get('id','') if row.get('kind')=='record' else '')))
        buttons.add(ttk.Button(buttons,text='Export text…',command=lambda:self.export_text(text.get('1.0','end-1c'))))
        if record.get('references',{}).get('total'):
            buttons.add(ttk.Button(buttons,text='Reference locations (no images loaded)',command=lambda:self.reference_locations(record)))
        if row.get('path'):
            buttons.add(ttk.Button(buttons,text='Open file location',command=lambda:os.startfile(str(Path(row['path']).resolve().parent))))
        if record.get('original_id'):
            original=record['original_id']
            buttons.add(ttk.Button(buttons,text='Open original ↗',command=lambda:self.open_id(original)))
            buttons.add(ttk.Button(buttons,text='Select original / siblings',command=lambda:self.select_id(original)))
        if row.get('kind')=='message' and not row['message'].get('shortened'):
            from aurora_history_controls import build_update_message_command
            buttons.add(ttk.Button(buttons,text='Edit live protected message',command=lambda:self.board.run_text(build_update_message_command(row['message'],text.get('1.0','end-1c')))))
        window.context_text=text
        window.context_title=title
        window.context_description=description
        window.context_keywords=keywords
        return window

    def select_id(self,identity):
        if self.tree.exists(identity):
            self.tree.selection_set(identity); self.tree.focus(identity); self.tree.see(identity); self.show_details()

    def open_id(self,identity):
        try:
            record=SummaryWorkspace(self.board.root/'aurora_context').read(identity)
            self.editor(record,self.rows.get(identity,dict(kind='record',id=identity)))
        except (ValueError,OSError) as error:self.status.set(str(error))

    def reference_tree_dialog(self):
        from aurora_reference_panel import ReferenceTreeViewer
        viewer=getattr(self,'reference_viewer',None)
        if viewer is not None and viewer.window.winfo_exists():
            viewer.window.deiconify(); viewer.window.lift(); return viewer.window
        self.reference_viewer=ReferenceTreeViewer(self)
        return self.reference_viewer.window

    def accounting_dialog(self):
        from aurora_context_accounting import format_accounting_details
        existing=getattr(self,'accounting_window',None)
        if existing is not None and existing.winfo_exists():
            existing.deiconify(); existing.lift(); existing.refresh_accounting(); return existing
        window,body,buttons=self.dialog('Request context accounting · observed / estimated / unknown',980,720)
        self.accounting_window=window
        self.dialog_label(body,text='Read-only request snapshots. The current conversation can change after a request; Refresh reads exported metadata, never sends a request.')
        text=self.text_editor(body,height=20)
        def refresh():
            snapshot=(self.app.state_cache or {}).get('context_accounting') or {}
            from aurora_transcript_runtime import status_text
            journal=(self.app.state_cache or {}).get('transcript') or {}
            text.configure(state='normal'); text.delete('1.0','end')
            text.insert('1.0',status_text(journal)+'\nRecording boundary: '+journal.get('conversation_id','none')+'\nChange conversation.transcript in Advanced settings.\n\n'+format_accounting_details(snapshot)); text.configure(state='disabled')
        buttons.add(ttk.Button(buttons,text='Refresh exported snapshot',command=refresh))
        buttons.add(ttk.Button(buttons,text='Copy accounting',command=lambda:(self.clipboard_clear(),self.clipboard_append(text.get('1.0','end-1c')))))
        window.refresh_accounting=refresh; refresh()
        return window

    def search_dialog(self):
        """Search through command ingress; selecting a hit does not load its body."""
        existing=getattr(self,'search_window',None)
        if existing is not None and existing.winfo_exists():
            existing.deiconify(); existing.lift(); return existing
        window,body,buttons=self.dialog('Search context · find a source before loading it',920,680)
        self.search_window=window
        window.search_request=None; window.search_result=None; window.search_options=None
        window.search_root_ids=None
        self.dialog_label(body,text='Search registered project candidates, selected files or a reference tree. Metadata is the default. Text search and tree traversal are bounded; external files, links and images stay unopened. All/any split literal words; phrase matches contiguous text. No Boolean or wildcard syntax is interpreted.')
        query=tk.StringVar(); scope=tk.StringVar(value='project')
        fields=tk.StringVar(value='metadata'); match=tk.StringVar(value='all'); depth=tk.StringVar(value='1')
        entry=ttk.Entry(body,textvariable=query); entry.pack(fill='x',pady=6)
        options=FlowBar(body); options.pack(fill='x')
        for label,variable,values in [('Scope',scope,('project','workspace','selected','references')),
                                      ('Search in',fields,('metadata','text','both')),
                                      ('Match',match,('all','any','phrase'))]:
            options.add(ttk.Label(options,text=label))
            options.add(ttk.Combobox(options,textvariable=variable,values=values,state='readonly',width=13))
        options.add(ttk.Label(options,text='Reference depth'))
        options.add(ttk.Spinbox(options,from_=0,to=3,textvariable=depth,width=3))
        summary=tk.StringVar(value='Selected/reference scopes use the files selected in the main Summary View when you press Search.')
        self.dialog_label(body,textvariable=summary)
        table=ttk.Frame(body); table.pack(fill='both',expand=True,pady=6)
        tree=ttk.Treeview(table,columns=('kind','why'),show='tree headings',height=6)
        tree.heading('#0',text='Source / reference'); tree.column('#0',width=300,minwidth=100)
        tree.heading('kind',text='Kind'); tree.column('kind',width=90,minwidth=60)
        tree.heading('why',text='Matching fields'); tree.column('why',width=260,minwidth=100)
        sy=ttk.Scrollbar(table,orient='vertical',command=tree.yview); sy.pack(side='right',fill='y')
        sx=ttk.Scrollbar(body,orient='horizontal',command=tree.xview); sx.pack(fill='x')
        tree.configure(yscrollcommand=sy.set,xscrollcommand=sx.set); tree.pack(fill='both',expand=True)
        detail=self.text_editor(body,height=5); detail.configure(state='disabled')
        hits={}
        def show_hit(_event=None):
            selected=tree.selection(); hit=hits.get(selected[0]) if selected else None
            detail.configure(state='normal'); detail.delete('1.0','end')
            if hit:
                labels={row['id']:row['label'] for row in self.state().get('records',[])}
                path=' → '.join(labels.get(identity,identity) for identity in hit['breadcrumb'])
                detail.insert('1.0','Via: '+path+'\n'+json.dumps(hit,ensure_ascii=False,indent=2))
            detail.configure(state='disabled')
        tree.bind('<<TreeviewSelect>>',show_hit)
        def open_hit():
            selected=tree.selection(); hit=hits.get(selected[0]) if selected else None
            if hit:self.open_id(hit['source_id'])
        def copy_hit():
            selected=tree.selection(); hit=hits.get(selected[0]) if selected else None
            if hit:
                self.clipboard_clear(); self.clipboard_append('aurora-context://'+hit['source_id'])
                summary.set('Copied source/owning index reference; no attachment changed.')
        def receive(found):
            window.search_result=found
            next_button.configure(state='normal' if found and found['next_offset'] is not None else 'disabled')
            if not found:
                summary.set('Search did not return a successful result. Inspect the result below; no automatic retry.'); return
            coverage=found['coverage']
            summary.set(f"Results for {found['query']!r} · {found['scope']} / {found['fields']} / {found['match']} · {found['total_matches']} matches; showing {len(found['hits'])} from offset {found['offset']}. Coverage {'complete within scope/depth' if coverage['complete'] else 'PARTIAL — narrow the scope or inspect missing sources'}; {coverage['records_read']} records read, {coverage['issue_count']} issues, {coverage['depth_boundaries']} depth boundaries.")
            hits.clear(); tree.delete(*tree.get_children())
            for index,hit in enumerate(found['hits']):
                key=str(index); hits[key]=hit
                tree.insert('','end',iid=key,text=hit['label'],values=(hit['kind'],', '.join(hit['matched_fields'])))
            detail.configure(state='normal'); detail.delete('1.0','end')
            detail.insert('1.0',json.dumps(coverage,ensure_ascii=False,indent=2)); detail.configure(state='disabled')
        def submit(next_page=False):
            try:
                if window.search_request:raise ValueError('Wait for the current search receipt.')
                if next_page:
                    found=window.search_result
                    if not found or found['next_offset'] is None:return
                    args=dict(window.search_options,offset=found['next_offset'],expected_version=found['version'])
                else:
                    args=dict(op='search',query=query.get(),scope=scope.get(),fields=fields.get(),match=match.get(),limit=10)
                    if scope.get() in {'selected','references'}:
                        args['source_ids']=(getattr(window,'search_root_ids',None) if scope.get()=='references' else None) or [key for key in self.tree.selection() if self.rows.get(key,{}).get('kind')=='record']
                    if scope.get()=='references':args['depth']=int(depth.get())
                    from aurora_context_search import normalize_search
                    normalize_search(args)
                previous=self.pending_request
                self.run('CONTEXT_SOURCE',**args)
                if self.pending_request and self.pending_request!=previous:
                    window.search_request=self.pending_request; window.search_options=args
                    hits.clear(); tree.delete(*tree.get_children()); show_hit()
                    summary.set('Searching through the runtime; awaiting this request’s receipt…')
                    next_button.configure(state='disabled')
            except ValueError as error:summary.set(str(error))
        buttons.add(ttk.Button(buttons,text='Search',command=submit))
        def use_main_selection():
            window.search_root_ids=None
            summary.set('Selected/reference scopes now use the main Summary View selection when Search is pressed.')
        buttons.add(ttk.Button(buttons,text='Use main selection as roots',command=use_main_selection))
        next_button=ttk.Button(buttons,text='Next results',command=lambda:submit(True),state='disabled'); buttons.add(next_button)
        buttons.add(ttk.Button(buttons,text='Open source / owning index',command=open_hit))
        buttons.add(ttk.Button(buttons,text='Copy source reference',command=copy_hit))
        entry.bind('<Return>',lambda _e:submit()); tree.bind('<Double-1>',lambda _e:open_hit())
        window.receive_search=receive; window.submit_search=submit
        window.search_query=query; window.search_scope=scope; window.search_fields=fields
        window.search_tree=tree; window.search_summary=summary
        entry.focus_set()
        return window

    def export_text(self,text):
        path=filedialog.asksaveasfilename(parent=self,defaultextension='.txt',filetypes=[('Text','*.txt')])
        if path:
            try:Path(path).write_text(text,encoding='utf-8')
            except OSError as error:self.status.set(str(error))

    def import_file(self,path=None):
        path=path or filedialog.askopenfilename(parent=self,title='Import a UTF-8 context source')
        if path:self.run('CONTEXT_SOURCE',op='import',path=str(path))

    def import_portal_profile(self,path=None):
        path=path or filedialog.askopenfilename(parent=self,title='Import a saved Portal profile card (reference only)',filetypes=[('Portal profile card','*.json')])
        if path:self.run('CONTEXT_SOURCE',op='import_portal_profile',path=str(path))

    def paste_path(self):
        try:self.import_file(self.clipboard_get().strip().strip('"'))
        except tk.TclError:self.status.set('Clipboard has no file path.')

    def drop(self,event):
        paths=self.tk.splitlist(event.data)
        if len(paths)!=1:self.status.set('Drop one file at a time; inspect its receipt before the next.'); return 'break'
        self.import_file(paths[0]); return 'break'

    def reference(self):
        row=self.selected()
        if not row:return
        if row['kind']=='record':self.run('REFERENCE_SUMMARY',source_id=row['id'])
        elif row['kind']=='message':self.run('REFERENCE_SUMMARY',message_id=row['message']['message_id'])
        else:self.status.set('Save this generated/loaded text as a sibling first, then summarize that exact source.')

    def compact(self):
        self.run('AURORA_COMPACTION',**dict(self.compaction_options,candidate_only=self.candidate.get(),coordinated=self.coordinated.get(),preview_only=False))

    def apply_pair(self):
        row=self.selected()
        if not row or row.get('record_kind')!='context_bundle':
            self.status.set('Select a complete Handoff / summary candidate pair. Individual candidates cannot be applied as a pair.');return
        try:
            record=self.record(row)
            self.run('CONTEXT_SOURCE',op='apply_bundle',source_id=record['id'],expected_version=record['provenance']['frozen_version'])
        except (OSError,ValueError,KeyError) as error:self.status.set('Cannot read candidate pair: '+str(error))

    def edit_compaction_targets(self):
        window,body,bar=self.dialog('Aurora_Compaction · targets',840,650)
        self.dialog_label(body,text='Default: current chat, including protected messages; Init and system-prompt sources excluded.\nread_scope=selected keeps legacy filtering. filtered_history also reads the recent rows kept by keep_recent.\nreplace_message_ids: null uses eligible targets; [] replaces none; a list narrows replacement to exact IDs.\nInit/PinnedInfo and files are never replaced. Supersession applies only within replacement targets. Preview uses no model.\nEdit JSON or choose a preset. Candidate only is controlled by the main pane checkbox.')
        text=self.text_editor(body,16)
        error=tk.StringVar(); self.dialog_label(body,textvariable=error)
        def populate(value):
            text.delete('1.0','end'); text.insert('1.0',json.dumps(value,indent=2))
        populate(dict(TARGET_DEFAULTS,**self.compaction_options))
        def values():
            value=json.loads(text.get('1.0','end-1c'))
            if not isinstance(value,dict) or value.keys()-(set(TARGET_DEFAULTS)|{'handoff_instructions'}):raise ValueError('Use supported targeting fields; optional handoff_instructions customizes paired preparation.')
            if 'handoff_instructions' in value and (not isinstance(value['handoff_instructions'],str) or len(value['handoff_instructions'])>8000):raise ValueError('handoff_instructions must be text up to 8000 characters.')
            normalize_targets(value)
            return value
        def act(preview=False):
            try:
                value=values()
                error.set('')
                if preview:self.run('AURORA_COMPACTION',**dict(value,preview_only=True,candidate_only=self.candidate.get(),coordinated=self.coordinated.get()))
                else:self.compaction_options=value; self.status.set('Compaction targeting updated for this panel session. Preview before running.'); window.destroy()
            except (ValueError,TypeError) as exc:
                error.set(str(exc)); self.status.set('Target options not applied: '+str(exc))
        bar.add(ttk.Button(bar,text='Current chat defaults',command=lambda:populate(TARGET_DEFAULTS)))
        bar.add(ttk.Button(bar,text='Legacy history',command=lambda:populate(dict(TARGET_DEFAULTS,profile='legacy_history'))))
        bar.add(ttk.Button(bar,text='Read broadly; keep latest 4',command=lambda:populate(dict(TARGET_DEFAULTS,read_scope='filtered_history',keep_recent=4))))
        def retention(policy):
            try:populate(dict(values(),summary_retention=policy)); error.set('')
            except (ValueError,TypeError) as exc:error.set(str(exc))
        bar.add(ttk.Button(bar,text='Keep previous summaries',command=lambda:retention('keep_all')))
        bar.add(ttk.Button(bar,text='Supersede selected generated summaries',command=lambda:retention('supersede_selected_generated')))
        selected=self.selected()
        if selected and selected['kind']=='record':
            bar.add(ttk.Button(bar,text='Selected file only',command=lambda:populate(dict(TARGET_DEFAULTS,include_history=False,source_ids=[selected['id']]))))
        bar.add(ttk.Button(bar,text='Preview selection (no model)',command=lambda:act(True)))
        bar.add(ttk.Button(bar,text='Use these targets',command=act))
        window.target_text=text
        return window

    def new_reference_list(self):
        row=self.selected()
        text='# Reference index\n\nKeep short descriptions here; open sources only when needed.\n\n'
        if row and row.get('kind')=='record':
            text+='- ['+row['label'].removeprefix('📄 ')+'](aurora-context://'+row['id']+') — '+(row.get('description') or 'Describe when this source is useful.')+'\n'
        text+='\nIndexes can link to other indexes; links are not expanded automatically.\n'
        return self.editor(dict(label='Reference index',text=text,description='Pointers to supporting sources; load only what is needed.',keywords=['reference-index']),
                           dict(scope='Add entries as: - [Label](path-or-aurora-context-URI) — what it is for. Plain Aurora URIs are also recognized.'))

    def reference_locations(self,record):
        window,body,bar=self.dialog('Reference index · pointers only',900,520)
        self.dialog_label(body,text='No child files or images have been loaded. Open one registered Aurora source explicitly.\nExternal paths remain locators; use the original file directory for relative links.\nOriginal location: '+record.get('original_path','(archived source)'))
        frame=ttk.Frame(body); frame.pack(fill='both',expand=True)
        tree=ttk.Treeview(frame,columns=('target',),show='tree headings'); tree.heading('#0',text='Description'); tree.heading('target',text='Location')
        tree.column('#0',width=300); tree.column('target',width=520)
        scroll=ttk.Scrollbar(frame,command=tree.yview); scroll.pack(side='right',fill='y'); tree.configure(yscrollcommand=scroll.set); tree.pack(fill='both',expand=True)
        horizontal=ttk.Scrollbar(body,orient='horizontal',command=tree.xview)
        tree.configure(xscrollcommand=horizontal.set); horizontal.pack(fill='x')
        refs=record['references']['items']
        for index,ref in enumerate(refs):tree.insert('','end',iid=str(index),text=ref.get('label') or ref.get('kind','Reference'),values=(ref.get('target',''),))
        status=tk.StringVar(value=record['references'].get('scope',''))
        self.dialog_label(body,textvariable=status)
        def chosen():return refs[int(tree.selection()[0])] if tree.selection() else {}
        def open_one():
            ref=chosen()
            if ref.get('source_id'):self.open_id(ref['source_id'])
            else:status.set('External locator only; copy it or explicitly import the chosen text file. No automatic fetch.')
        def copy_one():
            if chosen():self.clipboard_clear(); self.clipboard_append(chosen().get('target',''))
        bar.add(ttk.Button(bar,text='Open selected Aurora source',command=open_one))
        bar.add(ttk.Button(bar,text='Copy selected location',command=copy_one))
        tree.bind('<Double-1>',lambda _e:open_one()); tree.bind('<Return>',lambda _e:open_one())
        window.reference_tree=tree
        return window

    def attach(self):
        row=self.selected()
        if not row or row['kind']!='record':self.status.set('Select an imported or saved file first.'); return
        target=self.destination.get()
        if target in {'Add to Init','Replace Init'}:
            self.run('CONTEXT_SOURCE',op='init_add' if target=='Add to Init' else 'init_replace',source_id=row['id'],expected_version=self.state().get('init_version',''))
        else:
            options={}
            if self.replace_original.get():
                if not row.get('original_id'):
                    self.status.set('This file has no linked original to replace.'); return
                options['replace_source_id']=row['original_id']
            self.run('CONTEXT_SOURCE',op='attach',source_id=row['id'],destination=target,expected_version=self.state().get('version',''),**options)

    def configure_summary(self):
        state=dict(self.state()); config=state.get('config') or {}
        window,body,bar=self.dialog('Summary model and instructions',760,560)
        model=tk.StringVar(value=config.get('model','gpt-6-astra')); effort=tk.StringVar(value=config.get('effort','medium'))
        self.dialog_label(body,text='Saving configures future summary calls; it does not call a model. Summarization uses the existing API/subscription route without switching the main model.')
        self.dialog_label(body,text='Summary model')
        ttk.Entry(body,textvariable=model).pack(fill='x')
        self.dialog_label(body,text='Reasoning effort')
        ttk.Combobox(body,textvariable=effort,values=('low','medium','high'),state='readonly').pack(fill='x',pady=5)
        self.dialog_label(body,text='Summary instructions')
        text=self.text_editor(body); text.insert('1.0',config.get('instructions',''))
        self.dialog_label(body,text='Edits are checked against the version opened here. After saving, or if another edit conflicts, reload current settings before editing again. Reload replaces this draft.')
        def reload_current():
            state.clear(); state.update(self.state())
            config=state.get('config') or {}
            model.set(config.get('model','gpt-6-astra')); effort.set(config.get('effort','medium'))
            text.delete('1.0','end'); text.insert('1.0',config.get('instructions',''))
            self.status.set('Loaded current summary settings. No model call.')
        bar.add(ttk.Button(bar,text='Save summary settings',command=lambda:self.run('CONTEXT_SOURCE',op='configure',expected_version=state.get('version',''),model=model.get(),effort=effort.get(),instructions=text.get('1.0','end-1c'))))
        bar.add(ttk.Button(bar,text='Reload current settings',command=reload_current))
        window.summary_model=model; window.summary_effort=effort; window.context_text=text
        return window
