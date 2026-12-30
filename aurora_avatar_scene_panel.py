"""Opt-in, local practice window for independent views and gesture timing."""
from __future__ import annotations

from collections import deque
import math
import time
import tkinter as tk
from tkinter import ttk

from aurora_avatar_canvas_panel import SkyCanvas
from aurora_avatar_lab_controls import EditControls, ListenerControls, NAMES, bar, button, choice, label
from aurora_avatar_scene import LandingPractice, DURATION
from aurora_panel_layout import FocusViewport


class InteractionLab(tk.Toplevel):
    """One disposable scene per window. No background worker or runtime client."""
    FPS = 30

    def __init__(self, host):
        super().__init__(host)
        self.withdraw()
        self.title("Interaction lab · Landing practice")
        self.transient(host.winfo_toplevel())
        self.geometry(f"{min(980,self.winfo_screenwidth()-65)}x{min(780,self.winfo_screenheight()-106)}")
        self.minsize(430,460)
        self.lab = LandingPractice()
        self.closed = False
        self.timer = self.layout_timer = None
        self.operation = 0
        self.ticked = time.perf_counter()
        self.drag = self.pressed = None
        self.last_paint = 0.
        self._next_status = 0.
        self._stacked = None
        self._ready = False
        self._last_phase = "ready"
        self.events = deque(maxlen=64)
        self.receipts = deque(maxlen=32)
        self.status = tk.StringVar(self,"Local practice only. Play a six-second flight or step through it.")
        self.state_text = tk.StringVar(self)
        self.caption = tk.StringVar(self)
        self.visible = tk.BooleanVar(self,True)
        self.reduced = tk.BooleanVar(self,False)
        self.target = tk.StringVar(self,"zone")
        self.note = tk.StringVar(self,"Look here")
        self.bind("<Destroy>",self._destroyed,add="+")
        self.bind("<Escape>",self._escape)
        self.bind("<Unmap>",self._unmapped,add="+")
        self.bind("<Map>",self._mapped,add="+")
        self.protocol("WM_DELETE_WINDOW",self.close)
        layout = ttk.Frame(self,padding=(12,8))
        layout.pack(fill="both",expand=True)
        head = ttk.Frame(layout)
        head.pack(fill="x")
        ttk.Label(head,text="Landing practice",style="CompactHeader.TLabel").pack(side="left")
        ttk.Label(head,textvariable=self.state_text,style="Muted.TLabel").pack(side="right")
        self.actions = bar(layout)
        self.play = button(self.actions,"Play",lambda:self.act(self.toggle),style="Accent.TButton")
        self.step = button(self.actions,"Step",lambda:self.act(self.advance))
        self.abort = button(self.actions,"Abort",lambda:self.act(self.stop))
        self.take = button(self.actions,"Take over",lambda:self.act(self.toggle_takeover))
        self.fresh = button(self.actions,"New scene",lambda:self.act(self.reset))
        label(layout,textvariable=self.status)
        self.tabs = ttk.Notebook(layout)
        self.tabs.pack(fill="both",expand=True)
        pages = []
        for title in ("Scene","Edit","Listeners","Activity"):
            page = FocusViewport(self.tabs,padding=8)
            self.tabs.add(page,text=title)
            pages.append(page)
        self.stage, self.editor, self.inspect, self.activity = pages
        self._stage()
        self.edit = EditControls(self.editor.inner,self)
        self._inspect()
        self._activity()
        self.tabs.bind("<<NotebookTabChanged>>",self._page)
        self._ready = True
        self.edit.select_view()
        self.tabs.select(self.stage)
        self.refresh()
        self.deiconify()
        self.play.focus_set()

    def _stage(self):
        content = self.stage.inner
        self.surfaces = ttk.Frame(content)
        self.surfaces.pack(fill="x")
        self.surfaces.bind("<Configure>", self._arrange)
        self.cards = {}
        self.canvases = {}
        self.headings = {}
        for role in ("human","coach","animator"):
            card = self.cards[role] = ttk.Frame(self.surfaces)
            heading = self.headings[role] = ttk.Label(card,text=NAMES[role])
            heading.pack(anchor="w",pady=2)
            canvas = self.canvases[role] = SkyCanvas(card,miniature=role!="human",
                on_resize=lambda c,r=role:self._size_changed(r),on_action=self._pointer if role=="human" else None)
            canvas.pack(fill="both",expand=True)
        self._arrange()
        label(content,textvariable=self.caption,style="Draft.TLabel")
        row = bar(content)
        self.visibility = row.add(ttk.Checkbutton(row,text="Show avatar",variable=self.visible,
            command=lambda:self.act(lambda:self.lab.set_visible(self.lab.human,self.visible.get()))))
        self.motion = row.add(ttk.Checkbutton(row,text="Reduced motion",variable=self.reduced,
            command=lambda:self.act(self.motion_changed)))
        self.clear = button(row,"Clear cues",lambda:self.act(lambda:self.lab.clear_marks(self.lab.human)))
        self.home = button(row,"Reset camera",lambda:self.act(lambda:self.lab.camera(self.lab.human,(.5,.5),1.)))
        row.add(ttk.Label(row,text=" Mark"))
        self.mark_target = choice(row,self.target,("zone","diver","avatar","title","banner"),9)
        row.add(ttk.Entry(row,textvariable=self.note,width=16))
        self.ring = button(row,"Ring",lambda:self.act(lambda:self.mark("ring")))
        self.arrow = button(row,"Arrow",lambda:self.act(lambda:self.mark("arrow")))
        label(content,"Drag in your view to move an object. Moving the landing zone ends the current flight. "
                      "Right-click for a private arrow. The coach sees flight data. The animator sees gesture cues.",style="Muted.TLabel")

    def _arrange(self, event=None):
        stacked = (event.width if event else self.surfaces.winfo_width()) < 750
        if self._stacked == stacked:
            return
        self._stacked = stacked
        for card in self.cards.values():
            card.grid_forget()
        self.surfaces.columnconfigure(0,weight=1 if stacked else 5,uniform="cards")
        self.surfaces.columnconfigure(1,weight=1 if stacked else 2,uniform="cards")
        if stacked:
            self.cards["human"].grid(row=0,column=0,columnspan=2,sticky="nsew")
            self.cards["coach"].grid(row=1,column=0,padx=(0,4),sticky="nsew")
            self.cards["animator"].grid(row=1,column=1,padx=(4,0),sticky="nsew")
        else:
            self.cards["human"].grid(row=0,column=0,rowspan=2,padx=(0,10),sticky="nsew")
            self.cards["coach"].grid(row=0,column=1,sticky="nsew")
            self.cards["animator"].grid(row=1,column=1,sticky="nsew")

    def _inspect(self):
        page = self.inspect.inner
        label(page,"Personalized listeners",style="CompactHeader.TLabel")
        label(page,"Choose event type, object, origin and maximum motion rate. Ordered edits and stops keep priority. "
                   "Mute pauses delivery and editing. Revoke retires the view. No listener can run a model.")
        row = bar(page)
        self.rejoin = button(row,"Reconnect roles",lambda:self.act(self.reconnect))
        self.human_sync = button(row,"Sync my view",lambda:self.act(lambda:self.sync("human")))
        self.listeners = {r:ListenerControls(page,self,r) for r in ("coach","animator")}

    def _activity(self):
        page = self.activity.inner
        label(page,"Practice receipts and events",style="CompactHeader.TLabel")
        label(page,"Most recent first. Edits include the actor, target, outcome and shared revision. "
                   "Motion is counted on the Listeners tab. Closing this practice window discards its history.")
        self.log = tk.Text(page,wrap="word",background="#101c32",foreground="#d4e7ff",padx=10,pady=8,
                           height=15,width=25,relief="flat",state="disabled",takefocus=True)
        scroll = ttk.Scrollbar(page,orient="vertical",command=self.log.yview)
        scroll.pack(side="right",fill="y")
        self.log.configure(yscrollcommand=scroll.set)
        self.log.pack(fill="both",expand=True)

    def operation_id(self):
        self.operation += 1
        return f"practice-{self.operation}"

    def actors(self):
        return self.lab.actors(self.lab.human)

    def participant(self,role):
        who = self.actors().get(role)
        if not who:
            raise ValueError("Reconnect this view first.")
        return who

    def record_edit(self, receipt):
        status = "duplicate · no change" if receipt.duplicate else receipt.status
        detail = f"#{receipt.number} · {NAMES[receipt.actor]} · {receipt.target} {receipt.prop} · {status} · v{receipt.revision}"
        if receipt.status == "edited":
            detail += f" · {receipt.before} → {receipt.after}"
        self.receipts.appendleft(detail)
        if receipt.status == "conflict" and not receipt.duplicate:
            self.message(f"Conflict on {receipt.target}. Preview again to see the current version.")
        else:
            self.message(detail)

    def message(self, text):
        self.status.set(text)

    def act(self, operation):
        """Synchronously handle one explicit operator action, then update its view."""
        if self.closed:
            return
        try:
            operation()
        except ValueError as exc:
            self.message(str(exc))
        self.refresh()

    def toggle(self):
        if self.lab.phase == "running":
            self.lab.pause(self.lab.human)
            self.message("Paused. Play resumes from here.")
        else:
            self.lab.start(self.lab.human)
            self.message("Local flight. Abort cancels the current flight and pending gestures.")
        self.ticked = time.perf_counter()

    def advance(self):
        s,u = self.lab,self.lab.human
        if s.phase in ("ready","aborted","landed"):
            s.start(u)
        s.pause(u)
        target = next(t for t in (1.5,3.2,4.5,DURATION) if t>s.elapsed)
        s.advance(u,target-s.elapsed,manual=True)
        self.message("Stepped locally. Step again to advance." if s.phase=="paused" else "Touchdown confirmed.")

    def stop(self):
        self._discard_drag()
        self.lab.abort(self.lab.human)
        self.message("Aborted. Previous flight cues are retired.")

    def toggle_takeover(self):
        lab,user = self.lab,self.lab.human
        self._discard_drag()
        if lab.describe(user)["operator_only"]:
            lab.resume(user)
            lab.connect_roles(user)
            self.message("New role sessions connected. Play starts a new flight.")
        else:
            lab.takeover(user)
            self.message("You have control. Both role sessions and their pending gestures have ended.")

    def motion_changed(self):
        self.lab.reduce_motion(self.lab.human,self.reduced.get())
        self.message("Use Step for still poses and captions." if self.reduced.get() else "Play enables local movement.")

    def mark(self,kind):
        self.lab.mark(self.lab.human,kind,target=self.target.get(),caption=self.note.get())
        self.message("Mark attached for three seconds. The shared object stays unchanged.")

    def reset(self):
        self.lab.close(self.lab.human)
        self.lab = LandingPractice()
        self.lab.set_visible(self.lab.human,self.visible.get())
        self.lab.reduce_motion(self.lab.human,self.reduced.get())
        self.drag = self.pressed = None
        self.events.clear()
        self.receipts.clear()
        self.edit.actor.set("You")
        self.edit.update()
        self.edit.target.set("title")
        self.target.set("zone")
        self.note.set("Look here")
        self.message("New disposable scene. Earlier sessions, previews and receipts have ended.")

    def sync(self,role):
        result = self.lab.synchronize(self.participant(role))
        count = len(result["events"])
        self.message(f"{NAMES[role]} · {count} ordered events recovered. "+
                     ("Sync again for the next page." if result["more"] else "Snapshot current. No gestures replayed."))

    def reconnect(self):
        self.lab.connect_roles(self.lab.human)
        self.message("Missing roles reconnected with new private views.")

    def _discard_drag(self):
        drag, self.drag, self.pressed = self.drag, None, None
        if drag is not None:
            try:
                self.lab.cancel(self.lab.human,drag)
            except ValueError:
                pass  # already released by a stronger owner, expiry or transform

    def _pointer(self, action, target, world, viewport):
        if self.closed:
            return
        s,u = self.lab,self.lab.human
        try:
            if action=="point":
                s.mark(u,"arrow",frame=s.frame(u),viewport_point=viewport,caption=self.note.get())
                self.message("Private arrow for this frame. It expires on movement or resize.")
            elif action=="press":
                self._discard_drag()
                s.select(u,target)
                if target:
                    self.target.set(target)
                    self.message(f"Selected {target}. Use Ring or Arrow below the scene.")
                    if target!="diver":
                        if s.phase == "running":
                            s.pause(u)
                        self.pressed = (target,world,s.frame(u))
            elif action=="move" and self.pressed:
                obj, start, frame = self.pressed
                if self.drag is None and math.dist(start,world)>.01:
                    self.drag = s.capture(u,0,obj,frame)
                    self.message("Private preview. Release to place or press Escape to cancel.")
                if self.drag:
                    s.move(u,self.drag,world)
            elif action=="release":
                if self.drag is not None:
                    s.move(u,self.drag,world)
                    receipt = s.drop(u,self.operation_id(),self.drag)
                    self.edit.record(u,receipt)
                self.drag = self.pressed = None
            else:
                return
        except ValueError as exc:
            self._discard_drag()
            self.message(str(exc))
        self.refresh()

    def _escape(self,event=None):
        if self.drag or self.pressed:
            self._discard_drag()
            self.message("Placement cancelled.")
            self.refresh()
        else:
            self.close()
        return "break"

    def _size_changed(self,role):
        if not self._ready or self.closed:
            return
        if role=="human":
            self._discard_drag()
        who = self.actors().get(role)
        if who:
            self.lab.resized(who)
        if self.layout_timer is None:
            self.layout_timer = self.after_idle(self._settled)

    def _settled(self):
        self.layout_timer = None
        if not self.closed:
            self.refresh()

    def _page(self,event=None):
        if self.closed or not self._ready:
            return
        if self.tabs.select()!=str(self.stage):
            self._discard_drag()
            if self.lab.phase=="running":
                self.lab.pause(self.lab.human)
                self.message("Flight paused. Return to Scene and press Play to resume.")
        self.refresh()

    def _unmapped(self,event):
        if event.widget is self and self._ready and not self.closed:
            self._discard_drag()
            self.lab.pause(self.lab.human)
            self._cancel_timers()

    def _mapped(self,event):
        if event.widget is self and self._ready and not self.closed:
            self.ticked = time.perf_counter()
            self.refresh()

    def _cancel_timers(self):
        for name in ("timer","layout_timer"):
            identifier = getattr(self,name)
            if identifier is not None:
                self.after_cancel(identifier)
                setattr(self,name,None)

    def _tick(self):
        self.timer = None
        if self.closed or not self.winfo_ismapped():
            return
        now = time.perf_counter()
        try:
            self.lab.advance(self.lab.human,min(.25,max(0.,now-self.ticked)))
        except ValueError as exc:
            self.lab.pause(self.lab.human)
            self.message(str(exc))
        self.ticked = now
        self.refresh(tick=True)

    def _render_scene(self):
        actors = self.actors()
        for role,canvas in self.canvases.items():
            who = actors.get(role)
            if who is None:
                self.headings[role].configure(text=NAMES[role])
                canvas.placeholder("Disconnected")
                continue
            state = self.lab.describe(who)
            suffix = " · muted" if state["muted"] else " · sync needed" if state["needs_sync"] else ""
            title = NAMES[role] + suffix
            if title != self.headings[role].cget("text"):
                self.headings[role].configure(text=title)
            if suffix and role!="human":
                canvas.placeholder(suffix[3:].capitalize())
                continue
            frame = self.lab.project(who)
            canvas.draw(frame)
            if role == "human":
                text = frame["caption"] or next((mark.caption for mark in frame["marks"] if mark.caption),"")
                if not text:
                    text = {"ready":"Play to watch the coach mark the target and the avatar point.",
                            "running":"Approaching the landing zone", "paused":"Paused",
                            "aborted":"Flight cancelled", "landed":"Landed"}[self.lab.phase]
                if text != self.caption.get():
                    self.caption.set(text)
        self.last_paint = time.perf_counter()

    def _buttons(self):
        stage = self.tabs.select()==str(self.stage)
        phase = self.lab.phase
        taken = self.lab.describe(self.lab.human)["operator_only"]
        self.play.configure(text={"running":"Pause","paused":"Resume","landed":"Replay"}.get(phase,"Play"))
        self.take.configure(text="Release" if taken else "Take over")
        self.play.state(["!disabled" if stage and not taken and not self.lab.reduced else "disabled"])
        self.step.state(["!disabled" if stage and not taken else "disabled"])
        self.abort.state(["!disabled" if not taken and phase in ("running","paused","landed") else "disabled"])
        self.rejoin.state(["disabled" if taken or len(self.actors())==3 else "!disabled"])
        self.play.configure(style="TButton" if self.play.instate(["disabled"]) else "Accent.TButton")
        self.actions._schedule()
        names = tuple(k for k in self.lab.observe(self.lab.human)["objects"] if k!="scene")
        self.mark_target.configure(values=names)
        if self.target.get() not in names:
            self.target.set("zone")
        if self.drag and self.drag.target not in self.lab.previews(self.lab.human):
            self.drag = self.pressed = None
            self.message("The drag ended. Select the object again to move it.")

    def refresh(self, *, tick=False):
        if self.closed:
            return
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        started = time.perf_counter()
        for role, event in self.lab.service(self.lab.human):
            if role=="human" and event.position is None:
                self.events.appendleft(f"{event.seq} · {event.actor} · {event.source} / {event.kind} · {event.target} · v{event.revision}")
        phase = self.lab.phase
        phase_changed = self._last_phase != phase
        self._last_phase = phase
        if tick and phase_changed and phase=="landed":
            self.message("Touchdown confirmed. Replay starts another practice flight.")
        if not tick or phase_changed or started>=self._next_status:
            self.state_text.set(f"Offline  ·  {phase}  ·  {self.lab.elapsed:.1f} / 6 s  ·  v{self.lab.revision}")
            self._next_status = started+.12
        if not tick or phase_changed or self.drag is not None:
            self._buttons()
        page = self.tabs.select()
        if page == str(self.stage):
            self._render_scene()
        elif page == str(self.editor):
            self.edit.update()
        elif page == str(self.inspect):
            for listener in self.listeners.values():
                listener.update()
        elif page == str(self.activity):
            self.log.configure(state="normal")
            self.log.delete("1.0","end")
            self.log.insert("1.0","EDIT RECEIPTS\n"+("\n".join(self.receipts) or "No edits yet.")+
                            "\n\nSHARED EVENTS\n"+("\n".join(self.events) or "No shared events yet."))
            self.log.configure(state="disabled")
        delay = self.lab.next_update(self.lab.human)
        if delay is not None and self.winfo_ismapped():
            if delay==16:
                # One Tk callback, sized against the measured three-view paint budget.
                delay = max(2,round(1000/self.FPS-(time.perf_counter()-started)*1000))
            self.timer = self.after(delay,self._tick)

    def _destroyed(self,event):
        if event.widget is self:
            self._shutdown()

    def _shutdown(self):
        if self.closed:
            return
        self.closed = True
        self._cancel_timers()
        self.lab.close(self.lab.human)
        for mapping in (self.edit.pending,self.edit.latest,self.edit.last_edit,self.edit.drafts):
            mapping.clear()
        self.receipts.clear()
        self.events.clear()

    def close(self):
        if not self.closed:
            self._shutdown()
            self.destroy()
