"""Bounded 2D flight geometry shared by Live Ink previews and the avatar clock."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, replace
from math import dist, hypot
import re

import aurora_avatar_dynamics as dynamics


MAX_POINTS = 8
CURVES = ("smooth", "straight", "bezier")
PACES = ("even", "ease", "bezier")
MIN_MS, MAX_MS = 500, 9000


def unpack(encoded):
    """Coordinates on the wire are whole tenths of a percent. No arbitrary path expressions."""
    if (
        type(encoded) is not str
        or len(encoded) > 79
        or not re.fullmatch(r"[0-9]{1,4},[0-9]{1,4}(?:/[0-9]{1,4},[0-9]{1,4}){0,7}", encoded)
    ):
        raise ValueError("Use one to eight route points as x,y/x,y in 0 to 1000.")
    points = tuple(tuple(map(int, pair.split(","))) for pair in encoded.split("/"))
    check_points(points)
    return points


def check_points(points):
    if not 1 <= len(points) <= MAX_POINTS or any(
        len(p) != 2 or any(type(v) is not int or not 0 <= v <= 1000 for v in p) for p in points
    ):
        raise ValueError("Use one to eight route destinations within the current area.")
    if any(p == q for p, q in zip(points, points[1:])):
        raise ValueError("Separate adjacent waypoints or remove one.")


def pack(points):
    return "/".join(f"{x},{y}" for x, y in points)


def settings(curve, pace, ms, profile=None):
    if curve not in CURVES or pace not in PACES:
        raise ValueError("Use smooth, straight or bezier with even, ease or custom timing.")
    dynamics.timing(pace, profile)
    if type(ms) is not int or not MIN_MS <= ms <= MAX_MS:
        raise ValueError("Choose a flight time of 500 to 9000 ms.")
    return curve, pace, ms


def handle_name(slot):
    """A leaves the previous stop, B approaches this stop. Legs are numbered from 1."""
    return "ab"[slot % 2] + str(slot // 2 + 1)


def _handle(key, coords, convert, controls):
    if not re.fullmatch(r"[ab][1-8]", key) or len(coords) != 2:
        raise ValueError("Give Bézier controls as a1=X,Y or b1=X,Y for the first leg.")
    slot = (int(key[1]) - 1) * 2 + int(key[0] == "b")
    if slot in controls:
        raise ValueError("Give each Bézier handle only once.")
    controls[slot] = tuple(convert(v) for v in coords)


def _checked(controls, curve, count):
    if controls and (curve != "bezier" or max(controls) >= 2 * count):
        raise ValueError("Use curve=bezier and a handle on an existing leg.")
    return tuple((i, *controls[i]) for i in sorted(controls))


def encode_handles(controls):
    return "/".join(f"{handle_name(i)}={x},{y}" for i, x, y in controls)


def decode_handles(raw, curve, count):
    if type(raw) is not str or not 1 <= len(raw) <= 207:
        raise ValueError("Use a bounded list of control coordinates.")
    controls = {}

    def integer(v):
        if not re.fullmatch(r"[0-9]{1,4}", v) or int(v) > 1000:
            raise ValueError("Use Bézier handles in 0 to 1000.")
        return int(v)

    for entry in raw.split("/"):
        key, _, pair = entry.partition("=")
        _handle(key, pair.split(","), integer, controls)
    return _checked(controls, curve, count)


def wire(values, integer):
    if len(values) not in (4, 5, 6):
        raise ValueError("Use move, route, curve, pace, x,y/x,y, optional controls and motion, ms.")
    curve, pace, encoded, *extras, ms = values
    profile = None
    if extras and type(extras[-1]) is str and extras[-1].startswith(dynamics.WIRE):
        profile = dynamics.decode(extras.pop())
    if len(extras) > 1:
        raise ValueError("Use one handle list before the motion payload.")
    curve, pace, ms = settings(curve, pace, integer(ms, MIN_MS, MAX_MS), profile)
    points = unpack(encoded)
    if extras:
        extras = [encode_handles(decode_handles(extras[0], curve, len(points)))]
    if profile:
        extras.append(profile.wire())
    return "route", curve, pace, pack(points), *extras, ms


def parse(args, percent):
    """One Live Ink command, canonicalized independently of the current display."""
    options, coords, controls = {}, [], {}
    for arg in args:
        key, eq, value = arg.partition("=")
        if not eq:
            coords.append(percent(arg))
        elif key in ("ms", "curve", "pace", *dynamics.FIELDS):
            if key in options:
                raise ValueError(f"Give {key} only once.")
            options[key] = value
        elif re.fullmatch(r"[ab][1-8]", key):
            _handle(key, value.split(","), percent, controls)
        else:
            raise ValueError("Use route x y [x y …] with ms, curve and pace at most once each.")
    if not coords or len(coords) % 2:
        raise ValueError("Give complete x y pairs after route.")
    check_points(tuple(zip(coords[::2], coords[1::2])))
    ms = options.get("ms", "3200")
    if not re.fullmatch(r"[0-9]{1,4}", ms):
        raise ValueError("Use whole milliseconds for a route.")
    profile = dynamics.parse({k: v for k, v in options.items() if k in dynamics.FIELDS})
    pace = options.get("pace", "bezier" if profile and profile.timing else "even")
    config = settings(options.get("curve", "smooth"), pace, int(ms), profile)
    handles = _checked(controls, config[0], len(coords) // 2)
    if profile:
        return tuple(coords), config + (handles, profile)
    return tuple(coords), config + ((handles,) if handles else ())


def profile_of(options):
    return options[4] if len(options) == 5 else None


def envelope(size):
    """Same screen margins used by Move.position, measured in display pixels."""
    w, h = size
    unit = min(w / 1280, h / 720)
    return 60 * unit, 54 * unit


def clearance(point, size):
    w, h = size
    mx, my = envelope(size)
    x, y = point
    return min(x - mx, w - x - mx, y - my, h - y - my)


def _slope(before, after, a, b):
    # Chord-length Hermite interpolation. Zero at an extremum prevents a bend
    # from leaving the interval between adjacent stops on either axis.
    if before * after <= 0:
        return 0.0
    return 3 * (a + b) / ((2 * b + a) / before + (b + 2 * a) / after)


def _tangents(points):
    lengths = [dist(a, b) for a, b in zip(points, points[1:])]
    slopes = [
        tuple((v - u) / length for u, v in zip(a, b)) for a, b, length in zip(points, points[1:], lengths)
    ]
    yield slopes[0]
    for a, b, left, right in zip(lengths, lengths[1:], slopes, slopes[1:]):
        yield tuple(_slope(u, v, a, b) for u, v in zip(left, right))
    yield slopes[-1]


def _mid(a, b):
    return (a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5


def _flatten(out, a, b, c, d, depth=0):
    """Split a cubic until its control hull is within a fifth of a pixel of the chord."""
    dx, dy = d[0] - a[0], d[1] - a[1]
    chord = hypot(dx, dy)
    # Distance to the line alone would discard a collinear reversal or a
    # loop with coincident endpoints. Check control-polygon length as well.
    flat = max(abs((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) for p in (b, c)) <= 0.2 * chord
    if depth >= 9 or (flat and dist(a, b) + dist(b, c) + dist(c, d) <= chord + 0.2):
        out.append(d)
        return
    ab, bc, cd = _mid(a, b), _mid(b, c), _mid(c, d)
    left, right = _mid(ab, bc), _mid(bc, cd)
    middle = _mid(left, right)
    _flatten(out, a, ab, left, middle, depth + 1)
    _flatten(out, middle, right, cd, d, depth + 1)


@dataclass(frozen=True)
class RoutePlan:
    """One deterministic polyline and arc-length table in the actual viewport."""

    size: tuple
    stops: tuple
    samples: tuple
    lengths: tuple
    arrivals: tuple
    clearance: float
    controls: tuple = ()
    motion: dynamics.Track | None = None
    trace: RoutePlan | None = None

    @property
    def guide(self):
        return self.trace or self

    def timed(self, profile, pace, ms, area):
        """Keep the physical centerline distinct from the animated guide."""
        if profile is None:
            return self
        track = dynamics.build(self, profile, pace, ms, area)
        trace = None
        if track.offsets:
            samples, lengths, arrivals = track.samples(self)
            trace = replace(self, samples=samples, lengths=lengths, arrivals=arrivals,
                            clearance=min(clearance(p, self.size) for p in samples))
        return replace(self, motion=track, trace=trace)

    @property
    def length(self):
        return self.lengths[-1]

    def at(self, u):
        """Sample by fraction of the traveled distance, including both endpoints."""
        if u <= 0 or not self.length:
            return self.samples[0]
        if u >= 1:
            return self.samples[-1]
        d = u * self.length
        j = bisect_right(self.lengths, d)
        if j == len(self.samples):
            return self.samples[-1]
        t = (d - self.lengths[j - 1]) / (self.lengths[j] - self.lengths[j - 1])
        a, b = self.samples[j - 1], self.samples[j]
        return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t

    def position(self, t, pace):
        u = max(0.0, min(1.0, t))
        if self.motion:
            x, y = self.motion.point(self, u)
        else:
            x, y = self.at(u * u * (3 - 2 * u) if pace == "ease" else u)
        return x * 1000 / self.size[0], y * 1000 / self.size[1]

    def dots(self, spacing):
        n = min(900, max(1, round(self.length / max(1, spacing))))
        return tuple(self.at(i / n) for i in range(n + 1))


def build(origin, stops, size, curve, controls=()):
    """The start follows the live pose. Explicit waypoints always remain exact."""
    check_points(stops)
    if curve not in CURVES or len(size) != 2 or min(size) <= 0:
        raise ValueError("Choose a valid route and viewport.")
    w, h = size
    px = tuple((x * w / 1000, y * h / 1000) for x, y in (origin, *stops))
    # Starting on waypoint 1 is valid, including a stationary one-point route.
    repeated = dist(px[0], px[1]) < 1e-8
    points = px[1:] if repeated else px
    samples = [points[0]]
    indices = [0, 0] if repeated else [0]
    grips = []
    if curve == "bezier":
        manual = {i: (x * w / 1000, y * h / 1000) for i, x, y in controls}
        indices = [0]
        for i, (a, b) in enumerate(zip(px, px[1:])):
            one = manual.get(2 * i, tuple((2 * x + y) / 3 for x, y in zip(a, b)))
            two = manual.get(2 * i + 1, tuple((x + 2 * y) / 3 for x, y in zip(a, b)))
            grips.extend((one, two))
            _flatten(samples, a, one, two, b)
            indices.append(len(samples) - 1)
    elif curve == "smooth" and len(points) > 2:
        derivatives = list(_tangents(points))
        for a, b, left, right in zip(points, points[1:], derivatives, derivatives[1:]):
            k = dist(a, b) / 3
            first = tuple(n + v * k for n, v in zip(a, left))
            last = tuple(n - v * k for n, v in zip(b, right))
            _flatten(samples, a, first, last, b)
            indices.append(len(samples) - 1)
    else:
        samples.extend(points[1:])
        indices.extend(range(1, len(points)))
    lengths = [0.0]
    for a, b in zip(samples, samples[1:]):
        lengths.append(lengths[-1] + dist(a, b))
    # Measure the same rendered polyline the clock follows, including
    # extrema away from the knots on manually shaped legs.
    return RoutePlan(
        tuple(size),
        px,
        tuple(samples),
        tuple(lengths),
        tuple(lengths[i] for i in indices),
        min(clearance(p, size) for p in samples),
        tuple(grips),
    )


class Flight:
    """Keep the last geometry with the active motion only. No global position history."""

    def __init__(self, curve, pace, encoded, handles=None, motion=None, *, duration_ms=3200):
        if isinstance(handles, str) and handles.startswith(dynamics.WIRE):
            if motion is not None:
                raise ValueError("Use only one motion payload.")
            motion, handles = handles, None
        self.profile = dynamics.decode(motion) if motion is not None else None
        self.duration_ms = duration_ms
        self.area = (0, 0, 1000, 1000)
        self.viewport = None
        settings(curve, pace, duration_ms, self.profile)
        self.curve = curve
        self.pace = pace
        self.points = unpack(encoded)
        self.controls = () if handles is None else decode_handles(handles, curve, len(self.points))
        self._key = self._plan = None

    def plan(self, origin, size):
        key = origin, tuple(size), self.area
        if key != self._key:
            base = build(origin, self.points, size, self.curve, self.controls)
            self._plan = base.timed(self.profile, self.pace, self.duration_ms, self.area)
            self._key = key
        return self._plan
