"""On-demand explorer over the runtime's reference graph; no independent source writes."""
import json
import tkinter as tk
from tkinter import ttk
from aurora_panel_layout import FlowBar
from aurora_reference_graph import normalize_graph, project_reference_tree


class ReferenceTreeViewer:
    def __init__(self, panel):
        self.panel = panel
        self.window, body, buttons = panel.dialog('Reference trees · inspect before retrieving', 1000, 720)
        self.request = None
        self.graph = None
        self.rows = {}
        self.nodes = {}
        self.query = tk.StringVar()
        self.depth = tk.StringVar(value='3')
        self.lineage = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value='Choose selected roots or the workspace. Nothing is loaded into a model by browsing.')
        panel.dialog_label(body, text='Expandable trees over shared references. “shared” links reuse a source; “cycle” links stop a loop. External files and images remain pointers. Double-click or Enter opens a registered source explicitly.')
        controls = FlowBar(body); controls.pack(fill='x', pady=4)
        controls.add(ttk.Label(controls, text='Depth'))
        controls.add(ttk.Spinbox(controls, from_=0, to=8, width=3, textvariable=self.depth))
        controls.add(ttk.Checkbutton(controls, text='Include original / predecessor links', variable=self.lineage))
        controls.add(ttk.Label(controls, text='Find in loaded tree'))
        controls.add(ttk.Entry(controls, textvariable=self.query, width=24))
        controls.add(ttk.Button(controls, text='Find next', command=self.find_next))
        panel.dialog_label(body, textvariable=self.status)
        area = ttk.Frame(body); area.pack(fill='both', expand=True, pady=6)
        self.tree = ttk.Treeview(area, columns=('relation', 'status', 'destination'), show='tree headings', height=12, selectmode='browse')
        for column, label, width in [('#0', 'Reference / source', 350), ('relation', 'Link', 130),
                                     ('status', 'Evidence / expansion', 190), ('destination', 'Prompt binding', 130)]:
            self.tree.heading(column, text=label); self.tree.column(column, width=width, minwidth=90)
        sy = ttk.Scrollbar(area, orient='vertical', command=self.tree.yview)
        sx = ttk.Scrollbar(body, orient='horizontal', command=self.tree.xview)
        self.tree.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        sy.pack(side='right', fill='y'); self.tree.pack(fill='both', expand=True); sx.pack(fill='x')
        self.details = panel.text_editor(body, height=5); self.details.configure(state='disabled')
        self.tree.bind('<<TreeviewSelect>>', lambda _e: self.show_details())
        self.tree.bind('<Double-1>', self.open_event); self.tree.bind('<Return>', self.open_event)
        for label, command in [('Selected files as roots', self.selected_roots), ('Whole workspace', lambda: self.submit([])),
                               ('Refresh', self.refresh), ('Explore selected branch', self.explore),
                               ('Open source', self.open_source), ('Copy reference', self.copy_reference),
                               ('New reference list', self.new_index), ('Search this branch…', self.search_branch),
                               ('Expand loaded', lambda: self.expand(True)), ('Collapse', lambda: self.expand(False))]:
            buttons.add(ttk.Button(buttons, text=label, command=command))
        selected=[key for key in panel.tree.selection() if panel.rows.get(key,{}).get('kind')=='record']
        self.submit(selected)

    def chosen(self):
        selected = self.tree.selection()
        row = self.rows.get(selected[0]) if selected else None
        return (self.nodes[row['node_id']], row) if row else ({}, {})

    def submit(self, roots):
        if self.request:
            self.status.set('Waiting for the current request receipt. No duplicate traversal submitted.'); return
        try:
            options = normalize_graph(dict(source_ids=roots, depth=int(self.depth.get()), include_lineage=self.lineage.get()))
            previous = self.panel.pending_request
            self.panel.run('CONTEXT_SOURCE', op='reference_tree', **options)
            if self.panel.pending_request and self.panel.pending_request != previous:
                self.request = self.panel.pending_request
                self.status.set('Loading reference metadata through Aurora; waiting for the exact receipt…')
        except ValueError as error:
            self.status.set(str(error))

    def selected_roots(self):
        roots = [key for key in self.panel.tree.selection() if self.panel.rows.get(key, {}).get('kind') == 'record']
        if roots:self.submit(roots)
        else:self.status.set('Select candidate files in Summary View, or choose Whole workspace.')

    def refresh(self):
        self.submit(self.graph['options']['source_ids'] if self.graph else [])

    def receive_receipt(self, result, effects):
        if not self.window.winfo_exists() or result.get('request_id') != self.request:return
        self.request = None
        graph = next((item['reference_graph'] for item in effects if item.get('success') and 'reference_graph' in item), None)
        if graph is None:
            self.status.set('No successful tree result. Prior snapshot remains; inspect the receipt below.'); return
        self.graph = graph
        self.nodes = {node['id']: node for node in graph['nodes']}
        projection = project_reference_tree(graph)
        self.rows = {row['key']: row for row in projection['rows']}
        self.tree.delete(*self.tree.get_children())
        for row in projection['rows']:
            node = self.nodes[row['node_id']]
            label = node['label'] + (' [' + row['marker'] + ']' if row['marker'] else '')
            self.tree.insert(row['parent'], 'end', iid=row['key'], text=label, open=not row['parent'],
                             values=(row['relation'], node['status'], node.get('destination', 'pointer only')))
        coverage = graph['coverage']
        self.status.set(f"{len(graph['nodes'])} sources/pointers · {len(graph['edges'])} links · "
                        f"{'complete within depth/budgets' if coverage['complete'] else 'PARTIAL'}; "
                        f"{coverage['depth_boundaries']} depth boundaries, {coverage['dropped_edges']} omitted links, "
                        f"{coverage['roots_omitted']} omitted roots, {coverage['issue_count']} issues. "
                        + ('View row limit reached. ' if projection['truncated'] else '')
                        + 'Refresh after adding sources. Select a branch to inspect or search.')
        self.show_details()

    def observe_version(self, version):
        if self.window.winfo_exists() and self.graph and version and version != self.graph['version'] and not self.request:
            self.status.set('Workspace changed. Showing an older tree snapshot; Refresh to include new references. No automatic file reads.')

    def show_details(self):
        node, row = self.chosen()
        detail = dict(source=node, link=row.get('edge'), occurrence=row.get('marker')) if node else {
            'coverage': self.graph['coverage'], 'scope': self.graph['scope']} if self.graph else {}
        self.details.configure(state='normal'); self.details.delete('1.0', 'end')
        self.details.insert('1.0', json.dumps(detail, ensure_ascii=False, indent=2)); self.details.configure(state='disabled')

    def open_event(self, event):
        # Keep the native expand/collapse indicator usable without opening an editor.
        if getattr(event, 'num', None) == 1 and 'indicator' in self.tree.identify_element(event.x, event.y):return
        self.open_source()

    def open_source(self):
        node, _ = self.chosen()
        if node.get('source_id') and node.get('status') != 'missing':self.panel.open_id(node['source_id'])
        else:self.status.set('Pointer only or missing source. Copy its location; no external application is opened.')

    def explore(self):
        node, _ = self.chosen()
        if node.get('source_id') and node.get('status') != 'missing':self.submit([node['source_id']])
        else:self.status.set('Choose a registered Aurora source to explore.')

    def copy_reference(self):
        node, _ = self.chosen()
        if node:
            self.panel.clipboard_clear(); self.panel.clipboard_append(node['target'])
            self.status.set('Copied the exact reference; no prompt binding changed.')

    def new_index(self):
        node, _ = self.chosen()
        if node and node.get('source_id'):
            self.panel.editor(dict(label='Reference index', text='# Reference index\n\n- [Source](' + node['target'] + ') — describe why it matters.\n',
                                   description='References to supporting sources.', keywords=['reference-index']))
        else:self.panel.new_reference_list()

    def search_branch(self):
        node, _ = self.chosen()
        if not node.get('source_id') or node.get('status') == 'missing':
            self.status.set('Choose a registered Aurora source.'); return
        window = self.panel.search_dialog()
        window.search_scope.set('references')
        window.search_root_ids = [node['source_id']]
        window.search_summary.set('Search rooted at ' + node['label'] + '. Enter a query and press Search; no text is loaded yet.')

    def expand(self, value):
        for key in self.rows:self.tree.item(key, open=value)

    def find_next(self):
        query = self.query.get().strip().casefold()
        if not query:return
        matches = [key for key, row in self.rows.items() if query in json.dumps(self.nodes[row['node_id']], ensure_ascii=False).casefold()]
        if not matches:self.status.set('No match in this loaded tree. Search context can inspect a broader scope.'); return
        selected = self.tree.selection()
        index = (matches.index(selected[0]) + 1) % len(matches) if selected and selected[0] in matches else 0
        key = matches[index]
        self.tree.selection_set(key); self.tree.focus(key); self.tree.see(key); self.show_details()
        self.status.set(f'Loaded-tree match {index+1}/{len(matches)}. This filter does not read source bodies.')
