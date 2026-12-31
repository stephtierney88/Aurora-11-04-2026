"""Bounded rigid motion in Cinder's model space. No clock, renderer or command ledger here."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
import re


COMMANDS = frozenset(("motor", "pivot", "parent", "turn", "unrig", "rotate", "orient",
                      "omega", "trace", "project"))
_PART = re.compile(r"(?:[A-Za-z0-9_-]{1,22}\.)?[a-z0-9_-]{1,26}")
_ZERO = (0., 0., 0.)
_BASIS = ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))
_TURBINE = {"shaft": _ZERO, "guide": (-1.26, 0., 0.), "runner": (.22, 0., 0.), "housing": (-.42, 0., 0.)}


def parse_motion(tool, args):
    """Canonicalize the syntax before consulting state or admitting an ID."""
    def number(value, limit):
        if not re.fullmatch(r"[+-]?[0-9]{1,3}(?:\.[0-9])?", value) or abs(float(value)) > limit:
            raise ValueError(f"Use a value from -{limit} to {limit} with at most one decimal.")
        return float(value) or 0.

    if not args or not _PART.fullmatch(args[0]):
        raise ValueError("Choose a 3D part by name or by its current creation ID and name.")
    name, *tail = args
    if tool == "unrig" and not tail:
        return (name,)
    if tool == "parent" and len(tail) == 1 and _PART.fullmatch(tail[0]):
        return name, tail[0]
    if tool == "pivot":
        if len(tail) == 1 and tail[0] in ("center", "origin"):
            return name, None if tail[0] == "center" else _ZERO
        if len(tail) == 3:
            return name, tuple(number(v, 100) for v in tail)
        raise ValueError("Use pivot PART center, origin or x y z in the original model.")
    if tool == "motor" and tail == ["stop"]:
        return name, "stop"
    if tool == "trace":
        if tail == ["off"]:
            return name, "off"
        if len(tail) == 1 and (seconds := number(tail[0], 20)) >= 1:
            return name, seconds
        raise ValueError("Use trace PART 10 for 1–20 seconds of recent motion or trace PART off.")
    if tool == "project":
        if len(tail) == 1 and tail[0] in ("xy", "xz", "yz", "all", "off"):
            return name, tail[0]
        raise ValueError("Use project PART xy, xz, yz, all or off.")
    if tool == "orient":
        if len(tail) != 3:
            raise ValueError("Use orient PART X Y Z in degrees. The axes are applied in that order.")
        return name, tuple(number(v, 720) for v in tail)
    if tool in ("omega", "rotate"):
        space = tail.pop() if tail and tail[-1] in ("parent", "local") else "parent"
        if tool == "omega":
            if len(tail) != 3:
                raise ValueError("Use omega PART vx vy vz in degrees per second, then optional local or parent.")
            vector = tuple(number(v, 720) for v in tail)
            if math.hypot(*vector) > 720:
                raise ValueError("Keep the combined rotation rate at or below 720 degrees per second.")
            return name, vector, space
        if len(tail) == 2 and tail[0] in ("x", "y", "z"):
            return name, tail[0], number(tail[1], 720), space
        if len(tail) == 5 and tail[0] == "axis":
            axis = tuple(number(v, 100) for v in tail[1:4])
            if any(axis):
                return name, axis, number(tail[-1], 720), space
        raise ValueError("Use rotate PART z 45 or rotate PART axis 0 1 1 45. The axis must be nonzero.")
    if tool in ("motor", "turn"):
        if len(tail) == 2:
            tail.append("local")
        if len(tail) == 3 and tail[0] in ("x", "y", "z") and tail[2] in ("local", "parent"):
            return name, tail[0], number(tail[1], 720), tail[2]
        raise ValueError(f"Use {tool} PART x, y or z, a signed value and optional local or parent.")
    raise ValueError("Use parent CHILD PART, parent CHILD none, or unrig PART or all.")


def resolve_parts(tool, args, refs):
    """Check qualified names after retry detection. A recreated part has a new handle."""
    def resolve(value):
        if "." not in value:
            return value
        key = value.partition(".")[2]
        if refs.get(key) != value:
            raise ValueError("That 3D part was replaced. Check its current reference in Parts.")
        return key

    if tool == "parent":
        return resolve(args[0]), resolve(args[1])
    return (resolve(args[0]), *args[1:])


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _apply(rows, xyz):
    x, y, z = xyz
    return tuple(a * x + b * y + c * z for a, b, c in rows)


def _unit(xyz):
    length = math.hypot(*xyz)
    return tuple(v / length for v in xyz)


def _cross(a, b):
    x, y, z = a
    u, v, w = b
    return (y*w - z*v, z*u - x*w, x*v - y*u)


@dataclass(frozen=True)
class Pose:
    """Rigid transform of model coordinates. A @ B applies B first."""

    rows: tuple = _BASIS
    offset: tuple = _ZERO

    def point(self, xyz):
        return _add(_apply(self.rows, xyz), self.offset)

    def __matmul__(self, other):
        if self is IDENTITY:
            return other
        if other is IDENTITY:
            return self
        columns = tuple(zip(*other.rows))
        return Pose(tuple(_apply(columns, row) for row in self.rows), self.point(other.offset))

    def inverse(self):
        rows = tuple(zip(*self.rows))
        return Pose(rows, _apply(rows, _sub(_ZERO, self.offset)))

    def rigid(self):
        # Repeated basis changes can amplify a tiny scale error each time a
        # transposed rotation is reused as an inverse. Store unit axes again
        # at the edit boundary, without rounding positions or per-frame angles.
        x = _unit(self.rows[0])
        z = _unit(_cross(x, self.rows[1]))
        return Pose((x, _cross(z, x), z), self.offset)

    def around(self, axis, degrees, space, pivot):
        if not degrees:
            return self
        angle = math.radians(degrees % 360)
        c, s = math.cos(angle), math.sin(angle)
        if isinstance(axis, tuple):
            # Rodrigues' formula. A vector rate describes one fixed tilted axis.
            x, y, z = _unit(axis)
            k = 1 - c
            rows = ((c+x*x*k, x*y*k-z*s, x*z*k+y*s),
                    (y*x*k+z*s, c+y*y*k, y*z*k-x*s),
                    (z*x*k-y*s, z*y*k+x*s, c+z*z*k))
        else:
            rows = {
                "x": ((1, 0, 0), (0, c, -s), (0, s, c)),
                "y": ((c, 0, s), (0, 1, 0), (-s, 0, c)),
                "z": ((c, -s, 0), (s, c, 0), (0, 0, 1)),
            }[axis]
        result = self @ Pose(rows) if space == "local" else Pose(rows) @ self
        # Keep this point fixed even when the axis or the pivot changes mid-turn.
        return Pose(result.rows, _sub(self.point(pivot), _apply(result.rows, pivot)))

    def matrix(self):
        """Twelve row-major coefficients. The last homogeneous row is implicit."""
        return tuple(n for row, value in zip(self.rows, self.offset) for n in (*row, value))


IDENTITY = Pose()


@dataclass(frozen=True)
class Joint:
    name: str
    parent: str = ""
    pivot: tuple | None = None
    axis: str | tuple = "z"
    space: str = "local"
    speed: float = 0.
    at: float = 0.
    phase: float = 0.
    pose: Pose = IDENTITY
    signal: object | None = None

    def rate(self, age):
        if self.signal:
            return 0. if self.signal.lean else self.signal.value(age)
        return self.speed

    def sampled(self, age, center, reduced=False):
        """Accumulate degrees from model time, never from the number of painted frames."""
        if reduced or age <= self.at or not (self.speed or self.signal):
            return self
        delta = (self.signal.angle(age) - self.signal.angle(self.at) if self.signal
                 else self.speed * (age - self.at))
        pose = self.pose.around(self.axis, delta, self.space, self.pivot or center)
        return replace(self, at=age, phase=(self.phase + delta) % 360, pose=pose)


def centers(scene):
    """Rest coordinates before shifts, growth, repetition and any camera transform."""
    if scene.kind == "turbine":
        return _TURBINE.copy()
    if scene.kind == "model":
        return dict(zip(scene.parts, scene.mesh_centers)) if scene.mesh_centers else dict.fromkeys(scene.parts, _ZERO)
    result = {}
    for solid in scene.solids:
        n = solid.numbers
        if solid.shape in ("rod", "stroke"):
            xyz = n[:6] if solid.shape == "rod" else n
            result[solid.name] = tuple((min(xyz[i::3]) + max(xyz[i::3])) / 2 for i in range(3))
        else:
            result[solid.name] = n[:3]
    return result


def _base_poses(scene, age, rotation, reduced, origins):
    """Legacy motion already painted by Riverlight, excluding its common model rotation."""
    base = {}
    if scene.kind == "sketch":
        for solid in scene.solids:
            base[solid.name] = Pose(offset=solid.offset if reduced else solid.position(age))
        if scene.drive != "all":
            base[scene.drive] = IDENTITY.around(scene.axis, rotation, "local", _ZERO) @ base[scene.drive]
    elif scene.kind == "model":
        if scene.drive != "all":
            base[scene.drive] = IDENTITY.around(scene.axis, rotation, "local", origins[scene.drive])
    else:
        e = scene.explode / 100.
        base["shaft"] = IDENTITY.around("x", -rotation, "local", _ZERO)
        base["runner"] = Pose(offset=(.30 * e, 0., 0.)) @ base["shaft"]
        base["guide"] = Pose(offset=(-.54 * e, 0., 0.))
        base["housing"] = Pose(offset=(0., -.33 * e, 0.))
    return base


class Sample:
    """One immutable scene and time. Compute ancestors once, regardless of declaration order."""

    def __init__(self, scene, now, reduced=False):
        self.age = scene.elapsed(now)
        self.centers = centers(scene)
        rotation = 0 if reduced else math.degrees(scene.phase(now)[0])
        self.base = _base_poses(scene, self.age, rotation, reduced, self.centers)
        self.joints = {j.name: j.sampled(self.age, _ZERO if j.name == "all" else self.centers[j.name], reduced)
                       for j in scene.joints}
        self.world = {"": IDENTITY}
        self.pending = set()

    def frame(self, name):
        if name in self.world:
            return self.world[name]
        if name in self.pending:
            raise ValueError("A 3D part cannot be its own ancestor.")
        self.pending.add(name)
        pose = self.base.get(name, IDENTITY)
        joint = self.joints.get(name)
        if joint:
            pose = self.frame(joint.parent) @ pose @ joint.pose
        self.pending.remove(name)
        self.world[name] = pose
        return pose

    def reparent(self, joint, parent):
        """Retain the entire world pose, including a moving parent's translation."""
        before = self.frame(joint.name)
        basis = self.frame(parent) @ self.base.get(joint.name, IDENTITY)
        local = (basis.inverse() @ before).rigid()
        return replace(joint, parent=parent, pose=local, at=self.age)

    def matrices(self):
        # Send only the extra transform. The existing geometry, named drive,
        # radial copies and whole-scene rotation remain in their original paths.
        return {name: (self.frame(name) @ self.base.get(name, IDENTITY).inverse()).matrix()
                for name in self.joints}


