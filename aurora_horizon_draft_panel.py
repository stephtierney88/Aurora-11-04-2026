"""Detached Horizon review and deliberate publication through shared commands."""
import copy
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from aurora_horizon_identity import HORIZON_FIELDS
from aurora_horizon_preview import PRESERVATION_REASONS
from aurora_horizon_preview_panel import (HorizonPreviewPane, preview_receipt, observed_state_signature, entry_detail_text)
from aurora_horizon_draft_commands import encode_preservation_draft_command
from aurora_horizon_draft_selection import (HorizonDraftChoices, draft_receipt,
    reviewed_publication, publication_receipt)
from aurora_control_plane import extract_request_identity
from aurora_panel_layout import FlowBar, FocusViewport, bind_label_wrap, fit_popout_window
from aurora_recovery_panel import RecoveryReceiptClient


def draft_display(page):
    lines = ['Draft snapshot — read-only evidence, not current memory. Check Last Apply for the submission outcome.',
        f"Showing {len(page['entries'])} of {page['total']} selected-result rows; omitted before {page['omitted_before']}, after {page['omitted_after']}."]
    for horizon, s in page['summaries'].items():
        lines.append(f"{horizon.title()}: keep {s['retained']}, remove {s['removed']}, include {s['included']}, omit {s['omitted']}; "
                     f"source cap omitted {s['projection_omitted_by_cap']}; cap {s['cap']}.")
    for row in page['entries']:
        lines.extend(['', f"{row['horizon'].title()} · {row['kind']} · position {row['position']+1}", row['text'],
            f"Text {len(row['text'])}/{row['text_chars']} characters; shortened: {row['text_truncated']}."])
    lines.extend(['', 'Full draft digest: '+page['draft_digest'], 'Snapshot: '+page['snapshot_version'],
                  'Source: '+page['source_version'], 'Copy draft evidence includes row IDs, hashes and recorded provenance.',
                  'Apply uses all reviewed choices and the full digest, not just this displayed page.',
                  'Applying changes memory only. SAVE_TASKS is a separate command.'])
    return '\n'.join(lines)


