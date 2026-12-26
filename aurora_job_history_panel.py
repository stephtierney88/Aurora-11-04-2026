"""Read-only saved-job inspector. Selecting history never executes a job."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import threading
import tkinter as tk
from tkinter import filedialog, ttk

from aurora_job_history_reader import read_history_background
from aurora_panel_layout import FlowBar, FocusViewport, fit_popout_window
from aurora_transcript_detail import TranscriptDetail

ARCHIVE_FAMILIES = {'Synthetic jobs': 'synthetic', 'Model jobs (metadata only)': 'model'}


def _read_job_history(reader,root,request,cancel):
    """Worker owns plain data/callable, never a Tk pane during close/drain."""
    try:return reader(root,request,cancel)
    except Exception as error:return dict(status='unavailable',error_code=type(error).__name__,error=str(error)[:1000])


def model_history_text(value):
    """Readable saved projection; estimates, usage and omissions stay distinct."""
    item=value['inspection'];snapshot=value['record']['snapshot'];state=snapshot['state']
    context=snapshot['context'];source=item['source'];spec=snapshot['job']['specification']
    usage=item['recorded_usage'];receipt=snapshot['receipt']
    show=lambda v:'unknown' if v is None else str(v)
    lines=['HISTORICAL MODEL JOB · '+item['recorded_status'].upper(),
        'Current outcome: UNKNOWN · no task is resumed',
        'Coverage: '+item['coverage'].replace('_',' '),
        'OMITTED: prompt, source text, answer text and raw receipt bodies.',
        'Raw JSON contains the saved metadata projection only, not a complete answer backup.',
        'Semantic objective verified: NO','',
        'Model: '+item['model'],'State / phase: '+item['recorded_state']+' / '+item['recorded_phase'],
        'Saved (UTC): '+item['saved_at'],'Queued: '+state['queued_at'],
        'Started: '+show(state['started_at']),'Finished: '+show(state['finished_at']),
        'Elapsed seconds: '+show(state['elapsed_seconds']),
        'Submission attempts: '+str(state['submission_attempts']),
        'Cancellation requested at snapshot: '+str(state['cancel_requested']),
        'Error class: '+(state['error_code'] or 'none recorded'),'',
        'Job: '+item['job_id']+' · Agent: '+item['agent_id'],
        'Task: '+item['task_id'],'Request: '+item['request_id'],
        'Route revision: '+str(spec['expected_revision']),
        'Snapshot: '+item['snapshot_id'],'Source: '+value.get('source_root','unknown'),'',
        'INPUT ACCOUNTING',
        'Estimated input tokens: '+str(item['estimated_input_tokens']),
        'Tokenization complete: '+str(context['tokenization_complete']),
        'Declared request bytes: '+str(context['request_bytes']),
        'Recorded usage status: '+show(usage['usage_status'] if usage else None),
        'Recorded input / output tokens: '+show(usage['usage_input_tokens'] if usage else None)+' / '+show(usage['usage_output_tokens'] if usage else None),
        'Limits: '+str(spec['timeout_seconds'])+' seconds · '+str(spec['max_receipt_bytes'])+' receipt bytes',
        'Prepared context limits:',
        'Maximum estimated input tokens: '+str(context['limits']['max_estimated_tokens']),
        'Maximum request bytes: '+str(context['limits']['max_request_bytes']),
        'Maximum selected-source bytes: '+str(context['limits']['max_source_bytes']),'',
        'SOURCE POINTER · not reopened or revalidated',
        'Location: '+source['location'],'Source ID: '+source['source_id'],
        'Selected offsets: '+str(source['start'])+'..'+str(source['end'])+' / '+str(source['total']),
        'Source created: '+source['created_at'],'Version: '+source['version'],
        'Source digest: '+source['source_digest'],'Content SHA-256: '+source['content_sha256'],'',
        'Job SHA-256: '+item['job_sha256'],'Prepared SHA-256: '+item['prepared_sha256'],
        'Original summary SHA-256: '+snapshot['summary_sha256'],
        'Original receipt SHA-256: '+show(receipt['raw_sha256'] if receipt else None),
        'Receipt omission evidence: '+('original '+str(snapshot['receipt_omission']['bytes'])+
            ' bytes; SHA-256 '+snapshot['receipt_omission']['sha256'] if snapshot['receipt_omission'] else 'none recorded'),
        'Snapshot SHA-256: '+value['sha256'],'Checksums verify content, not authorship.',item['notice']]
    return '\n'.join(lines)


def job_history_text(value):
    if not value:return 'Choose an existing job archive folder, then Refresh. No work starts.'
    if value.get('status')!='loaded':
        return 'Unable to inspect this saved point.\n'+str(value.get('error_code') or value.get('status'))+'\n'+str(value.get('error',''))+'\nSnapshot: '+str(value.get('snapshot_id','not selected'))+'\nSource: '+str(value.get('source_root','unknown'))+'\nRefresh the archive and select again. Originals are unchanged.'
    if value.get('family')=='model':return model_history_text(value)
    item=value['inspection'];result=value['record']['result'];job=result['job'];binding=item['binding'] or {}
    cleanup={True:'complete',False:'incomplete',None:'unknown'}[item['cleanup_complete']]
    lines=['HISTORICAL JOB · '+item['recorded_status'].upper(),'Current outcome: UNKNOWN · no task is resumed',
        f"Acknowledgements recorded: {item['acknowledged_steps']} / {len(item['steps'])}; attempted: {item['attempted_steps']}",
        'Cleanup: '+cleanup+(' · '+item['cleanup_error'] if item['cleanup_error'] else ''),
        'Reason at snapshot: '+(result['reason'] or 'none recorded'),'',
        'Objective: '+job['objective'],'Semantic objective verified: NO','',
        'Saved (UTC): '+item['saved_at'],'Queued: '+str(result['queued_at']),
        'Started: '+str(result['started_at'] or 'not recorded'),'Finished: '+str(result['finished_at'] or 'not recorded'),
        'Job: '+item['job_id']+' · Agent: '+item['agent_id']+' · Project: '+item['project_id'],
        'Snapshot: '+item['snapshot_id'],'Source: '+value.get('source_root','unknown'),'',
        'Limits: '+str(job['limits']['max_steps'])+' steps · '+str(job['limits']['timeout_seconds'])+' seconds · '+str(job['limits']['max_receipt_bytes'])+' receipt bytes',
        'Saved receipts: '+str(item['receipt_bytes'])+' bytes',
        'References: '+str(item['reference_count'])+' declared cards · bodies NOT verified/read',
        'Cleanup scope: '+str(item.get('cleanup_scope') or 'owned binding'),
        'Watchdog alive at snapshot: '+str(item.get('watchdog_alive','unknown')),'','STEP COVERAGE']
    for step in item['steps']:
        lines += [str(step['index']+1)+'. '+step['operation']+' · '+step['coverage'].replace('_',' '),
            'Receipt status: '+str(step['recorded_receipt_status'] or 'none')+' · Request: '+step['request_id']]
    if item.get('omitted_receipt'):lines += ['','Omitted receipt: '+str(item['omitted_receipt'])]
    lines += ['','BINDING AT SNAPSHOT']+[key+': '+str(value) for key,value in binding.items()]
    lines += ['','Job SHA-256: '+item['job_sha256'],'Manifest SHA-256: '+item['manifest_sha256'],
        'Snapshot SHA-256: '+value['sha256'],'Checksums verify content, not authorship.',
        'Raw JSON contains the full saved description, manifest, references and receipts.',item['notice']]
    return '\n'.join(lines)


def job_history_row(row):
    """Compact labels only; exact identities/timestamps remain in selected evidence."""
    handle=row['snapshot_id'];available=row['status']=='available'
    label=('Available' if available else 'Unavailable')+' · …'+handle[-8:]
    try:date=datetime.fromisoformat(row['saved_at'].replace('Z','+00:00')).astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    except (KeyError,ValueError,TypeError):date='unknown'
    return label,(row.get('recorded_status','unavailable'),row.get('job_id','')+' / '+row.get('agent_id',''),date)


class JobHistoryPane(ttk.Frame):
    def __init__(self,parent,*,reader=read_history_background):
        super().__init__(parent,padding=12)
        self.reader=reader;self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='aurora-job-inspect')
        self.pending=None;self.cancel=None;self.queued=None;self.generation=0;self.closed=False
        self.rows={};self.archive_identity=None;self.list_root=None;self.list_family=None
        self.family=tk.StringVar(value='Synthetic jobs')
        self.path=tk.StringVar();self.status=tk.StringVar(value='Choose an existing archive folder, then Refresh.')
        ttk.Label(self,text='Saved job history',font=('Segoe UI',16,'bold')).pack(anchor='w')
        self._label('Read-only archive · saved state, not current progress. Opening a record never starts work.')
        ttk.Label(self,text='Archive type').pack(anchor='w',pady=(6,0))
        self.family_picker=ttk.Combobox(self,textvariable=self.family,values=tuple(ARCHIVE_FAMILIES),state='readonly')
        self.family_picker.pack(fill='x')
        ttk.Label(self,text='Archive folder').pack(anchor='w',pady=(6,0))
        row=ttk.Frame(self);row.pack(fill='x');self.entry=ttk.Entry(row,textvariable=self.path,width=12)
        self.entry.pack(side='left',fill='x',expand=True);self.choose=ttk.Button(row,text='Choose…',command=self.choose_folder);self.choose.pack(side='right',padx=(6,0))
        bar=FlowBar(self);bar.pack(fill='x',pady=8)
        self.refresh_button=ttk.Button(bar,text='Refresh list',command=self.refresh);bar.add(self.refresh_button)
        self.inspect_button=ttk.Button(bar,text='Inspect selected',command=self.inspect_selected);bar.add(self.inspect_button)
        self.cancel_button=ttk.Button(bar,text='Cancel read',command=self.cancel_read);bar.add(self.cancel_button)
        self._label(variable=self.status)
        table=ttk.Frame(self);table.pack(fill='x',pady=(6,8));table.columnconfigure(0,weight=1)
        self.tree=ttk.Treeview(table,columns=('outcome','job','date'),show='tree headings',height=5,selectmode='browse')
        for name,title,width in [('#0','Saved point / availability',215),('outcome','Recorded outcome',130),('job','Job / agent',170),('date','Saved (UTC)',200)]:
            self.tree.heading(name,text=title);self.tree.column(name,width=width,minwidth=90,stretch=False)
        self.tree.grid(row=0,column=0,sticky='ew')
        sy=ttk.Scrollbar(table,orient='vertical',command=self.tree.yview);sy.grid(row=0,column=1,sticky='ns')
        sx=ttk.Scrollbar(table,orient='horizontal',command=self.tree.xview);sx.grid(row=1,column=0,sticky='ew')
        self.tree.configure(yscrollcommand=sy.set,xscrollcommand=sx.set)
        self.detail=TranscriptDetail(self,readable_formatter=job_history_text);self.detail.pack(fill='both',expand=True);self.detail.show({})
        self.tree.bind('<<TreeviewSelect>>',self.selected);self.tree.bind('<Return>',lambda e:self.inspect_selected())
        self.entry.bind('<Return>',lambda e:self.refresh())
        self.trace=self.path.trace_add('write',lambda *_:self.path_changed())
        self.family_trace=self.family.trace_add('write',lambda *_:self.family_changed())
        self.bind('<Destroy>',lambda e:self.close() if e.widget is self else None,add='+')
        self.after_id=self.after(50,self.poll);self.controls()

    def _label(self,text=None,variable=None):
        label=ttk.Label(self,text=text,textvariable=variable);label.pack(fill='x',pady=3)
        label.bind('<Configure>',lambda e:label.configure(wraplength=max(120,e.width-8)))
        return label

    def choose_folder(self):
        path=filedialog.askdirectory(parent=self.winfo_toplevel(),title='Choose existing job history archive',mustexist=True)
        if path:self.path.set(path)

    def _invalidate(self, *, clear_rows=False):
        self.generation+=1;self.queued=None
        if self.cancel is not None:self.cancel.set()
        self.detail.show({})
        if clear_rows:
            self.tree.delete(*self.tree.get_children());self.rows={};self.archive_identity=None;self.list_root=None;self.list_family=None

    def family_changed(self):
        if self.closed:return
        self._invalidate(clear_rows=True)
        self.status.set('Archive type changed. Choose its existing folder and Refresh. Model archives contain metadata only; nothing starts.')
        self.controls()

    def path_changed(self):
        if self.closed:return
        self._invalidate(clear_rows=True);self.status.set('Folder selection changed. Refresh to read it; nothing starts.');self.controls()

    def controls(self):
        ready=not self.closed and self.family.get() in ARCHIVE_FAMILIES
        self.refresh_button.configure(state='normal' if ready and self.path.get() else 'disabled')
        self.inspect_button.configure(state='normal' if ready and self.tree.selection() and self.archive_identity and self.list_family==ARCHIVE_FAMILIES.get(self.family.get()) else 'disabled')
        self.cancel_button.configure(state='normal' if ready and (self.pending is not None or self.queued) else 'disabled')

    def _schedule(self,request):
        family=ARCHIVE_FAMILIES.get(self.family.get())
        if family is None:return
        request=dict(request)
        if family=='model':request['family']=family
        self.queued=(self.generation,self.path.get(),request);self._launch();self.controls()

    def _launch(self):
        if self.closed or self.pending is not None or self.queued is None:return
        generation,root,request=self.queued;self.queued=None;self.cancel=threading.Event()
        self.pending_generation=generation;self.pending_root=root;self.pending_request=request
        self.pending=self.executor.submit(_read_job_history,self.reader,root,request,self.cancel)
        self.status.set('Reading archive…' if request['operation']=='list' else 'Inspecting selected saved point…')

    def _read(self,root,request,cancel):
        return _read_job_history(self.reader,root,request,cancel)

    def refresh(self):
        if self.closed or not self.path.get():return
        self._invalidate(clear_rows=True);self._schedule(dict(operation='list'))

    def selected(self,_event=None):
        if self.closed or not self.tree.selection():return
        self._invalidate();self.status.set('Selected saved point. Use Inspect selected or Enter to read details.');self.controls()

    def inspect_selected(self):
        chosen=self.tree.selection()
        if self.closed or not chosen or not self.archive_identity or self.list_family!=ARCHIVE_FAMILIES.get(self.family.get()):return
        row=self.rows.get(chosen[0]);self._invalidate()
        if not row or row['status']!='available':
            value=dict(status='unavailable',error_code=(row or {}).get('status','missing'),error='This record could not be verified during listing.',snapshot_id=(row or {}).get('snapshot_id'),source_root=self.list_root)
            self.detail.show(value);self.status.set('Unavailable saved point: '+value['error_code']+'. Original preserved; Refresh after resolving the source.');return
        self._schedule(dict(operation='load',snapshot_id=row['snapshot_id'],expected_archive=self.archive_identity,expected_sha256=row['sha256']))

    def cancel_read(self):
        self._invalidate();self.status.set('Read cancelled. No job was cancelled or resumed; select again to inspect.');self.controls()

    def poll(self):
        if self.closed:return
        if self.pending is not None and self.pending.done():
            result=self.pending.result();self.pending=None
            if self.pending_generation==self.generation:
                if result.get('owned_resources_closed') is False:
                    result=dict(status='cleanup_incomplete',error='Owned read helper did not close cleanly; inspect task evidence.')
                family=self.pending_request.get('family','synthetic')
                if result.get('status') in ('listed','loaded') and result.get('family','synthetic')!=family:
                    result=dict(status='stale_selection',error='Archive type changed. Refresh and select again.')
                if result.get('status')=='listed':
                    self.archive_identity=result['archive_identity'];self.list_root=self.pending_root;self.list_family=family
                    for index,row in enumerate(result['records']):
                        iid='record-'+str(index);self.rows[iid]=row
                        label,values=job_history_row(row)
                        self.tree.insert('', 'end',iid=iid,text=label,values=values)
                    count=len(self.rows);bad=sum(r['status']!='available' for r in self.rows.values())
                    self.status.set(f'{count} saved points · {bad} unavailable · {result["unrelated_files"]} unrelated files. '+('Select a row, then Inspect selected.' if count else 'No saved points in this archive.'))
                elif result.get('status')=='loaded':
                    result['source_root']=self.pending_root;self.detail.show(result);item=result['inspection']
                    if family=='model':
                        self.status.set(f'Saved outcome: {item["recorded_status"]} · {item["coverage"].replace("_"," ")} · Metadata only · Current outcome unknown.')
                    else:
                        cleanup={True:'complete',False:'incomplete',None:'unknown'}[item['cleanup_complete']]
                        self.status.set(f'Saved outcome: {item["recorded_status"]} · {item["acknowledged_steps"]}/{len(item["steps"])} acknowledged · Cleanup {cleanup} · Current outcome unknown.')
                else:
                    result['source_root']=self.pending_root
                    result['snapshot_id']=self.pending_request.get('snapshot_id','not selected')
                    self.detail.show(result);self.status.set('Read unavailable: '+str(result.get('error_code') or result.get('status'))+'. Refresh and select again; originals unchanged.')
        self._launch();self.controls();self.after_id=self.after(60,self.poll)

    def close(self):
        if self.closed:return
        self.closed=True;self.generation+=1;self.queued=None
        if self.cancel is not None:self.cancel.set()
        try:self.after_cancel(self.after_id)
        except tk.TclError:pass
        self.path.trace_remove('write',self.trace)
        self.family.trace_remove('write',self.family_trace)
        self.cleanup_future=self.pending
        self.executor.shutdown(wait=False,cancel_futures=True)


def open_job_history(app):
    existing=getattr(app,'_job_history_window',None)
    if existing is not None and existing.winfo_exists():existing.lift();return existing
    window=tk.Toplevel(app);app._job_history_window=window;window.title('Aurora · Saved job history')
    fit_popout_window(window,900,760,app)
    viewport=FocusViewport(window,padding=0);viewport.pack(fill='both',expand=True)
    pane=JobHistoryPane(viewport.inner);pane.pack(fill='both',expand=True);window.pane=pane;window.viewport=viewport
    window.protocol('WM_DELETE_WINDOW',window.destroy);window.bind('<Escape>',lambda e:window.destroy())
    def wheel(event):
        if viewport.contains(event.widget) and not isinstance(event.widget,(tk.Text,ttk.Treeview)) and event.delta:
            viewport.canvas.yview_scroll(-int(event.delta/120) or (-1 if event.delta>0 else 1),'units');return 'break'
    window.bind('<MouseWheel>',wheel,add='+')
    return window
