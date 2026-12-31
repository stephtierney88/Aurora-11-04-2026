"""Read-only preparation for the local Live Ink entry. Only LiveInk.submit reserves IDs."""

from __future__ import annotations

from dataclasses import dataclass, replace

from aurora_buddy_ink_edits import EDIT_TOOLS
from aurora_buddy_ink_links import LINK_TOOLS
from aurora_buddy_ink_guide import next_id
from aurora_buddy_live_ink import COMMANDS, LAYER_OPS, SCREEN, TOOLS, Instruction, project, read_line


@dataclass(frozen=True)
class Draft:
    line: str
    cmd: Instruction
    automatic: bool

    def state(self, used):
        old = used.get(self.cmd.key)
        if old is None:
            return "new"
        return "duplicate" if old == self.cmd.signature() else "conflict"

    def numbered(self, key):
        body = self.line.split(maxsplit=1)[1]
        line = key + " " + body
        read_line(line)
        return line

    def location(self, area, viewport, *, window=None):
        """Projected pixel centers for the bar only. Preview never sends or paints a cue."""
        if not self.cmd.coords or self.cmd.tool not in TOOLS | {"region", "move", "edit", "slide", "cue", "window", "route", "path_flow"}:
            return ""
        region = SCREEN if self.cmd.tool == "region" else area
        if self.cmd.tool == "window":
            if window is None:
                return ""
            window.check(self.cmd.value.tag)
            points = window.map(self.cmd.coords, visible=False)
            origin = "Object" if window.client.target else "Client"
        else:
            points = project(self.cmd.coords, region)
            origin = "Screen" if region == SCREEN else "Region"

        def pixel(x, y):
            return ", ".join(
                str(min(edge - 1, round(value * edge / 1000)))
                for value, edge in zip((x, y), viewport)
            )

        label = pixel(*points[:2])
        if len(points) > 2:
            label += " → " + pixel(*points[-2:])
        return origin + " → " + label + " px"


def prepare_entry(raw, used, *, automatic):
    """Preserve explicit commands. An unnumbered retry reuses the last matching receipt."""
    if not automatic or not isinstance(raw, str):
        return Draft(raw, read_line(raw), False)
    if len(raw) > 512 or any(c in raw for c in "\r\n\0"):
        raise ValueError("Use a single short line.")
    first = raw.partition("|")[0].split(maxsplit=1)
    if not first or first[0].lower() not in (
        TOOLS | COMMANDS | LAYER_OPS | EDIT_TOOLS | LINK_TOOLS
        | {"region", "clear", "screen", "undo", "redo", "say", "face", "remove", "cue", "cancel",
           "recall", "add_scene", "stop_scene", "window", "dial", "gesture", "hover", "route", "link", "unlink"}
    ):
        return Draft(raw, read_line(raw), False)

    # A legal ID can itself be a verb. Never guess between two valid actions,
    # e.g. "layer clear" could erase the board or select a layer named clear.
    try:
        explicit = read_line(raw)
    except ValueError:
        explicit = None
    body = raw.strip()
    line = next_id(used) + " " + body
    try:
        candidate = read_line(line)
    except ValueError:
        if explicit is not None:
            return Draft(raw, explicit, False)
        raise
    if explicit is not None:
        raise ValueError("Two meanings. Add an ID or turn Auto ID off to use the first word as ID.")

    # Compare only canonical command digests against the bounded session ledger.
    # No separate caption history or time-based exception for repeated input.
    for key, digest in reversed(used.items()):
        prior = replace(candidate, key=key)
        if prior.signature() == digest:
            return Draft(key + " " + body, prior, True)
    return Draft(line, candidate, True)
