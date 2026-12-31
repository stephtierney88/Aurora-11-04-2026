"""Portable, bounded Live Ink recipes. File access is always a local operator choice."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile

from aurora_buddy_ink_cues import Cue, Flight
from aurora_buddy_ink_edits import Edit
from aurora_buddy_ink_links import LinkRequest
from aurora_buddy_live_ink import read_line, motion3d, COMMANDS, TOOLS
from aurora_buddy_speech import read_object
from aurora_buddy_water import ASSETS


FORMAT = "cinder-scene-v1"
MAX_BYTES = 384 * 1024
MAX_STEPS = 256
MAX_MS = 1_800_000
GEOMETRY = ((TOOLS - {"fly", "look", "orbit"}) | (COMMANDS - {"off", "drop", "play", "glide", "build"})
            | {"region", "layer", "front", "lock", "attach", "edit", "link"})


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf8")


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _time(value, start=0):
    if type(value) is not int or not start <= value <= MAX_MS:
        raise ValueError("Use ordered scene times in whole milliseconds, up to 30 minutes.")
    return value


@dataclass(frozen=True)
class Step:
    ms: int
    line: str


@dataclass(frozen=True)
class Scene:
    """Keep only immutable, checked data. An identity covers labels, timing and asset content."""

    source: str
    steps: tuple[Step, ...]
    duration: int
    assets: tuple
    pose: bytes
    digest: str

    @property
    def tag(self):
        return self.digest[:16]

    def describe(self):
        return dict(format=FORMAT, source=self.source, tag=self.tag, steps=len(self.steps),
                    duration_ms=self.duration, assets=dict(self.assets), rig=self.pose != b"null",
                    can_add_layers=self.can_add)

    @property
    def can_add(self):
        return (self.source == "selection" and self.pose == b"null"
                and all(s.line.split()[1].lower() not in COMMANDS | {"link"} for s in self.steps))

    def encode(self):
        data = _document(self.source, self.steps, self.duration, self.assets, json.loads(self.pose))
        if _hash(_encode(data)) != self.digest:
            raise ValueError("Scene contents changed. Review the original again.")
        return _encode(dict(data, sha256=self.digest)) + b"\n"


def _document(source, steps, duration, assets, pose):
    return dict(format=FORMAT, source=source, duration_ms=duration, assets=dict(assets),
                steps=[dict(ms=s.ms, line=s.line) for s in steps], pose=pose)


def required(steps):
    names = set()
    for entry in steps:
        cmd = read_line(entry.line)
        tool = cmd.value.drawing.tool if isinstance(cmd.value, Cue) else cmd.tool
        if tool in ("image", "orrery", "model"):
            names.add({"image": "png", "model": "mesh", "orrery": "orrery"}[tool])
        if tool in ("turbine", "build", "stage"):
            names.add("foils")
    return names


def _png_digest(image):
    if image is None:
        raise ValueError("This scene needs its original PNG. Launch with --ink-image.")
    return _hash(_encode([image.mode, *image.size]) + image.tobytes())


def fingerprints(names, image=None, mesh=None, atlas=None):
    """Hash only the decoded inputs used by the scene, never a path or a screenshot."""
    output = {}
    if "png" in names:
        output["png"] = _png_digest(image)
    if "mesh" in names:
        if not mesh:
            raise ValueError("This scene needs its original mesh. Launch with --ink-mesh.")
        output["mesh"] = _hash(_encode(mesh))
    if "orrery" in names:
        if atlas is None:
            from aurora_buddy_ink_render import load_png
            with load_png(ASSETS / "orrery.png", atlas=True) as sheet:
                output["orrery"] = _png_digest(sheet)
        else:
            output["orrery"] = _png_digest(atlas)
    if "foils" in names:
        output["foils"] = _hash(_encode(json.loads((ASSETS / "foils.json").read_bytes())))
    return tuple(sorted(output.items()))


def bind_assets(scene, image=None, mesh=None, atlas=None):
    actual = fingerprints(dict(scene.assets), image, mesh, atlas)
    if actual != scene.assets:
        bad = next(key for key, digest in scene.assets if dict(actual).get(key) != digest)
        raise ValueError(f"The {bad} content differs from the saved scene. Check the original asset.")
    return actual


def remap(line, key, known):
    """Rewrite only parsed ID slots. Never substitute in text, layer names, part names or colors."""
    cmd = read_line(line)
    head, separator, text = line.partition("|")
    words = head.split()
    words[0] = key

    def link(index):
        value = words[index]
        source = re.split(r"[@.]", value, maxsplit=1)[0]
        if source not in known:
            raise ValueError("A scene reference must name an earlier step in this scene.")
        words[index] = known[source] + value[len(source):]

    value = cmd.value
    if cmd.tool == "dial":
        raise ValueError("A temporary dial cannot be saved in a scene.")
    if cmd.tool == "window":
        raise ValueError("A reusable scene cannot select a live window.")
    if cmd.tool in ("recall", "add_scene", "stop_scene", "gesture"):
        raise ValueError("Scenes cannot start or control another scene.")
    if cmd.tool == "link":
        if value.source.count(".") == 2:
            link(2)
        link(3)
    elif cmd.tool == "unlink":
        link(2)
    elif cmd.tool == "path_flow" and value.key:
        link(3)
    elif isinstance(value, Flight) and value.target:
        link(3)
    elif isinstance(value, Cue):
        for i in range(2, words.index("->")):
            if words[i].lower() in ("on", "look_at"):
                link(i + 1)
    elif cmd.tool == "look_set":
        for i in range(2, 2 + len(value.members)):
            link(i)
    elif isinstance(value, LinkRequest):
        if value.ref:
            link(2)
        if value.source:
            link(3 if value.ref else 2)
    elif isinstance(value, Edit) or cmd.tool in ("remove", "cancel"):
        link(2)
    elif cmd.tool in motion3d.COMMANDS:
        for i in ([2, 3] if cmd.tool == "parent" else [2]):
            if "." in words[i]:
                link(i)
    result = " ".join(words) + (" | " + text.strip() if separator else "")
    read_line(result)
    return result


def normalize(rows):
    """Only accepted decisions belong to a take. Matching retries never add another action."""
    known, signatures, steps = {}, {}, []
    previous = 0
    for number, row in enumerate(rows, 1):
        if number > 511:
            raise ValueError("A scene can read at most 511 input rows.")
        previous = _time(row.ms, previous)
        cmd = read_line(row.line)
        sig = cmd.signature()
        if cmd.key in known:
            if sig != signatures[cmd.key]:
                raise ValueError("Conflicting scene command ID. Choose a fresh ID.")
            continue
        if len(steps) >= MAX_STEPS:
            raise ValueError("A scene holds up to 256 distinct steps.")
        new = f"g{len(steps) + 1}"
        steps.append(Step(previous, remap(row.line, new, known)))
        known[cmd.key] = new
        signatures[cmd.key] = sig
    if not steps:
        raise ValueError("Choose at least one scene step.")
    return tuple(steps)


def _make(source, steps, duration, assets, pose):
    if source not in ("selection", "sheet", "recording"):
        raise ValueError("Choose a selection, a cue sheet or a recorded sequence.")
    _time(duration, steps[-1].ms)
    if source == "selection":
        if duration or any((c := read_line(s.line)).tool not in GEOMETRY or c.speech
                           or (c.tool == "link" and c.value.source.count(".") != 2) for s in steps):
            raise ValueError("A geometry selection cannot contain timed actions or narration.")
    elif pose is not None:
        raise ValueError("Only a selected model can carry a pose.")
    if pose is not None:
        from aurora_buddy_scene_snapshot import validate_pose
        validate_pose(pose)
    digest = _hash(_encode(_document(source, steps, duration, assets, pose)))
    scene = Scene(source, steps, duration, assets, _encode(pose), digest)
    if len(scene.encode()) > MAX_BYTES:
        raise ValueError("The scene exceeds 384 KiB.")
    return scene


def create(source, rows, duration, *, image=None, mesh=None, atlas=None, pose=None):
    steps = normalize(rows)
    assets = fingerprints(required(steps), image, mesh, atlas)
    return _make(source, steps, duration, assets, pose)


def from_sheet(stream, *, image=None, mesh=None):
    """Read the existing, explicitly supplied JSONL format without starting any controller."""
    steps = []
    last = 0
    for i in range(512):
        raw = stream.readline(4097)
        if not raw:
            break
        if len(raw) > 4096 or i >= 511:
            raise ValueError("Use up to 511 rows and 4096 bytes per row.")
        if not raw.strip():
            continue
        item = read_object(raw.decode("utf8"), limit=4096)
        if set(item) not in ({"at"}, {"at", "line"}):
            raise ValueError("Use at in seconds with an optional numbered line.")
        at = item["at"]
        if type(at) not in (int, float) or not last <= at <= MAX_MS / 1000:
            raise ValueError("Use ordered times within 30 minutes.")
        if not math.isclose(round(at * 1000), at * 1000, rel_tol=0., abs_tol=1e-7):
            raise ValueError("Use millisecond precision for a saved sheet.")
        last = at
        if "line" in item:
            steps.append(Step(round(at * 1000), item["line"]))
    return create("sheet", steps, round(last * 1000), image=image, mesh=mesh)


def decode(blob):
    """Strict schema. A checksum detects changes but does not establish who authored a scene."""
    if len(blob) > MAX_BYTES:
        raise ValueError("Choose a scene up to 384 KiB.")
    data = read_object(blob.decode("utf8"), limit=MAX_BYTES)
    if set(data) != {"format", "source", "duration_ms", "assets", "steps", "pose", "sha256"} or data["format"] != FORMAT:
        raise ValueError("Expected one cinder-scene-v1 document.")
    if not isinstance(data["steps"], list) or not 1 <= len(data["steps"]) <= MAX_STEPS:
        raise ValueError("Use 1–256 scene steps.")
    rows = []
    for row in data["steps"]:
        if type(row) is not dict or set(row) != {"ms", "line"}:
            raise ValueError("Expected a scene step with only ms and line.")
        rows.append(Step(row["ms"], row["line"]))
    steps = normalize(rows)
    if steps != tuple(rows):
        raise ValueError("Use the original numbered steps without repetitions or substitutions.")
    assets = data["assets"]
    if (type(assets) is not dict or set(assets) != required(steps)
            or any(type(h) is not str or not re.fullmatch("[0-9a-f]{64}", h) for h in assets.values())):
        raise ValueError("This scene has incomplete or unexpected asset references.")
    scene = _make(data["source"], steps, data["duration_ms"], tuple(sorted(assets.items())), data["pose"])
    if data["sha256"] != scene.digest:
        raise ValueError("The scene changed. Open a checked copy or re-export the sheet.")
    return scene


def load(path):
    path = Path(path)
    if path.suffix.lower() != ".json" or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("Choose one scene JSON file up to 384 KiB.")
    with path.open("rb") as stream:
        return decode(stream.read(MAX_BYTES + 1))


def save(scene, path):
    """Create only. Refuse existing files, including earlier versions of this same scene."""
    raw = scene.encode()
    if decode(raw) != scene:
        raise ValueError("Scene integrity check failed.")
    publish(raw, path)


def publish(raw, path):
    """Create a checked scene or gesture without replacing another file."""
    path = Path(path)
    if path.suffix.lower() != ".json" or not path.parent.is_dir():
        raise ValueError("Choose a new .json name in an existing folder.")
    # Complete the write beside the destination. Publication must fail even
    # when a second writer creates the requested name after Save was clicked.
    path = path.absolute()
    if os.path.lexists(path):
        raise FileExistsError("Scene already exists.")
    temp = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".cinder-", suffix=".part", delete=False)
    original = os.fstat(temp.fileno())
    staged = Path(temp.name)
    try:
        with temp:
            temp.write(raw)
            temp.flush()
            os.fsync(temp.fileno())
        if not os.path.samestat(original, staged.lstat()) or staged.stat().st_size != len(raw):
            raise OSError("The staged scene changed.")
        if os.name == "nt":
            os.rename(staged, path)  # Windows refuses an existing destination.
        else:
            os.link(staged, path)
    finally:
        if os.path.lexists(staged) and os.path.samestat(original, staged.lstat()):
            staged.unlink()
