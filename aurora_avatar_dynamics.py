"""Optional, deterministic dynamics for an already validated Little Buddy flight.

The wire and the drawing panel share this grammar. A profile carries data only.
Time is measured in seconds, distance in 720p reference pixels, and control
points in percentages. Decimal inputs use integer hundredths in receipts.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
import math
import re

AXES = ("x", "y", "along", "normal")
KINDS = ("wave", "ripple", "noise", "grain", "bump")
SLOTS = 4
DEFAULT_SEED = 37
MAX_OFFSET = 64
SAMPLE_HZ = 120
WIRE = "motion:"
FIELDS = ("timing", "spring", "seed", *(f"band{i}" for i in range(1, SLOTS + 1)))


def fixed(value, low, high, label):
    """Parse a bounded decimal without accepting exponents, locale separators or nonfinite values."""
    if not isinstance(value, str) or not re.fullmatch(
        r"-?(?:[0-9]{1,4}(?:\.[0-9]{1,2})?|\.[0-9]{1,2})", value
    ):
        raise ValueError(f"Use {label} {low:g} to {high:g} with up to two decimal places.")
    whole, _, decimal = value.removeprefix("-").partition(".")
    n = int(whole or 0) * 100 + int(decimal.ljust(2, "0"))
    if value.startswith("-"):
        n = -n
    if not round(low * 100) <= n <= round(high * 100):
        raise ValueError(f"Use {label} from {low:g} to {high:g}.")
    return n


def decimal(n):
    sign = "-" if n < 0 else ""
    a, b = divmod(abs(n), 100)
    return f"{sign}{a}.{b:02d}".rstrip("0").rstrip(".")


def timing_points(raw):
    fields = raw.split(",")
    if len(fields) != 4:
        raise ValueError("Timing needs A time, A distance, B time, B distance in percent.")
    a, b, c, d = (fixed(v, 0, 100, "timing %") for v in fields)
    if not (500 <= a and a + 500 <= c <= 9500 and b <= d):
        raise ValueError("Set A and B times in 5–95%, at least 5% apart. Distance must not decrease.")
    return a, b, c, d


@dataclass(frozen=True)
class Band:
    slot: int
    kind: str
    axis: str
    amount: int
    rate: int
    phase: int

    def encoded(self):
        values = [self.kind, self.axis, decimal(self.amount), decimal(self.rate)]
        if self.phase or self.kind == "bump":
            values.append(decimal(self.phase))
        return f"band{self.slot}=" + ",".join(values)


def band(slot, raw):
    fields = raw.split(",")
    if len(fields) not in (4, 5) or fields[0] not in KINDS or fields[1] not in AXES:
        raise ValueError(f"Band {slot} needs type,axis,px,rate[,phase]. Try wave,y,6,2.")
    kind, axis, amp, rate, *last = fields
    amount = fixed(amp, -48, 48, f"band {slot} displacement in px")
    if amount == 0:
        raise ValueError("Choose a nonzero amplitude or turn that band off.")
    if kind == "bump":
        center = fixed(rate, 1, 99, "bump center %")
        width = fixed(last[0] if last else "6", 0.5, 40, "bump half-width %")
        return Band(slot, kind, axis, amount, center, width)
    if kind in ("wave", "noise"):
        frequency = fixed(rate, 0.1, 10, "frequency in Hz")
    else:
        frequency = fixed(rate, 8, 2200, "wavelength in px")
    phase = fixed(last[0] if last else "0", -360, 360, "phase in degrees")
    if kind in ("wave", "ripple"):
        phase %= 36000
    return Band(slot, kind, axis, amount, frequency, phase)


def spring_values(raw):
    fields = raw.split(",")
    if len(fields) not in (2, 3) or len(fields) == 3 and fields[2] not in ("body", "bands"):
        raise ValueError("Use spring=Hz,damping[,body|bands].")
    return (
        fixed(fields[0], 0.5, 8, "spring frequency in Hz"),
        fixed(fields[1], 0.1, 2, "damping ratio"),
        fields[2] if len(fields) == 3 else "body",
    )


@dataclass(frozen=True)
class Profile:
    timing: tuple = ()
    bands: tuple = ()
    seed: int = DEFAULT_SEED
    spring: tuple = ()

    def fields(self):
        if self.timing:
            yield "timing=" + ",".join(map(decimal, self.timing))
        for item in self.bands:
            yield item.encoded()
        if self.seed != DEFAULT_SEED:
            yield "seed=" + str(self.seed)
        if self.spring:
            rate, damping, scope = self.spring
            yield f"spring={decimal(rate)},{decimal(damping)},{scope}"

    def wire(self):
        return WIRE + "/".join(self.fields())

    def describe(self):
        state = {}
        if self.timing:
            state["timing_pct"] = [v / 100 for v in self.timing]
        if self.bands:
            state["bands"] = [v.encoded() for v in self.bands]
            if any(v.kind in ("grain", "noise") for v in self.bands):
                state["seed"] = self.seed
        if self.spring:
            f, z, scope = self.spring
            state["spring"] = dict(hz=f / 100, damping=z / 100, scope=scope)
        return state


def parse(options):
    """Return None for the old route so every existing digest and wire form survives."""
    if not options:
        return None
    if any(k not in FIELDS or type(v) is not str for k, v in options.items()):
        raise ValueError("Unrecognized motion option.")
    controls = timing_points(options["timing"]) if "timing" in options else ()
    bands = tuple(band(i, options[f"band{i}"]) for i in range(1, SLOTS + 1) if f"band{i}" in options)
    seed = options.get("seed", str(DEFAULT_SEED))
    if not re.fullmatch(r"[0-9]{1,4}", seed):
        raise ValueError("Use a seed from 0 to 9999.")
    if "seed" in options and not any(b.kind in ("noise", "grain") for b in bands):
        raise ValueError("Seed requires a noise or grain band.")
    spring = spring_values(options["spring"]) if "spring" in options else ()
    if spring and spring[2] == "bands" and not bands:
        raise ValueError("Add at least one band for a bands-only spring.")
    return Profile(controls, bands, int(seed), spring)


def decode(token):
    if type(token) is not str or not token.startswith(WIRE) or len(token) > 354:
        raise ValueError("Use one bounded route motion payload.")
    options = {}
    for field in token[len(WIRE) :].split("/"):
        name, eq, value = field.partition("=")
        if not eq or name in options:
            raise ValueError("Give each motion field exactly once.")
        options[name] = value
    return parse(options)


def _bezier(t, a, b):
    v = 1.0 - t
    return t * (3.0 * v * (v * a + t * b) + t * t)


def _slope(t, a, b):
    v = 1.0 - t
    return 3.0 * (v * v * a + 2 * t * v * (b - a) + t * t * (1 - b))


def _second(t, a, b):
    return 6.0 * ((1.0 - t) * (b - 2 * a) + t * (1 - 2 * b + a))


def invert(value, a, b):
    """Safeguarded Newton inversion, including endpoints and flat tangents."""
    if value <= 0:
        return 0.0
    if value >= 1:
        return 1.0
    lo, hi, u = 0.0, 1.0, value
    for _ in range(9):
        err = _bezier(u, a, b) - value
        if abs(err) < 1e-12:
            return u
        if err < 0:
            lo = u
        else:
            hi = u
        slope = _slope(u, a, b)
        u = u - err / slope if slope > 1e-12 else -1.0
        if not lo < u < hi:
            u = (lo + hi) * 0.5
    for _ in range(36):
        if _bezier(u, a, b) < value:
            lo = u
        else:
            hi = u
        u = 0.5 * (lo + hi)
    return u


@dataclass(frozen=True)
class Timing:
    pace: str
    handles: tuple = ()

    def progress(self, t):
        if t <= 0:
            return 0.0
        if t >= 1:
            return 1.0
        if self.handles:
            a, b, c, d = self.handles
            return _bezier(invert(t, a, c), b, d)
        return t * t * (3 - 2 * t) if self.pace == "ease" else t

    def arrival(self, s):
        """Time fraction of a distance fraction, including a zero-length first leg."""
        if self.handles:
            a, b, c, d = self.handles
            return _bezier(invert(s, b, d), a, c)
        return invert(s, 0.0, 1.0) if self.pace == "ease" else s

    def rates(self, t):
        """First and second derivatives of normalized route progress by normalized time."""
        if not 0 <= t <= 1:
            return 0.0, 0.0
        if self.handles:
            a, b, c, d = self.handles
            u = invert(t, a, c)
            dx, dy = _slope(u, a, c), _slope(u, b, d)
            return dy / dx, (_second(u, b, d) * dx - dy * _second(u, a, c)) / (dx**3)
        return (6 * t * (1 - t), 6 - 12 * t) if self.pace == "ease" else (1.0, 0.0)


def timing(pace, profile):
    controls = profile.timing if profile else ()
    if bool(controls) != (pace == "bezier") or pace not in ("even", "ease", "bezier"):
        raise ValueError("Use timing=25,0,70,100 alone or with pace=bezier.")
    return Timing(pace, tuple(v / 10000 for v in controls))


def _noise(i, seed):
    """Stable lattice value. No global random state or per-frame noise."""
    x = (i * 1664525 + seed * 1013904223) & 0xFFFFFFFF
    x = ((x ^ (x >> 16)) * 0x7FEB352D) & 0xFFFFFFFF
    x = ((x ^ (x >> 15)) * 0x846CA68B) & 0xFFFFFFFF
    return ((x ^ (x >> 16)) / 2147483647.5) - 1


def _smooth(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3.0 - 2.0 * x)


def signal(layer, seconds, station, fraction, seed):
    """Return a signed scalar in reference pixels. Bumps use the proportion of the route."""
    amp = layer.amount / 100.0
    if layer.kind == "bump":
        radius = abs(10000 * fraction - layer.rate) / layer.phase
        return 0.0 if radius >= 1 else amp * 0.5 * (1.0 + math.cos(math.pi * radius))
    phase = (
        seconds * layer.rate / 100.0 if layer.kind in ("wave", "noise") else station * 100.0 / layer.rate
    ) + layer.phase / 36000.0
    if layer.kind in ("wave", "ripple"):
        return amp * math.sin(math.tau * phase)
    j = math.floor(phase)
    salt = seed + layer.slot * 7919
    u = _smooth(phase - j)
    return amp * ((1.0 - u) * _noise(j, salt) + u * _noise(j + 1, salt))


def spring_step(frequency, damping, dt):
    """Exact homogeneous damped oscillator transition, including critical damping."""
    w = math.tau * frequency
    decay = damping * w
    if damping == 1:
        co, si = 1.0, dt
    else:
        rate = w * math.sqrt(abs(1.0 - damping * damping))
        if damping < 1:
            co, si = math.cos(rate * dt), math.sin(rate * dt) / rate
        else:
            co, si = math.cosh(rate * dt), math.sinh(rate * dt) / rate
    e = math.exp(-decay * dt)
    return e * (co + decay * si), e * si, -e * w * w * si, e * (co - decay * si)


def _sample(layer, seconds, station, fraction, seed, step):
    value = signal(layer, seconds, station, fraction, seed)
    if layer.kind in ("grain", "ripple"):
        # Roll off unresolved spatial texture instead of aliasing it into a slow beat.
        value *= 1.0 - _smooth((step * 100.0 / layer.rate - 0.25) * 4.0)
    return value


def band_samples(track, layer, length):
    """Local inspector. Sample the same input as the player, before projecting onto axes."""
    count = len(track.stations) - 1
    distance = length / track.scale
    return tuple(
        _sample(
            layer,
            i / count * track.duration,
            s * distance,
            s,
            track.profile.seed,
            (s - track.stations[i - 1]) * distance if i else 0.0,
        )
        for i, s in enumerate(track.stations)
    )


def _input(plan, profile, t, station, s, scale, step):
    dx = dy = 0.0
    tangent = None
    for layer in profile.bands:
        value = _sample(layer, t, station, s, profile.seed, step)
        if layer.axis == "y":
            dy += value
        elif layer.axis == "x":
            dx += value
        else:
            if tangent is None:
                eps = min(0.01, 2.0 * scale / plan.length)
                a, b = plan.at(s - eps), plan.at(s + eps)
                size = math.dist(a, b)
                tangent = ((b[0] - a[0]) / size, (b[1] - a[1]) / size) if size > 1e-8 else (0.0, 0.0)
            u, v = tangent
            if layer.axis == "normal":
                u, v = -v, u
            dx += u * value
            dy += v * value
    return dx, dy


def _response(plan, profile, stations, duration, scale):
    """A short fixed-time table. No wall-clock integration, timers or replay dependence."""
    if not stations:
        return ()
    count = len(stations) - 1
    dt = duration / count
    distance = plan.length / scale
    step = None
    body = False
    if profile.spring:
        hz, ratio, mode = profile.spring
        step = spring_step(hz / 100, ratio / 100, dt)
        body = mode == "body"
    last = plan.at(0)
    px = py = vx = vy = dx = dy = prior_s = 0.0
    previous = _input(plan, profile, 0.0, 0.0, 0.0, scale, 0.0)
    result = [(0.0, 0.0) if step else previous]
    for i in range(1, count + 1):
        t = i / count
        s = stations[i]
        target = _input(plan, profile, t * duration, s * distance, s, scale, (s - prior_s) * distance)
        prior_s = s
        if step:
            if body:
                # Work in the moving frame. A change in base velocity creates
                # an opposite relative impulse. Constant speed adds no force.
                p = plan.at(s)
                ux, uy = (p[0] - last[0]) / (scale * dt), (p[1] - last[1]) / (scale * dt)
                vx += dx - ux
                vy += dy - uy
                dx, dy, last = ux, uy, p
            a, b, c, d = step
            tx, ty = (previous[0] + target[0]) * 0.5, (previous[1] + target[1]) * 0.5
            px, vx = tx + a * (px - tx) + b * vx, c * (px - tx) + d * vx
            py, vy = ty + a * (py - ty) + b * vy, c * (py - ty) + d * vy
            previous = target
        else:
            px, py = target
        result.append((px, py))
    return tuple(result)


@dataclass(frozen=True)
class Track:
    """Displacements relative to a timed base path. The last clock sample is never mutable state."""

    profile: Profile
    clock: Timing
    duration: float
    scale: float
    box: tuple
    offsets: tuple
    stations: tuple

    def offset(self, t):
        if not self.offsets:
            return 0.0, 0.0
        p = max(0.0, min(1.0, t)) * (len(self.offsets) - 1)
        i = min(int(p), len(self.offsets) - 2)
        a, b = self.offsets[i : i + 2]
        return a[0] + (b[0] - a[0]) * (p - i), a[1] + (b[1] - a[1]) * (p - i)

    def point(self, plan, t, *, progress=None):
        s = self.clock.progress(t) if progress is None else progress
        x, y = plan.at(s)
        if not self.offsets or t <= 0.0 or t >= 1.0:
            return x, y
        station = plan.length * s
        i = bisect_right(plan.arrivals, station)
        if i >= len(plan.arrivals):
            return x, y
        lo, hi = plan.arrivals[i - 1 : i + 1]
        # Exact stops, including interior knots. Gentle taper on short legs.
        taper = _smooth(min(station - lo, hi - station) / min(64.0 * self.scale, 0.33 * (hi - lo)))
        dx, dy = self.offset(t)
        length = math.hypot(dx, dy)
        gain = self.scale * taper * min(1.0, MAX_OFFSET / max(1.0, length))
        left, top, right, bottom = self.box
        if x < left or y < top or x > right or y > bottom:
            return x, y
        if dx:
            gain = min(gain, ((right if dx > 0 else left) - x) / dx)
        if dy:
            gain = min(gain, ((bottom if dy > 0 else top) - y) / dy)
        return x + gain * dx, y + gain * dy

    def rates(self, plan, t):
        rate, acc = self.clock.rates(t)
        return rate * plan.length / self.duration, acc * plan.length / self.duration**2

    def describe(self, plan, t):
        state = self.profile.describe()
        speed, acc = self.rates(plan, t)
        state.update(
            progress=round(self.clock.progress(t), 5),
            path_speed_px_s=round(speed, 2),
            path_accel_px_s2=round(acc, 2),
            offset_cap=MAX_OFFSET,
        )
        return state

    def samples(self, plan):
        """Merge authored corners with time samples, including stationary legs."""
        if not self.offsets:
            return plan.samples, plan.lengths, plan.arrivals
        count = len(self.offsets) - 1
        targets = [(self.clock.arrival(d / plan.length), i) for i, d in enumerate(plan.arrivals)]
        pts = []
        lengths = []
        arrivals = []
        for t, index in sorted(targets + [(i / count, -1) for i in range(count + 1)]):
            point = (
                self.point(plan, t, progress=self.stations[round(t * count)])
                if index < 0
                else plan.stops[index]
            )
            if not pts or math.dist(pts[-1], point) > 1e-8:
                lengths.append(lengths[-1] + math.dist(pts[-1], point) if pts else 0.0)
                pts.append(point)
            if index >= 0:
                arrivals.append(lengths[-1])
        return tuple(pts), tuple(lengths), tuple(arrivals)


def build(plan, profile, pace, ms, area):
    """Use the real viewport and region for displacement limits."""
    clock = timing(pace, profile)
    w, h = plan.size
    scale = min(w / 1280, h / 720)
    left, top, right, bottom = area
    box = (
        max(60 * scale, left * w / 1000),
        max(54 * scale, top * h / 1000),
        min(w - 60 * scale, right * w / 1000),
        min(h - 54 * scale, bottom * h / 1000),
    )
    duration = ms / 1000.0
    count = math.ceil(duration * SAMPLE_HZ)
    stations = (
        tuple(clock.progress(i / count) for i in range(count + 1))
        if plan.length and (profile.bands or profile.spring)
        else ()
    )
    return Track(
        profile, clock, duration, scale, box, _response(plan, profile, stations, duration, scale), stations
    )
