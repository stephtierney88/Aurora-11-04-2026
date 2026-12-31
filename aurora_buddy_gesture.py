"""Portable gestures distilled from accepted Cinder cues. No input or screen history."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

from aurora_avatar_motion import PATHS
from aurora_buddy_ink_cues import Cue, Flight, SwoopCue, resolve_target
from aurora_buddy_ink_links import LinkRequest
from aurora_buddy_live_ink import CENTERED, read_line
from aurora_buddy_scene_file import Step, publish
from aurora_buddy_speech import read_object


FORMAT = "cinder-gesture-v1"
MAX_BEATS = 6
MAX_BYTES = 24 * 1024
MARKS = CENTERED - {"image", "orrery"}


def template(cmd):
    """Rebuild only supported fields. Neither a coordinate nor an old reference is copied."""
    tool = cmd.tool
    suffix = " | " + cmd.speech if cmd.speech else ""
    if tool == "fly":
        spec = cmd.value or Flight()
        bend = f" bend={spec.bend}" if spec.bend is not None else ""
        return f"fly ms={spec.duration}{bend} drift={spec.drift} seed={spec.seed}" + suffix
    if tool == "hover":
        height, rate, drift, seed, ms = cmd.value
        return f"hover height={height} rate={rate} drift={drift} seed={seed} ms={ms}" + suffix
    if tool in ("look", "look_at"):
        return "look" + suffix
    if tool == "orbit":
        radius = cmd.value.radius if isinstance(cmd.value, LinkRequest) else 89
        return f"orbit radius={radius}" + suffix
    if tool == "face":
        return "face " + cmd.value + suffix
    if tool == "say":
        return "say" + suffix
    spec = cmd.value if isinstance(cmd.value, Cue) else None
    mark = spec.drawing if spec else cmd
    if mark.tool not in MARKS or len(mark.coords) != 2:
        raise ValueError("Choose a centered mark, cue, fly, hover, look, orbit, face or say.")
    if spec:
        options = f"face {spec.face} flight={spec.flight} ms={spec.duration}"
        if isinstance(spec, SwoopCue):
            for name in ("bend", "drift", "seed"):
                value = getattr(spec, name)
                if value is not None:
                    options += f" {name}={value}"
        if spec.flight in PATHS:
            options += f" radius={spec.radius}"
    else:
        options = "face " + ("love" if tool == "heart" else "curious") + " flight=swoop ms=1640"
    if cmd.speech:
        options += " say=now" if not spec or spec.immediate else " say=arrival"
    style = mark.tool
    glove = mark.glove
    if glove:
        angle = "auto" if glove.angle is None else glove.angle
        style += f" size={glove.size} angle={angle} gap={glove.gap}"
    if mark.color:
        style += " @" + mark.color.lower()
    if mark.tool == "label":
        if "|" in mark.value:
            raise ValueError("A gesture label cannot contain the caption separator |.")
        style += " | " + mark.value
    return f"cue {options} -> {style}" + suffix


def bind(line, key, request):
    """Insert a checked target into command slots only. Caption text is never expanded."""
    tool, _, rest = line.partition(" ")
    address = f"{request.source} {request.anchor}"
    if tool == "cue":
        line = f"cue on {address} look_at {address} " + rest
    elif tool == "fly":
        line = f"fly on {address} " + rest
    elif tool == "look":
        line = f"look_at {address} " + rest
    elif tool == "orbit":
        line = f"orbit {address} " + rest
    elif tool not in ("face", "say", "hover"):
        raise ValueError("Choose a supported gesture step.")
    return read_line(key + " " + line)


def _wire(steps):
    rows = [dict(ms=step.ms, line=step.line) for step in steps]
    return dict(format=FORMAT, steps=rows)


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf8")


@dataclass(frozen=True)
class Gesture:
    steps: tuple[Step, ...]
    duration: int
    tag: str

    def describe(self):
        return dict(format=FORMAT, tag=self.tag, steps=len(self.steps), duration_ms=self.duration)

    def encode(self):
        doc = _wire(self.steps)
        digest = hashlib.sha256(_encode(doc)).hexdigest()
        if self.tag != digest[:16]:
            raise ValueError("Gesture changed. Review it again.")
        return _encode(dict(doc, sha256=digest)) + b"\n"


def make(rows, *, edit=False):
    """Round-trip a target-free recipe through the regular parser before staging it."""
    steps = tuple(rows)
    checked = []
    if not 1 <= len(steps) <= MAX_BEATS:
        raise ValueError("Choose one to six steps.")
    previous = -1
    end = 0
    targeted = False
    slot = LinkRequest(source="target@1")
    for row in steps:
        if (type(row.ms) is not int or type(row.line) is not str or not 0 <= row.ms <= 18000
                or row.ms <= previous or previous == -1 and row.ms != 0):
            raise ValueError("Start at 0 ms and increase each time, up to 18000 ms. Try Even timing.")
        cmd = bind(row.line, "review", slot)
        normalized = template(cmd)
        if (isinstance(cmd.value, Cue) and cmd.value.destination) or (not edit and normalized != row.line):
            raise ValueError("Use the reviewed gesture form without coordinates or target IDs.")
        checked.append(Step(row.ms, normalized))
        targeted |= cmd.tool in ("cue", "look_at", "orbit", "fly")
        span = (cmd.value.duration if cmd.tool in ("cue", "fly") else cmd.value[-1] if cmd.tool == "hover"
                else 3100 if cmd.tool == "orbit" else 0)
        end = max(end, row.ms + max(900, span) + (1200 if cmd.speech else 0))
        previous = row.ms
    if not targeted:
        raise ValueError("Include a drawing, fly, look or orbit for the new target.")
    steps = tuple(checked)
    tag = hashlib.sha256(_encode(_wire(steps))).hexdigest()[:16]
    return Gesture(steps, end, tag)


def teach(recording, selected, *, evenly=False):
    """Only an explicitly recorded take may be mined. Loaded takes remain untrusted data."""
    indices = tuple(selected)
    if recording.source != "recording" or not indices:
        raise ValueError("Select rows from a completed Record cues take.")
    if (any(type(i) is not int or not 0 <= i < len(recording.steps) for i in indices)
            or tuple(sorted(set(indices))) != indices):
        raise ValueError("Choose each recorded row once in its original order.")
    start = recording.steps[indices[0]].ms
    rows = []
    for i in indices:
        row = recording.steps[i]
        rows.append(Step(3500 * len(rows) if evenly else row.ms - start, template(read_line(row.line))))
    return make(rows)


def from_receipt(ink, line):
    """A matching direct receipt is required. Pre-reserved scene IDs are not proof of delivery."""
    cmd = read_line(line)
    if cmd.key not in ink.direct_ids or ink.used.get(cmd.key) != cmd.signature():
        raise ValueError("Enter a previously accepted numbered command from this session. Nothing sent.")
    return cmd.key, template(cmd)


def decode(blob):
    if len(blob) > MAX_BYTES:
        raise ValueError("Choose a gesture under 24 KiB.")
    data = read_object(blob.decode("utf8"), limit=MAX_BYTES)
    if (set(data) != {"format", "steps", "sha256"} or data["format"] != FORMAT
            or type(data["steps"]) is not list or not 1 <= len(data["steps"]) <= MAX_BEATS):
        raise ValueError("Expected one cinder-gesture-v1 file with one to six steps.")
    rows = []
    for step in data["steps"]:
        if type(step) is not dict or set(step) != {"ms", "line"}:
            raise ValueError("A gesture step has only ms and line.")
        rows.append(Step(step["ms"], step["line"]))
    gesture = make(rows)
    if data["sha256"] != hashlib.sha256(_encode(_wire(rows))).hexdigest():
        raise ValueError("Gesture contents changed. Open a checked copy.")
    return gesture


def load(path):
    path = Path(path)
    if path.suffix.lower() != ".json" or not path.is_file():
        raise ValueError("Choose a gesture JSON file.")
    with path.open("rb") as stream:
        return decode(stream.read(MAX_BYTES + 1))


def save(gesture, path):
    raw = gesture.encode()
    if decode(raw) != gesture:
        raise ValueError("Gesture integrity check failed.")
    publish(raw, path)


@dataclass(frozen=True)
class Pick:
    request: LinkRequest
    binding: object
    generation: int
    area: tuple
    layer: str

    @classmethod
    def select(cls, ink, request):
        binding, _ = resolve_target(ink, request)
        return cls(request, binding, ink.link.generation, ink.region, ink.board.layers.active)

    def check(self, ink):
        if not ink.board.listening or self != self.select(ink, self.request):
            raise ValueError("Target or active layer changed. Choose again.")
        ink.board.layers.check_edit(self.layer)


def plan(ink, gesture, target, prefix):
    """Preflight every step against the current projection before reserving a single ID."""
    target.check(ink)
    if ink.board.layers.branch():
        raise ValueError("Keep your redo history. Choose another layer for the gesture.")
    _, point = resolve_target(ink, target.request)
    entries = []
    marks = 0
    counts = {"visual": 0, "speech": 0}
    for i, row in enumerate(gesture.steps, 1):
        cmd = bind(row.line, prefix + str(i), target.request)
        if cmd.tool == "cue":
            _, shapes, actions, _ = ink._presentation(cmd, point)
            marks += len(shapes)
            counts["visual"] += len(shapes) + len(actions)
        elif cmd.tool != "say":
            counts["visual"] += 2 if cmd.tool == "orbit" else 1
        counts["speech"] += bool(cmd.speech)
        entries.append((row.ms, cmd, cmd.signature()))
    if len(ink.board.suggestions) + marks > 8:
        raise ValueError("The whole gesture needs more room. Remove a drawing first.")
    return tuple(entries), counts


def advance_until(ink, clock, stamp, model_frame):
    """Visit earlier gesture events on a sparse rehearsal clock. Leave ties for the caller."""
    while (run := ink.scenes.current) and run.target:
        next_ms = run.entries[run.sent][0] if run.sent < len(run.entries) else run.scene.duration
        due = run.start + next_ms / 1000
        active = ink.playback.current
        if active and active.due is not None and clock[0] < active.due < due:
            due = active.due
        if due >= stamp - 1e-9:
            return
        clock[0] = max(clock[0], due)
        model_frame()
        before = run.sent
        ink.scenes.advance(ink)
        ink.tick()
        if run is ink.scenes.current and before == run.sent and ink.playback.current is active:
            raise ValueError("Gesture rehearsal cannot reach the next event.")
