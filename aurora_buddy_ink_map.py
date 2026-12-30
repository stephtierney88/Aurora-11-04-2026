"""A schematic of Buddy's live marks. Mouse gestures stay inside this local widget."""

from __future__ import annotations

import math
import tkinter as tk

from aurora_avatar_markup import COLORS
from aurora_buddy_ink_edits import LOCAL_SIZES, plan
from aurora_buddy_live_ink import Glove, project, read_line


class InkMap(tk.Canvas):
    """Centers and bounds are in the active region. Only the editor's Apply sends anything."""

    def __init__(self, parent, editor, width, height):
        super().__init__(parent, bg="#071527", width=width, height=height,
                         bd=0, highlightthickness=0, cursor="crosshair")
        self.editor = editor
        self.radius = max(3, round(4 * editor.bar.factor))
        self.grabbed = None
        self.centers = {}
        self.handle = None
        self.box = None
        self.bind("<Configure>", self.redraw)
        self.bind("<ButtonPress-1>", self.press)
        self.bind("<B1-Motion>", self.drag)
        self.bind("<ButtonRelease-1>", self.release)

    def release(self, _event=None):
        self.grabbed = None

    def reset(self):
        self.release()
        self.centers.clear()
        self.handle = None
        self.box = None
        self.delete("all")

    def _frame(self, ink):
        """Letterbox the active screen or region. No capture, desktop lookup or hit testing."""
        w, h = self.winfo_width(), self.winfo_height()
        x, y, u, v = ink.region
        vw, vh = ink.link.viewport
        rw, rh = (u - x) * vw, (v - y) * vh
        pad = self.radius + 3
        scale = min((w - 2 * pad) / rw, (h - 2 * pad) / rh)
        dx, dy = rw * scale, rh * scale
        a, b = (w - dx) / 2, (h - dy) / 2
        self.area = a, b, dx, dy
        self.create_rectangle(a, b, a + dx, b + dy, outline="#346184", fill="#0e2340")
        for i in range(1, 4):
            self.create_line(a + i * dx / 4, b, a + i * dx / 4, b + dy, fill="#193554")
            self.create_line(a, b + i * dy / 4, a + dx, b + i * dy / 4, fill="#193554")

    def redraw(self, _event=None):
        self.centers.clear()
        self.handle = None
        self.box = None
        self.delete("all")
        bar = self.editor.bar
        if not self.winfo_manager() or not bar.layer or min(self.winfo_width(), self.winfo_height()) < 32:
            return
        ink = bar.ink
        self._frame(ink)
        order = ink.board.layers.order
        current = self.editor.current
        selected = current["ref"] if current and current["state"] == "visible" else None
        items = ink.links.items()
        slides = ink.links.slides
        preview = None
        if selected and current["id"] in items:
            item = items[current["id"]]
            try:
                change = read_line("preview " + self.editor.command("edit"))
                if item.ref != selected:
                    raise ValueError("Stale selection.")
                preview = plan(ink, change, item, project(change.coords, ink.region), Glove())
                ink.links.check_layout(preview, change.tool)
                items[item.name] = preview.geometry()
                if change.coords:
                    slides = {k: s for k, s in slides.items() if k != item.name}
            except ValueError:
                preview = None
        pose = ink.links.project(ink.clock(), items=items, slides=slides)
        for item in sorted(pose.values(), key=lambda it: (it.ref == selected, order.index(it.layer))):
            active = item.ref == selected and item.state == "visible"
            props = item.describe(ink.board, ink.region)
            if active and preview:
                props["size"] = preview.size or preview.actions[0][-1].get("size", props.get("size"))
                if preview.color:
                    props["color"] = preview.color
            self._draw(item, [m.points for m in item.marks], props, active)
        for name, binding in ink.links.parents.items():
            if name in pose and binding.source in pose:
                first, last = pose[name].ref, pose[binding.source].ref
                if first in self.centers and last in self.centers:
                    self.create_line(*self.centers[first], *self.centers[last],
                                     fill="#8cb9d8", dash=(2, 3), tags="links")

    def _draw(self, item, points, props, selected):
        a, b, dx, dy = self.area
        x, y, u, v = self.editor.bar.ink.region
        mapped = [tuple(a + (p - x) * dx / (u - x) if i % 2 == 0 else b + (p - y) * dy / (v - y)
                        for i, p in enumerate(segment)) for segment in points]
        xs = [p for seg in mapped for p in seg[::2]]
        ys = [p for seg in mapped for p in seg[1::2]]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        r = self.radius
        col = COLORS.get(props.get("color"), "#aecdf0") if item.state == "visible" else "#627b93"
        if props.get("color") == "Ink":
            col = "#91a7bd"
        for coords in mapped:
            if len(coords) == 4:
                if item.kind in {"ring", "halo", "heart", "frame", "highlight", "arrow"}:
                    shape = self.create_oval if item.kind == "ring" else self.create_rectangle
                    shape(*coords, outline=col, width=2)
                else:
                    self.create_line(*coords, fill=col, width=2)
        if item.state == "visible":
            self.centers[item.ref] = cx, cy
        if selected:
            sized = len(points[0]) == 2 or item.kind in ("image", "orrery")
            if sized:
                unit = LOCAL_SIZES.get(item.kind, (48,))[0]
                rx = ry = max(2.5 * r, 4 * r * props["size"] / unit)
            else:
                rx, ry = max(2.5 * r, max(xs) - cx), max(2.5 * r, max(ys) - cy)
            self.create_rectangle(cx - rx, cy - ry, cx + rx, cy + ry,
                                  outline="#ecf8ff", dash=(3, 3))
            # Reach the handle without grabbing an adjacent mark's center.
            choices = [(cx + ix * rx, cy + iy * ry) for ix, iy in
                       ((1, 1), (1, -1), (-1, 1), (-1, -1))]
            usable = [(x, y) for x, y in choices if r <= x <= self.winfo_width() - r
                      and r <= y <= self.winfo_height() - r]
            if not usable:
                usable = [(min(a + dx, max(a, x)), min(b + dy, max(b, y))) for x, y in choices]
            self.handle = hx, hy = max(
                usable, key=lambda pt: min(math.dist(pt, p) for p in self.centers.values())
            )
            self.box = ((max(xs) - min(xs)) / 2, (max(ys) - min(ys)) / 2,
                        props.get("size") if sized else None)
            self.create_rectangle(hx - r, hy - r, hx + r, hy + r, fill="#7cf3d1", outline="#062032")
        self.create_oval(cx - r, cy - r, cx + r, cy + r, fill=col,
                         outline="#ffffff" if selected else "#06172c", width=2 if selected else 1)

    def press(self, event):
        self.release()
        if not self.centers:
            return
        editor = self.editor
        radius = 2 * self.radius + 1
        pos = event.x, event.y
        resize = self.handle and math.dist(self.handle, pos) <= radius
        if resize:
            ref = editor.current["ref"]
        else:
            ref = min(reversed(self.centers), key=lambda k: math.dist(self.centers[k], pos))
            if math.dist(self.centers[ref], pos) > radius:
                return
            if not editor.current or editor.current["ref"] != ref:
                editor.select(ref)
        row = editor.current
        if not row or row["ref"] != ref or row["state"] != "visible" or ref not in self.centers:
            return
        center = self.centers[ref]
        if self.box is None:
            return
        if row.get("window"):
            editor.bar.feedback("Detach first to keep this position and edit the geometry.")
            return
        if not resize and row.get("attached_to"):
            editor.bar.feedback("Move the leader or detach this drawing first.")
            return
        rx, ry, size = self.box
        if resize:
            try:
                original = int(editor.inputs["scale"].get())
            except ValueError:
                original = 100
            self.grabbed = ref, "resize", center, max(1, math.dist(center, pos)), (original, size)
        else:
            self.grabbed = ref, "move", center, pos, (rx, ry)

    def drag(self, event):
        if not self.grabbed:
            return
        ref, action, center, origin, initial = self.grabbed
        editor = self.editor
        if not editor.current or editor.current["ref"] != ref:
            self.release()
            return
        if action == "move":
            a, b, dx, dy = self.area
            fields = {}
            for i, (key, pointer, edge, span) in enumerate((("x", event.x, a, dx), ("y", event.y, b, dy))):
                value = (center[i] - edge + pointer - origin[i]) * 100 / span
                inset = min(50, math.ceil(initial[i] * 1000 / span) / 10)
                fields[key] = f"{max(inset, min(100 - inset, value)):.1f}"
        else:
            factor = math.dist(center, (event.x, event.y)) / origin
            original, size = initial
            if size is None:
                fields = {"scale": str(max(10, min(400, round(min(400, max(10, original)) * factor))))}
            else:
                _, lo, hi = LOCAL_SIZES.get(editor.current["tool"], (0, 12, 120))
                fields = {"size": str(max(lo, min(hi, round(size * factor)))), "scale": "100"}
        for key, value in fields.items():
            box = editor.inputs[key]
            box.delete(0, "end")
            box.insert(0, value)
        self.redraw()
