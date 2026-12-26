"""Deliberate saved-source reads; shared services/workers own verification and cancellation."""
import copy
import hashlib
import json
import tkinter as tk
from tkinter import ttk

from aurora_navigation_card import _version
from aurora_panel_layout import FlowBar, bind_label_wrap, fit_popout_window, ui_scale
from aurora_selective_read import MAX_CHARACTERS, MAX_EVENTS, _bounds, _byte_limit
from aurora_transcript_detail import ArchiveViewport, TranscriptDetail


def read_descriptor(preview, identity):
    """Freeze metadata only; never inspect a source body while opening a viewer."""
    if identity not in preview.rows:raise ValueError('Select one saved source from these choices.')
    _version(preview.version); row=preview.rows[identity]
    workspace=preview.READ_KIND=='context_workspace'
    if workspace:
        total=row.get('characters')
        if type(total) is not int or total<1:total=None
        first=0;last=total;end=min(total,2000) if total is not None else 1
    else:
        handle=row['handle'];first=handle['start_seq'];last=handle['end_seq'];end=min(first+9,last)
        _bounds(first,end,MAX_EVENTS,minimum=1,inclusive=True)
        if handle.get('segment_id')!=identity:raise ValueError('Segment metadata identity differs.')
    return dict(kind=preview.READ_KIND,location=str(preview.path),version=preview.version,
        identity=identity,title=row.get('title','Saved source'),first=first,last=last,
        initial_start=first,initial_end=end,declared_digest=row.get('digest'),
        conversation_id=None if workspace else handle.get('conversation_id'))


def build_read_request(descriptor, start, end, max_bytes, representation):
    workspace=descriptor['kind']=='context_workspace'
    _bounds(start,end,MAX_CHARACTERS if workspace else MAX_EVENTS,minimum=0 if workspace else 1,inclusive=not workspace)
    _byte_limit(max_bytes)
    if start<descriptor['first'] or (descriptor['last'] is not None and end>descriptor['last']):
        raise ValueError('Range is outside this saved source. Choose bounds within the displayed extent.')
    common=dict(expected_version=descriptor['version'],max_bytes=max_bytes)
    if workspace:
        if representation!='saved text':raise ValueError('Workspace reads use saved text only.')
        return dict(common,operation='workspace_read',source_id=descriptor['identity'],start=start,end=end)
    if representation not in ('plain','gzip'):raise ValueError('Choose plain or gzip explicitly.')
    from pathlib import Path
    return dict(common,operation='selective_read',catalog_file=Path(descriptor['location']).name,
        segment_id=descriptor['identity'],start_seq=start,end_seq=end,representation=representation)


def validate_read_result(value, descriptor, request):
    """Reject foreign/late/mismatched worker evidence before it becomes copyable content."""
    workspace=descriptor['kind']=='context_workspace';source=value.get('source',{});handle=value.get('handle',{})
    expected_selection=(dict(start=request['start'],end=request['end'],units='Unicode code points',end_exclusive=True) if workspace else
        dict(start_seq=request['start_seq'],end_seq=request['end_seq'],units='event sequence',end_exclusive=False,representation=request['representation']))
    if (value.get('schema')!='aurora_selective_read_v1' or value.get('status')!='verified'
        or source!={k:descriptor[k] for k in ('kind','location','version')}
        or handle.get('source_id' if workspace else 'segment_id')!=descriptor['identity']
        or (not workspace and handle.get('conversation_id')!=descriptor['conversation_id'])
        or value.get('selection')!=expected_selection or value.get('actual_inclusion') is not False
        or value.get('coverage',{}).get('complete_selection') is not True):
        raise ValueError('Read evidence differs from the requested source/version/range; result discarded.')
    if descriptor.get('declared_digest') and handle.get('digest')!=descriptor['declared_digest']:
        raise ValueError('Read evidence differs from the selected record digest; result discarded.')
    content=value.get('content',{});coverage=value['coverage']
    if not isinstance(content,dict) or any(type(coverage.get(k)) is not int or coverage[k]<0 for k in ('total','returned','omitted_before','omitted_after')):
        raise ValueError('Malformed read content or coverage; result discarded.')
    if workspace:
        if not isinstance(content.get('text'),str) or len(content['text'])!=request['end']-request['start']:
            raise ValueError('Read text length differs from the requested range.')
    elif (not isinstance(content.get('events'),list) or any(not isinstance(e,dict) for e in content['events'])
          or [event.get('seq') for event in content['events']]!=list(range(request['start_seq'],request['end_seq']+1))):
        raise ValueError('Read event sequences differ from the requested range.')
    count=len(content['text']) if workspace else len(content['events'])
    if coverage['returned']!=count or coverage['total']!=coverage['omitted_before']+count+coverage['omitted_after']:
        raise ValueError('Read coverage differs from returned content; result discarded.')
    encoded=json.dumps(content,ensure_ascii=False,sort_keys=True,separators=(',', ':')).encode('utf-8')
    if hashlib.sha256(encoded).hexdigest()!=value.get('content_sha256'):
        raise ValueError('Returned content digest differs; result discarded.')


