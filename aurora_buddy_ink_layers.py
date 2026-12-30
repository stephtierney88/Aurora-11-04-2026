"""Local layer order and reversible visibility over the existing temporary cue IDs."""

from __future__ import annotations

from dataclasses import dataclass, field

LAYER_OPS = {"layer", "hide", "show", "lock", "unlock", "front", "back"}


@dataclass
class Layers:
    order: list = field(default_factory=lambda: ["main"])
    active: str = "main"
    hidden: set = field(default_factory=set)
    locked: set = field(default_factory=set)
    owners: dict = field(default_factory=dict)
    suppressed: list = field(default_factory=list)
    lost: set = field(default_factory=set)

    def edit(self, action, name):
        if action == "layer":
            if name not in self.order:
                if len(self.order) >= 8:
                    raise ValueError("Use one of the eight existing layers.")
                self.order.append(name)
            self.active = name
            return
        if name not in self.order:
            raise ValueError("Select an existing layer.")
        if action in ("hide", "show"):
            (self.hidden.add if action == "hide" else self.hidden.discard)(name)
        elif action in ("lock", "unlock"):
            (self.locked.add if action == "lock" else self.locked.discard)(name)
        elif action in ("front", "back"):
            self.check_edit(name)
            self.order.remove(name)
            self.order.insert(len(self.order) if action == "front" else 0, name)
        else:
            raise ValueError("Unknown layer operation.")

    def check_edit(self, name):
        if name in self.locked or name in self.hidden:
            raise ValueError("Show and unlock this layer before editing it.")

    def suppress(self, key, removed):
        """Remove or restore one group without selecting its layer or reordering siblings."""
        if key not in self.owners:
            raise ValueError("Choose an unexpired drawing.")
        self.check_edit(self.owners[key])
        if removed == (key in self.suppressed):
            raise ValueError("The drawing already has that visibility.")
        if removed:
            self.suppressed.append(key)
        else:
            self.suppressed.remove(key)

    def reversal(self, undo):
        self.check_edit(self.active)
        candidates = reversed(self.owners) if undo else reversed(self.suppressed)
        for key in candidates:
            if key not in self.lost and self.owners[key] == self.active and (key not in self.suppressed) == undo:
                self.suppress(key, undo)
                return key
        raise ValueError("No unexpired drawing available for this operation.")

    def branch(self):
        """The next accepted mark dismisses these segments through the same mailbox."""
        return tuple(k for k in self.suppressed if self.owners[k] == self.active)

    def prune(self, groups):
        self.owners = {k: v for k, v in self.owners.items() if k in groups}
        self.suppressed = [k for k in self.suppressed if k in self.owners]
        self.lost.intersection_update(self.owners)

    def visible(self, name):
        return (
            self.owners.get(name) in self.order
            and self.owners[name] not in self.hidden
            and name not in self.suppressed
            and name not in self.lost
        )

    def ordered(self, marks):
        items = []
        for mark in marks:
            if not mark.cue_id:
                items.append((-1, mark))
                continue
            group = mark.cue_id.rsplit("_", 1)[0][4:]
            if self.visible(group):
                items.append((self.order.index(self.owners[group]), mark))
        return tuple(mark for _, mark in sorted(items, key=lambda pair: pair[0]))

    def status(self):
        return dict(
            active=self.active,
            back_to_front=self.order.copy(),
            hidden=sorted(self.hidden),
            locked=sorted(self.locked),
            drawings={k: v for k, v in self.owners.items() if self.visible(k)},
            undone=self.suppressed.copy(),
            **({"lost": sorted(self.lost)} if self.lost else {}),
        )
