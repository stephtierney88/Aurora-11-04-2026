"""Shared composer route controls over existing settings, auth and delivery owners."""
import tkinter as tk
from tkinter import ttk

from aurora_message_routes import message_route_intent
from aurora_panel_layout import FlowBar, bind_label_wrap

LABELS = {'default':'Use runtime default', 'api_key':'API', 'openai_chatgpt':'Subscription'}


def route_view(selection, state, *, fresh=False):
    """Bounded presentation/gates from exported state; never inspect credentials."""
    if selection not in LABELS:
        raise ValueError('Choose runtime default, API or Subscription.')
    state = state or {}
    modes, io, work = (state.get(k) or {} for k in ('modes','conversation_io','work'))
    default = modes.get('auth', 'unknown')
    default_label = LABELS.get(default, {'auto':'Auto (Advanced)', 'codex_oauth':'Codex OAuth (Advanced)'}.get(default,'unknown'))
    active = bool(((state.get('processes') or {}).get('runtime') or {}).get('active'))
    current = bool(fresh and active)
    durable = modes.get('input_recovery') == 'durable'
    authorized = (state.get('security') or {}).get('authorized') is True
    locks = state.get('locks') or {}
    busy = bool((work.get('model_io') or {}).get('busy') or (work.get('model_turns') or {}).get('active_scopes'))
    queued = io.get('queued_input_count')
    setup_ok = bool(current and not durable and not modes.get('live') and not busy and queued == 0
                    and not locks.get('execution') and authorized)
    reason = ''
    if selection != 'default':
        if not current:reason = 'Start or refresh the runtime before sending with a selected route.'
        elif not durable:reason = 'Enable saved routing below before sending with API or Subscription.'
        elif not authorized:reason = 'Operator access is locked. Authorize in Advanced settings first.'
        elif locks.get('auth') and selection != default:reason = 'The runtime auth lock prevents this route override.'
        elif selection == 'api_key' and io.get('api_key_configured') is False:reason = 'No API key is configured in this runtime. Configure it, then refresh.'
    selected = (f'Runtime default: {default_label} · chosen at dispatch' if selection == 'default'
                else f'{LABELS[selection]} selected · message override')
    key = io.get('api_key_configured') if current else None
    connection = 'API key: '+('configured' if key is True else 'not configured' if key is False else 'unknown')
    connection += ' · Subscription: inspect Accounts · Access and limits not checked'
    setup = ('Saved routing enabled for this runtime session.' if durable and current else
             'Saved routing stores message text locally; no automatic replay. Pause and empty the queue to enable it.')
    if not current:setup = 'Runtime state unavailable or stale. Refresh before changing saved routing.'
    return dict(selection=selection, selected=selected, connection=connection, reason=reason,
                setup=setup, setup_enabled=setup_ok, explicit_allowed=not reason,
                inference='Inference enabled' if modes.get('live') and current else 'Inference paused' if current else 'Inference state unknown')


def route_for_send(selection, state, *, fresh=False):
    view = route_view(selection, state, fresh=fresh)
    if view['reason']:
        raise ValueError(view['reason'])
    return None if selection == 'default' else message_route_intent(selection)


class MessageRouteControls(ttk.Frame):
    """Main/popout share selection; changing it neither sends nor changes defaults."""
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        if not hasattr(app, 'conversation_route_var'):
            app.conversation_route_var = tk.StringVar(app, value='default')
        if not hasattr(app, 'conversation_route_notice'):
            app.conversation_route_notice = tk.StringVar(app, value='')
        self.selection = app.conversation_route_var
        self.selected, self.connection, self.setup, self.blocked = (tk.StringVar(self) for _ in range(4))
        ttk.Label(self, text='Billing for new messages', style='CardTitle.TLabel').pack(anchor='w')
        bar = self.choices = FlowBar(self);bar.pack(fill='x', pady=(3,3))
        style=ttk.Style(self)
        style.configure('MessageRoute.TRadiobutton', padding=(9,5))
        style.map('MessageRoute.TRadiobutton', background=[('selected','#245778')], foreground=[('selected','#ffffff')])
        self.buttons = {}
        for mode,label in LABELS.items():
            button=ttk.Radiobutton(bar,text=label,variable=self.selection,value=mode,style='MessageRoute.TRadiobutton',takefocus=True)
            bar.add(button);self.buttons[mode]=button
            button.bind('<Return>',lambda event,b=button:(b.invoke(),'break')[1])
        for variable in (self.selected,self.connection,self.blocked):
            label=ttk.Label(self,textvariable=variable,style='Muted.TLabel');label.pack(fill='x');bind_label_wrap(label)
        actions=self.actions=FlowBar(self);actions.pack(fill='x',pady=(4,2))
        self.enable=actions.add(ttk.Button(actions,text='Enable saved routing',command=self.enable_saved_routing))
        self.accounts=actions.add(ttk.Button(actions,text='Sign in / accounts…',command=self.open_accounts))
        self.advanced=actions.add(ttk.Button(actions,text='Advanced routes…',command=lambda:app.show_tab('Switchboard')))
        for variable in (self.setup,app.conversation_route_notice):
            label=ttk.Label(self,textvariable=variable,style='Muted.TLabel');label.pack(fill='x');bind_label_wrap(label)
        self.trace = self.selection.trace_add('write',lambda *_:self.refresh())
        self.bind('<Destroy>',self._destroyed,add='+')
        self.refresh()

    def _destroyed(self,event):
        if event.widget is self:
            self.selection.trace_remove('write',self.trace)

    def context(self):
        getter=getattr(self.app,'conversation_route_context',None)
        return getter() if callable(getter) else ({},False)

    def refresh(self):
        state,fresh=self.context()
        view=route_view(self.selection.get(),state,fresh=fresh)
        self.selected.set(view['selected']+' · '+view['inference'])
        self.connection.set(view['connection'])
        self.blocked.set(view['reason'] or 'Selection keeps drafts and leaves existing queued messages unchanged.')
        self.setup.set(view['setup'])
        pending=getattr(self.app,'settings_transaction_pending',None)
        self.enable.state(['!disabled'] if view['setup_enabled'] and pending is None else ['disabled'])

    def open_accounts(self):
        # Existing connection UI; selection and inference remain separate.
        from aurora_chatgpt_panel import ChatGPTConnection
        return ChatGPTConnection.open(self.app)

    def enable_saved_routing(self):
        state,fresh=self.context()
        if not route_view(self.selection.get(),state,fresh=fresh)['setup_enabled']:
            self.app.conversation_route_notice.set('Pause inference, empty the input queue and refresh before enabling saved routing.')
            return
        self.app.conversation_route_notice.set('Requesting saved routing; waiting for an exact settings receipt.')
        def completed(result):
            transaction=result.get('transaction') or {}
            ok=not result.get('error') and transaction.get('status') in {'applied','applied_noop'}
            self.app.conversation_route_notice.set('Saved routing confirmed. Refreshing effective state; your draft is unchanged.' if ok else
                'Saved routing was not confirmed. Inspect settings receipts before retrying. '+str(result.get('error') or transaction.get('status') or result.get('outer_status') or 'Unknown outcome.'))
        record=self.app._submit_settings_transaction('apply',changes=[{'key':'conversation.input_recovery','value':'durable'}],
            activity_label='saved message routing',inline_results=True,result_callback=completed)
        if record is None:
            status=getattr(self.app,'settings_transaction_status_var',None)
            self.app.conversation_route_notice.set(status.get() if status is not None else 'Settings request was not queued. Refresh and inspect settings.')
        self.refresh()
