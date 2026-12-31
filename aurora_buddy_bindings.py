"""Typed, session-local property connections for Cinder's named 3D parts.

All preparation is pure. LiveInk owns admission, command IDs, timers and publication.
A renderer receives immutable joints with constant rates or a finite response table.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from fractions import Fraction

from aurora_avatar_dynamics import SAMPLE_HZ, timing
from aurora_buddy_motion3d import Joint, Sample, centers
from aurora_buddy_properties import Link, Property, PropertyLinks

MAX_LINKS = 12
PORT = re.compile(r"(?P<part>[A-Za-z0-9_-]{1,22}\.[a-z0-9_-]{1,26})\.(?P<prop>speed|lean)")
NAME = re.compile(r"[A-Za-z0-9_-]{1,22}")
# Links to a route are one-shot. No implicit attachment to a second flight.
ROUTE_INPUTS = {
    "next.speed": ("px/s", "speed", "roll"),
    "next.accel": ("px/s²", "lean", "tilt"),
    "next.offset_x": ("ref px", "lean", "deflect"),
    "next.offset_y": ("ref px", "lean", "deflect"),
}
OUTPUTS = {"speed": ("deg/s", 720), "lean": ("deg", 60)}
ZERO = Fraction()


def number(raw, limit, label):
    if not re.fullmatch(r"[+-]?(?:[0-9]{1,8}/[1-9][0-9]{0,4}|[0-9]{1,4}(?:\.[0-9]{1,4})?|\.[0-9]{1,4})", raw):
        raise ValueError(f"Use a signed number or a ratio such as -7/3 for {label}.")
    value = Fraction(raw)
    if abs(value) > limit or abs(value.numerator) > 99999999 or value.denominator > 99999:
        raise ValueError(f"Keep {label} within ±{limit} with a denominator of at most 99999.")
    return value


@dataclass(frozen=True)
class Spec:
    source: str
    target: str
    gain: Fraction
    bias: Fraction
    clamp: tuple
    via: str
    axis: str
    space: str

    @property
    def dest(self):
        return self.target.split(".")[1]

    @property
    def prop(self):
        return self.target.rsplit(".", 1)[1]

    def line(self, handles=None):
        """Rebind only actual creation handles in a geometry selection."""

        def rewrite(port):
            if handles is None or port in ROUTE_INPUTS:
                return port
            _, part, name = port.split(".")
            return f"{handles[part]}.{part}.{name}"

        line = f"link {rewrite(self.source)} {rewrite(self.target)} gain={self.gain}"
        if self.via:
            line += " via=" + self.via
        if self.bias:
            line += f" bias={self.bias}"
        if self.clamp != limits(self.prop):
            line += f" clamp={self.clamp[0]},{self.clamp[1]}"
        if self.axis:
            line += f" axis={self.axis}"
        if self.space:
            line += f" space={self.space}"
        return line


def limits(prop):
    bound = Fraction(OUTPUTS[prop][1])
    return (-bound, bound)


def parse(tool, args, speech=""):
    """Normalize a single bounded command before consulting scene state or the ID ledger."""
    if speech:
        raise ValueError("Use a separate say command to explain a link.")
    if tool == "unlink":
        if not args or not NAME.fullmatch(args[0]) or args[1:] not in ([], ["hold"], ["restore"]):
            raise ValueError("Use unlink LINK_ID, or unlink LINK_ID restore to resume its previous rate.")
        return args[0], len(args) == 2 and args[1] == "restore"
    if tool != "link" or len(args) < 2:
        raise ValueError("Use link A.shaft.speed B.tail.speed gain=-7/3 axis=z.")
    source, target, *fields = args
    port, receiver = PORT.fullmatch(source), PORT.fullmatch(target)
    if not receiver or (source not in ROUTE_INPUTS and (not port or port["prop"] != "speed")):
        raise ValueError("Use a current creator.part.speed or next input, then creator.part.speed or .lean.")
    options = {}
    for token in fields:
        key, eq, raw = token.partition("=")
        if (
            not eq
            or key not in ("via", "axis", "space", "gain", "bias", "clamp")
            or not raw
            or key in options
        ):
            raise ValueError("Use each of gain, bias, clamp, via, axis and space at most once.")
        options[key] = raw
    via = options.get("via", "")
    _, prop, required = ROUTE_INPUTS.get(source, ("deg/s", "speed", ""))
    if prop != receiver["prop"] or via != required:
        hint = f" with via={required}" if required else " without a conversion"
        raise ValueError(f"Connect this source to .{prop}{hint}.")
    axis, space = options.get("axis", ""), options.get("space", "")
    if axis not in ("", "x", "y", "z") or space not in ("", "local", "parent"):
        raise ValueError("Choose axis=x, y or z and space=local or parent.")
    gain = number(options.get("gain", "1"), 1000, "gain")
    high = OUTPUTS[prop][1]
    bias = number(options.get("bias", "0"), high, "bias")
    clamp = limits(prop)
    if "clamp" in options:
        ends = options["clamp"].split(",")
        if len(ends) != 2:
            raise ValueError("Use clamp=LOW,HIGH in destination units.")
        clamp = tuple(number(v, high, "clamp") for v in ends)
        if clamp[0] >= clamp[1]:
            raise ValueError("Keep the low limit below the high limit.")
    return Spec(source, target, gain, bias, clamp, via, axis, space)


@dataclass(frozen=True)
class Binding:
    key: str
    spec: Spec
    surface: tuple
    previous: tuple

    def edge(self):
        s = self.spec

        def port(name):
            part, prop = name.rsplit(".", 1)
            unit = ROUTE_INPUTS[name][0] if name in ROUTE_INPUTS else OUTPUTS[prop][0]
            return Property((self.surface, part), name, unit, name not in ROUTE_INPUTS)

        return Link(port(s.source), port(s.target), s.gain, s.bias, s.clamp, s.via)


def surface(ink):
    return ink.link.generation, ink.link.viewport, ink.region


def order(bindings):
    """Use the same graph and exact arithmetic as the two-gear controller."""
    graph = PropertyLinks(tuple(b.edge() for b in bindings))
    incoming = {e.target: e for e in graph.edges}
    by_target = {b.spec.target: b for b in bindings}
    ready = []
    while incoming:
        for prop, edge in tuple(incoming.items()):
            if edge.source not in incoming:
                ready.append((by_target[prop.name], edge))
                del incoming[prop]
    return graph, ready


@dataclass(frozen=True)
class Signal:
    """Immutable input, response and integrated angle at fixed intervals of model time."""

    route: str
    start: float
    duration: float
    lean: bool
    inputs: tuple = field(repr=False)
    outputs: tuple = field(repr=False)
    angles: tuple = field(repr=False)

    def cursor(self, age):
        n = len(self.outputs) - 1
        t = min(1.0, max(0.0, (age - self.start) / self.duration)) * n
        i = min(n - 1, int(t))
        return i, t - i

    def value(self, age, *, source=False):
        data = self.inputs if source else self.outputs
        i, f = self.cursor(age)
        return data[i] + f * (data[i + 1] - data[i])

    def angle(self, age):
        if self.lean:
            return self.value(age)
        i, f = self.cursor(age)
        # Exact integral of the piecewise linear speed between stored samples.
        a, b = self.outputs[i : i + 2]
        return self.angles[i] + self.duration / (len(self.outputs) - 1) * f * (a + 0.5 * f * (b - a))


def compile_signal(edge, route, start, duration, inputs):
    gain, bias = float(edge.gain), float(edge.bias)
    lo, hi = map(float, edge.clamp)
    lean = edge.target.unit == "deg"
    n = len(inputs) - 1
    dt = duration / n
    angles = [0.0]
    values = []
    for k, x in enumerate(inputs):
        value = min(hi, max(lo, gain * x + bias))
        if lean:
            # Let even a nonzero initial acceleration arrive and leave gently.
            t = min(1.0, min(k, n - k) * dt / min(0.1, duration / 4))
            value *= t * t * (3 - 2 * t)
        elif k:
            angles.append(angles[-1] + 0.5 * dt * (values[-1] + value))
        values.append(value)
    return Signal(route, start, duration, lean, inputs, tuple(values), tuple(angles))


def route_inputs(move, size, requested):
    """Use the actual flight clock, physical path and final bounded spring offsets."""
    flight = move.flight[0]
    plan = flight.plan(move.origin, size)
    duration = move.duration
    track = plan.motion
    clock = track.clock if track else timing(flight.pace, None)
    n = math.ceil(duration * SAMPLE_HZ)
    channels = {v: [] for v in requested}
    need_rates = bool(requested & {"next.speed", "next.accel"})
    need_offset = bool(requested & {"next.offset_x", "next.offset_y"})
    for k in range(n + 1):
        t = k / n
        rate, acc = clock.rates(t) if need_rates else (0.0, 0.0)
        dx = dy = 0.0
        if need_offset and track and track.offsets:
            s = clock.progress(t)
            px, py = track.point(plan, t, progress=s)
            x, y = plan.at(s)
            dx, dy = (px - x) / track.scale, (py - y) / track.scale
        values = {
            "next.speed": rate * plan.length / duration,
            "next.accel": acc * plan.length / (duration**2),
            "next.offset_x": dx,
            "next.offset_y": dy,
        }
        for name, points in channels.items():
            points.append(values[name])
    return {name: tuple(points) for name, points in channels.items()}


def visible_parts(ink):
    """Only identities with a real joint center can send or receive motion."""
    if ink.model is None or ink.dial:
        return ()
    available = centers(ink.model)
    return tuple(ref for ref, name in ink.links.targets().items() if name in available and name != "all")


def mounted(scene, now, *, trip=None):
    """Recalculate on edits only. All ancestors are known before applying any follower."""
    if not scene.bindings:
        return scene
    graph, steps = order(scene.bindings)
    joints = {j.name: j for j in scene.joints}
    targets = {edge.target for edge in graph.edges}
    sources = {edge.source for edge in graph.edges} - targets

    def source_rate(prop):
        if prop.name in ROUTE_INPUTS:
            return ZERO
        name = prop.name.split(".")[1]
        j = joints.get(name)
        return Fraction(str(j.speed)) if j else ZERO

    exact = graph.resolve({src: source_rate(src) for src in sources}, targets | sources)
    sample = Sample(scene, now)
    prepared = set()
    if trip:
        key, move, size = trip
        needed = {v.spec.source for v in scene.bindings if v.spec.source in ROUTE_INPUTS}
        inputs = route_inputs(move, size, needed)
    for row, edge in steps:
        s = row.spec
        joint = joints.get(s.dest, Joint(s.dest))
        speed = float(exact[edge.target])
        curve = None
        if s.source in ROUTE_INPUTS:
            if trip:
                curve = compile_signal(edge, key, sample.age, move.duration, inputs[s.source])
            else:
                curve = joint.signal
        elif edge.source in targets:
            src = joints[s.source.split(".")[1]]
            if src.signal:
                f = src.signal
                # An existing signal remains valid until that one flight ends.
                if not trip and joint.signal and joint.signal.route == f.route:
                    curve = joint.signal
                else:
                    curve = compile_signal(edge, f.route, f.start, f.duration, f.outputs)
        if s.source in ROUTE_INPUTS or edge.source in prepared:
            prepared.add(edge.target)
            speed = 0.0
        axis = s.axis or row.previous[0]
        space = s.space or row.previous[1]
        if (
            s.dest in joints
            and joint.signal is curve
            and joint.speed == speed
            and joint.axis == axis
            and joint.space == space
        ):
            continue
        current = sample.joints.get(s.dest, joint)
        joints[s.dest] = replace(current, axis=axis, space=space, speed=speed, at=sample.age, signal=curve)
    return replace(scene, joints=tuple(joints.values()))


def retire(scene, keys, now, *, restore=None):
    """Park only the named outputs. Other valid edges keep following the new rates."""
    if scene is None or not scene.bindings or not keys:
        return scene
    _, steps = order(scene.bindings)
    sample = Sample(scene, now)
    joints = {j.name: j for j in scene.joints}
    lost = set()
    for row, edge in steps:
        if row.key not in keys:
            continue
        lost.add(edge.target)
        name = row.spec.dest
        if name in sample.joints:
            current = sample.joints[name]
            axis, space, speed = row.previous if restore == row.key else (current.axis, current.space, 0.0)
            joints[name] = replace(current, axis=axis, space=space, speed=speed, signal=None, at=sample.age)
    if not lost:
        return scene
    dests = {v.name for v in lost}
    updated = replace(
        scene,
        bindings=tuple(b for b in scene.bindings if b.spec.target not in dests),
        joints=tuple(joints.values()),
    )
    return mounted(updated, now)


def moment(ink):
    return ink.clock() if ink.warming is None else ink.warming


def check_part(ink, port):
    if port in ROUTE_INPUTS:
        return
    if port.rsplit(".", 1)[0] not in visible_parts(ink):
        raise ValueError("Choose a visible part by its current creation ID in Parts.")


def prepare(ink, cmd):
    """Make a complete proposal for the bar or the session. No mutation or ID reservation."""
    scene = ink.model
    if scene is None or ink.dial:
        raise ValueError("Show a 3D model or sketch first. Dismiss any temporary dial.")
    now = moment(ink)
    if cmd.tool == "unlink":
        key, restore = cmd.value
        if not any(b.key == key for b in scene.bindings):
            raise ValueError("That connection has ended. Check the current link IDs.")
        return retire(scene, {key}, now, restore=key if restore else None)
    s = cmd.value
    check_part(ink, s.source)
    check_part(ink, s.target)
    if len(scene.bindings) >= MAX_LINKS:
        raise ValueError("Twelve links fit. Unlink a branch first.")
    if any(v.spec.dest == s.dest for v in scene.bindings):
        raise ValueError("One writer per joint. Unlink the existing driver first.")
    if any(
        (s.prop == "lean" and b.spec.source == s.target[:-4] + "speed")
        or (b.spec.prop == "lean" and s.source == b.spec.target[:-4] + "speed")
        for b in scene.bindings
    ):
        raise ValueError("An angle-controlled part cannot also act as a rate source.")
    j = next((j for j in scene.joints if j.name == s.dest), Joint(s.dest))
    if not s.axis and isinstance(j.axis, tuple) and not any(j.axis):
        raise ValueError("Set axis=x, y or z for a zero-length prior axis.")
    link = Binding(cmd.key, s, surface(ink), (j.axis, j.space, j.speed))
    return mounted(replace(scene, bindings=(*scene.bindings, link)), now)


def model_edit(scene, tool, args, now, change):
    """Apply an ordinary model edit, then coherently re-evaluate its dependent rates."""
    if scene is None or not scene.bindings:
        return change(scene)
    if tool in ("motor", "omega", "orient"):
        dest = next((b for b in scene.bindings if b.spec.dest == args[0]), None)
        if dest:
            if tool != "motor" or args[1] != "stop":
                raise ValueError(f"Unlink {dest.key} before driving this part directly.")
            scene = retire(scene, {dest.key}, now)
    if tool == "unrig" and args[0] == "all":
        scene = retire(scene, {b.key for b in scene.bindings}, now)
    elif tool in ("drop", "unrig") or (tool == "part" and not args[1]):
        keys = {
            b.key
            for b in scene.bindings
            if b.spec.dest == args[0]
            or (b.spec.source not in ROUTE_INPUTS and b.spec.source.split(".")[1] == args[0])
        }
        scene = retire(scene, keys, now)
    elif tool == "pause":
        active = {j.name for j in scene.joints if j.signal}
        scene = retire(
            scene,
            {b.key for b in scene.bindings if b.spec.dest in active and b.spec.source in ROUTE_INPUTS},
            now,
        )
    result = change(scene)
    if result and result.bindings and tool in ("motor", "omega", "orient"):
        return mounted(result, now)
    return result


def begin(ink, key, move):
    """Consume pending links only after an accepted route. Never transfer a running connection."""
    scene = ink.model
    if not scene or not scene.bindings:
        return
    active = {j.name for j in scene.joints if j.signal}
    scene = retire(
        scene,
        {b.key for b in scene.bindings if b.spec.dest in active and b.spec.source in ROUTE_INPUTS},
        move.start,
    )
    if any(b.spec.source in ROUTE_INPUTS for b in scene.bindings):
        scene = mounted(scene, move.start, trip=(key, move, ink.link.viewport))
    if scene is not ink.model:
        ink.links.rate_changed(ink.model, scene)
        ink.model = scene


def check_flight(ink):
    model = ink.model
    if not model or not model.bindings:
        return
    if any(v.spec.source in ROUTE_INPUTS for v in model.bindings):
        if model.paused or ink.warming is not None or ink.board.reduced:
            raise ValueError("Play the loaded model and turn off Steady, or unlink the flight inputs first.")


def cancel(ink, keys, *, at=None):
    scene = retire(ink.model, keys, moment(ink) if at is None else at)
    if scene is not ink.model:
        if at is not None:  # Scheduled landing. Cancellation must drop the old picture.
            ink.links.rate_changed(ink.model, scene)
        else:
            ink.links.observation = ink.links.rate_pair = None
        ink.model = scene


def expire(ink):
    scene = ink.model
    if scene is None or not scene.bindings:
        return
    stamp = surface(ink)
    ended = ink.link.closed or not ink.board.listening or ink.board.dragging
    active = {j.name: j.signal for j in scene.joints if j.signal}
    keys = set()
    landed = set()
    now = moment(ink)
    age = scene.elapsed(now)
    for b in scene.bindings:
        if b.surface != stamp or ended:
            keys.add(b.key)
        elif b.spec.dest in active and b.spec.source in ROUTE_INPUTS:
            signal = active[b.spec.dest]
            route = ink.active_route
            if age + 1e-9 >= signal.start + signal.duration:
                # The next tick may arrive well after landing. Rebase every constant-rate
                # descendant at the true boundary so biases integrate across the gap.
                landed.add(b.key)
                landing = now - max(0.0, age - signal.start - signal.duration)
            elif (
                not route
                or route[0] != signal.route
                or ink.board.motion.move is not route[1]
                or ink.board.reduced
            ):
                keys.add(b.key)
    if landed:
        cancel(ink, landed, at=landing)
    if keys:
        cancel(ink, keys)


def describe(scene, now, reduced=False):
    """Expose effective values and lifetime. No expression, callbacks, paths or caption history."""
    if not scene or not scene.bindings:
        return []
    joints = {j.name: j for j in scene.joints}
    age = scene.elapsed(now)
    _, steps = order(scene.bindings)
    waiting = set()
    info = {}
    for b, edge in steps:
        s = b.spec
        joint = joints[s.dest]
        signal = joint.signal
        pending = s.source in ROUTE_INPUTS or edge.source in waiting
        if pending:
            waiting.add(edge.target)
        if signal:
            x = signal.value(age, source=True)
            y = signal.value(age)
            state = "flight"
        elif pending:
            x = None
            y = 0.0
            state = "waiting"
        else:
            source = joints.get(s.source.split(".")[1])
            x = source.speed if source else 0.0
            y = joint.speed
            state = "linked"
        pre = None if x is None else x * float(s.gain) + float(s.bias)
        lo, hi = map(float, s.clamp)
        info[b.key] = dict(
            id=b.key,
            source=s.source,
            target=s.target,
            input_unit=edge.source.unit,
            unit=edge.target.unit,
            via=s.via or "direct",
            gain=str(s.gain),
            bias=float(s.bias),
            clamp=(lo, hi),
            clamped=pre is not None and (pre < lo or pre > hi),
            input=None if x is None else round(x, 6),
            value=round(y, 6),
            state=state,
            route=signal.route if signal else None,
            axis=joint.axis,
            space=joint.space,
            previous_speed=b.previous[2],
            paused=scene.paused,
            steady=reduced,
        )
    return [info[b.key] for b in scene.bindings]