@dataclass(frozen=True)
class Trace:
    """Identity of one bounded trail. Never retain a desktop image or an old part by name."""
    part: str
    seconds: float


def _trace(scene, tool, name, value):
    current = scene.trace
    if value == "off":
        if not current or current.part != name:
            raise ValueError("Choose the currently traced part.")
        return replace(scene, trace=None)
    owner = "runner" if name == "blade" and scene.kind == "turbine" else name
    if owner not in scene.parts or owner in scene.hidden:
        raise ValueError("Trace one visible part of this model.")
    if tool == "trace":
        return replace(scene, trace=Trace(name, value), plane="all")
    if not current or current.part != name:
        current = Trace(name, 10.)
    return replace(scene, trace=current, plane=value)


def change_motion(scene, tool, args, now):
    """Prepare a new immutable configuration. Publish only through LiveInk.submit."""
    name, *tail = args
    if tool in ("trace", "project"):
        return _trace(scene, tool, name, tail[0])
    if tool == "unrig" and name == "all":
        return replace(scene, joints=())
    sample = Sample(scene, now)
    if name not in sample.centers and not (name == "all" and tool != "parent"):
        raise ValueError("Choose a current solid or mesh layer. For a turbine use guide, shaft, runner or housing.")
    joints = {j.name: j for j in scene.joints}
    joint = sample.joints.get(name, Joint(name))
    joint = replace(joint, at=sample.age)
    pivot = joint.pivot or sample.centers.get(name, _ZERO)
    if tool == "parent":
        parent = "" if tail[0] == "none" else tail[0]
        if parent and parent not in sample.centers:
            raise ValueError("Choose an existing parent in this 3D scene, or none.")
        ancestor = parent
        while ancestor:
            if ancestor == name:
                raise ValueError("A 3D part cannot be its own ancestor.")
            ancestor = joints[ancestor].parent if ancestor in joints else ""
        joint = sample.reparent(joint, parent)
    elif tool == "pivot":
        joint = replace(joint, pivot=tail[0])
    elif tool == "motor":
        if tail == ["stop"]:
            joint = replace(joint, speed=0.)
        else:
            axis, speed, space = tail
            joint = replace(joint, axis=axis, speed=speed, space=space)
    elif tool == "omega":
        vector, space = tail
        joint = replace(joint, axis=vector, speed=math.hypot(*vector), space=space)
    elif tool in ("turn", "rotate"):
        axis, angle, space = tail
        pose = joint.pose.around(axis, angle, space, pivot)
        joint = replace(joint, pose=pose.rigid() if tool == "rotate" else pose)
    elif tool == "orient":
        # Absolute, extrinsic X then Y then Z. Keep the current pivot in place
        # and let just this joint hold. Its parents and children retain their drives.
        pose = IDENTITY
        for axis, degrees in zip("xyz", tail[0]):
            pose = pose.around(axis, degrees, "parent", _ZERO)
        pose = Pose(pose.rows, _sub(joint.pose.point(pivot), pose.point(pivot)))
        joint = replace(joint, pose=pose, speed=0., phase=0.)
    elif tool == "unrig":
        if name not in joints:
            raise ValueError("That part already uses the original motion.")
        del joints[name]
        return replace(scene, joints=tuple(joints.values()))
    else:
        raise ValueError("Unknown 3D motion control.")
    joints[name] = joint
    return replace(scene, joints=tuple(joints.values()))


