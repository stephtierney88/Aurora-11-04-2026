"""Prepare a scene in isolation, then dispatch numbered steps through one Live Ink ledger."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import math
import secrets

from aurora_buddy_ink_cues import Cue, Flight
from aurora_buddy_gesture import Gesture, Pick, decode as decode_gesture, plan as plan_gesture
from aurora_buddy_ink_layers import Layers
from aurora_buddy_ink_links import LinkRequest
from aurora_buddy_live_ink import LiveInk, SCREEN, read_line, rectangle
from aurora_buddy_scene_file import Scene, bind_assets, decode, remap
from aurora_buddy_scene_snapshot import apply_pose
import aurora_buddy_bindings as bindings


def blank(ink):
    """Timed files can use Clear, Undo, region changes and part names. Never touch unrelated work."""
    return (not ink.dial and not ink.flows.live and not ink.groups and not ink.board.suggestions and ink.model is None and ink.region == SCREEN
            and ink.board.layers == Layers() and not ink.playback.current and not ink.link.pending
            and not ink.buddy.bubble and not ink.buddy.waiting and not ink.board.motion.move
            and not ink.board.motion.watch and not ink.board.dragging)


def _plan(scene, prefix):
    mapped = {}
    entries = []
    for n, step in enumerate(scene.steps, 1):
        key = prefix + str(n)
        cmd = read_line(remap(step.line, key, mapped))
        entries.append((step.ms, cmd, cmd.signature()))
        mapped[step.line.split()[0]] = key
    return tuple(entries)


def _add_layers(ink, scene, entries, prefix):
    """Isolate a selected 2D set from existing ink, locks, redo branches and layer names."""
    if not scene.can_add:
        raise ValueError("Add layers takes a 2D selection. Play a model or lesson on a blank canvas.")
    area = SCREEN
    if entries[0][1].tool == "region":
        area = rectangle(entries[0][1].coords)
        entries = entries[1:]
    if area != ink.region or not entries or entries[0][1].tool != "layer":
        raise ValueError("Use the same screen or region as the selection.")
    layers = ink.board.layers
    mapped, result = {}, []
    for ms, step, sig in entries:
        if step.tool == "region":
            raise ValueError("Cannot change coordinates while adding to a layer.")
        if step.tool in ("layer", "front", "lock"):
            if step.tool == "layer" and step.value not in mapped:
                mapped[step.value] = f"{prefix}L{len(mapped)+1}"
            if step.value not in mapped:
                raise ValueError("Only layers declared by the selection can be changed.")
            step = read_line(f"{step.key} {step.tool} {mapped[step.value]}")
            sig = step.signature()
        result.append((ms, step, sig))
    if len(layers.order) + len(mapped) > 8 or set(layers.order).intersection(mapped.values()):
        raise ValueError("Not enough free layers. Existing layers stay unchanged.")
    restore = read_line(f"{prefix}return layer {layers.active}")
    return (*result, (0, restore, restore.signature()))


def _at(ink, clock, stamp):
    """Sparse dry runs visit the prior caption deadline, with cancellation winning ties."""
    cue = ink.playback.current
    if cue and cue.due is not None:
        if math.isclose(stamp, cue.due, rel_tol=0., abs_tol=1e-9):
            stamp = max(stamp, cue.due)
        elif clock[0] < cue.due < stamp:
            clock[0] = cue.due
            ink.tick()
    clock[0] = max(stamp, math.nextafter(clock[0], math.inf))


def check_plan(ink, scene, entries, *, adding=False):
    """Check graph, order, capacities and time on a private clock with no window or renderer.

    A logical point only exercises graph structure in this scratch controller.
    Live placement always requires the actual current projection.
    """
    clock = [1.]
    with closing(LiveInk(clock=lambda: clock[0])) as probe:
        probe.show(*ink.link.viewport)
        if adding:
            probe.region = ink.region
            probe.board.layers = Layers(order=ink.board.layers.order.copy(), active=ink.board.layers.active)
        probe.image_ready = "png" in dict(scene.assets)
        probe.mesh_parts, probe.mesh_centers = ink.mesh_parts, ink.mesh_centers
        probe.board.reduced = probe.buddy.reduced = ink.board.reduced

        def logical_points(_now):
            x, y, u, v = probe.region
            return {name: ((x+u)//2, (y+v)//2) for name in probe.links.targets()}

        probe.links.observed = logical_points
        for i, (ms, cmd, sig) in enumerate(entries, 1):
            try:
                _at(probe, clock, 2. + ms/1000)
                probe.tick(dispatch=False)
                probe._deliver(cmd, sig, geometry=scene.source == "selection")
            except (ValueError, RuntimeError, KeyError) as exc:
                raise ValueError(f"Scene step {i} failed. Check targets, order, layer or capacity.") from exc
        apply_pose(probe, scene.pose)
        if adding and len(probe.board.suggestions) + len(ink.board.suggestions) > 8:
            raise ValueError("Not enough free drawing slots. Existing marks stay unchanged.")
        return {name: len(ids) for name, ids in probe.link._reserved.items()}


def needs_sample(ink, cmd):
    """Only commands requiring a current projected location wait for an actual model frame."""
    def projected(link):
        return link and ("." in link.source or ink.links.on_model(link.source.partition("@")[0]))
    if isinstance(cmd.value, Flight):
        return bool(projected(cmd.value.target))
    if isinstance(cmd.value, Cue):
        return bool(projected(cmd.value.follow) or projected(cmd.value.watch))
    if isinstance(cmd.value, LinkRequest):
        if cmd.tool == "attach" and cmd.value.offset is None:
            return bool(projected(cmd.value) or ink.links.on_model(cmd.value.ref.partition("@")[0]))
        if cmd.tool == "detach":
            return ink.links.on_model(cmd.value.ref.partition("@")[0])
    return False


def rehearse_scene(ink, clock, scene, seconds, painter, mesh, model_frame):
    """Sample an explicitly chosen file through the same parent and step admission as the bar."""
    ink.scenes.stage(ink, scene, image=painter.asset, mesh=mesh)
    ink.scenes.simulated_clock = clock
    clock[0] = 2.
    if scene.duration > seconds * 1000:
        raise ValueError("The scene exceeds the selected rehearsal time.")
    ink.submit("play1 recall " + scene.tag)
    for ms in sorted({step.ms for step in scene.steps} | {scene.duration}):
        stamp = 2. + ms / 1000
        active = ink.playback.current
        if active and active.due is not None:
            if math.isclose(stamp, active.due, rel_tol=0., abs_tol=1e-9):
                stamp = max(stamp, active.due)
            elif clock[0] < active.due < stamp:
                clock[0] = active.due
                model_frame()
                ink.tick()
        clock[0] = max(stamp, clock[0])
        while (run := ink.scenes.current):
            before = run.sent
            model_frame()
            ink.scenes.advance(ink)
            if not run.waiting:
                break
            if before == run.sent:
                raise ValueError("The saved target needs a current 3D frame. Use --frame with a visible part.")
        model_frame()
        ink.tick()
    if not ink.scenes.last or ink.scenes.last["phase"] != "finished":
        raise ValueError("Scene rehearsal interrupted.")
    return scene.duration / 1000, len(ink.used)


def inspect_or_save(scene_path, output, stream, image=None, mesh=None):
    """Prepare one data-only sheet or inspect an existing file without acquiring a display."""
    from contextlib import ExitStack
    from aurora_buddy_ink_render import load_png
    from aurora_buddy_scene_file import from_sheet, load, save
    from aurora_buddy_water import mesh_centers, read_mesh

    with ExitStack() as owned:
        ink = owned.enter_context(closing(LiveInk()))
        picture = owned.enter_context(load_png(image)) if image else None
        data, ink.mesh_parts = read_mesh(mesh) if mesh else (None, ())
        ink.mesh_centers = mesh_centers(data, ink.mesh_parts)
        scene = from_sheet(stream, image=picture, mesh=data) if output else load(scene_path)
        ink.scenes.stage(ink, scene, image=picture, mesh=data)
        if output:
            save(scene, output)
        return dict(mode="scene", saved=bool(output), projected=False, recording=False, **ink.scenes.status())


@dataclass
class Run:
    scene: Scene | Gesture
    key: str
    entries: tuple
    start: float
    generation: int
    viewport: tuple
    sent: int = 0
    move: object = None
    watch: object = None
    face: object = None
    waiting: bool = False
    preparing: bool = False
    target: Pick | None = None

    def info(self, phase):
        return dict(id=self.key, tag=self.scene.tag, phase=phase, sent=self.sent,
                    total=len(self.entries), prefix=self.entries[0][1].key[:-1])


class ScenePlayer:
    """One reviewed document. No timers, files, provider calls or implicit activation here."""

    def __init__(self):
        self.clear()
        self.deadline = None
        self.prepare_3d = False
        self.simulated_clock = None
        self.gesture = self.last_gesture = None

    def clear(self):
        self.scene = None
        self.current = None
        self.last = None
        self.bound = False

    def stage(self, ink, scene, **assets):
        """Check a candidate completely before replacing a previously reviewed document."""
        if self.current:
            raise ValueError("Stop the current scene before choosing another.")
        if decode(scene.encode()) != scene:
            raise ValueError("Review an original, unchanged scene.")
        bind_assets(scene, **assets)
        check_plan(ink, scene, _plan(scene, "s000000_"))
        self.scene = scene
        self.bound = True
        self.last = None

    def rebind(self, **assets):
        if self.scene:
            self.bound = False
            bind_assets(self.scene, **assets)
            self.bound = True

    def stage_gesture(self, gesture):
        """Keep the reviewed recording intact when deriving or discarding a gesture."""
        if self.current:
            raise ValueError("Stop playback before replacing a gesture.")
        if gesture is not None and decode_gesture(gesture.encode()) != gesture:
            raise ValueError("Review an unchanged gesture.")
        self.gesture, self.last_gesture = gesture, None

    def status(self):
        status = {}
        for name, item, last in (("scene", self.scene, self.last),
                                 ("gesture", self.gesture, self.last_gesture)):
            if item is None:
                continue
            info = item.describe()
            if name == "scene":
                info["bound"] = self.bound
            if self.current and self.current.scene is item:
                info["play"] = self.current.info("waiting" if self.current.waiting else "playing")
            elif last:
                info["play"] = dict(last)
            status[name] = info
        return status

    def control(self, ink, cmd, signature):
        if cmd.tool == "stop_scene":
            self.stop(ink, cmd.value)
            ink.used[cmd.key] = signature
            return "accepted"
        adding = cmd.tool == "add_scene"
        target = None
        if cmd.tool == "gesture":
            tag, request = cmd.value
            scene = self.gesture
            if not scene or scene.tag != tag:
                raise ValueError("Review the gesture and use its current tag.")
            if ink.dial or self.current:
                raise ValueError("Dismiss the dial or stop the current play first.")
            target = Pick.select(ink, request)
        else:
            scene = self.scene
            if not scene or not self.bound or scene.tag != cmd.value:
                raise ValueError("Use the current scene tag with all original assets present.")
            if ink.dial or self.current or not adding and not blank(ink):
                raise ValueError("Scenes need a blank canvas. Save work first. Only the operator can clear the bar.")
        if not ink.board.visible or ink.clock() <= max(ink.board._cutoff, ink.buddy.cutoff):
            raise ValueError("Release local control before playing.")
        # Keep room for the longest ref in a bounded line and never reuse old session identities.
        for _ in range(8):
            prefix = f"s{secrets.token_hex(3)}_"
            if not any(name.startswith(prefix) for name in (*ink.used, *ink.board.layers.order, cmd.key)):
                break
        else:
            raise ValueError("Could not reserve fresh scene IDs.")
        if target:
            entries, counts = plan_gesture(ink, scene, target, prefix)
        else:
            entries = _plan(scene, prefix)
            if adding:
                entries = _add_layers(ink, scene, entries, prefix)
        if len(ink.used) + len(entries) + 1 > 320:
            raise ValueError("Too few command IDs left. Use a new session for this scene.")
        if not target:
            counts = check_plan(ink, scene, entries, adding=adding)
        if any(len(ink.link._reserved[name]) + count > 2048 for name, count in counts.items()):
            raise ValueError("Too few channel reservations left for the complete scene.")
        now = ink.clock()
        if self.deadline is not None and now + scene.duration / 1000 >= self.deadline:
            raise ValueError("Not enough session time for this scene.")
        if ink.caption_allowed and not ink.caption_allowed():
            raise ValueError("The current display is unavailable.")
        # Commit the parent and all child digests together. Interruption never returns IDs.
        ink.used.update({cmd.key: signature, **{step.key: sig for _, step, sig in entries}})
        cold = self.prepare_3d and any(step.tool in ("sketch", "model", "turbine", "build", "stage")
                                        for _, step, _ in entries)
        self.current = Run(scene, cmd.key, entries, now, ink.link.generation, ink.link.viewport,
                           preparing=cold, waiting=cold, target=target)
        if target:
            self.last_gesture = None
        else:
            self.last = None
        if not cold:
            self.advance(ink)
        return "accepted"

    def stop(self, ink, key):
        if not self.current or self.current.key != key:
            raise ValueError("Choose the current scene play ID. Nothing stopped.")
        self.interrupt(ink, "stopped")

    def interrupt(self, ink, phase):
        run = self.current
        if not run:
            return
        self.current = None
        if run.target:
            self.last_gesture = run.info(phase)
        else:
            self.last = run.info(phase)
        keys = {cmd.key for _, cmd, _ in run.entries[:run.sent]}
        if phase == "finished":
            # Do not leave an unused one-flight input armed for an unrelated cue.
            if ink.model and ink.model.bindings:
                consumed = {j.name for j in ink.model.joints if j.signal}
                bindings.cancel(ink, {b.key for b in ink.model.bindings if b.key in keys
                                     and b.spec.source in bindings.ROUTE_INPUTS and b.spec.dest not in consumed})
            return
        if ink.model and ink.model.bindings:
            bindings.cancel(ink, {b.key for b in ink.model.bindings if b.key in keys})
        ink.flows.interrupt(keys)
        if ink.playback.current and ink.playback.current.key in keys:
            ink.playback.finish(ink, "interrupted")
        if ink.buddy.key.startswith("cap_") and ink.buddy.key[4:] in keys:
            ink.buddy._retire()
        for channel, old in (("move", run.move), ("watch", run.watch)):
            if old and getattr(ink.board.motion, channel) is old:
                setattr(ink.board.motion, channel, None)
                ink.links.tracks.pop(channel, None)
        if ink.board._suggested_face is run.face:
            ink.board._suggested_face = None

    def advance(self, ink):
        run = self.current
        if not run:
            return
        if (not ink.board.listening or not ink.board.visible or ink.board.dragging or ink.link.closed
                or ink.link.generation != run.generation or ink.link.viewport != run.viewport
                or (self.gesture is not run.scene if run.target else not self.bound or self.scene is not run.scene)
                or ink.board._cutoff >= run.start or ink.clock() >= (self.deadline or math.inf)
                or ink.caption_allowed and not ink.caption_allowed()):
            self.interrupt(ink, "interrupted")
            return
        if run.target:
            try:
                run.target.check(ink)
            except ValueError:
                self.interrupt(ink, "target_lost")
                return
        try:
            if run.preparing:
                run.preparing = run.waiting = False
                run.start = ink.clock()
                if self.deadline is not None and run.start + run.scene.duration / 1000 >= self.deadline:
                    self.interrupt(ink, "late")
                    return
            while run.sent < len(run.entries):
                ms, cmd, signature = run.entries[run.sent]
                now = ink.clock()
                lag = now - (run.start + ms / 1000)
                if lag < -1e-9:
                    return
                if lag >= 1.:
                    self.interrupt(ink, "late")
                    return
                run.waiting = False
                if ink.model is not None and needs_sample(ink, cmd) and not ink.links.observed(now):
                    run.waiting = True
                    return
                if ink.used.get(cmd.key) != signature:
                    raise RuntimeError("Scene reservation changed.")
                if (self.deadline is not None and now >= self.deadline
                        or ink.caption_allowed and not ink.caption_allowed()):
                    self.interrupt(ink, "interrupted")
                    return
                if self.simulated_clock is not None and run.sent:
                    # Match ordinary rehearsal ordering. A new line in the same
                    # millisecond follows any cutoff set by the previous line.
                    self.simulated_clock[0] = math.nextafter(now, math.inf)
                ink.tick(dispatch=False)
                motion = ink.board.motion
                old_move, old_watch, old_face = motion.move, motion.watch, ink.board._suggested_face
                if run.target:
                    # A later step may reach an edge while the target is moving.
                    # Decline that step without disarming independent marks.
                    try:
                        run.target.check(ink)
                        ink._deliver(cmd, signature)
                    except ValueError:
                        self.interrupt(ink, "target_lost")
                        return
                else:
                    ink._deliver(cmd, signature, geometry=run.scene.source == "selection")
                run.sent += 1
                if not run.target or motion.move is not old_move:
                    run.move = motion.move
                if not run.target or motion.watch is not old_watch:
                    run.watch = motion.watch
                if not run.target or ink.board._suggested_face is not old_face:
                    run.face = ink.board._suggested_face
                if not run.target and run.sent == len(run.entries):
                    apply_pose(ink, run.scene.pose)
            if ink.clock() + 1e-9 >= run.start + run.scene.duration / 1000:
                self.interrupt(ink, "finished")
        except (ValueError, RuntimeError, OSError) as exc:
            self.interrupt(ink, "interrupted")
            ink.hide()
            raise RuntimeError("Scene interrupted. Layer disarmed.") from exc
