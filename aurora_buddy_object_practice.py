"""One supervised object pick. Only two owned cards, no capture or automated input."""

from __future__ import annotations

from contextlib import ExitStack
import json
import math
import time
import tkinter as tk

from aurora_buddy_alpha import AlphaLayer
from aurora_buddy_feed import DisplayLease
from aurora_buddy_ink_render import InkPainter
from aurora_buddy_live_ink import LiveInk
from aurora_buddy_object import PickedObject
from aurora_buddy_win32 import ButtonSurface


NAVY, PANEL, MINT, GOLD, WHITE = "#071428", "#102948", "#74f2d3", "#ffd48b", "#f4f8ff"


class ObjectPractice:
    """The person supplies all foreground changes. Record only local decisions and counts."""

    def __init__(self, root, stack):
        self.root = root
        self.timer = self.pending = self.source = self.layer = self.last_box = None
        self.started = time.monotonic()
        self.end = self.started + 75
        self.phase = "pick"
        self.report = {"result": "closed", "case": "object", "observations": [],
                       "missed_drops": 0, "recording": False, "provider": False}
        self.ink = LiveInk()
        stack.callback(self.ink.close)
        self.track = self.ink.window
        self._build(stack)
        self.layer = AlphaLayer(root)
        stack.callback(self.layer.close)
        stack.callback(self.close)
        self.ink.show(*self.layer.size)
        self.ink.board.reduced = True
        self.painter = InkPainter(self.layer.size)
        self.last_tick = self.ink.clock()
        self.timer = root.after(30, self.tick)

    def _build(self, stack):
        root = self.root
        w, h = root.winfo_screenwidth(), root.winfo_screenheight()
        if w < 1152 or h < 700:
            raise ValueError("Object practice needs at least 1152 × 700 on the primary display.")
        scale = min(1.72, w / 1240, h / 850)
        self.unit = round(10 * scale)
        gap = self.unit * 6
        self.width = width = max(476, round(506 * scale))
        self.height = max(183, round(176 * scale))
        self.font = "Segoe UI", -round(15 * scale), "bold"
        self.small = "Segoe UI", -round(13 * scale)
        self.x, self.y = x, y = w // 2 - width - gap // 2, max(20, h // 2 - round(330 * scale))
        self.message = tk.StringVar(root, "1   Drag onto Review in A, or click Select A’s Review.")
        self.time_left = tk.StringVar(root, "75 s")

        def prepare(win, title, left, top):
            win.title(title)
            win.resizable(False, False)
            win.configure(bg=NAVY)
            win.attributes("-topmost", True)
            win.protocol("WM_DELETE_WINDOW", self.close)
            win.bind("<Escape>", self.close)
            win.geometry(f"+{left}+{top}")

        def card(code, title, left, color):
            win = tk.Toplevel(root)
            prepare(win, f"Cinder  ·  {code}  /  {title}", left, y)
            tk.Label(win, text=f"{code}    {title}", fg=color, bg=NAVY, font=self.font,
                     anchor="w").pack(fill="x", padx=self.unit * 2, pady=self.unit)
            canvas = tk.Canvas(win, width=width, height=self.height, bg=PANEL, highlightthickness=0)
            canvas.pack()
            if code == "A":
                self.hint = canvas
                canvas.create_rectangle(width-227, 37, width-25, 129, outline=MINT, width=3, tags="drop")
                canvas.create_text(width-126, 18, fill=MINT, font=self.font,
                                   text="Drop here  ↓", tags="drop")
            else:
                canvas.create_text(width//2, 20, fill=color, font=self.small, text="Wait for step 3")
            return win, canvas

        self.a, canvas = card("A", "Track Review", x, MINT)
        self.b, other = card("B", "Same label, different object", x + width + gap, GOLD)
        self.move = tk.Button(self.a, text="2   Move A", command=self.move_target, state="disabled",
                              font=self.font, relief="flat", bd=0, bg=PANEL,
                              disabledforeground="#97acc4", fg=NAVY)
        self.move.pack(fill="x", padx=self.unit, pady=self.unit, ipady=self.unit // 2)
        self.switch = tk.Button(self.b, text="3   Switch to B", font=self.font, relief="flat", bd=0,
                                bg=PANEL, fg=NAVY, disabledforeground="#97acc4", state="disabled")
        self.switch.pack(fill="x", padx=self.unit, pady=self.unit, ipady=self.unit // 2)
        self.message_label = tk.Label(root, textvariable=self.message, font=self.font, anchor="w",
                                      fg=WHITE, bg=NAVY, padx=self.unit, pady=self.unit)
        self.message_label.pack(fill="x")
        line = tk.Frame(root, bg=NAVY)
        line.pack(fill="x", padx=self.unit, pady=(0, self.unit))
        self.pick = tk.Button(line, text="1   Drag from here", bg=MINT, fg=NAVY, font=self.font,
                              relief="flat", bd=0, cursor="crosshair", padx=self.unit, pady=self.unit)
        self.pick.pack(side="left")
        self.pick.bind("<ButtonRelease-1>", self.drop)
        self.choose = tk.Button(line, text="Select A’s Review", command=self.choose_review,
                               bg="#275172", fg=WHITE, font=self.font, relief="flat", bd=0,
                               padx=self.unit, pady=self.unit)
        self.choose.pack(side="left", padx=self.unit)
        tk.Button(line, text="Stop", command=self.close, font=self.font, relief="flat",
                  bg="#8b374c", fg=WHITE, bd=0, padx=self.unit, pady=self.unit).pack(side="right")
        tk.Label(line, textvariable=self.time_left, bg=NAVY, fg=GOLD, font=self.font).pack(
            side="right", padx=self.unit * 2)
        tk.Label(line, text="Local only   ·   Esc exits", bg=NAVY,
                 fg="#c2d6e8", font=self.small).pack(pady=self.unit)
        root.update_idletasks()
        control_width = max(round(672 * scale), line.winfo_reqwidth() + 2 * self.unit)
        top = y + self.a.winfo_reqheight() + round(126 * scale)
        prepare(root, "Cinder  ·  Object check", (w - control_width) // 2, top)
        root.geometry(f"{control_width}x{root.winfo_reqheight()}")
        root.deiconify()
        root.update_idletasks()
        self.surfaces = []
        for page in (canvas, other):
            surface = ButtonSurface(page)
            stack.callback(surface.close)
            self.surfaces.append(surface)
            surface.position("preview", 31, 43)
            surface.position("review", width - 221, 43)
        self.first, self.second = self.surfaces
        root.report_callback_exception = lambda *_: self.finish("interrupted")

    def _review(self):
        return dict(self.first.proof().controls)["review"]

    def choose_review(self):
        """A practice-only alternative. The surface owns the button and supplies its bounds."""
        if self.phase == "pick":
            self._begin(tuple(map(round, self._review().bounds.at(.5, .5))), "card")

    def drop(self, event):
        if self.phase != "pick":
            return
        self._begin((event.x_root, event.y_root), "drag")

    def _begin(self, point, method):
        review = self._review()
        try:
            review.bounds.fraction(*point)
        except ValueError:
            self.report["missed_drops"] += 1
            self.message.set("Missed Review. Click Select A’s Review to pick it directly.")
            return
        if self.first.user.WindowFromPoint(_point(*point)) != review.handle:
            self.finish("covered")
            return
        self.phase = "checking"
        self.report["method"] = method
        self.pick.configure(state="disabled", bg=PANEL)
        self.choose.configure(state="disabled", bg=PANEL)
        self.hint.delete("drop")
        self.message.set("Checking the original button…   Keep both cards visible.")
        self.pending = PickedObject(self.layer, *point, clock=self.ink.clock)
        if self.pending.host.top != self.first.window or self.pending.host.leaf != review.handle:
            self.finish("wrong_window")

    def _select(self):
        self.source, self.pending = self.pending, None
        tag = self.track.select(self.source)
        self.line = f"guide window {tag} frame 0 0 100 100 @mint"
        if self.ink.submit(self.line) != "accepted" or self.ink.submit(self.line) != "duplicate":
            raise ValueError("Unexpected decision.")
        self.end = min(self.end, self.ink.clock() + 22)
        self.report["observations"].append("picked_a")
        self.phase = "pinned"
        self.message.set("2   Click Move A. Watch the corners follow Review.")
        self.move.configure(state="normal", bg=MINT)

    def move_target(self):
        if self.phase != "pinned" or not self.first.active():
            return
        self.phase = "moving"
        self.before = self._review().bounds
        self.before_client = self.first.proof().client
        self.move.configure(state="disabled", bg=PANEL)
        self.a.geometry(f"+{self.x + self.unit * 2}+{self.y + self.unit}")
        self.first.position("review", self.width - 244, self.height - 92)
        self.message.set("Checking window and object motion…")

    def _measure(self):
        if not self.track.refresh() or "guide" not in self.track.pins:
            raise ValueError("Unexpected loss.")
        box = self._review().bounds
        if self.track.status()["window"]["object_px"] != box.xyxy:
            raise ValueError("Wrong object position.")
        if box != self.last_box:
            # Transfer only the guide region. No pixels are read from either card.
            from PIL import Image
            image = self.painter.paint(self.ink)
            blank = Image.new("RGBA", self.layer.size)
            a, b, c, d = box.xyxy
            crop = (a-12, b-12, c+12, d+12)
            blank.paste(image.crop(crop), crop)
            if not blank.getbbox() or not self.track.matches():
                raise ValueError("Presentation changed.")
            self.layer.present(blank)
            if not self.track.matches():
                raise ValueError("The guide blocks the original button.")
            self.last_box = box
        if self.phase == "moving" and box != self.before and self.before_client != self.first.proof().client:
            self.report["observations"].append("followed_both")
            self.phase = "switch"
            self.switch.configure(state="normal", bg=GOLD)
            self.message.set("3   Click Switch to B. The corners should disappear.")

    def _leave(self):
        if self.track.refresh() or not self.source.closed or self.track.pins:
            raise ValueError("Unexpected tracking after a switch.")
        self.layer.close()
        self.layer = None
        self.report["observations"].append("lost_on_b")
        self.phase = "return"
        self.switch.configure(state="disabled", bg=PANEL)
        self.move.configure(text="4   Return to A", state="normal", bg=MINT)
        self.message.set("4   Click Return to A. The frame should stay gone.")

    def tick(self):
        self.timer = None
        now = self.ink.clock()
        if now >= self.end or now - self.last_tick > .85:
            self.finish("timeout" if now >= self.end else "slow")
            return
        self.last_tick = now
        self.time_left.set(f"{math.ceil(self.end - now)} s")
        try:
            if self.phase == "checking" and self.pending.advance():
                self._select()
            if self.phase == "switch" and self.second.active():
                self._leave()
            elif self.phase in ("pinned", "moving", "switch"):
                self._measure()
            elif self.phase == "return" and self.first.active():
                self.report["observations"].append("returned_to_a")
                if (self.track.tag or self.track.pins or self.ink.submit(self.line) != "duplicate"
                        or len(self.ink.used) != 1 or self.ink.tracking_status()["lost"] != ["guide"]):
                    raise ValueError("Old cue replayed.")
                self.report["observations"].append("retry_ignored")
                self.finish("passed")
                return
        except (OSError, ValueError, RuntimeError):
            self.finish("lost")
            return
        self.timer = self.root.after(27, self.tick)

    def finish(self, result):
        if self.phase in ("finished", "closed"):
            return
        self.report.update(result=result, stage=self.phase)
        self.phase = "finished"
        self.hide()
        self.message.set("Passed   ·   The guide stayed gone. One decision, no replay."
                         if result == "passed" else "Stopped   ·   Guide cleared. Close to finish.")
        self.timer = self.root.after(1700, self.close)

    def hide(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.layer:
            self.layer.close()
            self.layer = None
        if self.pending:
            self.pending.close()
            self.pending = None
        self.ink.hide()

    def close(self, *_):
        if self.phase == "closed":
            return
        self.report.setdefault("stage", self.phase)
        self.report["elapsed_s"] = round(time.monotonic() - self.started, 2)
        self.phase = "closed"
        try:
            self.hide()
        finally:
            self.root.quit()


def _point(x, y):
    from ctypes.wintypes import POINT
    return POINT(x, y)


def launch():
    from aurora_buddy_overlay_check import setup

    try:
        setup()
        with ExitStack() as stack:
            for category in ("buddy", "visual", "projection"):
                lease = DisplayLease(category)
                lease.acquire()
                stack.callback(lease.close)
            root = tk.Tk()
            stack.callback(root.destroy)
            root.withdraw()
            practice = ObjectPractice(root, stack)
            root.mainloop()
            practice.close()
        print(json.dumps(practice.report))
        return 0 if practice.report["result"] in ("closed", "passed") else 2
    except (OSError, RuntimeError, ValueError, tk.TclError):
        print(json.dumps({"case": "object", "result": "unavailable"}))
        return 2
