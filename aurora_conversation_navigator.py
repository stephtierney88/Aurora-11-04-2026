"""Presentation-only conversation minimap, metadata controls and context estimates."""
from __future__ import annotations

import tkinter as tk
import time
import json
from aurora_message_policy import FACETS,SORTS,filter_rows,encode_policy,normalize_policy
from tkinter import ttk, font as tkfont

from aurora_conversation import (VIEW_MODES, conversation_text, estimate_model_windows,
                                 select_conversation_rows, resolve_conversation_source_row)
from aurora_panel_layout import FlowBar, ScrollablePane, FocusViewport, fit_popout_window, ui_scale, bind_settled_repaint
from aurora_history_controls import build_update_message_command
from aurora_conversation_cards import CARD_VIEWS, MISSING_VIEWS, card_preview, card_text
from aurora_control_plane import journal_offsets, wait_for_command_receipt

BG, CARD, TEXT, MUTED = "#0b1320", "#151f30", "#e1e9f5", "#a0b0c6"
BLUE, RED, GREEN, AMBER = "#77bbff", "#b86570", "#83d5b4", "#d8bb77"


class MessageEditor(tk.Toplevel):
    """One revision-checked mutation; show receipt truth without replaying on timeout."""
    def __init__(self, app, row, *, root, send):
        super().__init__(app)
        self.row, self.root_path, self.send = dict(row), root, send
        self.receipt, self._poll_after = None, None
        self.title("Aurora · Edit / pin message")
        scale = ui_scale(app)
        self.minsize(round(420*scale), round(330*scale))
        self.viewport = FocusViewport(self, background=BG, padding=14)
        self.viewport.pack(fill="both", expand=True)
        body = self.viewport.inner
        body.columnconfigure(0, weight=1)
        body.rowconfigure(2, weight=1)
        ttk.Label(body, text="Edit this retained message", font=("Segoe UI Semibold", 12)).grid(row=0, column=0, sticky="w")
        details = ttk.Label(body, text="Sent from " + (row.get("model") or row.get("created_by") or row.get("role", "unknown")) + " · " + (row.get("timestamp_iso") or row.get("timestamp", "")), wraplength=500)
        details.grid(row=1, column=0, sticky="ew", pady=8)
        details.bind("<Configure>", lambda e: details.configure(wraplength=max(100,e.width)))
        area = ttk.Frame(body)
        area.grid(row=2, column=0, sticky="nsew")
        self.text = tk.Text(area, wrap="word", bg=CARD, fg=TEXT, insertbackground=TEXT, width=30, height=8, padx=10, pady=10)
        scrollbar = ttk.Scrollbar(area, command=self.text.yview)
        self.text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.text.pack(fill="both", expand=True)
        self.text.insert("1.0", row["text"])
        self.pin = tk.BooleanVar(self, value=bool(row.get("pinned")))
        self.pin_control = ttk.Checkbutton(body, text="Pinned in retained context", variable=self.pin)
        self.pin_control.grid(row=3, column=0, sticky="w", pady=10)
        self.managed = row.get("exemption") not in {None, "", "None", "Pinned"}
        if self.managed:
            self.pin_control.state(["disabled"])
        self.status = tk.StringVar(self, value="Complete message text, including command sections hidden in the conversation. Editing does not execute those commands. Changes affect future context. Pins still follow configured budgets. Author is preserved; applying cancels stale model work.")
        status = ttk.Label(body, textvariable=self.status, wraplength=500)
        status.grid(row=4, column=0, sticky="ew", pady=6)
        status.bind("<Configure>", lambda e: status.configure(wraplength=max(100,e.width)))
        actions = FlowBar(body)
        actions.grid(row=5, column=0, sticky="ew", pady=8)
        self.apply_button = actions.add(ttk.Button(actions, text="Apply edit / pin", command=self.apply))
        self.close_button = actions.add(ttk.Button(actions, text="Close", command=self.destroy))
        self.bind("<Destroy>", self._closed, add="+")
        fit_popout_window(self, round(680*scale), round(560*scale), app)

    def _closed(self, event):
        if event.widget is self and self._poll_after is not None:
            self.after_cancel(self._poll_after)
            self._poll_after = None

    def apply(self):
        if self._poll_after is not None or self.receipt is not None:
            return
        try:
            command = build_update_message_command(self.row, self.text.get("1.0", "end-1c"),
                "keep" if self.managed else "on" if self.pin.get() else "off")
            self.offsets = journal_offsets(self.root_path)
            self.request = self.send(command)
            if not self.request.get("request_id"):
                raise ValueError("No request identity returned")
        except Exception as error:
            self.status.set(f"Submission unconfirmed: {error}. Draft kept; inspect history before retrying.")
            self.apply_button.state(["disabled"])
            return
        self.apply_button.state(["disabled"])
        self.text.configure(state="disabled")
        self.pin_control.state(["disabled"])
        self.status.set("Queued. Waiting for the runtime's edit receipt…")
        self.deadline = time.monotonic() + 20
        self._poll_after = self.after(200, self.poll)

    def poll(self):
        self._poll_after = None
        try:
            receipt = wait_for_command_receipt(self.root_path, self.request["request_id"],
                client_id=self.request.get("client_id", ""), offsets=self.offsets, timeout_seconds=0)
        except Exception as error:
            self.status.set(f"Receipt unavailable: {error}. Outcome unknown; inspect before retrying.")
            return
        if receipt.get("terminal"):
            self.receipt = receipt
            results = receipt.get("history_command_results", [])
            result = results[-1] if results else {}
            self.status.set("Applied. The conversation will refresh; reopen to make another change." if result.get("success") else
                "Not applied: " + str(result.get("reason") or receipt.get("reason") or receipt.get("status", "unknown")))
        elif time.monotonic() >= self.deadline:
            self.status.set("Receipt not received. Outcome unknown; inspect the conversation before retrying. No automatic retry.")
        else:
            self._poll_after = self.after(250, self.poll)


