"""Revision-qualified transforms on Live Ink groups. No input hooks or second ID ledger."""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
import re

from aurora_avatar_markup import COLORS, parse_cue, revised


EDIT_TOOLS = {"move", "resize", "edit", "restore"}
# These use local artwork in place of the visual mailbox's anchor.
LOCAL_SIZES = {
    "label": (16, 11, 36),
    "spot": (52, 12, 120),
    "arrow": (108, 24, 260),
    "image": (280, 32, 480),
    "orrery": (99, 32, 320),
}
PALETTE = {name.lower(): name for name in COLORS}


@dataclass(frozen=True)
class Edit:
    name: str
    revision: int
    center: tuple = ()
    dimensions: tuple = ()
    scale: int | None = None
    size: int | None = None
    width: int | None = None
    angle: int | str | None = None
    gap: int | None = None
    color: str = ""
    text: str = ""

    @property
    def ref(self):
        return f"{self.name}@{self.revision}"


def _integer(value, label, lo, hi):
    if not re.fullmatch(r"-?[0-9]{1,3}", value) or not lo <= int(value) <= hi:
        raise ValueError(f"Give {label} a whole number from {lo} to {hi}.")
    return int(value)


def parse_edit(tool, args, text, percent):
    """Keep a normalized edit in the original command digest, including its exact target."""
    if not args or not re.fullmatch(r"[A-Za-z0-9_-]{1,22}@[1-9][0-9]{0,3}", args[0]):
        raise ValueError("Use the current ID@revision from Marks, for example move 1@1 44 45.")
    name, _, rev = args[0].partition("@")
    if int(rev) > 2048:
        raise ValueError("Use a current mark revision from 1 to 2048.")
    args = args[1:]
    fields = {}
    if text and (tool != "edit" or len(text) > 64 or not text.isprintable()):
        raise ValueError("Only edit accepts label text. Use at most 64 printable characters.")
    if tool == "move" and len(args) == 2:
        fields["center"] = tuple(map(percent, args))
    elif tool == "resize" and len(args) == 1:
        fields["scale"] = _integer(args[0], "scale", 10, 400)
    elif tool == "resize" and len(args) == 2:
        fields["dimensions"] = tuple(map(percent, args))
    elif tool == "edit":
        limits = {"width": (1, 16), "size": (11, 480), "gap": (0, 96),
                  "angle": (-360, 360), "scale": (10, 400)}
        for token in args:
            if token.startswith("@"):
                color = PALETTE.get(token[1:].lower())
                if not color or "color" in fields:
                    raise ValueError("Use one palette color such as @sky.")
                fields["color"] = color
                continue
            key, sep, value = token.partition("=")
            if not sep or key in fields or key not in (*limits, "x", "y"):
                raise ValueError("Use x= y=, scale=, size=, width=, angle=, gap= or @color once each.")
            if key in ("x", "y"):
                fields[key] = percent(value)
            elif key == "angle" and value.lower() == "auto":
                fields[key] = "auto"
            else:
                number = _integer(value, key, *limits[key])
                fields[key] = number % 360 if key == "angle" else number
        if ("x" in fields) != ("y" in fields):
            raise ValueError("Move the center with both x= and y=.")
        if "x" in fields:
            fields["center"] = fields.pop("x"), fields.pop("y")
        if not fields and not text:
            raise ValueError("Give a change, for example edit 1@1 @gold | Blade.")
    elif tool not in {"remove", "restore"} or args:
        raise ValueError("Use move ID@rev x y, resize ID@rev percent or remove / restore ID@rev.")
    return Edit(name, int(rev), text=text, **fields)


