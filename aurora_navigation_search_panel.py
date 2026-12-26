"""Optional, fixed-scope metadata search beside a navigation-card preview."""
import json
import tkinter as tk
from tkinter import ttk

from aurora_navigation_search import normalize_navigation_query
from aurora_panel_layout import FlowBar, bind_label_wrap, fit_popout_window, ui_scale
from aurora_transcript_detail import ArchiveViewport, TranscriptDetail


def readable_search(value):
    if not value:
        return 'Enter a literal query, then Search frozen roots. This searches metadata only; nothing is attached or read from source bodies.'
    if value.get('status') != 'searched':
        return str(value.get('error') or value.get('reason') or value.get('status'))+'\nIf the source changed, refresh the originating view and open a search from its new selection.'
    coverage=value['coverage'];source=value['source']
    lines=['FROZEN METADATA SEARCH — not attached or body-verified',
        'Source: '+source['location'], 'Version: '+source['version'],
        'Query: '+value['query']+' · match: '+value['match'],
        f"Searched {coverage['selected']} selected roots · matched {coverage['matched']} · unselected {coverage['unselected']}",
        value['ordering'], 'Frozen search roots: '+', '.join(value['selection'])]
    if not value['candidate_ids']:
        lines.append('No matches. Change the query, or explicitly choose different roots in the preview and open another search. Scope was not expanded.')
    for row in value['hits']:
        handle=row.get('handle') or dict(source_id=row['source_id'],uri=row.get('uri'),declared_digest=row.get('digest'))
        lines.extend(['',row.get('label') or row.get('title','Unnamed source'),
            'Matched fields: '+', '.join(row.get('matched_fields',[])),
            row.get('description',''), 'Handle: '+json.dumps(handle,ensure_ascii=False,sort_keys=True)])
    for row in value['display_shortening']:
        lines.append(f"Shortened {row['source_id']} {row['field']}: {row['shown']} of {row['original']} {row['unit']} displayed; search matched the full field.")
    lines.extend(['','Use selected matches changes only the parent preview selection. Preview selected remains a separate action.',value['scope']])
    return '\n'.join(lines)