class MessagePolicyEditor(MessageEditor):
    """Separate revision-checked policy editor; existing text/pin editing stays available."""
    def __init__(self,app,row,*,root,send):
        tk.Toplevel.__init__(self,app)
        self.row,self.root_path,self.send=dict(row),root,send
        self.receipt,self._poll_after=None,None
        self.title('Aurora · Protection / inclusion / placement')
        scale=ui_scale(app)
        self.minsize(round(420*scale),round(320*scale))
        footer=ttk.Frame(self,padding=10);footer.pack(side='bottom',fill='x')
        self.status=tk.StringVar(self,value='Apply replaces this message’s overrides; {} restores inherited behavior. Original content/order/role stay unchanged.')
        label=ttk.Label(footer,textvariable=self.status,wraplength=620);label.pack(fill='x')
        label.bind('<Configure>',lambda e,widget=label:widget.configure(wraplength=max(200,e.width)))
        actions=FlowBar(footer);actions.pack(fill='x',pady=6)
        self.apply_button=actions.add(ttk.Button(actions,text='Apply message policy',command=self.apply))
        actions.add(ttk.Button(actions,text='Reset draft to inherited',command=self.reset_draft))
        actions.add(ttk.Button(actions,text='Close',command=self.destroy))
        scroll=ScrollablePane(self,background=BG,padding=14,fit_width=True);scroll.pack(fill='both',expand=True)
        body=scroll.inner;body.columnconfigure(1,weight=1)
        policy=row.get('context_policy') or {};readback=row.get('policy_readback') or {}
        mode=readback.get('mode','unknown')
        intro=ttk.Label(body,text=f'Effective runtime mode: {mode}. Legacy keeps saved overrides inactive. Enable context.message_policy=explicit in shared Advanced settings. Settings apply to future context; changes cancel stale model work.',wraplength=620)
        intro.grid(row=0,column=0,columnspan=2,sticky='ew',pady=(0,12))
        intro.bind('<Configure>',lambda e:intro.configure(wraplength=max(200,e.width)))
        self.fields={}
        choices={'inclusion':('inherit','always','exclude'),'placement':('chronological','prefix','tail')}
        labels=[('inclusion','Request inclusion'),('placement','Request placement'),('decay_minutes','Age expiry minutes (inherit / -1 off)'),
                ('importance','Importance (0–10)'),('relevance','Relevance (0–10)'),
                ('importance_weight','Expiry importance weight (0–10)'),('relevance_weight','Expiry relevance weight (0–10)')]
        labels += [('protect_'+kind,'Protect from '+kind) for kind in ('clear','delete','compaction','eviction')]
        for index,(key,label) in enumerate(labels,1):
            value=policy.get(key,'inherit' if key.startswith('protect_') or key=='decay_minutes' else choices[key][0] if key in choices else 0)
            if value is None:value='inherit'
            if type(value) is bool:value='yes' if value else 'no'
            variable=tk.StringVar(self,value=str(value));self.fields[key]=variable
            ttk.Label(body,text=label).grid(row=index,column=0,sticky='w',padx=(0,12),pady=5)
            options=choices.get(key,('inherit','yes','no') if key.startswith('protect_') else None)
            widget=ttk.Combobox(body,textvariable=variable,values=options,state='readonly',width=20) if options else ttk.Entry(body,textvariable=variable,width=20)
            widget.grid(row=index,column=1,sticky='ew',pady=5)
        text='Prefix = early request shelf after source attachments. Tail = after selected historical messages, before current input. Chronological keeps normal history placement. Always bypasses recent-message caps, not explicit omissions or request admission. Age expiry uses original time; -1 does not protect against clears, compaction or image eviction. Scores extend expiry by 1 + importance×weight/10 + relevance×weight/10. Weights default zero. Delete protection rejects explicit deletes/clears atomically. Managed Init/PinnedInfo keep their dedicated controls.'
        help_label=ttk.Label(body,text=text,wraplength=620)
        help_label.grid(row=len(labels)+1,column=0,columnspan=2,sticky='ew',pady=12)
        help_label.bind('<Configure>',lambda e:help_label.configure(wraplength=max(200,e.width)))
        ttk.Label(body,text='Current effective readback (snapshot):',wraplength=620).grid(row=len(labels)+2,column=0,columnspan=2,sticky='w')
        preview_frame=ttk.Frame(body)
        preview_frame.grid(row=len(labels)+3,column=0,columnspan=2,sticky='ew')
        preview=tk.Text(preview_frame,height=8,wrap='word',bg=CARD,fg=TEXT,width=30)
        preview_scroll=ttk.Scrollbar(preview_frame,command=preview.yview)
        preview.configure(yscrollcommand=preview_scroll.set)
        preview_scroll.pack(side='right',fill='y');preview.pack(fill='both',expand=True)
        preview.insert('1.0',json.dumps(readback,ensure_ascii=False,indent=2));preview.configure(state='disabled')
        self.bind('<Destroy>',self._closed,add='+')
        fit_popout_window(self,round(760*scale),round(800*scale),app)

    def reset_draft(self):
        for key,var in self.fields.items():
            var.set('inherit' if key.startswith('protect_') or key in {'decay_minutes','inclusion'} else 'chronological' if key=='placement' else '0')

    def apply(self):
        if self._poll_after is not None or self.receipt is not None:return
        try:
            values={}
            for key,var in self.fields.items():
                text=var.get().strip()
                if text=='inherit':continue
                if key.startswith('protect_'):values[key]=text=='yes'
                elif key in {'inclusion','placement'}:
                    if text!='chronological':values[key]=text
                else:
                    number=float(text)
                    if number or key=='decay_minutes':values[key]=number
            values=normalize_policy(values)
            command=f"SET_MESSAGE_POLICY({self.row['message_id']},{self.row['revision']},{encode_policy(values)})"
        except (ValueError,KeyError) as error:
            self.status.set('Invalid draft: '+str(error));return
        try:
            self.offsets=journal_offsets(self.root_path);self.request=self.send(command)
            if not self.request.get('request_id'):raise ValueError('No request identity returned')
        except Exception as error:
            self.status.set(f'Submission unconfirmed: {error}. Inspect before retrying.');self.apply_button.state(['disabled']);return
        self.apply_button.state(['disabled'])
        self.status.set('Queued; waiting for a policy receipt. Legacy mode keeps these overrides inactive.')
        self.deadline=time.monotonic()+20;self._poll_after=self.after(200,self.poll)


