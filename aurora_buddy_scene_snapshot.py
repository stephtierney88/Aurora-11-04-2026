"""Selected, visible Live Ink geometry. No command history, receipt, permission or clock is saved."""

from dataclasses import replace
import json
import math
import re

from aurora_avatar_markup import COLORS
from aurora_buddy_ink_edits import drawings, LOCAL_SIZES
from aurora_buddy_live_ink import SCREEN
from aurora_buddy_motion3d import Pose, Sample
from aurora_buddy_scene_file import Step, create


def _vector(value, length, bound):
    if (type(value) is not list or len(value) != length
            or any(type(v) not in (float, int) or not -bound <= v <= bound for v in value)):
        raise ValueError("Expected bounded numeric pose coefficients.")


def validate_pose(data):
    """Accept rigid local frames only. Reflection, scale and arbitrary object fields are forbidden."""
    if type(data) is not dict or set(data) != {"turn", "travel", "joints"}:
        raise ValueError("Check the saved model pose.")
    _vector([data["turn"]], 1, math.tau)
    _vector([data["travel"]], 1, 10_000)
    joints = data["joints"]
    if type(joints) is not dict or len(joints) > 32 + ("all" in joints):
        raise ValueError("The pose can use 32 part joints and one assembly.")
    for name, matrix in joints.items():
        if type(name) is not str or not re.fullmatch(r"[a-z0-9_-]{1,26}", name):
            raise ValueError("Invalid saved joint name.")
        _vector(matrix, 13, 100_000)
        if not 0 <= matrix[12] < 360:
            raise ValueError("Check the saved joint angle.")
        pose = _frame(matrix)
        try:
            rigid = pose.rigid()
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError("Use a rigid 3D pose.") from exc
        if any(abs(a - b) > 1e-7 for a, b in zip(pose.matrix(), rigid.matrix())):
            raise ValueError("Use a rigid 3D pose.")


def _frame(matrix):
    return Pose(tuple(tuple(matrix[i:i+3]) for i in (0, 4, 8)), tuple(matrix[3:12:4]))


def apply_pose(ink, raw):
    """Only after normal commands created and validated all parts, joints and parents."""
    if raw == b"null":
        return
    data = json.loads(raw)
    validate_pose(data)
    model = ink.model
    if not model or {j.name for j in model.joints} != set(data["joints"]):
        raise ValueError("The pose must match the rebuilt joints exactly.")
    joints = tuple(replace(j, at=0., pose=_frame(data["joints"][j.name]), phase=data["joints"][j.name][-1])
                   for j in model.joints)
    solids = tuple(replace(s, start=-2., moved=-2., multiplied=-2., before=s.offset) for s in model.solids)
    ink.model = replace(model, turn=data["turn"], travel=data["travel"], joints=joints,
                        solids=solids, at=ink.clock(), age=0.)
    ink.links.observation = None


def _numbers(values, divisor=1):
    return " ".join(f"{v / divisor:.1f}".removesuffix(".0") for v in values)


def _model(ink, add, ids):
    model = ink.model
    if not model:
        raise ValueError("The selected model is no longer available.")
    now = ink.clock() if ink.warming is None else ink.warming
    base = add(f"{model.kind} {_numbers(model.anchor)}")
    handles = {name: base for name in ink.links.parts}
    for solid in model.solids:
        color = next(k for k, v in COLORS.items() if v == solid.color)
        handles[solid.name] = add(f"{solid.shape} {solid.name} {_numbers(solid.numbers)} @{color}")
        if any(solid.offset):
            add(f"shift {solid.name} {_numbers(solid.offset)}")
        if solid.copies != 1 or solid.axis != "x":
            add(f"repeat {solid.name} {solid.copies} {solid.axis}")
    for name, handle in ink.links.parts.items():
        ids[handle] = handles[name] + "." + name
    add(f"view {_numbers((model.yaw, model.pitch))}")
    add(f"explode {_numbers([model.explode])}")
    if model.kind == "turbine":
        add(f"flow {_numbers([model.flow])}")
        add(f"stage {_numbers([model.progress(now) * 100])}")
    else:
        add(f"drive {model.drive} {model.axis}")
    if model.spin is not None:
        add(f"spin {_numbers([model.spin])}")
    if any(b.spec.source.count(".") != 2 for b in model.bindings):
        raise ValueError("Record the full flight or unlink its inputs before saving the model pose.")
    prior = {b.spec.dest: b.previous for b in model.bindings}
    sample = Sample(model, now)
    pose = {}
    for joint in sample.joints.values():
        name = joint.name
        pivot = "center" if joint.pivot is None else _numbers(joint.pivot)
        add(f"pivot {name} {pivot}")
        if joint.parent:
            add(f"parent {name} {joint.parent}")
        axis, space, speed = prior.get(name, (joint.axis, joint.space, joint.speed))
        if isinstance(axis, tuple):
            add(f"omega {name} {_numbers(axis)} {space}")
            if not speed and any(axis):
                add(f"motor {name} stop")
        else:
            add(f"motor {name} {axis} {_numbers([speed])} {space}")
        pose[name] = [*joint.pose.matrix(), joint.phase]
    for binding in model.bindings:
        add(binding.spec.line(handles))
    if model.trace:
        add(f"trace {model.trace.part} {_numbers([model.trace.seconds])}")
        if model.plane != "all":
            add(f"project {model.trace.part} {model.plane}")
    for name in sorted(model.hidden):
        add(f"part {name} off")
    if model.focus != "none":
        add(f"focus {model.focus}")
    if model.paused:
        add("pause")
    turn, travel = model.phase(now)
    return dict(turn=turn, travel=travel, joints=pose)