def drop_motion(scene, name, now):
    """Release direct children in place. Reusing a dropped name never adopts them."""
    if not scene.joints:
        return ()
    sample = Sample(scene, now)
    return tuple(sample.reparent(sample.joints[j.name], "") if j.parent == name else j
                 for j in scene.joints if j.name != name)


def describe(scene, refs, now, reduced=False):
    """Bounded operator readback. No geometry, source paths or cue text."""
    sample = Sample(scene, now, reduced)
    parts = {}
    for name, center in sample.centers.items():
        joint = sample.joints.get(name, Joint(name))
        parts[name] = dict(
            ref=refs[name], visible=name not in scene.hidden, center=center,
            parent=joint.parent or "none", pivot=joint.pivot or "center",
            axis=joint.axis, space=joint.space, speed=joint.rate(sample.age),
            phase=round(joint.phase, 6) % 360, configured=name in sample.joints,
        )
        if name in sample.joints:
            parts[name]["frame"] = tuple(round(v, 8) for v in sample.frame(name).matrix())
    info = dict(kind=scene.kind, paused=scene.paused, steady=reduced,
                drive=scene.drive, spin=scene.spin, parts=parts)
    if "all" in sample.joints:
        root = sample.joints["all"]
        info["assembly"] = dict(axis=root.axis, space=root.space, speed=root.speed,
                                pivot=root.pivot or _ZERO, frame=root.pose.matrix())
    if scene.trace:
        info["trace"] = dict(part=scene.trace.part, seconds=scene.trace.seconds, plane=scene.plane)
    return info