class ConversationNavigator(ttk.Frame):
    """Own one transcript and one mini viewer; detaching never duplicates the transcript."""
    def __init__(self, parent, *, preferences, mode, system, times, models, edits, on_change):
        super().__init__(parent)
        self.scale = ui_scale(self)
        self.px = lambda value: max(1, round(value * self.scale))
        self.map_font = tkfont.Font(self, family="Segoe UI", size=8)
        self.preferences, self.mode, self.system = preferences, mode, system
        self.times, self.models, self.edits, self.on_change = times, models, edits, on_change
        saved_card_view = preferences.get('conversation_card_view', 'Original')
        self.card_view = tk.StringVar(self, value=saved_card_view if saved_card_view in CARD_VIEWS else 'Original')
        saved_missing=preferences.get('conversation_card_missing_view','Next available')
        self.card_missing_view=tk.StringVar(self,value=saved_missing if saved_missing in MISSING_VIEWS else 'Next available')
        self.card_overrides = {}
        self.facet=tk.StringVar(self,value=preferences.get('conversation_facet','All'))
        self.sort=tk.StringVar(self,value=preferences.get('conversation_sort','Original order'))
        self.query=tk.StringVar(self,value='')
        if self.facet.get() not in FACETS:self.facet.set('All')
        if self.sort.get() not in SORTS:self.sort.set('Original order')
        self.metadata = tk.BooleanVar(self, value=preferences.get("conversation_metadata", True))
        self.send_feedback = tk.BooleanVar(self, value=preferences.get("conversation_send_feedback", True))
        self.legacy_popout = tk.BooleanVar(self, value=preferences.get("legacy_chat_popout", False))
        self.commands = tk.BooleanVar(self, value=preferences.get("conversation_commands", False))
        self.mini_mode = tk.StringVar(self, value=preferences.get("conversation_mini_mode", "Overview history"))
        self.mini_style = tk.StringVar(self, value=preferences.get("conversation_mini_style", "Readable text"))
        self.preview_font = tkfont.Font(self, family="Segoe UI", size=10)
        saved_budgets = preferences.get("conversation_model_budgets", {})
        self.budgets = dict(saved_budgets) if isinstance(saved_budgets, dict) else {}
        self.snapshot, self.rows, self.map_rows, self.line_ranges = {}, [], [], {}
        self.selected_message_id = None
        self.navigation_notice = ""
        self.popout = self.settings = self.mini = None
        self._draw_after = None
        self.side = preferences.get("conversation_mini_side", "right")
        if self.side not in {"left", "right"}:
            self.side = "right"
        self.collapsed = bool(preferences.get("conversation_mini_collapsed", False))
        self.rowconfigure(0, weight=1)
        self.columnconfigure(1, weight=1)
        self.main = ttk.Frame(self)
        self.main.grid(row=0, column=1, sticky="nsew")
        self._build_filters(self.main)
        transcript=self.transcript_frame=ttk.Frame(self.main);transcript.pack(fill='both',expand=True)
        self.text = tk.Text(transcript, bg=CARD, fg=TEXT, wrap="word", relief="flat", padx=14, pady=12,
                            height=4, width=20, font=("Segoe UI", 11), state="disabled")
        self.scrollbar = ttk.Scrollbar(transcript, command=self.text.yview)
        self.text.configure(yscrollcommand=self._scrolled)
        self.scrollbar.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self.text.tag_configure("user_role", foreground=BLUE, font=("Segoe UI Semibold", 11), spacing1=8)
        self.text.tag_configure("assistant_role", foreground=GREEN, font=("Segoe UI Semibold", 11), spacing1=8)
        self.text.bind("<Configure>", lambda _event: self.schedule_draw())
        bind_settled_repaint(self.text)
        self.text.bind("<Button-1>", self.select_message, add="+")
        self.text.bind('<KeyRelease>', self.select_keyboard_message, add='+')
        self.text.tag_configure("selected_message", background="#23364c")
        self.text.tag_configure('card_notice',foreground='#ff8989')
        self._revision = None
        self._build_mini(self)
        self.bind("<Destroy>", self._destroyed, add="+")

    def _build_filters(self,parent):
        self.filter_host=ttk.Frame(self.winfo_toplevel())
        self.filter_host.pack(in_=parent,fill='x')
        parent=self.filter_host
        strip=ttk.Frame(parent);strip.pack(fill='x')
        canvas=tk.Canvas(strip,height=self.px(34),bg=BG,highlightthickness=0)
        sx=ttk.Scrollbar(strip,orient='horizontal',command=canvas.xview)
        canvas.configure(xscrollcommand=sx.set);canvas.pack(fill='x');sx.pack(fill='x')
        inner=ttk.Frame(canvas);canvas.create_window(0,0,window=inner,anchor='nw')
        inner.bind('<Configure>',lambda _e:canvas.configure(scrollregion=canvas.bbox('all')))
        for name in FACETS:
            button=ttk.Radiobutton(inner,text=name,variable=self.facet,value=name,command=self.changed,style='Toolbutton')
            button.pack(side='left',padx=2)
            button.bind('<FocusIn>',lambda _e,b=button:canvas.xview_moveto(max(0,b.winfo_x()/max(1,inner.winfo_width()))))
        canvas.bind('<MouseWheel>',lambda e:canvas.xview_scroll(-1 if e.delta>0 else 1,'units'))
        tools=FlowBar(parent);tools.pack(fill='x',pady=3)
        tools.add(ttk.Label(tools,text='View sort'))
        sorter=ttk.Combobox(tools,textvariable=self.sort,values=SORTS,state='readonly',width=18);tools.add(sorter)
        sorter.bind('<<ComboboxSelected>>',lambda _e:self.changed())
        tools.add(ttk.Label(tools,text='Contains'))
        entry=ttk.Entry(tools,textvariable=self.query,width=18);tools.add(entry)
        entry.bind('<Return>',lambda _e:self.changed())
        tools.add(ttk.Button(tools,text='Filter',command=self.changed))
        tools.add(ttk.Button(tools,text='Clear / surrounding',command=self.show_surrounding))
        tools.add(ttk.Label(tools,text='Card display'))
        ttk.Style(self).map('CardView.TCombobox',fieldbackground=[('readonly','#18283c')],foreground=[('readonly','#e1e9f5')])
        cards=ttk.Combobox(tools,textvariable=self.card_view,values=CARD_VIEWS,state='readonly',width=18,style='CardView.TCombobox')
        tools.add(cards);cards.bind('<<ComboboxSelected>>',lambda _e:self.changed())
        tools.add(ttk.Label(tools,text='Missing field'))
        missing=ttk.Combobox(tools,textvariable=self.card_missing_view,values=tuple(MISSING_VIEWS),state='readonly',width=18,style='CardView.TCombobox')
        tools.add(missing);missing.bind('<<ComboboxSelected>>',lambda _e:self.changed())

    def move_filters(self, parent):
        self.filter_host.pack_forget()
        ancestor=parent
        while ancestor is not None and not hasattr(ancestor,'_aurora_scroll_owner'):ancestor=getattr(ancestor,'master',None)
        self.filter_host._aurora_scroll_owner=getattr(ancestor,'_aurora_scroll_owner',None)
        if parent is not None:
            options={'in_':parent,'fill':'x'}
            if parent is self.main:options['before']=self.transcript_frame
            self.filter_host.pack(**options)

    def set_workspace_mode(self, enabled):
        self.workspace_mode=bool(enabled)
        if self.popout is None:
            if enabled and not self.preferences.get('workspace_mini_visible',False):self.mini.grid_remove()
            else:self.mini.grid()
        self.schedule_draw()

    def show_surrounding(self):
        selected=self.selected_message();self.facet.set('All');self.sort.set('Original order');self.query.set('')
        if selected and selected.get('role') in {'system','developer'}:self.system.set(True)
        if selected and selected.get('role')=='command':self.commands.set(True)
        self.changed()
        if self.selected_message_id in self.line_ranges:self.text.see(self.line_ranges[self.selected_message_id][0])

    def _destroyed(self, event):
        if event.widget is self:
            if self.filter_host.winfo_exists():self.filter_host.destroy()
            if self._draw_after is not None:
                self.after_cancel(self._draw_after)
                self._draw_after = None
            for window in (self.popout, self.settings):
                if window is not None and window.winfo_exists():
                    window.destroy()

    def _scrolled(self, first, last):
        self.scrollbar.set(first, last)
        self.schedule_draw()

    def select_message(self, event):
        index = self.text.index(f"@{event.x},{event.y}")
        self.select_message_index(index)

    def select_keyboard_message(self, event):
        if event.keysym in {'Up','Down','Left','Right','Home','End','Prior','Next'}:
            self.select_message_index(self.text.index('insert'))

    def select_message_index(self, index):
        self.selected_message_id = next((key for key, (start, end) in self.line_ranges.items()
            if self.text.compare(start, "<=", index) and self.text.compare(index, "<=", end)), None)
        self.highlight_selection()

    def highlight_selection(self):
        self.text.tag_remove("selected_message", "1.0", "end")
        if self.selected_message_id in self.line_ranges:
            self.text.tag_add("selected_message", *self.line_ranges[self.selected_message_id])

    def selected_message(self):
        displayed = next((row for row in self.rows if row["message_id"] == self.selected_message_id), None)
        return resolve_conversation_source_row(self.snapshot, self.mode.get(), displayed)

    def select_snapshot_message(self, displayed, mode):
        """Accept a detached viewer selection only at the same current row revision."""
        self.selected_message_id = None
        source = resolve_conversation_source_row(self.snapshot, mode, displayed) if mode == self.mode.get() else None
        if source and sum(row['message_id'] == source['message_id'] for row in self.rows) == 1:
            self.selected_message_id = source['message_id']
        self.highlight_selection()
        return self.selected_message_id is not None

    def schedule_draw(self):
        if self._draw_after is None and self.winfo_exists():
            self._draw_after = self.after_idle(self.draw)

    def _build_mini(self, parent):
        if self.mini is not None:
            self.mini.destroy()
        self.mini = ttk.Frame(parent, padding=(4, 0))
        if parent is self:
            self.mini.grid(row=0, column=0 if self.side == "left" else 2,
                           sticky="nw" if self.collapsed and self.side == "left" else "nsew", padx=3)
            if getattr(self,'workspace_mode',False) and not self.preferences.get('workspace_mini_visible',False):self.mini.grid_remove()
        else:
            self.mini.pack(fill="both", expand=True)
        if self.collapsed:
            ttk.Button(self.mini, text="↓ Mini viewer" if self.side == "left" else "◀", width=13 if self.side == "left" else 3,
                       command=self.toggle_collapse).pack(anchor="n")
            self.canvas = None
            return
        header = ttk.Frame(self.mini)
        header.pack(fill="x")
        ttk.Label(header, text="Mini viewer", font=("Segoe UI Semibold", 10)).pack(side="left")
        ttk.Button(header, text="⚙", width=3, command=self.open_settings).pack(side="right")
        ttk.Button(header, text="↑" if self.side == "left" else "▶", width=3, command=self.toggle_collapse).pack(side="right")
        bar = FlowBar(self.mini)
        self.mini_actions = bar
        bar.pack(fill="x")
        for label, callback in (("Left", lambda: self.dock("left")), ("Right", lambda: self.dock("right")),
                                ("Pop out", self.detach)):
            bar.add(ttk.Button(bar, text=label, command=callback))
        # Reserve graph space before the optional explanatory footer when the
        # transcript is shortened by expanded controls or a small window.
        self.preview_shell = ttk.Frame(self.mini)
        self.preview_shell.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(self.preview_shell, width=self.px(280), height=self.px(48), bg=BG, highlightthickness=0, takefocus=True)
        self._preview_visible_ids = None
        self._preview_geometry = None
        self._preview_follow_main = True
        self.mini_scrollbar = ttk.Scrollbar(self.preview_shell, command=self._mini_scroll)
        self.mini_scrollbar.pack(side="right", fill="y")
        self.canvas.configure(yscrollcommand=self.mini_scrollbar.set)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _event: self.schedule_draw())
        self.canvas.bind("<Button-1>", self._click)
        self.canvas.bind("<Motion>", self._hover)
        self.canvas.bind("<MouseWheel>", self._mini_wheel)
        self.canvas.bind("<Home>", lambda _event: self.text.yview_moveto(0))
        self.canvas.bind("<End>", lambda _event: self.text.see("end"))
        self.canvas.bind("<Prior>", lambda _event: self.text.yview_scroll(-1, "pages"))
        self.canvas.bind("<Next>", lambda _event: self.text.yview_scroll(1, "pages"))
        self.hover = tk.StringVar(self, value="Click a message to jump. Hover for details.")
        self.mini_hover_label = tk.Label(self.mini, textvariable=self.hover, wraplength=self.px(230), height=2, anchor="w", justify="left",
                 bg=BG, fg=MUTED, font=("Segoe UI", 8))
        self.mini_hover_label.pack(fill="x", pady=3)
        self.mini_legend_label = tk.Label(self.mini, text="Blue: on screen · Red: excluded now\nP / V / R: estimates · ? unknown",
                 anchor="w", justify="left", bg=BG, fg=MUTED, font=("Segoe UI", 8))
        self.mini_legend_label.pack(fill="x")
        self._mini_compact = None
        self.schedule_draw()

    def _remember(self):
        self.preferences['conversation_card_view'] = self.card_view.get()
        self.preferences['conversation_card_missing_view'] = self.card_missing_view.get()
        self.preferences.update(conversation_facet=self.facet.get(),conversation_sort=self.sort.get(),conversation_metadata=self.metadata.get(), conversation_commands=self.commands.get(),
            conversation_send_feedback=self.send_feedback.get(), legacy_chat_popout=self.legacy_popout.get(),
            conversation_mini_mode=self.mini_mode.get(), conversation_model_budgets=self.budgets,
            conversation_mini_style=self.mini_style.get(),
            conversation_mini_side=self.side, conversation_mini_collapsed=self.collapsed)

    def toggle_collapse(self):
        if getattr(self,'workspace_mode',False):
            if self.popout is not None:self.dock('right')
            self.preferences['workspace_mini_visible']=False
            self.set_workspace_mode(True)
            return
        if self.popout is not None:
            self.dock("right")
        self.collapsed = not self.collapsed
        self._build_mini(self)
        self._remember()

    def dock(self, side="right"):
        if getattr(self,'workspace_mode',False):self.preferences['workspace_mini_visible']=True
        self.side, self.collapsed = side, False
        # Destroy the old child before its top-level; keep the main transcript intact.
        if self.mini is not None:
            self.mini.destroy()
            self.mini = None
        if self.popout is not None:
            self.popout.destroy()
            self.popout = None
        self._build_mini(self)
        self._remember()

    def detach(self):
        if getattr(self,'workspace_mode',False):self.preferences['workspace_mini_visible']=True
        if self.popout is not None:
            self.popout.lift()
            return
        self.collapsed = False
        self.popout = tk.Toplevel(self)
        self.popout.title("Aurora · Conversation mini viewer")
        fit_popout_window(self.popout, self.px(330), self.px(650), self.winfo_toplevel())
        self.popout.minsize(self.px(260), self.px(240))
        self.popout.protocol("WM_DELETE_WINDOW", lambda: self.dock("right"))
        self._build_mini(self.popout)
        self._remember()

    def open_settings(self):
        if self.settings is not None and self.settings.winfo_exists():
            self.settings.lift()
            return
        window = self.settings = tk.Toplevel(self)
        window.title("Conversation · View options")
        fit_popout_window(window, self.px(620), self.px(670), self.winfo_toplevel())
        scroll = ScrollablePane(window, background=BG, padding=14, fit_width=True)
        scroll.pack(fill="both", expand=True)
        body = scroll.inner
        ttk.Label(body, text="Display only — these controls do not edit model context.", wraplength=self.px(540)).pack(anchor="w")
        app = self.winfo_toplevel()
        if hasattr(app, "show_tab"):
            ttk.Button(body, text="Inspect full context", command=lambda: app.show_tab("History Context")).pack(anchor="w", pady=(6, 0))
        positions = FlowBar(body)
        positions.pack(fill="x", pady=(6, 0))
        for label, callback in (("Dock left", lambda: self.dock('left')), ("Dock right", lambda: self.dock('right')), ("Pop out mini", self.detach)):
            positions.add(ttk.Button(positions, text=label, command=callback))
        ttk.Label(body, text="Mini viewer: blue outlines show messages on screen; red means excluded now. Model lanes are estimates; ? means unknown.", wraplength=self.px(540)).pack(anchor="w", pady=6)
        ttk.Label(body, text="Conversation view").pack(anchor="w", pady=(12, 3))
        combo = ttk.Combobox(body, textvariable=self.mode, values=VIEW_MODES, state="readonly", width=32)
        combo.pack(fill="x")
        combo.bind("<<ComboboxSelected>>", lambda _event: self.on_change())
        for label, variable in (("Include system messages/events", self.system), ("Include commands", self.commands),
                                ("Timestamps", self.times), ("Sent from / model", self.models), ("Edited by (even the same model)", self.edits),
                                ("Pins, decay and retention details", self.metadata),
                                ("Show send status and queued-message preview", self.send_feedback),
                                ("Use legacy chat strip for the Popout chat shortcut", self.legacy_popout)):
            ttk.Checkbutton(body, text=label, variable=variable, command=self.changed).pack(anchor="w", pady=2)
        ttk.Label(body, text="Mini viewer source").pack(anchor="w", pady=(10, 3))
        appearance = ttk.Combobox(body, textvariable=self.mini_style,
                                 values=("Readable text", "Compact map (legacy)"), state="readonly")
        appearance.pack(fill="x", pady=(0, 5))
        appearance.bind("<<ComboboxSelected>>", lambda _event: (self.changed(), self.schedule_draw()))
        mini = ttk.Combobox(body, textvariable=self.mini_mode,
                           values=("Overview history", "Follow conversation") + VIEW_MODES, state="readonly")
        mini.pack(fill="x")
        mini.bind("<<ComboboxSelected>>", lambda _event: self.changed())
        ttk.Label(body, text="Model text budgets (optional)", font=("Segoe UI Semibold", 10)).pack(anchor="w", pady=(12, 3))
        ttk.Label(body, text="0 = unknown. Supply a conversation-text budget after reserving system, image/tool and output tokens. These estimates do not enforce a limit or prove what the provider saw.", wraplength=self.px(540)).pack(anchor="w")
        fields = self._budget_fields = {}
        for model in dict.fromkeys(self.snapshot.get("models", {}).values()):
            row = ttk.Frame(body)
            row.pack(fill="x", pady=3)
            ttk.Label(row, text=model).pack(side="left")
            variable = tk.StringVar(window, value=str(self.budgets.get(model, 0)))
            ttk.Entry(row, textvariable=variable, width=12).pack(side="right")
            fields[model] = variable
        status = tk.StringVar(window, value="Model capacities are not inferred from their names.")
        ttk.Label(body, textvariable=status, wraplength=self.px(540)).pack(anchor="w", pady=6)
        def apply():
            try:
                values = {model: int(variable.get()) for model, variable in fields.items()}
                if any(value < 0 or value > 100_000_000 for value in values.values()):
                    raise ValueError()
            except ValueError:
                status.set("Enter whole token counts between 0 and 100,000,000; nothing changed.")
                return
            self.budgets.update(values)
            self.changed()
            status.set("Display estimates updated. Runtime selection is unchanged.")
        ttk.Button(body, text="Apply text budgets", command=apply).pack(anchor="w")
        ttk.Label(body, text="SHOW_ALL: latest observed text, including removed rows.\nSHOW_ALL_IN_ORDER: first-observed text/order, before later edits.\nFULL_TRANSCRIPT: observed session events, subject to archive limits. Older missing text cannot be recovered. Historical log remains separate.", wraplength=self.px(540)).pack(anchor="w", pady=12)
        ttk.Button(body, text="Reset view defaults", command=self.reset_view).pack(anchor="w")

    def reset_view(self):
        self.card_view.set('Original');self.card_overrides.clear();self.card_missing_view.set('Next available')
        self.preferences["conversation_awaiting_expanded"] = True
        self.send_feedback.set(True)
        self.legacy_popout.set(False)
        self.facet.set('All');self.sort.set('Original order');self.query.set('')
        self.mode.set("Current context")
        self.system.set(False)
        self.commands.set(False)
        for variable in (self.times, self.models, self.edits, self.metadata):
            variable.set(True)
        self.mini_mode.set("Overview history")
        self.mini_style.set("Readable text")
        self.budgets.clear()
        for variable in getattr(self, "_budget_fields", {}).values():
            variable.set("0")
        self.dock("right")
        self.changed()

    def changed(self):
        self.navigation_notice = ""
        self._remember()
        self.on_change()

    def render(self, snapshot):
        self.snapshot = snapshot
        include_system=self.system.get() or self.facet.get()=='Init / System / Handoff'
        include_commands=self.commands.get() or self.facet.get()=='Commands'
        source_rows,note=select_conversation_rows(snapshot,self.mode.get(),include_system=include_system,include_commands=include_commands)
        self.rows=filter_rows(source_rows,facet=self.facet.get(),sort=self.sort.get(),query=self.query.get().strip())
        note=f"{len(self.rows)} of {len(source_rows)} visible-source rows · {self.facet.get()} · {self.sort.get()} · "+note
        if self.sort.get()=='Last interaction':note+=' Interaction = recorded text edit/policy change only; unknowns last.'
        if self.navigation_notice:note += ' ' + self.navigation_notice
        note += ' Card display: '+self.card_view.get()+'; model input unchanged.'

        blocks = [conversation_text({"rows": [row]}, show_time=self.times.get(), show_model=self.models.get(),
                  show_edits=self.edits.get(), show_metadata=self.metadata.get(), decay=snapshot.get("decay", {}),
                  card_view=self.card_overrides.get(row['message_id'],self.card_view.get()),card_missing=MISSING_VIEWS[self.card_missing_view.get()]) for row in self.rows]
        content = "\n\n".join(blocks) or "No messages in this view. Start the runtime or choose another view."
        revision = (content, tuple(row["message_id"] for row in self.rows))
        changed = revision != self._revision
        if changed:
            same_rows = self._revision is not None and revision[1] == self._revision[1]
            selection = self.text.tag_ranges("sel")
            at_bottom = self.text.yview()[1] >= .98
            first = self.text.index("@0,0")
            anchor = next((key for key, (start, end) in self.line_ranges.items() if self.text.compare(start, "<=", first) and self.text.compare(end, ">=", first)), None)
            position = self.text.yview()[0]
            self.text.configure(state="normal")
            self.text.delete("1.0", "end")
            self.text.insert("end", content)
            self.line_ranges, line = {}, 1
            for row, block in zip(self.rows, blocks):
                end = line + block.count("\n")
                self.line_ranges[row["message_id"]] = (f"{line}.0", f"{end}.end")
                self.text.tag_add("assistant_role" if row.get("role") == "assistant" else "user_role", f"{line}.0", f"{line}.end")
                selected_view=self.card_overrides.get(row['message_id'],self.card_view.get())
                if selected_view!='Original':
                    preview=card_preview(row,selected_view,missing_view=MISSING_VIEWS[self.card_missing_view.get()])
                    for notice in preview['notices']:
                        marker='['+notice+']';offset=block.rfind(marker)
                        if offset>=0:self.text.tag_add('card_notice',f'{line}.0+{offset}c',f'{line}.0+{offset+len(marker)}c')
                line = end + 2
            self.text.configure(state="disabled")
            self.highlight_selection()
            if same_rows and selection:
                self.text.tag_add("sel", *selection)
            if at_bottom:
                self.text.see("end")
            elif same_rows:
                # Age/threshold labels can change without a history mutation.
                # Keep the reader's position inside a long message on refresh.
                self.text.yview_moveto(position)
            elif anchor in self.line_ranges:
                self.text.yview(self.line_ranges[anchor][0])
            else:
                self.text.yview_moveto(position)
            self._revision = revision
        mini_mode = self.mini_mode.get()
        if mini_mode == "Overview history":
            mini_mode = "SHOW_ALL" if snapshot.get("archive", {}).get("enabled") else "Retained messages"
        elif mini_mode == "Follow conversation":
            mini_mode = self.mode.get()
        map_rows, _ = select_conversation_rows(snapshot, mini_mode, include_system=include_system, include_commands=include_commands)
        if self.mini_mode.get()=='Follow conversation':map_rows=list(self.rows)
        windows = estimate_model_windows(map_rows, snapshot.get("models", {}), self.budgets)
        viewable = bool(self.text.winfo_viewable())
        redraw = changed or map_rows != self.map_rows or windows != getattr(self, "windows", []) or viewable != getattr(self, "_viewable", None)
        self._viewable = viewable
        self.map_rows, self.windows = map_rows, windows
        if redraw:
            self.schedule_draw()
        return f"{len(self.rows)} messages · {note}"


    def draw(self):
        self._draw_after = None
        canvas = self.canvas
        if canvas is None or not canvas.winfo_exists():
            return
        # Keep the graph visible when expanded controls shorten the transcript.
        # All docking/legend controls remain reachable in View options.
        available = self.mini.winfo_height()
        compact = (available < self.px(210), available < self.px(125))
        if compact != self._mini_compact:
            self._mini_compact = compact
            for widget in (self.mini_hover_label, self.mini_legend_label):
                widget.pack_forget()
            if not compact[0]:
                self.mini_hover_label.pack(fill='x', pady=3)
                self.mini_legend_label.pack(fill='x')
            if compact[1]:
                self.mini_actions.pack_forget()
            else:
                self.mini_actions.pack(fill='x', before=self.preview_shell)
        canvas.delete("all")
        width, height = max(self.px(150), canvas.winfo_width()), max(self.px(32), canvas.winfo_height())
        self.hit_rows = []
        top = self.px(7)
        line_height = self.map_font.metrics("linespace") + self.px(3)
        for window in getattr(self, "windows", []) if height >= line_height * len(getattr(self, "windows", [])) + self.px(40) else []:
            label = f"{window['slot']}: {window['model']} · {window['budget'] or '?'}"
            while label and self.map_font.measure(label) > width-self.px(12):
                label = label[:-2] + "…"
            canvas.create_text(self.px(5), top, text=label, anchor="nw", fill=MUTED, font=self.map_font)
            top += line_height
        top += self.px(9)
        if not self.map_rows:
            canvas.configure(scrollregion=(0, 0, width, height))
            canvas.create_text(8, top, text="No retained history yet.", anchor="nw", fill=MUTED, width=width-16)
            return
        visible_start, visible_end = self.text.index("@0,0"), self.text.index(f"@0,{self.text.winfo_height()}")
        visible_ids = set()
        for shown in self.rows:
            bounds = self.line_ranges.get(shown["message_id"])
            if self.text.winfo_viewable() and bounds and self.text.compare(bounds[0], "<=", visible_end) and self.text.compare(bounds[1], ">=", visible_start):
                visible_ids.update((shown["message_id"], shown.get("target_id", shown["message_id"])))
        if self.mini_style.get() != "Compact map (legacy)":
            self._draw_readable(width, height, top, visible_ids)
            return
        canvas.configure(scrollregion=(0, 0, width, height))
        canvas.yview_moveto(0)
        self._preview_visible_ids = None
        weights = [max(1, min(12, row.get("text", "").count("\n") + len(row.get("text", "")) // 100 + 1)) for row in self.map_rows]
        scale = max(self.px(12), height-top-self.px(5)) / sum(weights)
        y, lanes = top, min(4, len(getattr(self, "windows", [])))
        for row, weight in zip(self.map_rows, weights):
            bottom = y + weight * scale
            key = row["message_id"]
            visible = key in visible_ids
            color = GREEN if row.get("in_current") else RED if row.get("in_current") is False else "#536073"
            canvas.create_rectangle(self.px(6), y, width-self.px(14+lanes*10), max(y+1, bottom-1), fill=color, outline="")
            # Small text strokes preserve the editor-minimap feel without tiny unreadable glyphs.
            if bottom-y > self.px(7):
                canvas.create_line(self.px(10), y+self.px(3), min(width-self.px(20+lanes*10), self.px(18)+len(row.get("text", "")) % max(20, int(width-self.px(60)))), y+self.px(3), fill=CARD)
            for i, window in enumerate(getattr(self, "windows", [])[:lanes]):
                fits = window["fits"].get(key)
                lane_color = "#536073" if fits is None else GREEN if fits else AMBER
                x = width-self.px(10+(lanes-i)*10)
                canvas.create_rectangle(x, y, x+self.px(6), max(y+1, bottom-1), fill=lane_color, outline="")
            if visible:
                canvas.create_rectangle(self.px(3), y, width-self.px(3), max(y+2, bottom), outline=BLUE, width=self.px(2), tags=("viewport",))
            self.hit_rows.append((y, bottom, row))
            y = bottom

    def _preview_lines(self, text, width, limit=3):
        """Bound a preview by measured glyph width, including long unbroken text."""
        lines, line = [], ""
        for char in " ".join(str(text).split()):
            if line and self.preview_font.measure(line + char) > width:
                split = line.rfind(" ")
                lines.append(line[:split] if split > 0 else line.rstrip())
                line = line[split+1:] if split > 0 else ""
                if len(lines) == limit:
                    while lines[-1] and self.preview_font.measure(lines[-1] + "…") > width:
                        lines[-1] = lines[-1][:-1]
                    lines[-1] += "…"
                    break
            line += char
        else:
            if line:
                lines.append(line)
        return "\n".join(lines) or "[No text]"

    def _draw_readable(self, width, height, top, visible_ids):
        canvas, y = self.canvas, top
        lanes = min(4, len(getattr(self, "windows", [])))
        right = width - self.px(14 + lanes * 8)
        text_width = max(self.px(50), right - self.px(22))
        line_height = self.preview_font.metrics("linespace")
        visible_y = None
        for row in self.map_rows:
            key = row["message_id"]
            excluded = row.get("in_current") is False
            color = RED if excluded else GREEN if row.get("in_current") else MUTED
            label = row.get("role", "unknown").title()
            if row.get("pinned"):
                label += " · Pinned"
            if excluded:
                label += " · outside context"
            label = self._preview_lines(label, text_width, 1)
            preview = self._preview_lines(card_text(row,self.card_overrides.get(key,self.card_view.get()),missing_view=MISSING_VIEWS[self.card_missing_view.get()]), text_width)
            bottom = y + (preview.count("\n") + 2) * line_height + self.px(16)
            canvas.create_rectangle(self.px(5), y, right, bottom-self.px(3), fill=CARD, outline=color)
            canvas.create_text(self.px(12), y+self.px(5), text=label, anchor="nw", fill=color,
                               font=self.preview_font, tags=("preview_heading",))
            canvas.create_text(self.px(12), y+self.px(7)+line_height, text=preview, anchor="nw", fill=TEXT,
                               font=self.preview_font, tags=("preview_text",))
            for i, window in enumerate(getattr(self, "windows", [])[:lanes]):
                fits = window["fits"].get(key)
                lane_color = MUTED if fits is None else GREEN if fits else AMBER
                x = right+self.px(5+i*8)
                canvas.create_rectangle(x, y, x+self.px(4), bottom-self.px(3), fill=lane_color, outline="")
            if key in visible_ids:
                if visible_y is None:
                    visible_y = y
                canvas.create_rectangle(self.px(2), y, width-self.px(2), bottom-self.px(2),
                                        outline=BLUE, width=self.px(2), tags=("viewport",))
            self.hit_rows.append((y, bottom, row))
            y = bottom + self.px(4)
        extent = max(height, y)
        canvas.configure(scrollregion=(0, 0, width, extent))
        # Follow main-conversation movement, but keep independent mini scrolling
        # stable during refreshes and hover/click redraws.
        visible_changed = visible_ids != getattr(self, "_preview_visible_ids", None)
        geometry_changed = (width, height, extent) != getattr(self, "_preview_geometry", None)
        if visible_changed:
            self._preview_follow_main = True
        # A newly docked canvas can draw once at width/height 1 before Tk settles.
        # Resizing changes card heights and the scroll extent even if the main
        # visible IDs stay the same. Re-anchor until the user scrolls this viewer.
        if visible_y is not None and (visible_changed or (geometry_changed and self._preview_follow_main)):
            canvas.yview_moveto(max(0, visible_y-self.px(4)) / extent)
        self._preview_visible_ids = visible_ids
        self._preview_geometry = (width, height, extent)

    def _mini_scroll(self, *args):
        self._preview_follow_main = False
        self.canvas.yview(*args)

    def _mini_wheel(self, event):
        if self.mini_style.get() != "Compact map (legacy)":
            self._preview_follow_main = False
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
            return "break"

    def _row_at(self, y):
        y = self.canvas.canvasy(y)
        return next((row for top, bottom, row in getattr(self, "hit_rows", []) if top <= y <= bottom), None)

    def _hover(self, event):
        row = self._row_at(event.y)
        if row:
            text = conversation_text({"rows": [row]}, show_metadata=True, decay=self.snapshot.get("decay", {}),
                                     card_view=self.card_overrides.get(row['message_id'],self.card_view.get()),card_missing=MISSING_VIEWS[self.card_missing_view.get()])
            self.hover.set(text[:280].replace("\n", " "))
        else:
            self.hover.set(" · ".join(f"{w['slot']}: {w['model']} ({w['budget'] or '?'} text tokens)" for w in getattr(self, "windows", [])))

    def _click(self, event):
        row = self._row_at(event.y)
        if not row:
            return
        key = row["message_id"]
        self.selected_message_id = None
        self.navigation_notice = ""
        if key not in self.line_ranges:
            source_rows, _ = select_conversation_rows(self.snapshot, self.mode.get(), include_system=True, include_commands=True)
            if not any(source.get('message_id') == key for source in source_rows):
                self.mode.set("SHOW_ALL_FULL_TRANSCRIPT" if key.startswith("event:") else "SHOW_ALL" if self.snapshot.get("archive", {}).get("enabled") else "Retained messages")
            if self.facet.get() != 'All' or self.query.get().strip():
                self.facet.set('All')
                self.query.set('')
                self.navigation_notice = "Mini viewer: display filters cleared to reveal the selected message."
            if row.get('role') in {'system', 'developer'}:self.system.set(True)
            if row.get('role') == 'command':self.commands.set(True)
            self._remember()
            self.on_change()
        if key in self.line_ranges:
            self.selected_message_id = key
            self.text.see(self.line_ranges[key][0])
            self.text.yview(self.line_ranges[key][0])
            self.schedule_draw()
        else:
            self.navigation_notice = "Mini-view message is no longer available in this snapshot. No message is selected; refresh and choose again."
            self.hover.set(self.navigation_notice)
            self.on_change()
        self.highlight_selection()
