"""Exact, directed links between properties supplied by a local scene. No callbacks or expressions."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction


# A name specifies the dimensions of the gain, never a callable or a unit guess.
CONVERSIONS = {
    "roll": ("px/s", "deg/s"),
    "tilt": ("px/s²", "deg"),
    "deflect": ("ref px", "deg"),
}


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
    bias: Fraction = Fraction()
    clamp: tuple[Fraction, Fraction] | None = None
    via: str = ""

    def apply(self, value):
        """Use the same operation for exact motor inputs and bounded sampled signals."""
        result = value * self.gain + self.bias
        if self.clamp:
            low, high = self.clamp
            return min(high, max(low, result))
        return result


@dataclass(frozen=True)
class PropertyLinks:
    """Small immutable graph. The caller owns admission, decisions, and endpoint discovery."""

    edges: tuple[Link, ...] = ()

    def __post_init__(self):
        parents = {}
        identities = {}
        for edge in self.edges:
            src, dst = edge.source, edge.target
            for port in (src, dst):
                if identities.setdefault((port.owner, port.name), port) != port:
                    raise ValueError("A property cannot change units or access within one graph.")
            if type(edge.via) is not str:
                raise ValueError("Use a named conversion.")
            if edge.via:
                if CONVERSIONS.get(edge.via) != (src.unit, dst.unit):
                    raise ValueError("The named conversion does not match these property units.")
            elif not src.unit or src.unit != dst.unit:
                raise ValueError("Link properties with matching units.")
            if type(edge.bias) is not Fraction:
                raise ValueError("Use an exact bias for the link.")
            if edge.clamp is not None and (
                type(edge.clamp) is not tuple
                or len(edge.clamp) != 2
                or any(type(n) is not Fraction for n in edge.clamp)
                or edge.clamp[0] >= edge.clamp[1]
            ):
                raise ValueError("Use an increasing pair of exact limits.")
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

    def connect(self, source, target, gain, *, bias=Fraction(), clamp=None, via=""):
        return PropertyLinks((*self.edges, Link(source, target, gain, bias, clamp, via)))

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
        if not live.issuperset(inputs) or any(
            e.source not in live or e.target not in live for e in self.edges
        ):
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
                    values[edge.target] = edge.apply(values[edge.source])
                else:
                    remaining.append(edge)
            if len(remaining) == len(waiting):
                raise ValueError("A source value is missing.")
            waiting = remaining
        return values
