"""Operator controls for the disposable practice scene; no runtime bridge."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from aurora_environment_canvas import PALETTE
from aurora_environment_events import INTERESTS, Subscription, TARGETS
from aurora_environment_sessions import PROFILES
from aurora_panel_layout import FlowBar, bind_label_wrap

NAMES = {k:v.display for k,v in PROFILES.items()}
ROLES = {v:k for k,v in NAMES.items()}


def label(parent, text="", **kw):
    row = ttk.Label(parent, text=text, anchor="w", justify="left", wraplength=340, **kw)
    row.pack(fill="x", pady=3)
    return bind_label_wrap(row,source=parent,inset=18)


def bar(parent):
    row = FlowBar(parent)
    row.pack(fill="x",pady=3)
    return row


def button(row, text, callback, **kwargs):
    return row.add(ttk.Button(row,text=text,command=callback,**kwargs))


def choice(row, variable, options, width, callback=None):
    menu = row.add(ttk.Combobox(row,textvariable=variable,values=tuple(options),width=width,state="readonly"))
    if callback:
        menu.bind("<<ComboboxSelected>>",lambda _:callback())
    return menu


class EditControls:
    """Keep preview bindings separate from selections and one last retry per actor."""
    def __init__(self, parent, host):
        self.host = host
        self.pending = {}
        self.latest = {}
        self.last_edit = {}
        self.drafts = {}
        self.editing = None
        self.actor = tk.StringVar(parent,"You")
        self.target = tk.StringVar(parent,"title")
        self.paint = tk.StringVar(parent,"Mint")
        self.caption = tk.StringVar(parent,"Ready for landing")
        self.info = tk.StringVar(parent)
        self.value = tk.StringVar(parent)
        self.x = tk.StringVar(parent,"69")
        self.y = tk.StringVar(parent,"82")
        label(parent,"Try a shared edit",style="CompactHeader.TLabel")
        label(parent,"Choose a view and target. Preview locks that choice. Switching views keeps their previews separate.")
        row = bar(parent)
        row.add(ttk.Label(row,text="View"))
        self.actor_menu = choice(row,self.actor,NAMES.values(),14,self.changed)
        row.add(ttk.Label(row,text="Object"))
        self.target_menu = choice(row,self.target,("title","banner","zone","avatar"),11,self.selected)
        self.zoom = button(row,"Zoom in",lambda:self.host.act(self.zoom_view))
        button(row,"Reset camera",lambda:self.host.act(self.reset_view))
        label(parent,textvariable=self.info)
        row = bar(parent)
        row.add(ttk.Label(row,text="Color"))
        choice(row,self.paint,PALETTE,10)
        button(row,"Preview color",lambda:self.preview("paint"))
        row = bar(parent)
        row.add(ttk.Label(row,text="Text"))
        row.add(ttk.Entry(row,textvariable=self.caption,width=24))
        button(row,"Preview text",lambda:self.preview("label"))
        row = bar(parent)
        for title, value in (("X %",self.x),("Y %",self.y)):
            row.add(ttk.Label(row,text=title))
            row.add(ttk.Entry(row,textvariable=value,width=5))
        button(row,"Preview placement",lambda:self.preview("position"))
        label(parent,"Placement uses percentages from the top left. Keep the landing zone within X 10–90 and Y 60–90.",style="Muted.TLabel")
        row = bar(parent)
        self.undo = button(row,"Preview my undo",lambda:self.host.act(self.prepare_undo))
        self.remove = button(row,"Preview banner removal",lambda:self.preview("delete"))
        label(parent,textvariable=self.value,style="Draft.TLabel")
        row = bar(parent)
        self.apply = button(row,"Apply preview",lambda:self.host.act(self.commit), style="Accent.TButton")
        self.retry = button(row,"Repeat last ID",lambda:self.host.act(self.repeat))
        self.race = button(row,"Race title colors",lambda:self.host.act(self.compare))
        label(parent,"Race tries two title colors against one version. The second should conflict. Repeat last ID should return the existing receipt. All changes disappear when you close this practice window.",style="Muted.TLabel")

    def who(self):
        return self.host.participant(ROLES[self.actor.get()])

    def changed(self):
        self.host.act(self.select_view)

    def select_view(self):
        who = self.who()
        if who is self.editing:
            return
        fields = (self.target,self.paint,self.caption,self.x,self.y)
        if self.editing in self.host.actors().values():
            self.drafts[self.editing] = tuple(v.get() for v in fields)
        self.editing = who
        defaults = (self.host.lab.state(who).selected or "title","Mint","Ready for landing","69","82")
        for field, value in zip(fields,self.drafts.get(who,defaults)):
            field.set(value)

    def selected(self):
        self.host.act(lambda:self.host.lab.select(self.who(),self.target.get()))

    def zoom_view(self):
        who = self.who()
        lab = self.host.lab
        obj = lab.observe(who)["objects"].get(self.target.get())
        if not obj:
            raise ValueError("Select a visible target before zooming.")
        lab.camera(who,obj.position,1.6)

    def reset_view(self):
        self.host.lab.camera(self.who(),(.5,.5),1.)

    def preview(self, prop):
        self.host.act(lambda:self.prepare(prop))

    def prepare(self, prop):
        who, lab = self.who(), self.host.lab
        target = "banner" if prop=="delete" else self.target.get()
        self.pending.pop(who,None)
        if prop == "paint":
            value = self.paint.get()
        elif prop == "position":
            try:
                value = tuple(float(v.get())/100 for v in (self.x,self.y))
            except ValueError:
                raise ValueError("Use two numeric percentages.") from None
        elif prop == "label":
            value = self.caption.get()
        else:
            value = None
        binding = lab.bind(who,prop,target=target)
        value = lab.review_value(who,binding,value)
        self.pending[who] = (self.host.operation_id(),binding,value)
        self.host.message("Preview frozen. Check the target and value before applying.")

    def prepare_undo(self):
        who = self.who()
        self.pending.pop(who,None)
        if who not in self.last_edit:
            raise ValueError("This view has no reversible edit.")
        binding, value = self.host.lab.inverse(who,self.last_edit[who])
        self.pending[who] = (self.host.operation_id(),binding,value)
        self.host.message("Previewing your inverse against its original result.")

    def commit(self):
        who = self.who()
        if who not in self.pending:
            raise ValueError("Preview an edit first.")
        intent = self.pending[who]
        receipt = self.host.lab.apply(who,*intent)
        self.latest[who] = self.pending.pop(who)
        self.record(who,receipt)

    def record(self, who, receipt):
        self.host.record_edit(receipt)
        if receipt.status == "edited" and not receipt.duplicate:
            self.last_edit[who] = receipt.number

    def repeat(self):
        who = self.who()
        if who not in self.latest:
            raise ValueError("This view has no completed attempt.")
        self.record(who,self.host.lab.apply(who,*self.latest[who]))

    def compare(self):
        scene = self.host.lab
        a,b = self.host.participant("coach"),self.host.participant("animator")
        before = scene.observe(a)["objects"].get("title")
        if before is None:
            raise ValueError("Start a new scene to restore the banner and title.")
        picks = (scene.bind(a,"paint",target="title"),scene.bind(b,"paint",target="title"))
        for who,binding,color in ((a,picks[0],"Amber" if before.paint!="Amber" else "Sky"),
                                  (b,picks[1],"Lilac")):
            intent = (self.host.operation_id(),binding,color)
            receipt = scene.apply(who,*intent)
            self.latest[who] = intent
            self.record(who,receipt)
        self.host.message("Coach applied one color. Animator saw a conflict. See the two receipts in Activity.")

    def update(self):
        actors = self.host.actors()
        choices = tuple(NAMES[k] for k in actors)
        self.actor_menu.configure(values=choices)
        if self.actor.get() not in choices:
            self.actor.set("You")
        who = self.who()
        self.select_view()
        snapshot = self.host.lab.observe(who)
        for mapping in (self.pending,self.latest,self.last_edit,self.drafts):
            for actor in tuple(mapping):
                if actor not in actors.values():
                    del mapping[actor]
        options = tuple(k for k in ("title","banner","zone","avatar")
                        if k in snapshot["objects"] and k in PROFILES[who.role].writable)
        self.target_menu.configure(values=options)
        if self.target.get() not in options:
            self.target.set(options[0] if options else "")
        shape = snapshot["objects"].get(self.target.get())
        if shape:
            self.info.set(f"{self.target.get()}  ·  {shape.paint}  ·  X {shape.position[0]:.0%}, Y {shape.position[1]:.0%}"
                          f"  ·  {shape.label}  ·  zoom {snapshot['inputs'].camera[2]:g}×")
        else:
            self.info.set("No editable objects in this view.")
        intent = self.pending.get(who)
        if intent:
            _, binding, value = intent
            prefix = f"Undo #{binding.inverse_of}" if binding.inverse_of else "Frozen"
            if binding.prop == "delete":
                detail = "Remove banner and title together. This has no undo."
            elif binding.prop == "position":
                detail = f"move to X {value[0]:.1%}, Y {value[1]:.1%}"
            else:
                detail = f"{binding.prop} → {value}"
            self.value.set(f"{prefix}  ·  {NAMES[who.role]}  ·  {binding.target}  ·  {detail}")
        else:
            self.value.set("No edit preview for this view.")
        for b, enabled in ((self.undo,who in self.last_edit),(self.apply,bool(intent)),(self.retry,who in self.latest),
                           (self.remove,who is self.host.lab.human and "banner" in snapshot["objects"]),
                           (self.race,"title" in snapshot["objects"] and len(actors)==3)):
            b.state(["!disabled" if enabled else "disabled"])


class ListenerControls:
    """Scope, mute, revoke and synchronize one virtual participant."""
    FILTERS = {"All allowed":INTERESTS, "Scene edits":frozenset(i for i in INTERESTS if i[0]=="scene"),
               "Flight":frozenset(i for i in INTERESTS if i[0]=="flight"),
               "Cues":frozenset(i for i in INTERESTS if i[0]=="cues"),
               "Celebrate only":frozenset((("cues","celebrate"),)),
               "Control":frozenset(i for i in INTERESTS if i[0]=="control")}

    def __init__(self, parent, host, role):
        self.host = host
        self.role = role
        self.filters = tk.StringVar(parent,"All allowed")
        self.rate = tk.StringVar(parent,str(PROFILES[role].preferred.hz))
        self.target = tk.StringVar(parent,"All objects")
        self.origin = tk.StringVar(parent,"All sources")
        self.info = tk.StringVar(parent)
        self.identity = None
        box = ttk.Frame(parent,style="Card.TFrame",padding=10)
        box.pack(fill="x",pady=5)
        label(box,NAMES[role],style="CardTitle.TLabel")
        label(box,textvariable=self.info,style="CardBody.TLabel")
        row = bar(box)
        choice(row,self.filters,self.FILTERS,14)
        choice(row,self.target,("All objects",*sorted(PROFILES[role].visible)),12)
        choice(row,self.origin,("All sources","Simulation",*NAMES.values()),14)
        choice(row,self.rate,("5","15","24","30","60"),4)
        row.add(ttk.Label(row,text="Hz"))
        row = bar(box)
        self.apply = button(row,"Apply filter",lambda:host.act(self.configure))
        self.mute = button(row,"Mute",lambda:host.act(self.toggle))
        self.sync = button(row,"Sync",lambda:host.act(lambda:host.sync(role)))
        self.revoke = button(row,"Revoke",lambda:host.act(self.disconnect))

    def configure(self):
        who = self.host.participant(self.role)
        origin = self.origin.get()
        actor = "host" if origin=="Simulation" else ROLES.get(origin)
        watch = Subscription(interests=self.FILTERS[self.filters.get()],
                             targets=TARGETS if self.target.get()=="All objects" else frozenset((self.target.get(),)),
                             actors=frozenset((actor,)) if actor else Subscription().actors,hz=int(self.rate.get()))
        self.host.lab.listen(who,watch)
        state = self.host.lab.describe(who)
        if state["needs_sync"]:
            self.host.lab.synchronize(who)
        if not state["interests"] or not state["targets"]:
            self.host.message("No matching events within this role’s grant. Adjust the filter.")
        else:
            self.host.message("Filter applied to future events. Check the effective grant above.")

    def toggle(self):
        lab = self.host.lab
        who = self.host.participant(self.role)
        muted = not lab.describe(who)["muted"]
        lab.mute(lab.human,who,muted)
        if not muted:
            lab.synchronize(who)
        self.host.message(f"{NAMES[self.role]} {'muted' if muted else 'resumed from a fresh snapshot'}.")

    def disconnect(self):
        lab = self.host.lab
        lab.revoke(lab.human,self.host.participant(self.role))
        self.host.message(f"{NAMES[self.role]} disconnected. Reconnect for a fresh view.")

    def update(self):
        who = self.host.actors().get(self.role)
        if self.identity is not who:
            self.identity = who
            self.filters.set("All allowed")
            self.rate.set(str(PROFILES[self.role].preferred.hz))
            self.target.set("All objects")
            self.origin.set("All sources")
        state = self.host.lab.describe(who) if who else None
        for b in (self.apply,self.mute,self.sync,self.revoke):
            b.state(["!disabled" if state else "disabled"])
        if not state:
            self.info.set("Disconnected. No active listener.")
            return
        muted = state["muted"]
        self.mute.configure(text="Resume" if muted else "Mute")
        self.sync.state(["disabled" if muted else "!disabled"])
        self.apply.state(["disabled" if muted else "!disabled"])
        self.mute.master._schedule()
        status = "Muted" if muted else "Sync needed" if state["needs_sync"] else "Listening"
        latency = "none yet" if state["latency_ms"] is None else f"{state['latency_ms']:.1f} ms"
        kinds = ", ".join(k for _,k in state["interests"]) or "none"
        self.info.set(f"{status}  ·  {state['source']}  ·  up to {state['hz']} Hz  ·  {who.origin[:8]}\n"
                      f"Effective events · {kinds}\nObjects · {', '.join(state['targets'])}   "
                      f"From · {', '.join(state['actors'])}\n"
                      f"Delivered {state['delivered']}  ·  last delay {latency}  ·  peak {state['peak']}  ·  "
                      f"coalesced {state['coalesced']}  ·  dropped {state['dropped']}  ·  gaps {state['gaps']}")