class NavigationSearchDialog(tk.Toplevel):
    def __init__(self,preview,selected):
        super().__init__(preview);self.withdraw();self.preview=preview
        self.path=preview.path;self.version=preview.version;self.selected=tuple(sorted(selected))
        self.parent_fence=self.parent_state();self.closed=False;self.job=None;self.callback=None
        self.result=None;self.request_signature=None;self.rows={}
        self.title('Aurora — Search selected context');self.configure(bg='#0b1220');self.minsize(360,400)
        fit_popout_window(self,round(1000*ui_scale(preview)),round(780*ui_scale(preview)),preview.owner_app(preview.browser))
        self.viewport=ArchiveViewport(self);self.viewport.pack(fill='both',expand=True)
        body=self.viewport.inner;body.columnconfigure(0,weight=1)
        self.notice=tk.StringVar();self.status=tk.StringVar(value='No search yet.');self.query=tk.StringVar();self.match=tk.StringVar(value='all')
        label=ttk.Label(body,textvariable=self.notice);label.grid(row=0,column=0,sticky='ew');bind_label_wrap(label)
        querybar=FlowBar(body);querybar.grid(row=1,column=0,sticky='ew',pady=5)
        group=ttk.Frame(querybar);ttk.Label(group,text='Literal query').pack(side='left',padx=(0,5))
        self.query_entry=ttk.Entry(group,textvariable=self.query,width=26);self.query_entry.pack(side='left');querybar.add(group)
        self.match_picker=ttk.Combobox(querybar,textvariable=self.match,values=('all','any','phrase'),state='readonly',width=8);querybar.add(self.match_picker)
        self.search_button=querybar.add(ttk.Button(querybar,text='Search frozen roots',command=self.search))
        self.cancel_button=querybar.add(ttk.Button(querybar,text='Cancel search',command=self.cancel))
        bar=FlowBar(body);bar.grid(row=2,column=0,sticky='ew',pady=5)
        self.use_button=bar.add(ttk.Button(bar,text='Use selected matches',command=self.use_matches))
        self.read_button=bar.add(ttk.Button(bar,text='Read one match…',command=self.open_read))
        self.copy_button=bar.add(ttk.Button(bar,text='Copy selected handles',command=self.copy_handles))
        bar.add(ttk.Button(bar,text='Close',command=self.destroy))
        area=ttk.Frame(body);area.grid(row=3,column=0,sticky='nsew');area.columnconfigure(0,weight=1);area.rowconfigure(0,weight=1)
        self.tree=ttk.Treeview(area,columns=('title','why','id'),show='headings',selectmode='extended',height=5)
        for key,title,width in (('title','Matching source',260),('why','Matched fields',220),('id','Exact ID',400)):
            self.tree.heading(key,text=title);self.tree.column(key,width=width,minwidth=80)
        self.tree.grid(row=0,column=0,sticky='nsew')
        sy=ttk.Scrollbar(area,command=self.tree.yview);sy.grid(row=0,column=1,sticky='ns')
        sx=ttk.Scrollbar(area,orient='horizontal',command=self.tree.xview);sx.grid(row=1,column=0,sticky='ew')
        self.tree.configure(yscrollcommand=sy.set,xscrollcommand=sx.set)
        self.tree.bind('<<TreeviewSelect>>',lambda _e:self.controls())
        self.detail=TranscriptDetail(body,readable_formatter=readable_search);self.detail.grid(row=4,column=0,sticky='nsew',pady=5);body.rowconfigure(4,weight=1)
        label=ttk.Label(body,textvariable=self.status);label.grid(row=5,column=0,sticky='ew');bind_label_wrap(label)
        self.query.trace_add('write',self.changed);self.match.trace_add('write',self.changed)
        self.query_entry.bind('<Return>',lambda _e:self.search())
        self.protocol('WM_DELETE_WINDOW',self.destroy);self.bind('<Escape>',lambda _e:self.destroy())
        self.detail.show({});self.observe_parent();self.deiconify()

    def parent_state(self):
        return (self.preview.path,self.preview.version,tuple(sorted(self.preview.rows)))

    def parent_valid(self):
        return not self.preview.closed and self.parent_state()==self.parent_fence

    def signature(self):return (self.version,self.selected,self.query.get(),self.match.get())

    def observe_parent(self):
        if self.closed:return
        state=('Parent choices still match this source/version. Current row selection may differ.' if self.parent_valid() else
            'Parent choices/version changed. Frozen results remain inspectable; applying them is disabled. Open a new search from reloaded choices.')
        self.notice.set(f'Fixed source: {self.path}\nVersion: {self.version}\nSearching only {len(self.selected)} frozen roots. No source-body reads or automatic attachment.\n'+state)
        self.controls()

    def controls(self):
        if self.closed:return
        busy=self.job is not None;selected=self.tree.selection()
        usable=bool(self.result and self.signature()==self.request_signature and 1<=len(selected)<=16 and all(s in self.rows for s in selected))
        self.search_button.configure(state='normal' if not busy and self.query.get().strip() else 'disabled')
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        self.use_button.configure(state='normal' if usable and not busy and self.parent_valid() and self.preview.job is None else 'disabled')
        self.copy_button.configure(state='normal' if usable and not busy else 'disabled')
        self.read_button.configure(state='normal' if usable and len(selected)==1 and not busy and self.parent_valid() and self.preview.job is None else 'disabled')
        self.query_entry.configure(state='disabled' if busy else 'normal');self.match_picker.configure(state='disabled' if busy else 'readonly')

    def clear(self):
        self.result=None;self.request_signature=None;self.rows={};self.tree.delete(*self.tree.get_children());self.detail.show({})

    def changed(self,*_):
        if self.closed:return
        if self.job is not None:self.cancel()
        self.clear();self.status.set('Query changed; earlier results cleared. Search the same frozen roots explicitly.');self.controls()

    def search(self):
        if self.job is not None:return
        self.clear()
        try:
            options=normalize_navigation_query(self.query.get(),self.match.get())
            request=self.preview.build_search_request(list(self.selected),self.version,options)
            self.request_signature=self.signature();self.job=self.preview.launch_job(request)
        except (OSError,ValueError,RuntimeError) as error:self.finish(dict(status='error',error=str(error)));return
        self.status.set('Searching frozen metadata… No body reads or model call.');self.controls();self.callback=self.after(40,self.poll)

    def poll(self):
        self.callback=None
        if self.closed or self.job is None:return
        result=self.job.poll()
        if result is None:self.callback=self.after(40,self.poll);return
        self.job=None;self.finish(result)

    def finish(self,result):
        self.result=None;self.rows={};self.tree.delete(*self.tree.get_children())
        if result.get('status')=='searched':
            if (self.signature()!=self.request_signature or result.get('source',{}).get('version')!=self.version
                or result.get('source',{}).get('location')!=str(self.path) or tuple(sorted(result.get('selection',[])))!=self.selected
                or not set(result.get('candidate_ids',[]))<=set(self.selected)):
                result=dict(status='discarded',error='Query or source selection changed; late search discarded.')
            else:
                self.result=result
                for row in result['hits']:
                    sid=row.get('source_id') or row['handle']['segment_id'];self.rows[sid]=row
                    self.tree.insert('','end',iid=sid,values=(row.get('label') or row.get('title'),', '.join(row['matched_fields']),sid))
        self.detail.show(result)
        self.status.set((f"{len(self.rows)} matches. Select matching rows, then Use selected matches; this will not run a preview." if self.rows else
            'No matches. Change the query, or explicitly select different roots and open another search. Nothing expanded.') if self.result else
            str(result.get('error') or result.get('reason') or result.get('status'))+' · Existing parent choices are unchanged.')
        self.observe_parent()

    def open_read(self):
        selected=self.tree.selection()
        if (self.job is not None or not self.result or self.signature()!=self.request_signature or len(selected)!=1
            or not self.parent_valid() or selected[0] not in self.rows):return
        return self.preview.open_read(selected[0])

    def use_matches(self):
        selected=list(self.tree.selection())
        if self.job is not None or not self.result or self.signature()!=self.request_signature or not 1<=len(selected)<=16:return
        if not self.parent_valid() or self.preview.job is not None or any(s not in self.rows or s not in self.preview.rows for s in selected):
            self.status.set('Parent source/choices changed or a preview is running. Reload choices and open a new search; no selection changed.');self.observe_parent();return
        self.preview.tree.selection_set(selected);self.preview.input_signature=None;self.preview.changed()
        self.preview.status.set(f'{len(selected)} matches selected from a frozen metadata search. Choose Preview selected to continue; nothing is attached.')
        self.status.set('Parent selection updated explicitly. Search evidence retained; preview remains a separate action.')

    def copy_handles(self):
        selected=list(self.tree.selection())
        if self.job is not None or not self.result or self.signature()!=self.request_signature or not selected or any(s not in self.rows for s in selected):return
        value=dict(source=self.result['source'],query=self.result['query'],match=self.result['match'],
            search_selection=list(self.selected),selected_candidate_ids=selected,hits=[self.rows[s] for s in selected],
            scope='Frozen search metadata; not attached, body-verified or guaranteed current.')
        self.clipboard_clear();self.clipboard_append(json.dumps(value,ensure_ascii=False,indent=2))
        self.status.set('Copied selected frozen handles and match evidence. Nothing attached.')

    def cancel(self):
        if self.callback is not None:self.after_cancel(self.callback);self.callback=None
        if self.job is not None:
            self.job.cancel();self.job=None;self.clear();self.status.set('Search cancelled. Query and frozen roots retained; parent choices unchanged.')
        self.controls()

    def destroy(self):
        if not self.closed:self.cancel();self.closed=True
        super().destroy()
