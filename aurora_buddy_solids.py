"""Small, inspectable solids in scene coordinates. Data only, no supplied source code."""

from __future__ import annotations

from dataclasses import dataclass, replace
import re

from aurora_avatar_markup import COLORS

SHAPES = {"ball": 4, "block": 6, "rod": 7, "hoop": 5, "stroke": None}
EDITS = {"shift", "repeat", "drop"}


def parse(tool, args):
    args = list(args)
    if (
        not args
        or not re.fullmatch(r"[a-z][a-z0-9_-]{0,21}", args[0])
        or args[0] in ("none", "all")
    ):
        raise ValueError("Start with a short lower-case part name.")
    name = args.pop(0)
    if tool == "repeat":
        if (
            len(args) != 2
            or not re.fullmatch(r"[0-9]{1,2}", args[0])
            or not 1 <= int(args[0]) <= 24
            or args[1] not in ("x", "y", "z")
        ):
            raise ValueError("Repeat takes a part, a count from 1 to 24, then x, y or z.")
        return name, int(args[0]), args[1]
    color = "Mint"
    if tool in SHAPES and args and args[-1].startswith("@"):
        color = args.pop()[1:].capitalize()
        if color not in COLORS:
            raise ValueError("Use a palette color like @sky.")
    n = {"shift": 3, "drop": 0, **SHAPES}[tool]
    if (n is not None and len(args) != n) or (
        n is None and (not 6 <= len(args) <= 30 or len(args) % 3)
    ):
        raise ValueError("Check the number of 3D coordinates.")
    if any(not re.fullmatch(r"-?[0-9]{1,3}(?:\.[0-9])?", s) or abs(float(s)) > 100 for s in args):
        raise ValueError("3D coordinates run from -100 to 100.")
    values = tuple(float(s) for s in args)
    if tool in EDITS:
        return (name, *values)
    points = values if tool == "stroke" else values[:6] if tool == "rod" else values[:3]
    dims = values[len(points) :]
    if any(d <= 0 for d in dims) or (tool == "hoop" and dims[1] >= dims[0]):
        raise ValueError("Use positive sizes. A hoop's tube must be narrower than its radius.")
    if any(points[j : j + 3] == points[j + 3 : j + 6] for j in range(0, len(points) - 3, 3)):
        raise ValueError("Choose different adjacent points.")
    return name, values, COLORS[color]


@dataclass(frozen=True)
class Solid:
    name: str
    shape: str
    numbers: tuple
    color: str
    start: float
    offset: tuple = (0.0, 0.0, 0.0)
    before: tuple = (0.0, 0.0, 0.0)
    moved: float = -10.0
    copies: int = 1
    axis: str = "x"
    multiplied: float = -10.0

    def position(self, age):
        t = max(0.0, min(1.0, (age - self.moved) / 0.55))
        t = t * t * (3 - 2 * t)
        return tuple(u + (v - u) * t for u, v in zip(self.before, self.offset))

    def state(self, age, reduced):
        fraction = (
            1.0
            if reduced
            else min(1.0, max(0.0, (age - self.start) / (0.95 if self.shape == "stroke" else 0.34)))
        )
        copies = (
            self.copies
            if reduced
            else max(1, min(self.copies, 1 + int((age - self.multiplied) * 16)))
        )
        return dict(
            id=self.name,
            shape=self.shape,
            n=self.numbers,
            color=self.color,
            offset=self.offset if reduced else self.position(age),
            fraction=fraction,
            copies=copies,
            total=self.copies,
            axis=self.axis,
        )


def edit(solids, tool, args, age):
    parts = {p.name: p for p in solids}
    name = args[0]
    if tool in SHAPES:
        if name in parts or len(parts) >= 24:
            raise ValueError("Choose a new name. A sketch holds up to 24 parts.")
        parts[name] = Solid(name, tool, args[1], args[2], age)
    elif name not in parts:
        raise ValueError("Choose a current sketch part.")
    elif tool == "shift":
        p = parts[name]
        parts[name] = replace(p, before=p.position(age), offset=args[1:], moved=age)
    elif tool == "repeat":
        parts[name] = replace(parts[name], copies=args[1], axis=args[2], multiplied=age)
    elif tool == "drop":
        del parts[name]
    if sum(p.copies for p in parts.values()) > 128:
        raise ValueError("Use at most 128 instances in one sketch.")
    return tuple(parts.values())