def _drawing(ink, item, add):
    """Rebuild the complete group once, with any later style edit as one revision."""
    board = ink.board
    kind = item.kind
    mark = item.marks[0]
    pts = (*mark.points, *(v for part in item.marks[1:] for v in part.points[-2:]))
    x, y, u, v = ink.region
    coords = tuple(round(1000 * (p - (x, y)[i % 2]) / (u - x, v - y)[i % 2]) for i, p in enumerate(pts))
    info = item.describe(board, ink.region)
    line = f"{kind} {_numbers(coords, 10)}"
    if kind == "point":
        line += f" size={info['size']} angle={info['angle']} gap={info['gap']}"
    if kind not in ("spot", "orrery", "image"):
        line += " @" + info["color"]
    if kind == "label":
        line += " | " + board.labels[mark.cue_id]
    key = add(line)
    changes = []
    if kind == "spot" and info["color"] != "Gold":
        changes.append("@" + info["color"])
    if "width" in info and info["width"] != {"highlight": 2, "beam": 9, "arrow": 5}.get(kind, 4):
        changes.append(f"width={info['width']}")
    if kind in LOCAL_SIZES:
        if mark.cue_id in board.sizes:
            changes.append(f"size={info['size']}")
    elif kind != "point" and "size" in info and info["size"] != {"star": 78, "pulse": 54}.get(kind, 40):
        changes.append(f"size={info['size']}")
    if changes:
        add(f"edit {key}@1 " + " ".join(changes))
    return key, 2 if changes else 1


def snapshot(ink, refs, *, model=False, image=None, mesh=None, atlas=None):
    """A selection is exact. Reject stale revisions and missing leaders instead of widening it."""
    if ink.dial and model:
        raise ValueError("A temporary dial model cannot be saved in a reusable scene.")
    wanted = set(refs)
    if len(wanted) != len(refs) or not (wanted or model):
        raise ValueError("Select one or more current marks or the model.")
    items = {it.name: it for it in drawings(ink) if it.ref in wanted and ink.board.layers.visible(it.name)}
    now = ink.clock()
    if (len(items) != len(wanted) or any(m.expires <= now for it in items.values() for m in it.marks)
            or not ink.board.listening):
        raise ValueError("The selection changed. Refresh and select the visible marks again.")
    for name in items:
        if name in ink.window.pins:
            raise ValueError("Detach window marks before saving a reusable selection.")
        parent = ink.links.parents.get(name)
        if parent and (parent.source not in items if parent.key else not model):
            raise ValueError("Select the linked leader or model as well, or detach the mark first.")
    steps = []
    ids, revisions = {}, {}

    def add(line):
        code = f"g{len(steps)+1}"
        steps.append(Step(0, f"{code} {line}"))
        return code

    if ink.region != SCREEN:
        add("region " + _numbers(ink.region, 10))
    pose = _model(ink, add, ids) if model else None
    layers = ink.board.layers
    selected_layers = [layer for layer in layers.order if any(it.layer == layer for it in items.values())]
    for layer in selected_layers:
        add(f"layer {layer}")
        for name, item in items.items():
            if item.layer == layer:
                ids[name], revisions[name] = _drawing(ink, item, add)
    # Honor author order within a layer. Attach parents before their own children.
    pending = set(items).intersection(ink.links.parents)
    while pending:
        ready = sorted(k for k in pending if ink.links.parents[k].source not in pending)
        if not ready:
            raise ValueError("Check the selected attachment chain.")
        for name in ready:
            link = ink.links.parents[name]
            leader = ids[link.source]
            if link.key:
                leader += f"@{revisions[link.source]}"
            x, y, u, v = ink.region
            offset = tuple(round(p * 1000 / scale) for p, scale in zip(link.offset, (u-x, v-y)))
            add(f"attach {ids[name]}@{revisions[name]} {leader} {link.anchor} {_numbers(offset, 10)}")
            revisions[name] += 1
            pending.remove(name)
    if "main" in selected_layers[1:]:
        for layer in selected_layers:
            add(f"front {layer}")
    if layers.active in selected_layers and layers.active != selected_layers[-1]:
        add(f"layer {layers.active}")
    for layer in selected_layers:
        if layer in layers.locked:
            add(f"lock {layer}")
    return create("selection", steps, 0, pose=pose, image=image, mesh=mesh, atlas=atlas)
