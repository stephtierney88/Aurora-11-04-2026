"""Supervised Live Ink practice on two owned Windows cards. No capture or input injection."""

from __future__ import annotations

from contextlib import ExitStack
import json
import tkinter as tk

from aurora_buddy_feed import DisplayLease
from aurora_buddy_ink_bar import InkBar
from aurora_buddy_object_practice import GOLD, MINT, NAVY, PANEL, WHITE, _point
from aurora_buddy_win32 import ButtonSurface


class Drag:
    """Keep one local gesture until release. Never keep a pointer trail."""

    def __init__(self):
        self.start = None
        self.moved = False

    def press(self, event):
        self.start = event.x_root, event.y_root
        self.moved = False

    def motion(self, event):
        if self.start and event.state & 0x100:  # Tk Button1Mask
            x, y = self.start
            self.moved |= max(abs(x - event.x_root), abs(y - event.y_root)) >= 6

    def take(self):
        moved = self.moved
        self.start = None
        self.moved = False
        return moved


def control(surface, name):
    return dict(surface.proof().controls)[name]


def review_position(surface):
    """Measure the card origin and its button's local origin in one sample."""
    proof = surface.proof()
    box = dict(proof.controls)["review"].bounds
    left, top = proof.client.left, proof.client.top
    return (left, top), (box.left - left, box.top - top)


def accepts(surface, target, x, y):
    """An inactive card can receive a drop from the controller. Require the exact child."""
    a, b, c, d = target.bounds.xyxy
    return (a <= x < c and b <= y < d
            and surface.user.WindowFromPoint(_point(x, y)) == target.handle)