def content_text(value):
    content=value.get('content',{})
    return content['text'] if 'text' in content else json.dumps(content.get('events',[]),ensure_ascii=False,indent=2)


def readable_read(value):
    if not value:return 'Choose a range, then Read saved range. Nothing has been read or attached.'
    if value.get('status')!='verified':return str(value.get('error') or value.get('status','Read unavailable'))
    c=value['coverage'];s=value['source'];units='characters' if s['kind']=='context_workspace' else 'events'
    return '\n'.join(['VERIFIED SAVED CONTENT — not attached to a model request',
        'Source: '+s['location'],'Version: '+s['version'],'Handle: '+json.dumps(value['handle'],ensure_ascii=False),
        'Range: '+json.dumps(value['selection'],ensure_ascii=False),
        f"Returned {c['returned']} of {c['total']} {units} · omitted before {c['omitted_before']} · after {c['omitted_after']}",
        'Returned content digest: '+value['content_sha256'],
        'Verification: '+json.dumps(value['verification'],ensure_ascii=False,indent=2),value['scope']])


class SelectiveReadDetail(TranscriptDetail):
    def __init__(self,parent):
        super().__init__(parent,readable_formatter=readable_read)
        self.picker.configure(values=('Content','Evidence','Raw JSON'));self.mode.set('Content')
        self.text.configure(height=18)

    def render(self):
        code=self.mode.get()=='Raw JSON' or (self.mode.get()=='Content' and 'events' in self.value.get('content',{}))
        self.text.configure(font='TkFixedFont' if code else ('Segoe UI',11))
        if self.mode.get()!='Content':return super().render()
        text=content_text(self.value) if self.value.get('status')=='verified' else readable_read(self.value)
        self.text.configure(state='normal');self.text.delete('1.0','end');self.text.insert('1.0',text);self.text.configure(state='disabled')


