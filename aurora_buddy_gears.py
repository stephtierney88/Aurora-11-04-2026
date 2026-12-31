"""Two external spur gears driven by explicit, revision-scoped property links."""

from __future__ import annotations

from dataclasses import dataclass, replace
from fractions import Fraction
import re

from aurora_buddy_properties import Property, PropertyLinks

MIN_TEETH, MAX_TEETH = 18, 48
SIDES = ("a", "b")


def teeth(values):
    if len(values) != 2 or any(not re.fullmatch("[0-9]{2}", v) or
                               not MIN_TEETH <= int(v) <= MAX_TEETH for v in values):
        raise ValueError("Choose two whole tooth counts from 18 to 48.")
    return tuple(map(int, values))


def parse_pair(args, rate):
    if len(args) not in (0, 2, 3):
        raise ValueError("Use dial gears or dial gears 20 40 24 for A teeth, B teeth and A RPM.")
    return (teeth(args[:2]) if args else (20, 40), rate(args[2]) if len(args) == 3 else 24)


def parse_edit(args):
    if len(args) == 1 and args[0] == "unlink":
        return "unlink", None
    if len(args) == 2 and args[0] in ("select", "drop", "restore") and args[1] in SIDES:
        return tuple(args)
    if len(args) == 3:
        if args[0] == "teeth":
            return "teeth", teeth(args[1:])
        if args[0] == "link" and all(re.fullmatch(r"[ab]\.(rpm|teeth|angle)", v) for v in args[1:]):
            return "link", tuple(args[1:])
    raise ValueError("Check the dial action. Use rate, pause, play, reset or dismiss. Gears also support teeth, link, unlink, select, drop and restore.")


@dataclass(frozen=True)
class Gear:
    teeth: int
    rpm: int = 0
    angle: float = 0.
    born: int = 1


