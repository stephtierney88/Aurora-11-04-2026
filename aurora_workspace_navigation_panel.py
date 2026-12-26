"""CD0b2 inspector over explicitly selected saved Context records."""
from pathlib import Path
import tkinter as tk

from aurora_navigation_card_panel import NavigationCardDialog
from aurora_workspace_navigation import WorkspaceNavigationJob, selected_workspace_sources


class WorkspaceNavigationDialog(NavigationCardDialog):
    READ_KIND='context_workspace'
    RELOAD_LABEL='Use current source selection'
    ID_LABEL='Exact saved source ID'
    CHOICE_HINT='Choose 1–16 saved records in Context, then explicitly load that selection here. Generated strings/live messages are separate. All six limits apply to proposed text; tokens are heuristic.'

    def source_path(self,panel):return (Path(panel.board.root)/'aurora_context'/'index.json').absolute()

    def owner_app(self,panel):return panel.app

    def __init__(self,panel):
        super().__init__(panel)
        self.title('Aurora — Workspace navigation preview')
        self.source_notice=tk.StringVar(master=self);self.source_label.configure(textvariable=self.source_notice)
        self.observe_source()

    def observe_source(self):
        same=self.source_path(self.browser)==self.path;current=self.browser.state().get('version')
        state=('Matches current workspace; choices remain frozen until explicitly reloaded.' if current==self.version else
               'Exported workspace version differs or is unavailable. Refresh the panel and explicitly reload choices.') if same else 'Context now shows a different workspace. This window still uses its fixed source.'
        text='Fixed source: '+str(self.path)+'\n'+state+'\nSaved records only. Preview never attaches context or reads source bodies.'
        if self.source_notice.get()!=text:self.source_notice.set(text)
        self.source_label.configure(foreground='#9fc9f5' if same and current==self.version else '#f0c96b')

    def load_choices(self):
        if self.job is not None:return
        try:
            if self.source_path(self.browser)!=self.path:raise ValueError('Return to this fixed workspace before loading another selection. Existing choices are unchanged.')
            version=self.browser.state().get('version');selected=self.browser.tree.selection()
            choices=selected_workspace_sources(self.browser.rows,selected,version)
            for identity,row in choices.items():
                row['characters']=self.browser.rows[identity].get('characters')
                row['digest']=self.browser.rows[identity].get('digest')
        except ValueError as error:self.status.set(str(error));self.controls();return
        self.loading=True
        try:
            self.version=version;self.rows=choices;self.tree.delete(*self.tree.get_children())
            for identity,row in choices.items():self.tree.insert('','end',iid=identity,values=(row['title'],identity))
            self.tree.selection_set(selected)
            self.choices_note.set(f'{len(choices)} explicitly selected saved records, not the entire workspace. To change candidates, select them in Context and reload here.\nFrozen exported version: {self.version}')
        finally:self.loading=False
        self.input_signature=None;self.changed()
        if hasattr(self,'source_notice'):self.observe_source()

    def build_request(self,selected,options):
        return dict(operation='workspace_preview',source_ids=selected,expected_version=self.version,options=options)

    def build_search_request(self,selected,version,options):
        return dict(operation='workspace_search',source_ids=selected,expected_version=version,**options)

    def launch_job(self,request):return WorkspaceNavigationJob(self.path.parent,request,timeout=20)