class SelectiveReadDialog(tk.Toplevel):
    def __init__(self,preview,identity):
        descriptor=read_descriptor(preview,identity)
        super().__init__(preview);self.withdraw();self.preview=preview;self.descriptor=descriptor
        self.path=preview.path;self.version=preview.version;self.closed=False;self.job=None;self.callback=None
        self.result=None;self.request=None;self.request_signature=None;self.loading=False
        self.title('Aurora — Read saved context');self.configure(bg='#0b1220');self.minsize(360,400)
        fit_popout_window(self,round(1020*ui_scale(preview)),round(760*ui_scale(preview)),preview.owner_app(preview.browser))
        self.viewport=ArchiveViewport(self);self.viewport.pack(fill='both',expand=True)
        body=self.viewport.inner;body.columnconfigure(0,weight=1);body.rowconfigure(5,weight=1)
        label=ttk.Label(body,text=descriptor['title'],font=('Segoe UI',14,'bold'));label.grid(row=0,column=0,sticky='ew');bind_label_wrap(label)
        self.notice=tk.StringVar();self.notice_label=ttk.Label(body,textvariable=self.notice)
        self.notice_label.grid(row=1,column=0,sticky='ew');bind_label_wrap(self.notice_label)
        workspace=descriptor['kind']=='context_workspace'
        self.variables={key:tk.StringVar(value=str(value)) for key,value in
            (('start',descriptor['initial_start']),('end',descriptor['initial_end']),('max_bytes',131072))}
        self.representation=tk.StringVar(value='saved text' if workspace else 'plain');self.inputs=[]
        bar=FlowBar(body);bar.grid(row=2,column=0,sticky='ew',pady=6)
        labels={'start':'Start character (0-based)' if workspace else 'First event',
                'end':'Stop before character' if workspace else 'Last event (included)','max_bytes':'Byte limit'}
        for key,var in self.variables.items():
            group=ttk.Frame(bar);ttk.Label(group,text=labels[key]).pack(side='left',padx=(0,4))
            entry=ttk.Entry(group,textvariable=var,width=8);entry.pack(side='left');self.inputs.append(entry);bar.add(group)
            var.trace_add('write',self.changed);entry.bind('<Return>',lambda _e:self.read())
        self.picker=ttk.Combobox(bar,textvariable=self.representation,values=('saved text',) if workspace else ('plain','gzip'),state='readonly',width=10)
        bar.add(self.picker);self.representation.trace_add('write',self.changed)
        self.status=tk.StringVar(value='Not read. Review the range, then choose Read saved range.')
        label=ttk.Label(body,textvariable=self.status,foreground='#9fc9f5');label.grid(row=3,column=0,sticky='ew');bind_label_wrap(label)
        actions=FlowBar(body);actions.grid(row=4,column=0,sticky='ew',pady=5)
        self.source_choices_button=actions.add(ttk.Button(actions,text='Source choices…',command=self.show_source_choices))
        self.read_button=actions.add(ttk.Button(actions,text='Read saved range',style='Accent.TButton',command=self.read))
        self.cancel_button=actions.add(ttk.Button(actions,text='Cancel read',command=self.cancel))
        self.next_button=actions.add(ttk.Button(actions,text='Prepare next range',command=self.next_range))
        self.smaller_button=actions.add(ttk.Button(actions,text='Halve range',command=self.halve_range))
        self.copy_button=actions.add(ttk.Button(actions,text='Copy content',command=lambda:self.copy(False)))
        self.copy_result_button=actions.add(ttk.Button(actions,text='Copy full result',command=lambda:self.copy(True)))
        self.attachment_button=actions.add(ttk.Button(actions,text='Preview excerpt attachment…',command=self.prepare_attachment)) if workspace else None
        self.model_job_button=actions.add(ttk.Button(actions,text='Prepare model job…',command=self.prepare_model_job)) if workspace else None
        self.reference_button=actions.add(ttk.Button(actions,text='Prepare archive reference…',command=self.prepare_reference)) if not workspace else None
        actions.add(ttk.Button(actions,text='Close',command=self.destroy))
        self.detail=SelectiveReadDetail(body);self.detail.grid(row=5,column=0,sticky='nsew');self.detail.show({})
        label=ttk.Label(body,text='Reads verify the whole bounded saved source. Links and images stay references. Reading does not attach or execute. Evidence shows exact paths, versions and coverage.')
        label.grid(row=6,column=0,sticky='ew');bind_label_wrap(label)
        self.protocol('WM_DELETE_WINDOW',self.destroy);self.bind('<Escape>',lambda _e:self.destroy())
        self.observe_parent();self.deiconify()

    def parent_valid(self):
        return not self.preview.closed and self.preview.path==self.path and self.preview.version==self.version and self.descriptor['identity'] in self.preview.rows

    def signature(self):return tuple((key,var.get()) for key,var in self.variables.items())+(('representation',self.representation.get()),)

    def observe_parent(self):
        if self.closed:return
        d=self.descriptor;workspace=d['kind']=='context_workspace'
        extent=(f"{d['last']} Unicode characters" if d['last'] is not None else 'length unknown; choose bounds explicitly') if workspace else f"events {d['first']}–{d['last']}"
        current=self.parent_valid()
        state=('Saved version; not the current external file.' if current else
               'Source choices changed. Use Source choices… to reload choices and open a new reader. This earlier read remains inspectable.')
        self.notice.set(f"Saved {'text' if workspace else 'transcript'} · {extent}\n{state}")
        self.notice_label.configure(foreground='#9fc9f5' if current else '#f0c96b')
        self.controls()

    def show_source_choices(self):
        """Navigate to the exact parent; never refresh, read, retry or replace evidence."""
        if self.closed:return False
        parent=self.preview
        if parent.closed or not parent.winfo_exists():
            self.status.set('Source choices are unavailable. Reopen the source from Context or the transcript browser; no read or retry ran.')
            return False
        parent.deiconify();parent.lift()
        busy=parent.job is not None
        parent.status.set(('A preview is already running. Wait for it or cancel it explicitly. ' if busy else '')+
            'Refresh the source view if needed, then choose '+parent.RELOAD_LABEL+'. No choices reloaded, read, or attached by this navigation.')
        target=parent.tree if busy else parent.reload_button
        target.focus_set();parent.viewport.reveal(target)
        return True

    def controls(self):
        if self.closed:return
        busy=self.job is not None;ready=bool(self.result and self.signature()==self.request_signature and not busy)
        self.read_button.configure(state='normal' if not busy and self.parent_valid() else 'disabled')
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        self.next_button.configure(state='normal' if ready and (self.result['coverage'].get('next_start') is not None or self.result['coverage'].get('next_start_seq') is not None) else 'disabled')
        self.smaller_button.configure(state='disabled' if busy else 'normal')
        for button in (self.copy_button,self.copy_result_button):button.configure(state='normal' if ready else 'disabled')
        if self.attachment_button:
            self.attachment_button.configure(state='normal' if ready and self.parent_valid() and self.attachment_panel() is not None else 'disabled')
        if self.model_job_button:
            self.model_job_button.configure(state='normal' if ready and self.parent_valid() else 'disabled')
        if self.reference_button:
            self.reference_button.configure(state='normal' if ready and self.parent_valid() else 'disabled')
        for entry in self.inputs:entry.configure(state='disabled' if busy else 'normal')
        self.picker.configure(state='disabled' if busy else 'readonly')

    def changed(self,*_):
        if self.loading or self.closed:return
        self.cancel();self.result=None;self.detail.show({});self.request_signature=None
        self.status.set('Range or representation changed. Read again explicitly; earlier content cleared.');self.controls()

    def attachment_panel(self):
        app=self.preview.owner_app(self.preview.browser)
        return getattr(getattr(app,'switchboard',None),'summary_panel',None)

    def prepare_reference(self):
        if self.job is not None or not self.result or self.signature()!=self.request_signature or not self.parent_valid():return
        try:
            from aurora_transcript_references import options_from_read
            from aurora_transcript_reference_panel import RangeReferenceDialog
            options=options_from_read(self.result,metadata=dict(title=self.descriptor['title'][:160]))
            browser=self.preview.browser
            # Reuse an exact detached draft; never silently replace an in-flight publication.
            key=('read_reference',options['location'],options['expected_version'],options['read_evidence']['content_sha256'])
            window=browser.archive_dialogs.get(key)
            if window is None or not window.winfo_exists():
                window=RangeReferenceDialog(browser,read_options=options);browser.archive_dialogs[key]=window;browser.register_source_view(window)
            window.deiconify();window.lift()
            self.status.set('Opened a frozen archive reference draft. Preview, Publish, Adopt and Attach remain separate explicit actions.')
            return window
        except (ValueError,TypeError) as error:self.status.set(str(error))

    def prepare_attachment(self):
        if self.job is not None or not self.result or self.signature()!=self.request_signature or not self.parent_valid():return
        try:
            from aurora_attachment_views import options_from_read
            panel=self.attachment_panel()
            if panel is None:raise ValueError('Open this source from the Control Panel to preview an attachment.')
            window=panel.attachment_dialog(read_options=options_from_read(self.result))
            self.status.set('Opened a frozen excerpt draft without attaching it. Preview and Apply are separate; inspect the attachment receipt for its current outcome.')
            return window
        except (ValueError,TypeError) as error:self.status.set(str(error))

    def prepare_model_job(self):
        """Freeze this inspected range for the explicitly opened local binding."""
        if self.job is not None or not self.result or self.signature()!=self.request_signature or not self.parent_valid():return
        try:
            from aurora_read_model_job_panel import open_read_model_job_for_app
            window=open_read_model_job_for_app(self.preview.owner_app(self.preview.browser),copy.deepcopy(self.result))
            self.status.set('Opened an exact excerpt draft. Prepare, job Preview and Run are separate; nothing sent.')
            return window
        except (ValueError,TypeError) as error:self.status.set(str(error))

    def read(self):
        if self.closed or self.job is not None:return
        self.result=None;self.detail.show({})
        try:
            if not self.parent_valid():raise ValueError('Source choices changed. Use Source choices… and explicitly reload choices before opening a new reader.')
            values={}
            for key,var in self.variables.items():
                try:values[key]=int(var.get())
                except ValueError:raise ValueError(key.replace('_',' ').capitalize()+' must be a whole number.') from None
            self.request=build_read_request(self.descriptor,**values,representation=self.representation.get())
            self.request_signature=self.signature();self.job=self.preview.launch_job(self.request)
        except (OSError,ValueError,RuntimeError) as error:self.finish(dict(status='error',error=str(error)));return
        self.status.set('Verifying saved source and reading the selected range…');self.controls();self.callback=self.after(40,self.poll)

    def poll(self):
        self.callback=None
        if self.closed or self.job is None:return
        result=self.job.poll()
        if result is None:self.callback=self.after(40,self.poll);return
        self.job=None;self.finish(result)

    def finish(self,value):
        self.result=None
        if value.get('status')=='verified':
            try:
                if self.signature()!=self.request_signature or not self.parent_valid():raise ValueError('Choices changed; late read discarded.')
                validate_read_result(value,self.descriptor,self.request)
                self.result=copy.deepcopy(value)
            except (ValueError,TypeError,KeyError) as error:value=dict(status='discarded',error=str(error))
        self.detail.show(value)
        if self.result:
            c=value['coverage'];units='characters' if self.descriptor['kind']=='context_workspace' else 'events'
            self.status.set(f"Verified: {c['returned']} of {c['total']} {units} · omitted before {c['omitted_before']}, after {c['omitted_after']}. Not attached.")
        else:self.status.set(readable_read(value)+' · For stale sources, refresh the source view and reload choices. For size limits, narrow the range; no fallback or retry ran.')
        self.observe_parent()

    def set_range(self,start,end,note):
        self.loading=True
        try:self.variables['start'].set(str(start));self.variables['end'].set(str(end))
        finally:self.loading=False
        self.changed();self.status.set(note+' Choose Read saved range; nothing read yet.')

    def next_range(self):
        if self.job is not None or not self.result or self.signature()!=self.request_signature:return
        c=self.result['coverage'];workspace=self.descriptor['kind']=='context_workspace'
        start=c.get('next_start' if workspace else 'next_start_seq')
        if start is None:return
        end=min(start+c['returned']-(0 if workspace else 1),self.descriptor['last'] if self.descriptor['last'] is not None else c['total'])
        self.set_range(start,end,'Prepared the adjacent range.')

    def halve_range(self):
        if self.job is not None:return
        try:
            start=int(self.variables['start'].get());end=int(self.variables['end'].get());inclusive=self.descriptor['kind']!='context_workspace'
            count=end-start+int(inclusive)
            if count<=1:raise ValueError('Enter a range longer than one unit to halve it.')
            self.set_range(start,start+max(1,count//2)-int(inclusive),'Reduced the selected range.')
        except ValueError as error:self.status.set(str(error))

    def copy(self,full):
        if self.job is not None or not self.result or self.signature()!=self.request_signature:return
        text=json.dumps(self.result,ensure_ascii=False,indent=2) if full else content_text(self.result)
        self.clipboard_clear();self.clipboard_append(text);self.status.set('Copied frozen '+('result with provenance.' if full else 'selected content.')+' Nothing attached.')

    def cancel(self):
        if self.callback is not None:self.after_cancel(self.callback);self.callback=None
        if self.job is not None:
            self.job.cancel();self.job=None;self.result=None;self.detail.show({});self.status.set('Read cancelled. Range retained; nothing attached.')
        self.controls()

    def destroy(self):
        if not self.closed:self.cancel();self.closed=True
        super().destroy()