class WindowLesson(InkBar):
    """A guided layout for the real picker, admission, presentation and teardown paths."""

    def __init__(self, root, stack):
        self.phase = "opening"
        self.report = dict(case="window_lesson", result="closed", observations=[],
                           missed_drops=0, recording=False, provider=False)
        self.drag = Drag()
        self.source = self.guide_until = None
        self.lines = {}
        self.switched = False
        super().__init__(root, 90)
        stack.callback(self.exit)
        self.started = self.ink.clock()
        self.prompt = tk.StringVar(root)
        self._layout(stack)
        self.show()
        if not self.layer:
            raise ValueError("Check the display and close other Buddy layers.")
        self._offer("a")

    def _layout(self, stack):
        root = self.root
        w, h = root.winfo_screenwidth(), root.winfo_screenheight()
        if w < 1152 or h < 700:
            raise ValueError("Use a primary display of at least 1152 × 700.")
        # Keep the actual picker widget and its release binding. No practice shortcut.
        for widget in (self.options, self.fold, self.controls, self.auto, self.pick, self.fresh, self.dial_panel.start,
                       self.dial_panel.gears_button, self.hud, self.status):
            widget.pack_forget()
        root.title("Cinder   /   Guided Live Ink")
        self.stop.configure(text="Stop", command=self.stop_lesson, bg="#8b384c")
        self.object_pick.pack_forget()
        self.object_pick.configure(font=self.font, padx=self.pad, pady=self.pad, fg=NAVY,
                                   disabledforeground="#b3cce4")
        self.object_pick.pack(side="left")
        self.object_pick.bind("<ButtonPress-1>", self.press, add="+")
        self.object_pick.bind("<B1-Motion>", self.drag.motion)
        tk.Label(self.strip, textvariable=self.prompt, bg=self.strip["bg"], fg=WHITE, font=self.font,
                 justify="left", anchor="w", width=1, height=2).pack(
                     side="left", padx=self.pad, fill="x", expand=True)
        tk.Label(root, text="Local practice    ·    No recording    ·    Esc exits",
                 bg=self.strip["bg"], fg="#aac4de", font=self.status["font"]).pack(pady=(0, self.pad))
        self.width = min(890, max(455, round(.38*w)))
        self.y = max(16, round(.42*h - 194*self.factor))
        self.x = round(.415*w) - self.width
        self.a, self.first, self.hint_a, self.move = self._card(
            stack, "A", self.x, MINT, "2   Move A", self.move_a)
        self.b, self.second, self.hint_b, self.switch = self._card(
            stack, "B", w-self.x-self.width, GOLD, "3   Switch to B", self.switch_b)
        width = min(w-40, round(720*self.factor))
        root.geometry(f"{width}x{root.winfo_reqheight()}+{(w-width)//2}+{round(.69*h)}")
        root.deiconify()
        root.update_idletasks()

    def _card(self, stack, code, left, color, action, callback):
        win = tk.Toplevel(self.root)
        win.title(f"Cinder   /   {code}")
        win.configure(bg=NAVY)
        win.resizable(False, False)
        win.attributes("-topmost", True)
        win.geometry(f"+{left}+{self.y}")
        win.protocol("WM_DELETE_WINDOW", self.exit)
        win.bind("<Escape>", self.exit)
        hint = tk.Label(win, bg=NAVY, fg=color, font=self.font, anchor="w", width=1,
                        text=f"{code}    ·    Same names, different buttons")
        hint.pack(fill="x", padx=self.pad*2, pady=self.pad)
        canvas = tk.Canvas(win, bg=PANEL, width=self.width, height=max(155, round(135*self.factor)),
                           highlightthickness=0)
        canvas.pack()
        button = tk.Button(win, text=action, command=callback, bg=PANEL, fg=NAVY, font=self.font,
                           bd=0, relief="flat", state="disabled", disabledforeground="#9eb8d1")
        button.pack(fill="x", padx=self.pad, pady=self.pad, ipady=self.pad//2)
        win.update_idletasks()
        surface = ButtonSurface(canvas)
        stack.callback(surface.close)
        surface.position("preview", 22, 32)
        surface.position("review", self.width-212, 32)
        return win, surface, hint, button

    def keep_clear(self, controller):
        cards = [self.layer.api.client_rect(s.window) for s in (self.first, self.second)]
        return (controller, *(tuple(int(k/self.scale) for k in rect) for rect in cards))

    def sync_window(self):
        super().sync_window()
        self.window_row.pack_forget()  # The lesson shows the current target in the card header.

    def sync_cue(self):
        super().sync_cue()
        self.cue_row.pack_forget()

    def _offer(self, code):
        first = code == "a"
        self.phase = "pick_" + code
        self.surface, self.name = (self.first, "review") if first else (self.second, "preview")
        self.target = "Review in A" if first else "Preview in B"
        left = self.width-212 if first else 22
        self.surface.canvas.create_rectangle(left-7, 25, left+197, 119, tags="drop",
                                             outline=MINT if first else GOLD, width=3)
        step = 1 if first else 4
        hint = self.hint_a if first else self.hint_b
        hint.configure(text="A    ·    Drop on Review    ↘" if first else "B    ·    ↙    Drop on Preview")
        self.object_pick.configure(text=f"{step}   Drag to object", state="normal",
                                   bg=MINT if first else GOLD)
        self.prompt.set(f"Hold the button on the left.\nDrag it onto {self.target} and release.")

    def press(self, event):
        if self.phase.startswith("pick_") and not self.expired():
            self.drag.press(event)
            self.prompt.set(f"Keep holding.\nRelease on {self.target}.")

    def pick_object(self, event):
        moved = self.drag.take()
        if not self.phase.startswith("pick_") or self.expired():
            return
        target = control(self.surface, self.name)
        if not moved or not accepts(self.surface, target, event.x_root, event.y_root):
            self.report["missed_drops"] += 1
            self.prompt.set(f"Missed. Hold and drag again.\nRelease on {self.target}.")
            return
        self.phase = "reading_" + self.phase[-1]
        self.surface.canvas.delete("drop")
        self.object_pick.configure(state="disabled", bg=PANEL)
        self.prompt.set(f"Checking {self.target}…\nKeep the cards still.")
        super().pick_object(event, expected=(self.surface.window, target.handle))
        if not self.pending_object:
            self.fail("unavailable")

    def bind_pick(self, source, point):
        super().bind_pick(source, point)
        self.source = source
        key = self.phase[-1]
        text = ("Review checks the work." if key == "a" else "Preview shows the draft.")
        color = "mint" if key == "a" else "gold"
        # A normal frame adds five scaled pixels outside its bounds. Bring
        # its elbows just inside the button so the hit test samples real ink.
        a, b, c, d = control(self.surface, self.name).bounds.xyxy
        inset = 5 * self.painter.scale * self.scale + 4
        x, y = round(100*inset/(c-a)), round(100*inset/(d-b))
        line = (f"{key} window {self.pick_tag} cue ms=750 -> "
                f"frame {x} {y} {100-x} {100-y} @{color} | {text}")
        if self.issue(line) != "accepted" or self.issue(line) != "duplicate":
            raise ValueError("Check the pinned cue.")
        self.guide_until = self.ink.playback.current.watch.until
        self.lines[key] = line
        self.phase = "show_" + key
        self.report["observations"].append("drag_" + key)

    def _verify_guide(self, key):
        """Compare UIA to the independent native rectangle, then hit-test a painted corner."""
        window = self.ink.window
        target = control(self.surface, self.name)
        if (window.status()["window"].get("object_px") != target.bounds.xyxy
                or set(window.pins) != {key} or not self.ink.board.layers.visible(key)
                or self.source.host.leaf != target.handle or not window.matches()):
            raise ValueError("Lost the original guide.")
        a, b, c, d = target.bounds.xyxy
        scale = self.scale
        left, top = (a+scale-1)//scale, (b+scale-1)//scale
        pixels = self.painter.frame.load()
        for y in range(top, min(top+12, d//scale)):
            for x in range(left, min(left+24, c//scale)):
                if pixels[x, y][3] and accepts(self.surface, target, x*scale, y*scale):
                    return
        raise ValueError("No exposed ink on the button.")

    def move_a(self):
        if self.phase != "move" or self.expired() or not self.first.active():
            return
        self.phase = "moving"
        self.before = review_position(self.first)
        self.move.configure(state="disabled", bg=PANEL)
        self.a.geometry(f"+{self.x+16}+{self.y+10}")
        self.first.position("review", self.width-230, 60)
        self.prompt.set("Checking both movements…")

    def switch_b(self):
        if self.phase == "switch" and not self.expired() and self.second.active():
            self.switched = True

    def _quiet(self):
        ink = self.ink
        return not (ink.playback.current or ink.playback.pending or ink.board.motion.watch
                    or ink.buddy.bubble or ink.board.marks())

    def _correct(self):
        ink = self.ink
        old = self.lines["a"]
        if (not self.source.closed or ink.window.tag or ink.window.pins or not self._quiet()
                or ink.window.last != {"active": False, "state": "lost"}
                or self.issue(old) != "duplicate" or self.issue("late" + old[1:]) is not None
                or set(ink.used) != {"a"}):
            raise ValueError("Old guide still active.")
        self.report["observations"].extend(("lost_on_b", "stale_refused", "retry_ignored"))
        self.guide_until = None
        self.switch.configure(state="disabled", bg=PANEL)
        self.hint_a.configure(text="A    ·    Guide released")
        self._offer("b")

    def dismiss(self):
        if self.phase != "dismiss" or self.expired() or not self.second.active():
            return
        if not self.ink.window.matches() or self.issue("end remove b@1") != "accepted":
            self.fail("lost")
            return
        self.phase = "clearing"
        self.switch.configure(state="disabled", bg=PANEL)

    def draw(self):
        super().draw()
        if self.done or not self.layer:
            return
        try:
            self._observe()
        except (ValueError, OSError, RuntimeError):
            self.fail("lost")

    def _observe(self):
        window = self.ink.window
        events = self.report["observations"]
        if self.guide_until and self.phase not in ("clearing", "hide"):
            left = self.guide_until - self.ink.clock()
            if left <= 0:
                self.fail("guide_expired")
                return
            if left < 10:
                hint = self.hint_a if self.surface is self.first else self.hint_b
                hint.configure(text=f"{self.target}    ·    Guide expires in {self.remaining(left)}")
        if self.phase.startswith("reading_") and not self.pending_object:
            self.fail("unverified")
        elif self.phase in ("show_a", "show_b"):
            if not window.tag or not self.ink.playback.current:
                raise ValueError("Target gone.")
            if not self.ink.buddy.bubble or not self.ink.buddy.bubble.done:
                return
            key = self.phase[-1]
            self._verify_guide(key)
            events.append("caption_and_hit_" + key)
            if key == "a":
                self.phase = "move"
                self.hint_a.configure(text="A    ·    Follow Review")
                self.move.configure(state="normal", bg=MINT)
                self.prompt.set("2   Click Move A.\nWatch the corners follow Review.")
            else:
                self.phase = "dismiss"
                self.hint_b.configure(text="B    ·    Preview instead")
                self.switch.configure(text="5   Dismiss guide", command=self.dismiss, state="normal", bg=GOLD)
                self.prompt.set("5   Click Dismiss guide in B.\nOnly Preview should be marked.")
        elif self.phase == "moving" and window.tag:
            before, button = self.before
            current, local = review_position(self.first)
            if current != before and local != button:
                self._verify_guide("a")
                events.append("followed_both")
                self.phase = "switch"
                self.switch.configure(state="normal", bg=GOLD)
                self.hint_b.configure(text="B    ·    Preview instead?")
                self.prompt.set("3   Click Switch to B.\nThe first guide should disappear.")
        elif self.phase == "switch" and self.second.active():
            # Windows changes foreground on press. Wait for the actual button release.
            if self.switched:
                self._correct()
        elif self.phase == "clearing":
            if (not self._quiet() or self.issue(self.lines["b"]) != "duplicate"
                    or self.issue("end remove b@1") != "duplicate" or not window.tag):
                raise ValueError("Dismissal did not hold.")
            events.append("dismissed")
            self.phase = "hide"
            self.hint_b.configure(text="B    ·    Guide dismissed")
            self.toggle.configure(text="6   Hide", command=self.hide_guide)
            self.prompt.set("6   Click Hide above.\nCinder should disappear.")
        elif self.phase in ("move", "moving", "dismiss", "switch", "hide") and not window.tag:
            raise ValueError("The target is no longer live.")

    def hide(self):
        # An unmap, lag fence or display failure cannot count as the operator's Hide.
        if self.done:
            super().hide()
        else:
            self.fail("hidden_early")

    def hide_guide(self):
        if self.phase != "hide" or self.expired():
            return
        layer = self.layer
        super().hide()
        if (layer and not layer.window and self.source.closed and not self.ink.window.tag and not self.ink.window.pins
                and set(self.ink.used) == {"a", "b", "end"} and self._quiet()):
            self.phase = "stop"
            self.report["observations"].append("hidden")
            self.toggle.configure(text="Hidden", state="disabled")
            self.stop.configure(text="7   Stop", bg=MINT, fg=NAVY)
            self.prompt.set("7   Click Stop to finish.\nNo guide should remain.")
        else:
            self.fail("hidden_early")

    def stop_lesson(self):
        if not self.expired():
            if self.phase == "stop":
                self.report.update(result="passed")
                self.report["observations"].append("stop")
            self.exit()

    def fail(self, reason):
        if not self.done:
            self.report.update(result=reason)
            self.exit()

    def exit(self, *_):
        if self.done:
            return
        if self.result == "interrupted":
            self.report.update(result=self.result)
        elif self.end and self.ink.clock() >= self.end:
            self.report.update(result="timeout")
        self.report.update(stage=self.phase, elapsed_s=round(self.ink.clock()-self.started, 2),
                           decisions=len(self.ink.used))
        super().exit()


def launch():
    from aurora_buddy_overlay_check import setup

    try:
        setup()
        with ExitStack() as stack:
            for category in ("buddy", "visual"):
                lease = DisplayLease(category)
                lease.acquire()
                stack.callback(lease.close)
            root = tk.Tk()
            stack.callback(root.destroy)
            root.withdraw()
            lesson = WindowLesson(root, stack)
            root.mainloop()
            lesson.exit()
        print(json.dumps(lesson.report))
        return 0 if lesson.report["result"] in ("closed", "passed") else 2
    except (OSError, RuntimeError, ValueError, tk.TclError):
        print(json.dumps({"case": "window_lesson", "result": "unavailable"}))
        return 2
