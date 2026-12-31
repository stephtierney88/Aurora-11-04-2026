"""Exact, directed links between properties supplied by a local scene. No callbacks or expressions."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class Property:
    """The scene supplies both the lifetime token and the unit. A display name alone is insufficient."""

    owner: tuple
    name: str
    unit: str
    writable: bool = True


@dataclass(frozen=True)
class Link:
    source: Property
    target: Property
    gain: Fraction


@dataclass(frozen=True)
class PropertyLinks:
    """Small immutable graph. The caller owns admission, decisions, and endpoint discovery."""

    edges: tuple[Link, ...] = ()

    def __post_init__(self):
        parents = {}
        for edge in self.edges:
            src, dst = edge.source, edge.target
            if not src.unit or src.unit != dst.unit:
                raise ValueError("Link properties with matching units.")
            if not dst.writable:
                raise ValueError("The receiving property is read-only.")
            if type(edge.gain) is not Fraction:
                raise ValueError("Use an exact ratio for the link.")
            if dst in parents:
                raise ValueError("Unlink the existing driver first.")
            node = src
            while node != dst and node in parents:
                node = parents[node]
            if node == dst:
                raise ValueError("A property link cannot form a cycle.")
            parents[dst] = src

    def connect(self, source, target, gain):
        return PropertyLinks((*self.edges, Link(source, target, gain)))

    def unlink(self, source, target):
        kept = tuple(e for e in self.edges if (e.source, e.target) != (source, target))
        if len(kept) == len(self.edges):
            raise ValueError("No current link between those properties.")
        return PropertyLinks(kept)

    def retire(self, owner):
        """Remove both ends of every affected link. There is no lookup by old name."""
        return PropertyLinks(tuple(e for e in self.edges if owner not in (e.source.owner, e.target.owner)))

    def resolve(self, inputs, available):
        """Compute a complete snapshot or refuse it. Never reuse a previously derived value."""
        live = set(available)
        if not live.issuperset(inputs) or any(e.source not in live or e.target not in live for e in self.edges):
            raise ValueError("A linked property is no longer available.")
        if any(e.target in inputs for e in self.edges):
            raise ValueError("A linked property already has a driver.")
        if any(type(v) not in (int, Fraction) for v in inputs.values()):
            raise ValueError("Use exact numeric inputs.")
        values = dict(inputs)
        waiting = list(self.edges)
        while waiting:
            remaining = []
            for edge in waiting:
                if edge.source in values:
                    values[edge.target] = values[edge.source] * edge.gain
                else:
                    remaining.append(edge)
            if len(remaining) == len(waiting):
                raise ValueError("A source value is missing.")
            waiting = remaining
        return values