class HorizonDraftPane(ttk.Frame):
    def __init__(self, parent, app, scope='all', root=None):
        super().__init__(parent)
        self.app = app
        self.client = RecoveryReceiptClient(root or Path(__file__).resolve().parent, app.send_raw)
        self.choices = None; self.page = None; self.request = None
        self.reviewed = None; self.apply_identity = None
        self.observed = None; self.stale = False; self._after = None; self.active = False
        self.acknowledgements = {}; self.ack_widgets = []
        self.scroll = FocusViewport(self, background='#0b1320'); self.scroll.pack(fill='both', expand=True)
        body = self.scroll.inner
        notice = ttk.Label(body, text='1. Load and choose plans. 2. Build and inspect a read-only draft. '
            '3. Apply deliberately in memory; save separately. Opening sends nothing. Closing does not cancel submitted work.', justify='left')
        notice.pack(fill='x',padx=8,pady=6); bind_label_wrap(notice)
        bar = FlowBar(body); bar.pack(fill='x',padx=8)
        self.scope = tk.StringVar(value=scope if scope in {'all',*HORIZON_FIELDS} else 'all')
        self.scope_box = bar.add(ttk.Combobox(bar,textvariable=self.scope,values=('all',*HORIZON_FIELDS),state='readonly',width=12))
        self.scope_box.bind('<<ComboboxSelected>>',lambda _e:self.scope_changed())
        self.load_button = bar.add(ttk.Button(bar,text='Load complete choices',command=self.load))
        bar.add(ttk.Label(bar,text='Layout'))
        saved_layout=getattr(app,'horizon_review_layout','Workspace')
        self.layout_mode=tk.StringVar(value=saved_layout if saved_layout in ('Workspace','Stacked') else 'Workspace')
        self.layout_box=bar.add(ttk.Combobox(bar,textvariable=self.layout_mode,values=('Workspace','Stacked'),state='readonly',width=11))
        self.layout_box.bind('<<ComboboxSelected>>',lambda _e:self.arrange_layout())
        self.status = tk.StringVar(value='Load choices explicitly. Maximum 200 rows; choose a narrower horizon if needed.')
        label = ttk.Label(body,textvariable=self.status,justify='left');label.pack(fill='x',padx=8,pady=6);bind_label_wrap(label)
        holder = ttk.Frame(body);holder.pack(fill='x',padx=8,pady=4);holder.columnconfigure(0,weight=1)
        self.tree = ttk.Treeview(holder,columns=('text','choice','source'),show='headings',height=7,selectmode='extended')
        for name,title,width in [('text','Plan preview',260),('choice','Your choice',105),('source','Horizon / source',145)]:
            self.tree.heading(name,text=title);self.tree.column(name,width=width,minwidth=width,stretch=name=='text')
        self.tree.grid(row=0,column=0,sticky='nsew')
        sy=ttk.Scrollbar(holder,orient='vertical',command=self.tree.yview);sy.grid(row=0,column=1,sticky='ns')
        sx=ttk.Scrollbar(holder,orient='horizontal',command=self.tree.xview);sx.grid(row=1,column=0,sticky='ew')
        self.tree.configure(yscrollcommand=sy.set,xscrollcommand=sx.set)
        self.tree.bind('<<TreeviewSelect>>',lambda _e:self.select())
        self.tree.bind('<Control-a>',self.select_all)
        self.selection_anchor = None
        self.tree.bind('<Button-1>',lambda _e:setattr(self,'selection_anchor',None),add='+')
        for key in ('Up','Down','Home','End'):
            self.tree.bind('<'+key+'>',self.navigate_rows)
            self.tree.bind('<Shift-'+key+'>',self.navigate_rows)
        actions=FlowBar(body);actions.pack(fill='x',padx=8,pady=4)
        self.select_all_button=actions.add(ttk.Button(actions,text='Select all rows',command=self.select_all))
        self.keep_button=actions.add(ttk.Button(actions,text='Keep / include selected',command=lambda:self.choose(True)))
        self.remove_button=actions.add(ttk.Button(actions,text='Remove / omit selected',command=lambda:self.choose(False)))
        self.clear_button=actions.add(ttk.Button(actions,text='Clear choices',command=self.clear_choices))
        self.detail=HorizonPreviewPane.text_area(body,4)
        self.write(self.detail,'Select a row to inspect text, identity, source and shortening. Ctrl+A selects all rows; choices remain explicit.')
        self.reasons=HorizonPreviewPane.text_area(body,4)
        self.write(self.reasons,'Conflict reasons will appear after Load choices. Acknowledging them cannot bypass capacity, overlap or identity checks.')
        self.ack_holder=ttk.Frame(body);self.ack_holder.pack(fill='x',padx=8)
        build=FlowBar(body);build.pack(fill='x',padx=8,pady=6)
        self.build_button=build.add(ttk.Button(build,text='Build read-only draft',command=self.build))
        self.review_button=build.add(ttk.Button(build,text='Review conflicts',command=self.review_conflicts))
        build.add(ttk.Label(build,text='Result page size'))
        self.limit=tk.StringVar(value='5')
        self.limit_box=build.add(ttk.Combobox(build,textvariable=self.limit,values=('1','5','10','20'),state='readonly',width=4))
        self.limit_box.bind('<<ComboboxSelected>>',lambda _e:self.changed())
        self.previous=build.add(ttk.Button(build,text='Previous result',command=lambda:self.page_step(-1)))
        self.next=build.add(ttk.Button(build,text='Next result',command=lambda:self.page_step(1)))
        self.output=HorizonPreviewPane.text_area(body,8)
        self.write(self.output,'No draft requested. Comparison rows and draft results are separate; both are read-only.')
        self.copy_button=ttk.Button(body,text='Copy draft evidence',command=self.copy_result);self.copy_button.pack(anchor='w',padx=8,pady=6)
        apply_bar=FlowBar(body);apply_bar.pack(fill='x',padx=8,pady=6)
        self.apply_button=apply_bar.add(ttk.Button(apply_bar,text='Apply reviewed draft',command=self.apply))
        self.copy_apply_button=apply_bar.add(ttk.Button(apply_bar,text='Copy apply evidence',command=self.copy_apply))
        self.activity_button=apply_bar.add(ttk.Button(apply_bar,text='Find request in Activity',command=self.open_activity))
        self.apply_output=HorizonPreviewPane.text_area(body,5)
        self.evidence_view=tk.StringVar(value='Last Apply' if getattr(app,'horizon_publication_notice',None) else 'Plan details')
        self.evidence_widgets={'Plan details':self.detail,'Conflicts':self.reasons,'Draft':self.output,'Last Apply':self.apply_output}
        self.evidence_bar=FlowBar(body)
        self.evidence_buttons={}
        for name in self.evidence_widgets:
            self.evidence_buttons[name]=self.evidence_bar.add(ttk.Radiobutton(self.evidence_bar,text=name,
                value=name,variable=self.evidence_view,command=self.arrange_layout))
        self.tree.bind('<Return>',lambda _e:(self.show_evidence('Plan details'),'break')[1])
        self.tree.bind('<Double-Button-1>',lambda _e:self.show_evidence('Plan details'),add='+')
        self.body=body
        self.stack_order=list(body.pack_slaves())
        self.stack_options={w:w.pack_info() for w in self.stack_order}
        self.workspace_order=[notice,bar,label,holder,actions,build,apply_bar,self.evidence_bar]
        self.arrange_layout()
        self.show_apply_notice()
        self.bind('<Destroy>',self.closed,add='+');self.controls()

    write = staticmethod(HorizonPreviewPane.write)
    available = HorizonPreviewPane.available

    def show_evidence(self, name):
        """Select a full evidence view; does not build, apply, acknowledge or resend."""
        if name not in self.evidence_widgets:return
        self.evidence_view.set(name);self.arrange_layout()

    def review_conflicts(self):
        """Reveal full reasons for deliberate reading; never acknowledge or submit."""
        if not self.choices:return
        self.show_evidence('Conflicts')
        self.reasons.focus_set()
        self.scroll.reveal(self.reasons)

    def arrange_layout(self):
        """Reuse the same widgets in an open workspace or the retained stacked view."""
        mode=self.layout_mode.get()
        if mode not in ('Workspace','Stacked'):mode='Workspace';self.layout_mode.set(mode)
        self.app.horizon_review_layout=mode  # Presentation only; current panel session.
        focused=self.focus_get()
        for widget in self.body.pack_slaves():widget.pack_forget()
        self.tree.configure(height=5 if mode=='Workspace' else 7)
        for name,widget in self.evidence_widgets.items():
            widget.configure(height=8 if mode=='Workspace' else {'Plan details':4,'Conflicts':4,'Draft':8,'Last Apply':5}[name])
        if mode=='Stacked':
            for widget in self.stack_order:widget.pack(**self.stack_options[widget])
            return
        for widget in self.workspace_order:
            widget.pack(**self.stack_options.get(widget,dict(fill='x',padx=8,pady=4)))
        name=self.evidence_view.get()
        self.evidence_widgets[name].master.pack(fill='x',padx=8,pady=4)
        if name=='Conflicts':self.ack_holder.pack(fill='x',padx=8)
        if name=='Draft':self.copy_button.pack(anchor='w',padx=8,pady=6)
        if focused and any(str(focused).startswith(str(widget.master)+'.') for key,widget in self.evidence_widgets.items() if key!=name):
            self.evidence_buttons[name].focus_set()

    def select_all(self, event=None):
        self.selection_anchor = None
        self.tree.selection_set(self.tree.get_children());self.select();return 'break'

    def navigate_rows(self, event):
        """Flat comparison rows: keyboard selection never chooses or submits plans."""
        rows = self.tree.get_children()
        if not rows:return 'break'
        focused = self.tree.focus()
        index = rows.index(focused) if focused in rows else 0
        target = (0 if event.keysym=='Home' else len(rows)-1 if event.keysym=='End'
                  else max(0,min(len(rows)-1,index+(1 if event.keysym=='Down' else -1))))
        if event.state & 1:
            if self.selection_anchor not in rows:self.selection_anchor=rows[index]
            start,end=sorted((rows.index(self.selection_anchor),target))
            selected=rows[start:end+1]
        else:
            self.selection_anchor=rows[target];selected=(rows[target],)
        self.tree.focus(rows[target]);self.tree.selection_set(selected);self.tree.see(rows[target])
        self.select();return 'break'

    def select(self):
        selected=self.tree.selection()
        focused=self.tree.focus()
        if self.choices and selected:
            item=focused if focused in selected else selected[0]
            self.write(self.detail,entry_detail_text(self.choices.rows[int(item)]))

    def open_activity(self):
        """Navigate existing request-level evidence without resending or resolving uncertainty."""
        notice=getattr(self.app,'horizon_publication_notice',None) or {}
        identity=notice.get('identity') or {}
        callback=getattr(self.app,'show_activity_request',None)
        if not callable(callback) or not identity.get('client_id') or not identity.get('request_id'):
            self.status.set('Exact request identity or Activity is unavailable. Copy apply evidence; no request resent.')
            return
        result=callback(copy.deepcopy(identity))
        self.status.set(result['message']+' Last Apply status is unchanged; this only inspects request-level evidence.')

    def choose(self, include):
        if not self.choices or self.stale or self.client.pending:return
        selected=[int(i) for i in self.tree.selection()]
        if not selected:self.status.set('Select one or more rows first. No choice changed.');return
        self.choices.choose(selected,include)
        for i in selected:self.tree.set(str(i),'choice',self.choices.actions[i])
        self.changed()

    def clear_choices(self):
        if not self.choices or self.client.pending:return
        self.choices.actions=[None]*len(self.choices.rows)
        for item in self.tree.get_children():self.tree.set(item,'choice','Choose…')
        for value in self.acknowledgements.values():value.set(False)
        self.changed()

    def changed(self):
        self.page=None;self.reviewed=None;self.write(self.output,'Choices or result-page size changed. Build a new read-only draft explicitly.')
        if self.stale:self.status.set('Choices are historical. Reload complete choices before building another draft.')
        elif self.choices:
            missing=sum(not value.get() for value in self.acknowledgements.values())
            self.status.set(f"{self.choices.actions.count(None)} rows still need an explicit choice; {missing} horizon(s) need conflict acknowledgement. Review conflicts, then build a read-only draft.")
        self.controls()

    def scope_changed(self):
        self.reviewed=None;self.stale=True;self.status.set('Scope changed. Existing choices are historical; Load complete choices to continue.');self.controls()

    def load(self):
        if self.client.pending:return
        if not self.available():self.status.set('Runtime unavailable or export stale. No request queued.');return
        self.reviewed=None
        self.request=('preview',self.scope.get());self.observed=observed_state_signature(self.app.state_cache or {});self.stale=False
        self.submit(f'PREVIEW_HORIZON_REFRESH({self.scope.get()},0,200)')

    def build(self, offset=0):
        if self.client.pending or not self.choices:return
        if self.stale or not self.available():self.status.set('Choices are stale or runtime unavailable. Reload explicitly; no request queued.');return
        try:
            manifest=self.choices.manifest({h for h,v in self.acknowledgements.items() if v.get()})
            limit=int(self.limit.get())
            self.request=('draft',manifest,offset,limit,self.page['draft_digest'] if self.page else None)
            self.show_evidence('Draft')
            self.submit(encode_preservation_draft_command(manifest,offset=offset,limit=limit))
        except (ValueError,TypeError) as error:self.status.set(str(error));self.request=None;self.controls()

    def submit(self, command):
        try:
            record=self.client.start(command)
            if self.request[0]=='apply':
                self.apply_identity=extract_request_identity(record)
                self.apply_notice('pending','Waiting for the exact receipt. Memory may change; no automatic resend.')
                self.status.set('Apply submitted. Closing this window does not cancel it.')
            else:self.status.set('Waiting for this read-only request’s exact receipt. No changes are applied.')
        except Exception as error:
            if self.request and self.request[0]=='apply':
                self.apply_notice('uncertain',f'Submission unconfirmed ({type(error).__name__}). Inspect Activity before another action.')
            self.client.pending=None;self.request=None;self.stale=True
            self.status.set(f'Submission unconfirmed ({type(error).__name__}). No automatic resend; inspect Activity or reload explicitly.')
        self.controls()

    def apply(self):
        if self.client.pending or not self.reviewed:return
        if (self.stale or not self.available()
                or self.observed!=observed_state_signature(self.app.state_cache or {})):
            self.stale=True;self.reviewed=None
            self.status.set('Draft is stale or runtime unavailable. Reload choices; no Apply queued.');self.controls();return
        try:
            manifest=self.choices.manifest({h for h,v in self.acknowledgements.items() if v.get()})
            if manifest!=self.reviewed['manifest']:raise ValueError('Choices changed; build another draft.')
            candidate=reviewed_publication(self.choices,manifest,self.reviewed['draft'])
        except (ValueError,TypeError,KeyError) as error:
            self.reviewed=None;self.status.set(str(error));self.controls();return
        self.reviewed=None;self.apply_identity=None
        self.request=('apply',candidate)
        self.show_evidence('Last Apply')
        self.apply_notice('pending','Preparing explicit Apply. No automatic retry.')
        self.submit(candidate['command'])

    def apply_notice(self, state, message, receipt=None):
        self.app.horizon_publication_notice=dict(state=state,message=message,
            identity=copy.deepcopy(self.apply_identity),receipt=copy.deepcopy(receipt))
        self.show_apply_notice()

    def show_apply_notice(self):
        notice=getattr(self.app,'horizon_publication_notice',None)
        if not notice:
            text='No Apply submitted here. Publication changes memory only; use SAVE_TASKS in Commands to save it. '
            text+='Legacy synchronization can later replace these plans; preserve mode stops automatic hierarchy refresh.'
        else:
            identity=notice.get('identity') or {}
            text=f"Last Apply · {notice['state'].upper()}\n{notice['message']}\nRequest: {identity.get('request_id') or 'unknown'}"
            text+=f" · Client: {identity.get('client_id') or 'unknown'}\nHistorical receipt; current memory may differ. No automatic retry."
            if notice.get('receipt'):
                detail=json.dumps(notice['receipt'],ensure_ascii=False,indent=2)
                text+='\n'+detail[:24000]
                if len(detail)>24000:text+='\nDisplay shortened; Copy apply evidence retains the complete receipt.'
        try:self.write(self.apply_output,text)
        except tk.TclError:pass  # Destroy callbacks can run after the text child is gone.

    def copy_apply(self):
        notice=getattr(self.app,'horizon_publication_notice',None)
        if notice:self.clipboard_clear();self.clipboard_append(json.dumps(notice,ensure_ascii=False,indent=2))

    def page_step(self, direction):
        if self.page and not self.stale:self.build(max(0,self.page['offset']+direction*self.page['limit']))

    def render_choices(self, page):
        fresh=HorizonDraftChoices(page)
        same=self.choices is not None and self.choices.preview==page
        old_ack={h:v.get() for h,v in self.acknowledgements.items()} if same else {}
        if same:fresh.actions=list(self.choices.actions)
        self.choices=fresh;self.page=None;self.reviewed=None;self.tree.delete(*self.tree.get_children())
        for i,row in enumerate(fresh.rows):self.tree.insert('','end',iid=str(i),values=(
            ' '.join(row['text'].split())[:160],fresh.actions[i] or 'Choose…',row['horizon']+' / '+row['kind']))
        for widget in self.ack_widgets:widget.destroy()
        self.ack_widgets=[];self.acknowledgements={};lines=[]
        for horizon,review in page['preservation_review']['horizons'].items():
            reasons=review['reasons'];s=page['summaries'][horizon]
            lines.append(f"{horizon.title()}: {s['current_count']} current + {s['incoming_candidates']} incoming; cap {s['cap']}; source omitted {s['incoming_omitted_by_cap']}.")
            lines.extend(PRESERVATION_REASONS[reason] for reason in reasons)
            if reasons:
                value=tk.BooleanVar(value=old_ack.get(horizon,False));self.acknowledgements[horizon]=value
                widget=ttk.Checkbutton(self.ack_holder,text=f'Reviewed {len(reasons)} reasons for {horizon}',variable=value,command=self.changed)
                widget.pack(anchor='w',pady=3);self.ack_widgets.append(widget)
        self.write(self.reasons,'\n'.join(lines)+'\nNo conflict detected is not proof of semantic consistency. Build and review a draft before Apply.')
        self.selection_anchor=None
        if fresh.rows:self.tree.focus('0');self.tree.selection_set('0');self.select()
        else:self.write(self.detail,'No current or incoming rows in this scope. An empty draft still applies nothing.')
        self.write(self.output,'No draft requested for this loaded snapshot. Nothing is applied.')
        self.show_evidence('Conflicts')
        self.status.set(('Same snapshot; explicit choices preserved. ' if same else 'Loaded a complete new snapshot; choices start unset. ')+
                        f'{len(fresh.rows)} rows. Review Conflicts before building. Enter on a row opens Plan details; full text stays in the runtime.')

    def tick(self):
        self._after=None
        if not self.active:return
        if self.observed is not None and (not self.available() or self.observed!=observed_state_signature(self.app.state_cache or {})):
            if not self.stale:self.status.set('Exported state or availability changed. Choices/results remain historical; reload explicitly.')
            self.stale=True
            self.reviewed=None
        receipt=self.client.poll() if self.client.pending else None
        if receipt is not None:
            try:
                if self.request[0]=='preview':
                    self.render_choices(preview_receipt(receipt,self.request[1],0,200))
                elif self.request[0]=='draft':
                    _,manifest,offset,limit,digest=self.request
                    self.page=draft_receipt(receipt,self.choices,manifest,offset,limit,digest)
                    self.reviewed=reviewed_publication(self.choices,manifest,self.page) if not self.stale else None
                    self.write(self.output,draft_display(self.page))
                    self.status.set('Historical read-only draft received. Nothing applied, saved or scheduled.')
                else:
                    outcome=publication_receipt(receipt,self.request[1],self.apply_identity)
                    result=outcome['result'];state=outcome['state']
                    message=('Applied in memory. Not saved; SAVE_TASKS is separate.' if state=='applied' else
                        'Reviewed state unchanged. No save performed.' if state=='unchanged' else
                        'Rejected before publication: '+result.get('reason','inspect receipt') if state=='rejected' else
                        'Effect uncertain: '+result.get('reason','inspect state and Activity'))
                    if result.get('refresh_warning'):message+=' Pinned display refresh warning: '+str(result['refresh_warning'])
                    self.apply_notice(state,message,receipt);self.stale=True;self.reviewed=None
                    self.status.set(message+' Reload choices before another Apply.')
                if self.stale and self.request[0]!='apply':self.status.set(self.status.get()+' State changed while waiting; reload choices before another request.')
            except (ValueError,TypeError,KeyError) as error:
                if self.request and self.request[0]=='apply':self.apply_notice('uncertain',str(error)+' Inspect Activity and memory; do not blindly retry.',receipt)
                self.status.set(str(error)+' Existing rows/results remain historical. Reload explicitly; no automatic retry.');self.stale=True
                self.reviewed=None
            self.request=None
        self.controls();self._after=self.after(300 if self.client.pending else 1000,self.tick)

    def controls(self):
        pending=bool(self.client.pending);usable=bool(self.choices) and not self.stale and not pending
        missing=sum(not value.get() for value in self.acknowledgements.values())
        self.review_button.configure(text=f'Review conflicts ({missing} pending)' if missing else 'Review conflicts',
            state='normal' if self.choices else 'disabled')
        self.scope_box.configure(state='disabled' if pending else 'readonly');self.limit_box.configure(state='disabled' if pending else 'readonly')
        self.load_button.configure(state='disabled' if pending else 'normal')
        for button in [self.select_all_button,self.keep_button,self.remove_button,self.clear_button,*self.ack_widgets]:
            button.configure(state='normal' if usable else 'disabled')
        ready=False
        if usable:
            try:self.choices.manifest({h for h,v in self.acknowledgements.items() if v.get()});ready=True
            except ValueError:pass
        self.build_button.configure(state='normal' if ready else 'disabled')
        self.previous.configure(state='normal' if usable and self.page and self.page['offset']>0 else 'disabled')
        self.next.configure(state='normal' if usable and self.page and self.page['omitted_after']>0 else 'disabled')
        self.copy_button.configure(state='normal' if self.page else 'disabled')
        self.apply_button.configure(state='normal' if usable and self.reviewed and self.available() else 'disabled')
        self.copy_apply_button.configure(state='normal' if getattr(self.app,'horizon_publication_notice',None) else 'disabled')
        identity=(getattr(self.app,'horizon_publication_notice',None) or {}).get('identity') or {}
        self.activity_button.configure(state='normal' if identity.get('client_id') and identity.get('request_id')
            and callable(getattr(self.app,'show_activity_request',None)) else 'disabled')

    def copy_result(self):
        if self.page:self.clipboard_clear();self.clipboard_append(json.dumps(self.page,ensure_ascii=False,indent=2))

    def set_active(self, active):
        self.active=active
        if self._after is not None:self.after_cancel(self._after);self._after=None
        if not active:
            if self.request and self.request[0]=='apply':
                self.apply_notice('uncertain','Viewer closed while waiting. Submitted work was not cancelled; inspect Activity and memory.')
            self.client.pending=None;self.request=None;self.reviewed=None
        if active:self.tick()

    def closed(self,event):
        if event.widget is self:self.set_active(False)


def open_horizon_draft(app, scope='all'):
    window=getattr(app,'horizon_draft_window',None)
    if window is not None and window.winfo_exists():window.deiconify();window.lift();return window.pane
    window=tk.Toplevel(app);app.horizon_draft_window=window;window.title('Horizon plans — review and apply')
    window.pane=HorizonDraftPane(window,app,scope);window.pane.pack(fill='both',expand=True)
    fit_popout_window(window,980,800);window.bind('<Escape>',lambda _e:window.destroy());window.pane.set_active(True)
    return window.pane
