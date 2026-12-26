"""Read-only historical search UI over the existing bounded archive worker."""
import copy
import json
import tkinter as tk
from tkinter import ttk

from aurora_panel_layout import FlowBar, bind_label_wrap, fit_popout_window
from aurora_transcript_detail import ArchiveViewport, TranscriptDetail
from aurora_transcript_explorer import TranscriptJob
from aurora_historical_search_commands import load_request
from aurora_historical_search_views import MEANINGS, EVIDENCE_SCHEMA, readable_evidence


def readable_panel_result(value):
    """GUI-specific cards retain the complete structured result in Raw JSON."""
    if value.get('schema') == EVIDENCE_SCHEMA:
        return readable_evidence(value)
    if 'text' in value:
        return value['text']
    if 'rows' in value:
        return '\n'.join([value['heading'], value['scope'],
            f"Matches: {value['matched']} · this page: {value['returned']}",
            'Select a result, then Inspect original. Enter also inspects the selected result.',
            'No matching metadata in this range.' if not value['rows'] else '',
            'Coverage and omissions:\n' + json.dumps(value['coverage'], ensure_ascii=False, indent=2)])
    return json.dumps(value, ensure_ascii=False, indent=2)


class HistoricalSearchDialog(tk.Toplevel):
    def __init__(self, browser):
        super().__init__(browser); self.withdraw()
        self.browser=browser; self.path=browser.path; self.version=browser.version
        self.row=copy.deepcopy(browser.chosen()); self.job=None; self.callback=None; self.closed=False
        self.result=None; self.last_result=None; self.query=None; self.page_offsets=[]
        self.generation=0; self.ticket=None; self.selection_key=None
        self.title('Aurora — Search archived messages'); self.minsize(360,360)
        fit_popout_window(self,920,760,browser.panel.app)
        self.viewport=ArchiveViewport(self); self.viewport.pack(fill='both',expand=True)
        body=self.viewport.inner; body.columnconfigure(0,weight=1)
        h=self.row['handle']
        self.source_label=ttk.Label(body,text=f"{self.path}\nSegment {h['segment_id']} · events {h['start_seq']}–{h['end_seq']} · version {self.version[:12]}\nHistorical metadata only; labels do not establish current protection or inclusion.")
        self.source_label.grid(row=0,column=0,sticky='ew'); bind_label_wrap(self.source_label)
        self.source_label.configure(background='#131c2b',padding=5)
        self.annotation=tk.StringVar(); self.meaning=tk.StringVar(value=MEANINGS['recorded_revision'])
        self.start=tk.StringVar(value=str(h['start_seq'])); self.end=tk.StringVar(value=str(min(h['end_seq'],h['start_seq']+99)))
        self.representation=tk.StringVar(value=browser.representation.get()); self.limit=tk.StringVar(value='10')
        self.filters=tk.StringVar(value='{}'); self.inputs=[]
        form=ttk.Frame(body); form.grid(row=1,column=0,sticky='ew',pady=5); form.columnconfigure(0,weight=1)
        self.advanced_widgets=[]; self.advanced_open=False
        for row,(label,var,choices) in enumerate((
            ('Find in descriptions, comments, tags or keywords (not message bodies)',self.annotation,None),
            ('Meaning of a match',self.meaning,tuple(MEANINGS.values())),
            ('Additional filters (JSON; combined with Find)',self.filters,None))):
            item=ttk.Label(form,text=label); item.grid(row=row*2,column=0,sticky='ew'); bind_label_wrap(item)
            widget=ttk.Combobox(form,textvariable=var,values=choices,state='readonly') if choices else ttk.Entry(form,textvariable=var)
            widget.grid(row=row*2+1,column=0,sticky='ew',pady=(0,3)); self.inputs.append(widget)
            widget.bind('<Return>',lambda _e:self.search())
            if row==2:self.advanced_widgets.extend((item,widget))
        self.annotation_entry=self.inputs[0]
        hint=ttk.Label(form,text='Example: {"pinned": true, "tags_all": ["route"]}. Other filters: role, model, important, importance/relevance min/max, keywords_all, recorded/sent date ranges. Raw JSON retains all match evidence.')
        hint.grid(row=6,column=0,sticky='ew'); bind_label_wrap(hint)
        self.advanced_widgets.append(hint)
        self.advanced_button=ttk.Button(form,text='Advanced filters…',command=self.toggle_advanced)
        self.advanced_button.grid(row=8,column=0,sticky='w')
        for widget in self.advanced_widgets:widget.grid_remove()
        ranges=FlowBar(body); ranges.grid(row=2,column=0,sticky='ew')
        self.range_groups=[]
        for label,var,width in (('First event',self.start,7),('Last event (inclusive)',self.end,7),('Results/page',self.limit,4)):
            group=ttk.Frame(ranges); ranges.add(group); self.range_groups.append(group)
            ttk.Label(group,text=label).pack(side='left',padx=(0,5)); entry=ttk.Entry(group,textvariable=var,width=width); entry.pack(side='left')
            entry.bind('<Return>',lambda _e:self.search()); self.inputs.append(entry)
        group=ttk.Frame(ranges); ranges.add(group); self.range_groups.append(group)
        ttk.Label(group,text='Source').pack(side='left',padx=(0,5))
        ttk.Combobox(group,textvariable=self.representation,values=('plain','gzip'),width=7,state='readonly').pack(side='left')
        bar=FlowBar(body); bar.grid(row=3,column=0,sticky='ew',pady=5)
        self.search_button=bar.add(ttk.Button(bar,text='Search messages',command=self.search))
        self.previous_button=bar.add(ttk.Button(bar,text='Previous results',command=self.previous))
        self.next_button=bar.add(ttk.Button(bar,text='Next results',command=self.next))
        self.cancel_button=bar.add(ttk.Button(bar,text='Cancel read',command=self.cancel))
        bar.add(ttk.Button(bar,text='Close',command=self.destroy))
        self.status=tk.StringVar(value='Choose filters, then Search messages. At most 100 events / 128 KiB; nothing is injected or executed.')
        self.status_label=ttk.Label(body,textvariable=self.status); self.status_label.grid(row=4,column=0,sticky='ew'); bind_label_wrap(self.status_label)
        self.status_label.configure(background='#131c2b',foreground='#9fc9f5',padding=5)
        area=ttk.Frame(body); area.grid(row=5,column=0,sticky='nsew',pady=5); area.columnconfigure(0,weight=1)
        self.tree=ttk.Treeview(area,columns=('number','message','observation'),show='headings',height=5,selectmode='browse')
        for key,label,width in (('number','#',45),('message','Message / role',285),('observation','Recorded observation',320)):
            self.tree.heading(key,text=label); self.tree.column(key,width=width,minwidth=40,stretch=key!='number')
        self.tree.grid(row=0,column=0,sticky='nsew')
        sy=ttk.Scrollbar(area,command=self.tree.yview); sy.grid(row=0,column=1,sticky='ns')
        sx=ttk.Scrollbar(area,orient='horizontal',command=self.tree.xview); sx.grid(row=1,column=0,sticky='ew')
        self.tree.configure(yscrollcommand=sy.set,xscrollcommand=sx.set)
        self.tree.bind('<<TreeviewSelect>>',lambda _e:self.select())
        self.tree.bind('<Return>',lambda _e:self.inspect())
        self.tree.bind('<Double-1>',lambda _e:self.inspect())
        actions=FlowBar(body); actions.grid(row=6,column=0,sticky='ew',pady=4)
        self.inspect_button=actions.add(ttk.Button(actions,text='Inspect original',command=self.inspect))
        self.card_button=actions.add(ttk.Button(actions,text='Selected result',command=self.show_card))
        self.copy_button=actions.add(ttk.Button(actions,text='Copy evidence link',command=self.copy_link))
        self.overview_button=actions.add(ttk.Button(actions,text='Search overview',command=self.overview))
        self.detail=TranscriptDetail(body,readable_formatter=readable_panel_result); self.detail.grid(row=7,column=0,sticky='nsew')
        for var in (self.annotation,self.meaning,self.start,self.end,self.limit,self.representation,self.filters):
            var.trace_add('write',lambda *_:self.invalidate())
        self.bind('<Control-f>',lambda _e:self.annotation_entry.focus_set())
        self.bind('<Escape>',lambda _e:self.escape())
        self.protocol('WM_DELETE_WINDOW',self.destroy)
        self.controls(); self.deiconify(); self.annotation_entry.focus_set()

    def controls(self):
        busy=self.job is not None; chosen=self.chosen()
        for widget,enabled in ((self.search_button,True),(self.previous_button,bool(self.result) and bool(self.page_offsets)),
            (self.next_button,bool(self.result) and self.result.get('next_offset') is not None),
            (self.inspect_button,bool(chosen)),(self.card_button,bool(chosen)),(self.copy_button,bool(chosen)),
            (self.overview_button,bool(self.result))):
            widget.configure(state='normal' if enabled and not busy else 'disabled')
        self.cancel_button.configure(state='normal' if busy else 'disabled')

    def notice(self,text,error=False):
        self.status.set(text); self.status_label.configure(foreground='#ff8b91' if error else '#9fc9f5')

    def toggle_advanced(self):
        """Hiding the editor never silently removes its filters."""
        self.advanced_open=not self.advanced_open
        for widget in self.advanced_widgets:
            if self.advanced_open:widget.grid()
            else:widget.grid_remove()
        self.advanced_caption()

    def advanced_caption(self):
        active=self.filters.get().strip() not in ('','{}')
        self.advanced_button.configure(text=('Hide advanced filters' if self.advanced_open else 'Advanced filters…')+(' (set)' if active else ''))

    def invalidate(self):
        self.cancel(quiet=True); self.generation+=1
        self.result=None; self.last_result=None; self.query=None; self.page_offsets=[]; self.selection_key=None
        self.tree.delete(*self.tree.get_children()); self.detail.show({})
        self.notice('Filters changed. Search again; previous results and links were cleared.'); self.controls()
        self.advanced_caption()

    def options(self):
        # Parse the complete request with the service parser, including duplicate-key checks.
        base=dict(segment_id=self.row['handle']['segment_id'],expected_version=self.version,
            start_seq=int(self.start.get()),end_seq=int(self.end.get()),limit=int(self.limit.get()),offset=0,
            semantics=next(k for k,v in MEANINGS.items() if v==self.meaning.get()),representation=self.representation.get())
        request=load_request(json.dumps(base)[:-1]+',"filters":'+self.filters.get()+'}')
        if self.annotation.get():
            if 'annotation_query' in request['filters']:raise ValueError('Use Find or filters.annotation_query, not both.')
            request['filters']['annotation_query']=self.annotation.get()
            request=load_request(json.dumps(request))
        h=self.row['handle']
        if request['start_seq']<h['start_seq'] or request['end_seq']>h['end_seq']:
            raise ValueError('Choose events within this selected segment.')
        return request

    def search(self):
        if self.job is not None:return
        self.invalidate()
        try:query=self.options()
        except (ValueError,TypeError,StopIteration) as error:
            self.notice('Search not started: '+str(error),True); return
        self.launch_search(query,[])

    def launch_search(self,query,offsets):
        self.query=copy.deepcopy(query); self.page_offsets=list(offsets)
        self.result=None; self.last_result=None; self.selection_key=None
        self.tree.delete(*self.tree.get_children()); self.detail.show({})
        self.launch(dict(operation='message_search',options=query))

    def next(self):
        if self.job is not None or not self.result or self.result['next_offset'] is None:return
        query=dict(self.query,offset=self.result['next_offset'],expected_query_version=self.result['query_version'])
        self.launch_search(query,self.page_offsets+[self.query['offset']])

    def previous(self):
        if self.job is not None or not self.result or not self.page_offsets:return
        query=dict(self.query,offset=self.page_offsets[-1],expected_query_version=self.result['query_version'])
        self.launch_search(query,self.page_offsets[:-1])

    def chosen(self):
        selection=self.tree.selection()
        if not self.result or not selection:return None
        return self.result['rows'][int(selection[0])]

    def select(self):
        row=self.chosen(); key=json.dumps(row['evidence_link'],sort_keys=True) if row else None
        if key==self.selection_key:return
        if self.job is not None and self.ticket[1]=='message_evidence':
            self.cancel(quiet=True); self.notice('Selection changed; previous inspection cancelled. Inspect the new result explicitly.')
        self.selection_key=key; self.show_card(); self.controls()

    def show_card(self):
        if self.job is not None:return
        row=self.chosen()
        if row:self.detail.show(row)

    def overview(self):
        if self.job is None and self.result:self.detail.show(self.result)

    def inspect(self):
        row=self.chosen()
        if self.job is not None or not row:return
        self.detail.show({})
        self.launch(dict(operation='message_evidence',evidence_link=copy.deepcopy(row['evidence_link'])))

    def copy_link(self):
        row=self.chosen()
        if self.job is None and row:
            self.clipboard_clear(); self.clipboard_append(json.dumps(row['evidence_link'],ensure_ascii=False))
            self.notice('Copied exact evidence link. Inspection re-verifies the source; no file or URL was opened.')

    def launch(self,request):
        self.generation+=1; self.ticket=(self.generation,request['operation'],self.selection_key)
        try:
            self.job=TranscriptJob(self.path.parent,dict(request,catalog_file=self.path.name,expected_version=self.version),timeout=35)
            self.notice('Reading selected archive evidence… Cancel read or Escape stops this read.'); self.controls()
            self.callback=self.after(40,self.poll)
        except (OSError,ValueError) as error:
            self.job=None; self.notice('Read not started: '+str(error),True); self.controls()

    def poll(self):
        self.callback=None
        if self.closed or self.job is None:return
        ticket=self.ticket; result=self.job.poll()
        if result is None:self.callback=self.after(40,self.poll); return
        self.job=None
        if ticket[0]!=self.generation or (ticket[1]=='message_evidence' and ticket[2]!=self.selection_key):
            self.notice('Selection changed; late result discarded.'); self.controls(); return
        self.last_result=result
        if result.get('status')!='verified':
            self.detail.show(result); self.result=None; self.tree.delete(*self.tree.get_children()); self.page_offsets=[]
            self.notice('Read failed. No fallback or retry. Refresh archive metadata and reopen Search if the source changed.',True)
        else:
            value=result
            if ticket[1]=='message_search':
                self.result=value
                for index,row in enumerate(value['rows']):
                    lines=row['text'].splitlines()
                    self.tree.insert('', 'end',iid=str(index),values=(row['number'],lines[0],lines[2]))
                self.detail.show(value)
                self.notice(f"{value['matched']} matches in selected range · {value['returned']} on this page. Select a result to inspect.")
                if value['rows']:
                    self.tree.focus('0'); self.tree.selection_set('0')
                self.tree.focus_set()
            else:
                self.detail.show(value)
                self.notice('Exact original row verified. '+('Recorded body available.' if value['body_available_in_record'] else 'Body was not recorded; no newer body substituted.'))
                self.detail.text.focus_set()
        self.controls()

    def cancel(self,quiet=False):
        if self.callback is not None:self.after_cancel(self.callback); self.callback=None
        if self.job is not None:self.job.cancel(); self.job=None
        self.generation+=1
        if not quiet:self.notice('Read cancelled. No automatic retry; choose Search or Inspect explicitly.')
        self.controls()

    def escape(self):
        if self.job is not None:self.cancel()
        else:self.destroy()

    def destroy(self):
        if self.closed:return
        self.cancel(quiet=True); self.closed=True; super().destroy()