@dataclass(frozen=True)
class Drawing:
    name: str
    kind: str
    layer: str
    marks: tuple
    state: str

    @property
    def ref(self):
        return f"{self.name}@{self.marks[0].revision}"

    @property
    def bounds(self):
        points = tuple(p for m in self.marks for p in m.points)
        xs, ys = points[::2], points[1::2]
        return min(xs), min(ys), max(xs), max(ys)

    def describe(self, board, region):
        """Only geometry and editable properties. No caption, label body or local path."""
        mark = self.marks[0]
        left, top, right, bottom = self.bounds
        x, y, u, v = region
        result = dict(
            id=self.name, revision=mark.revision, ref=self.ref, tool=self.kind,
            layer=self.layer, state=self.state, segments=len(self.marks),
            center=[round(((left + right) // 2 - x) * 100 / (u - x), 1),
                    round(((top + bottom) // 2 - y) * 100 / (v - y), 1)],
        )
        if self.kind not in {"image", "orrery"}:
            stroke = board.strokes.get(mark.cue_id)
            result["color"] = stroke.color if stroke else mark.color
        if self.kind in LOCAL_SIZES:
            result["size"] = board.sizes.get(mark.cue_id, LOCAL_SIZES[self.kind][0])
        elif mark.effect:
            result["size"] = mark.effect.size
        if not mark.effect:
            result["width"] = mark.width
        if self.kind == "point":
            glove = board.gloves.get(mark.cue_id)
            angle = glove.angle if glove else mark.effect.angle
            result.update(angle="auto" if angle is None else angle, gap=glove.gap if glove else 0)
        return result


def drawings(ink):
    """One row per original ID. Never infer a group from a nearby point or a partial path."""
    board = ink.board
    layers = board.layers
    current = {m.cue_id: m for m in board.suggestions}
    for name, keys in ink.groups.items():
        owner = layers.owners.get(name)
        if owner not in layers.order or not keys or not all(k in current for k in keys):
            continue
        marks = tuple(current[k] for k in keys)
        if len({m.revision for m in marks}) != 1:
            continue
        state = ("hidden" if owner in layers.hidden else "locked" if owner in layers.locked
                 else "removed" if name in layers.suppressed else "lost" if name in layers.lost else "visible")
        yield Drawing(name, ink.kinds[name], owner, marks, state)


def resolve(ink, cmd):
    edit = cmd.value
    item = next((item for item in drawings(ink) if item.name == edit.name), None)
    if not item or any(m.expires <= ink.clock() for m in item.marks):
        raise ValueError("That drawing expired or was removed. Check Marks.")
    if item.ref != edit.ref:
        raise ValueError(f"Drawing changed. Check {item.ref} in Marks before editing.")
    ink.board.layers.check_edit(item.layer)
    if item.state == "lost" and cmd.tool not in ("detach", "attach", "remove"):
        raise ValueError("Target lost. Detach or attach to a new target first.")
    if (cmd.tool == "restore") != (item.state == "removed"):
        raise ValueError("Only a removed drawing can be restored. Restore before editing.")
    if any(m.key in ink.board._bound for m in item.marks):
        raise ValueError("The source owns this mark.")
    return item


def visibility_changed(board, keys):
    """A visibility change invalidates old edit drafts, including an undo/redo round trip."""
    board.suggestions = tuple(replace(m, revision=m.revision + 1) if m.cue_id in keys else m
                              for m in board.suggestions)
    board.motion.prune(board.layers.ordered(board.suggestions), board.clock())


def transformed(drawing, edit, region, center):
    """Scale each shared vertex once in display space, keeping its axis direction."""
    left, top, right, bottom = drawing.bounds
    before = right - left, bottom - top
    x, y, u, v = region
    after = before
    if edit.dimensions:
        after = tuple((p * span + 500) // 1000 for p, span in zip(edit.dimensions, (u - x, v - y)))
        if any(bool(old) != bool(new) or raw and not new
               for old, new, raw in zip(before, after, edit.dimensions)):
            raise ValueError("Keep each axis visible. A flat line needs zero on its flat axis.")
    elif edit.scale and drawing.kind not in ("image", "orrery"):
        after = tuple(max(1, (v * edit.scale + 50) // 100) if v else 0 for v in before)
    cx, cy = center or ((left + right) // 2, (top + bottom) // 2)
    start = cx - after[0] // 2, cy - after[1] // 2
    if start[0] < x or start[1] < y or start[0] + after[0] > u or start[1] + after[1] > v:
        raise ValueError("Move the center or shrink the drawing to fit the current area.")

    def coordinate(value, axis):
        span = before[axis]
        if not span:
            return start[axis]
        offset = value - (left, top)[axis]
        return start[axis] + (offset * after[axis] + span // 2) // span

    for m in drawing.marks:
        pts = tuple(coordinate(v, i % 2) for i, v in enumerate(m.points))
        if len(pts) == 4 and pts[:2] == pts[2:]:
            raise ValueError("That size would collapse a segment. Use a larger size.")
        yield pts


@dataclass(frozen=True)
class Revision:
    drawing: Drawing
    actions: tuple
    size: int | None
    glove: object
    text: str
    color: str

    def geometry(self):
        """A read-only proposal used by both group validation and the editor map."""
        marks = tuple(replace(mark, points=tuple(action[-1]["points"]))
                      for mark, action in zip(self.drawing.marks, self.actions, strict=True))
        return replace(self.drawing, marks=marks)

    def finish(self, board):
        """Publish presentation details only after all original keys advanced together."""
        updated = {m.cue_id: m for m in board.suggestions}
        phase = {}
        for old in self.drawing.marks:
            new = updated.get(old.cue_id)
            if (new is None or new.key != old.key or new.revision != old.revision + 1
                    or new.expires != old.expires or new.expires <= board.clock()):
                raise RuntimeError("Drawing changed during delivery.")
            if old.effect and old.points != new.points:
                # A Live Ink transform moves the existing track. Keep its elapsed
                # animation time so a finished sweep does not start over.
                phase[old.cue_id] = replace(new, effect=replace(
                    new.effect, start=old.effect.start, travel_start=old.effect.travel_start,
                    travel_ms=old.effect.travel_ms,
                ))
        if phase:
            board.suggestions = tuple(phase.get(m.cue_id, m) for m in board.suggestions)
        for old in self.drawing.marks:
            key = old.cue_id
            if self.text:
                board.labels[key] = self.text
            if self.glove is not None:
                board.gloves[key] = self.glove
            if self.size is not None:
                board.sizes[key] = self.size
            if self.color and key in board.strokes:
                board.strokes[key] = replace(board.strokes[key], color=self.color)


def plan(ink, cmd, item, center, default_glove, *, exact=None):
    """Check every segment and tool option before DirectLink reserves the batch."""
    edit = cmd.value
    board = ink.board
    mark = item.marks[0]
    info = item.describe(board, ink.region)
    if edit.text and item.kind != "label":
        raise ValueError("Only a label can change text.")
    if edit.color and "color" not in info:
        raise ValueError("Preloaded pictures keep their original colors.")
    if edit.width is not None and "width" not in info:
        raise ValueError("Use size for this mark instead of stroke width.")
    if edit.size is not None and "size" not in info:
        raise ValueError("Use resize for this drawing or width for its stroke.")
    if (edit.gap is not None or edit.angle is not None) and item.kind != "point":
        raise ValueError("Only the glove takes angle and gap.")
    local_size = None
    new_size = edit.size
    if edit.scale and (len(mark.points) == 2 or item.kind in ("image", "orrery")):
        if new_size is not None:
            raise ValueError("Use either size or scale for this mark.")
        new_size = (info["size"] * edit.scale + 50) // 100
    if new_size is not None:
        _, lo, hi = LOCAL_SIZES.get(item.kind, (0, 12, 120))
        if not lo <= new_size <= hi:
            raise ValueError(f"Keep {item.kind} size between {lo} and {hi}.")
        if item.kind in LOCAL_SIZES:
            local_size = new_size

    props = {}
    glove = None
    if new_size is not None and local_size is None:
        props["size"] = new_size
    if item.kind == "point":
        base = board.gloves.get(mark.cue_id, default_glove)
        angle = info["angle"] if edit.angle is None else edit.angle
        glove = replace(base, size=new_size or base.size, angle=None if angle == "auto" else angle,
                        gap=base.gap if edit.gap is None else edit.gap)
        props["angle"] = 35 if glove.angle is None else glove.angle
    if edit.width is not None:
        props["width"] = edit.width
    if edit.color:
        props["color"] = edit.color
        if mark.fill:
            props["fill"] = edit.color

    actions = []
    geometry = (m.points for m in exact) if exact is not None else transformed(item, edit, ink.region, center)
    for old, pts in zip(item.marks, geometry, strict=True):
        # A text-only label revision still advances its timed anchor once.
        patch = dict(props, points=list(pts))
        action = ("revise", old.cue_id, old.revision, patch)
        _, _, args = parse_cue((cmd.key, *action[:-1], json.dumps(patch)))
        revised(old, args[-1], board.clock())
        actions.append(action)
    return Revision(item, tuple(actions), local_size, glove, edit.text, edit.color)