@dataclass(frozen=True)
class GearDial:
    """One shared clock and receipt owner. Only disconnected rates are stored on the gears."""

    key: str
    generation: int
    initial: int
    at: float
    a: Gear
    b: Gear
    original: tuple[int, int]
    selected: str = "a"
    links: PropertyLinks = PropertyLinks()
    revision: int = 1
    paused: bool = False
    age: float = 0.
    kind = "gears"

    @classmethod
    def open(cls, key, generation, setup, now):
        (a, b), speed = setup
        pair = cls(key, generation, speed, now, Gear(a, speed), Gear(b), (a, b))
        return pair.connect("a.rpm", "b.rpm")

    @property
    def ref(self):
        return f"{self.key}@{self.revision}"

    @property
    def other(self):
        return "b" if self.selected == "a" else "a"

    @property
    def rpm(self):
        return self.gear(self.selected).rpm

    @property
    def link(self):
        return self.links.edges[0] if self.links.edges else None

    def gear(self, side):
        return self.a if side == "a" else self.b

    def owner(self, side):
        return self.generation, self.key, side, self.gear(side).born

    def port(self, address):
        side, field = address.split(".")
        if side not in SIDES or not self.gear(side).born:
            raise ValueError("That gear is absent. Restore it before linking.")
        unit = {"rpm": "rpm", "teeth": "count", "angle": "degrees"}[field]
        return Property(self.owner(side), address, unit, field == "rpm")

    def rates(self, preview=None):
        ports = {s: self.port(s + ".rpm") for s in SIDES if self.gear(s).born}
        inputs = {p: self.gear(s).rpm for s, p in ports.items() if not self.link or s == self.selected}
        if preview is not None:
            inputs[ports[self.selected]] = preview
        resolved = self.links.resolve(inputs, ports.values())
        return {s: resolved[p] for s, p in ports.items()}

    def sample(self, now, reduced=False):
        dt = 0. if self.paused or reduced else max(0., now-self.at)
        angles = {s: (self.gear(s).angle + 6*float(v)*dt) % 360 for s, v in self.rates().items()}
        return self.age+dt, angles

    def status(self, now, reduced=False):
        age, angles = self.sample(now, reduced)
        rates = self.rates()
        gears = {s: dict(instance=f"{self.key}.{s}.{self.gear(s).born}", teeth=self.gear(s).teeth,
                         rpm=float(speed), angle_deg=angles[s]) for s, speed in rates.items()}
        link = self.link
        details = None if not link else dict(source=link.source.name, target=link.target.name,
                                             unit="rpm", numerator=link.gain.numerator,
                                             denominator=link.gain.denominator)
        return dict(ref=self.ref, kind=self.kind, rpm=self.rpm, initial_rpm=self.initial,
                    paused=self.paused, steady=reduced, simulated_s=age, selected=self.selected,
                    gears=gears, link=details)

    def connect(self, source, target):
        src, dst = self.port(source), self.port(target)
        driver, follower = source[0], target[0]
        gain = Fraction(-self.gear(driver).teeth, self.gear(follower).teeth)
        links = self.links.connect(src, dst, gain)
        # At contact A is facing right and B left. A tooth faces a gap when
        # the combined tooth phase differs by half a pitch. Keep the driver
        # still and index only the follower by at most half of one tooth.
        a, b = self.a, self.b
        remainder = (180*(b.teeth-1) - a.teeth*a.angle - b.teeth*b.angle + 180) % 360 - 180
        driven = self.gear(follower)
        indexed = replace(driven, rpm=0, angle=(driven.angle+remainder/driven.teeth) % 360)
        return replace(self, selected=driver, links=links, **{follower: indexed})

    def _reshape(self, sizes):
        pair = replace(self, a=replace(self.a, teeth=sizes[0]), b=replace(self.b, teeth=sizes[1]))
        if self.link:
            pair = replace(pair, links=PropertyLinks()).connect(self.link.source.name, self.link.target.name)
        return pair

    def update(self, action, value, now, reduced):
        if action == "dismiss":
            return None
        age, angles = self.sample(now, reduced)
        pair = replace(self, at=now, age=age, revision=self.revision+1,
                       a=replace(self.a, angle=angles.get("a", 0.)),
                       b=replace(self.b, angle=angles.get("b", 0.)))
        if action in ("pause", "play"):
            return replace(pair, paused=action == "pause")
        if action == "reset":
            # Reset motion and dimensions. Never recreate a missing gear or a severed link.
            pair = replace(pair, age=0., paused=False,
                           a=replace(pair.a, angle=0., rpm=self.initial if self.selected == "a" else 0),
                           b=replace(pair.b, angle=0., rpm=self.initial if self.selected == "b" else 0))
            return pair._reshape(self.original)
        if action == "rate":
            return replace(pair, **{self.selected: replace(pair.gear(self.selected), rpm=value)})
        if action == "teeth":
            if not (self.a.born and self.b.born):
                raise ValueError("Restore both gears to change the pair.")
            return pair._reshape(value)
        if action == "link":
            return pair.connect(*value)
        if action == "unlink":
            if not self.link:
                raise ValueError("The gears are already independent.")
            return replace(pair, links=self.links.unlink(self.link.source, self.link.target))
        gear = pair.gear(value)
        if action == "restore":
            if gear.born:
                raise ValueError("That gear is already present.")
            return replace(pair, **{value: Gear(gear.teeth, born=pair.revision)})
        if not gear.born:
            raise ValueError("That gear is absent.")
        if action == "select":
            if self.link:
                raise ValueError("Unlink before choosing another driver.")
            return replace(pair, selected=value)
        if action == "drop" and self.a.born and self.b.born:
            return replace(pair, selected="b" if value == "a" else "a",
                           links=pair.links.retire(pair.owner(value)), **{value: Gear(gear.teeth, born=0)})
        raise ValueError("Keep one gear or dismiss the whole dial.")
