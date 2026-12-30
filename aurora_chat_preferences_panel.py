"""Explicit versioned Chat preference drafts over the existing receipt authority."""
from copy import deepcopy
import json
import tkinter as tk
from tkinter import ttk
import uuid

from aurora_chat_settings import KEYS, SCHEMA, RECEIPT_SCHEMA, digest, normalized_overrides
from aurora_settings_registry import resolve_setting_definition
from aurora_panel_layout import FlowBar,bind_label_wrap

ROUTES={'API':'api_key','Subscription':'openai_chatgpt','Advanced: auto':'auto','Advanced: codex_oauth':'codex_oauth'}
ORDER=('auth.mode','model.text','model.transport','inference.reasoning_effort','inference.verbosity',
       'inference.temperature','inference.service_tier','auth.subscription_policy','model.vision','model.reasoning')


class ChatPreferencesPane(ttk.Frame):
    def __init__(self,parent,host):
        super().__init__(parent);self.host=host;self.key=None;self.states={};self.loading=False;self.fields={}
        self.status=tk.StringVar(value='Select a Chat, then Load saved preferences.')
        bar=FlowBar(self);bar.pack(fill='x',pady=5)
        self.load_button=bar.add(ttk.Button(bar,text='Load saved preferences',command=self.load))
        self.reset_button=bar.add(ttk.Button(bar,text='Use saved values',command=self.use_saved))
        self.review_button=bar.add(ttk.Button(bar,text='Review draft',command=self.review))
        self.save_button=bar.add(ttk.Button(bar,text='Save reviewed',command=self.save))
        self.inspect_button=bar.add(ttk.Button(bar,text='Inspect prior save',command=self.inspect_save))
        label=ttk.Label(self,textvariable=self.status,justify='left');label.pack(fill='x');bind_label_wrap(label)
        hint=ttk.Label(self,text='Checked = Chat override in this draft; unchecked = Inherit. Save applies it to future inputs. Message overrides remain separate. No sign-in, inference or billing fallback occurs here.',justify='left',style='Muted.TLabel')
        hint.pack(fill='x',pady=5);bind_label_wrap(hint)
        form=ttk.Frame(self);form.pack(fill='x');form.columnconfigure(2,weight=1)
        assert set(ORDER)==KEYS
        for i,key in enumerate(ORDER):
            definition=resolve_setting_definition(key)
            ttk.Label(form,text='Route' if key=='auth.mode' else definition.title).grid(row=i,column=0,sticky='w',padx=3,pady=3)
            enabled=tk.BooleanVar();value=tk.StringVar()
            check=ttk.Checkbutton(form,text='Override',variable=enabled);check.grid(row=i,column=1,sticky='w',padx=3)
            choices=tuple(ROUTES) if key=='auth.mode' else definition.allowed_values
            if key in ('model.text','model.vision','model.reasoning'):
                # Preserve editable custom names and offer the full host catalogue.
                choices=tuple(getattr(self.host.app,'current_model_choices',()) or
                              ('gpt-6.1-sol','gpt-6.3-astra','gpt-6-astra'))
            widget=ttk.Combobox(form,textvariable=value,values=choices,width=24) if choices else ttk.Entry(form,textvariable=value,width=24)
            widget.grid(row=i,column=2,sticky='ew',padx=3)
            self.fields[key]=(enabled,value,widget,check)
            enabled.trace_add('write',self.edited);value.trace_add('write',self.edited)
        box=ttk.Frame(self);box.pack(fill='both',expand=True,pady=5)
        self.output=tk.Text(box,width=42,height=15,wrap='word',state='disabled',takefocus=True,bg='#101b2d',fg='#dce6f7')
        self.output.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(box,command=self.output.yview);scroll.pack(side='right',fill='y');self.output.configure(yscrollcommand=scroll.set)
        self.output.bind('<Tab>',lambda e:host.advance(e,False));self.output.bind('<Shift-Tab>',lambda e:host.advance(e,True))
        self.render()

    def view(self,key=None):
        return self.states.setdefault(key or self.key,dict(base=None,owner=None,draft=None,reviewed=None,plan=None,attempt=None,receipt=None,notice=''))

    def current(self):
        owner=self.host.owner or {}
        return bool(self.key and owner.get('owner_id') and self.view()['owner']==(owner.get('session_id'),owner.get('owner_id')))

    def scope(self,key=None):
        return dict(session_id=self.host.owner['session_id'],owner_id=self.host.owner['owner_id'],chat_id=(key or self.key)[1])

    def switch(self):
        owner=self.host.owner or {};chat=self.host.selected
        key=(owner.get('catalog_id'),chat) if owner.get('catalog_id') and chat in self.host.rows else None
        if key!=self.key:self.key=key;self.render(form=True)
        else:self.render()

    def raw(self):return {key:(enabled.get(),value.get()) for key,(enabled,value,_,_) in self.fields.items()}

    def candidate(self):
        return normalized_overrides({key:ROUTES.get(value,value) if key=='auth.mode' else value
            for key,(enabled,value) in self.view()['draft'].items() if enabled})

    def edited(self,*_):
        if self.loading or not self.key:return
        state=self.view();state['draft']=self.raw();state['reviewed']=None
        state['notice']='Unsaved draft. Review before Save; other fields are preserved.';self.render()

    def controls(self):
        state=self.view() if self.key else {};idle=not self.host.pending
        bound=bool(self.key and self.host.owner and self.host.owner.get('owner_id'))
        ready=bool(self.current() and state.get('base') and state['base']['status']=='confirmed' and not state.get('attempt'))
        for button,yes in ((self.load_button,bound and idle),(self.reset_button,ready and idle),
                (self.review_button,ready and idle),(self.save_button,ready and idle and state.get('reviewed') is not None),
                (self.inspect_button,bound and idle and state.get('attempt'))):
            button.configure(state='normal' if yes else 'disabled')
        for enabled,_,widget,check in self.fields.values():
            check.configure(state='normal' if bound else 'disabled')
            widget.configure(state=('normal' if enabled.get() else 'disabled') if bound else 'disabled')
        if self.host.rows.get(self.host.selected,{}).get('managed_reviewer'):
            self.review_button.configure(state='disabled')
            self.save_button.configure(state='disabled')
            for _,_,widget,check in self.fields.values():
                check.configure(state='disabled')
                widget.configure(state='disabled')

    def load(self,key=None):
        key=key or self.key
        if not key or self.host.pending or not self.host.owner:return
        self.host.submit('preferences',_scope=self.scope(key),_callback=self.receive,_key=key,chat_id=key[1])

    def use_saved(self):
        if not self.current() or not self.view()['base'] or self.view()['attempt']:return
        state=self.view();values=state['base']['overrides']
        state['draft']={k:(k in values,next((label for label,v in ROUTES.items() if v==values[k]),str(values[k])) if k=='auth.mode' and k in values else str(values.get(k,''))) for k in ORDER}
        state['reviewed']=None;state['notice']='Saved values copied into draft. No save performed.';self.render(form=True)

    def review(self):
        state=self.view()
        if not self.current() or not state['base'] or state['base']['status']!='confirmed' or state['attempt'] or self.host.pending:return
        try:state['reviewed']=self.candidate();state['notice']='Draft reviewed locally against the loaded revision. Save performs the authoritative version check.'
        except ValueError as error:state['reviewed']=None;state['notice']='Invalid draft: '+str(error)
        self.render()

    def save(self):
        state=self.view()
        if not self.current() or self.host.pending or state['attempt'] or state['reviewed'] is None:return
        if state['reviewed']!=self.candidate():state['reviewed']=None;self.render();return
        state['attempt']=dict(chat_id=self.key[1],overrides=deepcopy(state['reviewed']),version=state['base']['version'],request_id='gui-pref-'+uuid.uuid4().hex)
        state['reviewed']=None;state['notice']='Save submitted; awaiting exact receipt.'
        if not self.host.submit('save_preferences',_scope=self.scope(),_callback=self.receive,_key=self.key,**state['attempt']):
            state['notice']='Save submission unconfirmed. Refresh status and Inspect prior save before another Save.'
        self.render()

    def inspect_save(self):
        if self.key and self.view()['attempt'] and not self.host.pending and self.host.owner:
            self.host.submit('inspect_preferences_save',_scope=self.scope(),_callback=self.receive,_key=self.key,**self.view()['attempt'])

    def confirm(self,state,receipt,key,fields):
        intent=dict(schema=SCHEMA,catalog_id=key[0],chat_id=key[1],expected_version=fields['version'],overrides=fields['overrides'],restores_version=None)
        if (not isinstance(receipt,dict) or receipt.get('schema')!=RECEIPT_SCHEMA or receipt.get('status')!='settings_saved'
                or receipt.get('terminal') is not True or receipt.get('runtime_activation') is not False
                or receipt.get('catalog_id')!=key[0] or receipt.get('chat_id')!=key[1]
                or receipt.get('request_id')!=fields['request_id'] or receipt.get('before_version')!=fields['version']
                or receipt.get('command_digest')!=digest(intent)):
            raise ValueError('Preference save receipt does not match the submitted intent.')
        state.update(receipt=deepcopy(receipt),attempt=None,reviewed=None,base=None,plan=None,
                     notice='Exact save receipt confirmed. Loading current saved values; your draft is retained.')

    def receive(self,request,value):
        key=request['key'];state=self.view(key);action=request['action'];fields=request['fields']
        if action=='preferences':
            if (value.get('catalog_id')!=key[0] or value.get('chat_id')!=key[1] or value.get('status') not in ('confirmed','uncertain')
                    or type(value.get('revision')) is not int or not isinstance(value.get('version'),str)):
                raise ValueError('Preference readback does not match this Chat.')
            normalized_overrides(value['overrides'])
            state.update(base=deepcopy(value),owner=(request['scope']['session_id'],request['scope']['owner_id']),reviewed=None,plan=None)
            if state['draft'] is None:
                state['draft']={k:(k in value['overrides'],next((label for label,v in ROUTES.items() if v==value['overrides'][k]),str(value['overrides'][k])) if k=='auth.mode' and k in value['overrides'] else str(value['overrides'].get(k,''))) for k in ORDER}
            state['notice']='Saved preferences loaded. Existing draft retained; Use saved values explicitly discards it.'
            if value['status']=='confirmed':
                self.host.submit('plan',_scope=request['scope'],_callback=self.receive,_key=key,chat_id=key[1],request_overrides={})
            else:state['notice']='Saved preferences are uncertain. Inspect prior save if present; no new Save or fallback plan is enabled.'
        elif action=='plan':
            plan=value.get('plan',{})
            if plan.get('catalog_id')!=key[0] or plan.get('chat_id')!=key[1] or not state['base'] or plan.get('settings_version')!=state['base']['version']:
                raise ValueError('Preferences changed while reading their effective plan. Load saved again.')
            state['plan']=deepcopy(plan)
        elif action=='save_preferences':
            self.confirm(state,value.get('receipt') or value.get('terminal_receipt'),key,fields);self.load(key)
        else:
            if any(value.get(k)!=v for k,v in (('catalog_id',key[0]),('chat_id',key[1]),('request_id',fields['request_id']),('read_only',True))):
                raise ValueError('Prior-save inspection identity mismatch.')
            status=value.get('save_status')
            if status=='confirmed':self.confirm(state,value['receipt'],key,fields);self.load(key)
            elif status=='not_admitted':
                state.update(attempt=None,reviewed=None,notice='Prior save was not admitted. Load saved, review, then explicitly Save again.');self.load(key)
            else:state['notice']='Prior save remains '+str(status)+'. New saves stay blocked; no automatic retry.'
        if self.key==key:self.render(form=action=='preferences')

    def failed(self,request):
        if request.get('callback')!=self.receive:return
        state=self.view(request['key']);state['owner']=None;state['reviewed']=None;state['plan']=None
        state['notice']='Outcome unavailable/unconfirmed. Draft retained. Refresh status, then Inspect prior save if present; no automatic retry.'
        if self.key==request['key']:self.render()

    def render(self,form=False):
        state=self.view() if self.key else None
        if form:
            self.loading=True
            try:
                raw=state['draft'] if state and state['draft'] is not None else {}
                for k,(enabled,value,_,_) in self.fields.items():enabled.set(raw.get(k,(False,''))[0]);value.set(raw.get(k,(False,''))[1])
            finally:self.loading=False
        self.status.set(state['notice'] if state and state['notice'] else 'Select a Chat, then Load saved preferences.')
        lines=['Saved Chat preferences. Unchecked fields inherit; global settings and admitted inputs are unchanged.']
        if state and state['base']:
            base=state['base'];lines += [f"Saved revision {base['revision']} · {base['status']}",'Version: '+base['version']]
            if base.get('pending'):lines += ['Pending save IDs: '+', '.join(base['pending'])]
            if not self.current():lines.append('Historical snapshot: refresh controller and Load saved before saving.')
            for k in ORDER:
                effect=(state['plan'] or {}).get('effective',{}).get(k,{})
                lines += ['',k+' saved: '+json.dumps(base['overrides'].get(k,'Inherit')),
                    'Effective snapshot: '+str(effect.get('value','not inspected'))+' · '+str(effect.get('source','unknown'))]
            lines += ['','Account access / quota / model support: not checked.']
        if state and state['reviewed'] is not None:
            lines=['REVIEWED DRAFT — complete override set; missing keys inherit.',json.dumps(state['reviewed'],ensure_ascii=False,indent=2),'']+lines
        if state and state['receipt']:lines += ['','Last confirmed save receipt:',json.dumps(state['receipt'],indent=2)]
        if state and state['attempt']:lines += ['','Unresolved save intent (Inspect prior save):',json.dumps(state['attempt'],indent=2)]
        self.output.configure(state='normal');self.output.delete('1.0','end');self.output.insert('1.0','\n'.join(lines));self.output.configure(state='disabled');self.controls()
