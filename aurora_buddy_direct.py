"""An optional standalone Little Buddy controlled by a single attached JSON stream."""
from __future__ import annotations

from queue import Empty
import json
import sys
import time
import tkinter as tk

from aurora_avatar_effects import animated
from aurora_avatar_markup import MarkupBoard
from aurora_avatar_markup_view import paint
from aurora_buddy_feed import DisplayLease
from aurora_buddy_bubble import button
from aurora_buddy_link import DirectLink, Stdio
from aurora_buddy_panel import BuddyWindow


class DirectWindow(BuddyWindow):
    """Reuse the local speech controls and one shared markup board, never the Aurora feed."""
    def __init__(self, host, seconds, character, source, sink, *, continuous=False):
        self.link = self.io = self.pump = None
        self.preview = MarkupBoard(clock=time.monotonic,continuous=continuous)
        self.visual = DisplayLease("visual")
        self.preview.character = character
        self.preview.show_character(True)
        self.ends = time.monotonic()+seconds
        self.remaining = seconds
        self.painted = False
        self.compact = False
        self.ready = False
        self.outcome = "closed"
        self.worst_tick = 0.
        self.last_tick = None
        self.ticks = self.slow = 0
        super().__init__(host, standalone=True, feed=self._feed)
        try:
            self.title("Little Buddy  ·  Codex direct")
            self.arm_button.configure(text="Allow Codex cues")
            self.fold_button = button(self.voice_button.master,"Fold",self.toggle_fold)
            self.fold_button.pack(side="right",padx=6)
            self.character.set(character)
            self.stage.configure(width=544, height=270)
            self.minsize(450, 448)
            self.preview.place(170, 524)
            self.link = DirectLink(self.buddy, self.preview)
            self.io = Stdio(source, sink, self.link)
            self.visual.acquire()
            self.link.arm()
            self.listen.set(True)
            self._update_status()
            self.io.start()
            self.pump = self.after(30, self._drain)
        except BaseException:
            self._shutdown()
            self.destroy()
            raise

    def toggle_fold(self):
        """Keep the local Stop button reachable without covering the work area."""
        self.compact = not self.compact
        row = self.actions["Markup…"].master
        if self.compact:
            self.stage.pack_forget()
            row.pack_forget()
            self.minsize(450,125)
            self.fold_button.configure(text="Expand")
        else:
            row.pack(fill="x",pady=(8,2),before=self.arm_button.master)
            self.stage.pack(fill="x",before=row)
            self.minsize(450,448)
            self.fold_button.configure(text="Fold")
        self.geometry("")
        self.render()

    def surface_changed(self, projected):
        self.link.change_surface(projected)
        self._measure_viewport()
        if self.ready and not self.closed and not self.link.closed:
            self.io.reply("surface",**self.link.status())
            self._update_status()
            self.render()

    def _feed(self):
        if not self.link or not self.buddy.epoch:
            raise ValueError("Resume the Codex link on the controller first.")
        return self.link.snapshot()

    def visual_snapshot(self):
        return self._feed()["visual_cues"]

    def _update_status(self):
        if not self.link:
            return
        b = self.preview
        source = ("Codex continuous" if b.continuous else "Codex direct") if self.buddy.epoch else "Codex paused"
        surface = "On screen" if self._markup_window and self._markup_window.layer else "Preview"
        detail = b.target_notice or ("Visual cues off" if self.buddy.epoch and not b.listening
                                    else f"{len(b.suggestions)} marks")
        self._note(f"{source}  ·  {surface}  ·  {self.remaining}s left  ·  {self.buddy.audio}\n{detail}",
                   warn=bool(b.target_notice))

    def markup(self):
        from aurora_avatar_markup_panel import MarkupWindow
        if not self._markup_window or self._markup_window.closed:
            self._markup_window = MarkupWindow(self,shared_board=self.preview,shared_lease=self.visual)
            self._markup_window.title("Little Buddy  ·  Codex marks")
        else:
            self._markup_window.deiconify()
            self._markup_window.lift()
        return self._markup_window

    def _choose_character(self, event=None):
        super()._choose_character(event)
        self.preview.control()
        self.preview.character = self.character.get()
        if self._markup_window:
            self._markup_window.character.set(self.preview.character)
            self._markup_window.render()
        self._update_status()
        self.render()

    def motion(self):
        self.preview.reduced = self.reduce.get()
        if self._markup_window:
            self._markup_window.reduced.set(self.preview.reduced)
            self._markup_window.render()
        super().motion()

    def _resized(self, event):
        if hasattr(self.stage, "_aurora_frame"):
            self.stage._aurora_frame = None
        super()._resized(event)
        self._measure_viewport()

    def _measure_viewport(self):
        if not self.link:return
        pad=self._markup_window
        if pad and pad.layer:
            rect=getattr(pad.layer,"rect",None)
            if rect:self.link.viewport=(rect[2]-rect[0],rect[3]-rect[1])
        else:
            canvas=pad.pad if self.compact and pad and pad.pad.winfo_ismapped() else self.stage
            self.link.viewport=(canvas.winfo_width(),canvas.winfo_height())
            if self.compact and min(self.link.viewport)<=1:
                # A supervised fixture may start folded before the first layout.
                self.link.viewport=(self.stage.winfo_reqwidth(),self.stage.winfo_reqheight())

    def _draw_stage(self, frame):
        if self.compact:
            return
        board = self.preview
        # Practice gestures from a local button stay local. A message about a
        # real target must never implicitly point at the mock Review button.
        practice = (self.buddy.origin=="local" and self.buddy.bubble and not
                    (board.ink or board.suggestions or board.motion.watch or board.motion.move))
        if practice:
            if self.painted:
                self.stage.delete("ink")
                if hasattr(self.stage,"_aurora_frame"):
                    self.stage._aurora_frame = None
                self._drawn = None
            self.painted = False
            super()._draw_stage(frame)
        else:
            if not self.painted:
                self.stage.delete("foreground")
                if hasattr(self.stage,"_aurora_frame"):
                    self.stage._aurora_frame = None
            self.painted = True
            # Speech may suggest an expression. Only an explicit visual cue
            # supplies a direction, a pointer or a named target.
            b = self.buddy
            react = frame.pose.face if (b.emote and b.clock()-b.started<2.1 and
                                       b.started>=board._cutoff_mono) else None
            paint(self.stage,board,reaction=react)

    def arm(self):
        if not self.listen.get():
            self.hide()
            return
        try:
            self.visual.acquire()
            self.link.arm()
        except (ValueError,OSError) as exc:
            self.hide()
            self._note(str(exc),warn=True)
            return
        self.stopped = False
        if self._markup_window:
            self._markup_window.cues.set(True)
            self._markup_window.render()
        self._update_status()
        self.render()

    def hide(self, _event=None):
        if self.link:
            self.link.disarm()
        self.visual.close()
        result = super().hide(_event)
        if self.io and not self.closed:
            self.io.reply("paused",**self.link.status())
        return result

    def _moved(self, event):
        if (event.widget is self and self._geometry and self.link and self.buddy.epoch and
                (self.preview.motion.watch or self.preview.motion.move or
                 self.link.pending or self.buddy.clip) and self._geometry!=(
                     self.winfo_rootx(), self.winfo_rooty(), self.winfo_width())):
            self.hide()
        super()._moved(event)

    def _sync_pad(self):
        pad = self._markup_window
        if pad and not pad.closed:
            if self.preview.character!=self.character.get():
                self.character.set(self.preview.character)
            if self.preview.reduced!=self.buddy.reduced:
                self.reduce.set(self.preview.reduced)
                super().motion()

    def _drain(self):
        self.pump = None
        if self.closed:
            return
        now = time.monotonic()
        if self.last_tick is not None:
            gap = now-self.last_tick
            self.worst_tick = max(self.worst_tick,gap)
            self.ticks += 1
            self.slow = self.slow+1 if gap>.55 else 0
        self.last_tick = now
        if self.io.halt.is_set() or now>=self.ends or self.slow>=3:
            self.outcome = self.io.reason if self.io.halt.is_set() else (
                "timeout" if now>=self.ends else "slow display")
            self.close()
            return
        self.remaining = max(0,int(self.ends-now+.999))
        self._sync_pad()
        self._measure_viewport()
        try:
            if not self.ready:
                # A slow initial layout can leave a 1x1 canvas past the first timer.
                if not self.compact and (not self.stage.winfo_ismapped() or min(self.link.viewport)<=1):
                    self.pump = self.after(30, self._drain)
                    return
                self.ready = True
                self.io.reply("ready",seconds=self.remaining,**self.link.status())
            for _ in range(4):
                try:
                    stamp, generation, request = self.io.incoming.get_nowait()
                except Empty:
                    break
                if set(request)=={"status"} and request["status"] is True:
                    self.io.reply("status",seconds_left=self.remaining,**self.link.status())
                    continue
                try:
                    decisions = self.link.submit(request,received=stamp,generation=generation)
                except ValueError as exc:
                    self.io.reply("refused",reason=str(exc))
                    continue
                self.io.reply("receipt",items=decisions)
            changed = self.link.advance()
            if changed:
                self.render()
                if self._markup_window:
                    self._markup_window.render()
                self.io.reply("delivery",items=changed,**self.link.status())
            elif self.preview.listening and self.winfo_ismapped():
                self._draw_stage(self.buddy.frame())
            self._update_status()
        except Exception:
            self.outcome = "display interrupted"
            self.close()
            raise
        if not self.closed:
            active = not self.compact and not self.preview.reduced and (
                self.preview.motion.deadlines(now,False) or any(animated(m) for m in self.preview.marks()))
            self.pump = self.after(40 if active or self.link.pending else 100,self._drain)

    def _shutdown(self):
        if self.closed:
            return
        self._cancel("pump")
        if self.link:
            self.link.close()
        try:
            super()._shutdown()
        finally:
            self.visual.close()
            self.preview.close()
            if self.io:
                self.io.reply("ended",reason=self.outcome,ticks=self.ticks,
                              max_tick_ms=round(self.worst_tick*1000),**self.link.status())
                self.io.close()


def launch_direct(seconds, character, *, continuous=False):
    """Run until Exit, stdin EOF, an explicit stop, a failed link or its fixed timeout."""
    src, dst = getattr(sys.stdin,"buffer",None), getattr(sys.stdout,"buffer",None)
    source, sink = getattr(src,"raw",src), getattr(dst,"raw",dst)
    if source is None or sink is None:
        return 2
    root = None
    try:
        root = tk.Tk()
        root.withdraw()
        window = DirectWindow(root, seconds, character, source, sink, continuous=continuous)
        def failed(*_error):
            window.outcome = "display interrupted"
            window.close()
        root.report_callback_exception = failed
        root.mainloop()
        return 0 if window.outcome in ("closed","end of input","stopped","timeout") else 2
    except (ValueError, OSError, tk.TclError):
        print(json.dumps(dict(event="unavailable",reason="Close the other Buddy or check the display.")),flush=True)
        return 2
    finally:
        if root:
            try:root.destroy()
            except tk.TclError:pass
