"""Offline landing practice controller. No Tk, native inputs or provider access."""
from __future__ import annotations

from dataclasses import replace
import math

from aurora_avatar_gestures import Clip, Cue, GesturePose, Mark, flight_position
from aurora_avatar_state import AvatarPreviewState
from aurora_environment_canvas import PracticeCanvas
from aurora_environment_sessions import Frame, point, serialized, _text

DURATION = 6.


class LandingPractice(PracticeCanvas):
    """One local simulation shared by a human and two narrowly subscribed roles."""
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.avatar = AvatarPreviewState(skin="basic")
        self.avatar.show()
        self.reduced = False
        self.phase = "ready"
        self.elapsed = 0.
        self.round_id = 0
        self._zone = self._nodes["zone"].position
        self._start = self._nodes["diver"].position
        self._position = self._start
        self._marks = {}
        self._mark_seq = 0
        self._pending = {}
        self._clip = None
        self._anchor_drag = None
        self._last_fact = None
        self._sample = 0
        self._hinted = False
        self._last_cue = {}
        self._actors = {}
        self.connect_roles(self.human)

    @serialized
    def actors(self, operator):
        self._owner(operator)
        return {"human": self.human, **self._actors}

    @serialized
    def connect_roles(self, operator):
        self._owner(operator)
        if self._takeover:
            raise ValueError("Release human takeover before reconnecting.")
        absent = [role for role in ("coach", "animator") if role not in self._actors]
        if len(self._views) + len(absent) > 8:
            raise ValueError("Too many practice views.")
        for role in absent:
            self._actors[role] = self.join(operator, role)

    @serialized
    def frame(self, who):
        result = super().frame(who)
        return replace(result, sample=self._sample) if "diver" in self._views[who].profile.visible else result

    def _snapshot(self, who):
        result = super()._snapshot(who)
        if "diver" in result["objects"]:
            result["objects"]["diver"] = replace(self._nodes["diver"], position=self._position)
        if not self.avatar.visible:
            result["objects"].pop("avatar", None)
        return result

    def _emit(self, now, source, kind, target, **kwargs):
        event = self._publish(now, source, kind, target, self.revision, **kwargs)
        if event is not None:
            self._last_fact = event
            if (source,kind) in (("flight","approach"),("cues","point"),("cues","celebrate")):
                self._last_cue[source] = event
        return event

    def _clear_clip(self):
        self._clip = None
        if self.avatar.visible and not self.avatar.dragging and self.avatar.pose != "idle":
            self.avatar.set_pose("idle")

    def _clear_auto(self):
        self._pending.clear()
        self._last_cue.clear()
        self._marks = {k:m for k,m in self._marks.items() if m.event_id is None}
        self._clear_clip()

    def _invalidate(self, who):
        """Cancel private and projected effects before revoking a capability."""
        self._pending.pop(who, None)
        self._marks = {k:m for k,m in self._marks.items() if m.origin != who.origin}
        if self._clip and self._clip.origin == who.origin:
            self._clear_clip()
        if self._anchor_drag and self._anchor_drag.frame.origin == who.origin:
            self._anchor_drag = None
            self.avatar.end_drag()

    def _fence(self, who):
        self._invalidate(who)
        super()._fence(who)

    def _retire(self, who):
        if self._actors.get(who.role) is who:
            del self._actors[who.role]
        super()._retire(who)

    @serialized
    def takeover(self, operator):
        self._owner(operator)
        self._clear_auto()
        self._marks.clear()
        if self.phase in ("running", "paused", "landed"):
            self.phase = "aborted"
        self.round_id += 1
        super().takeover(operator)

    @serialized
    def set_visible(self, operator, value):
        self._owner(operator)
        if type(value) is not bool:
            raise ValueError("Choose a visibility state.")
        if self.avatar.visible == value:
            return
        self._clear_auto()
        if value:
            self.avatar.show()
        else:
            self.avatar.hide()
            self._marks = {k:m for k,m in self._marks.items() if m.target != "avatar"}
            if self._anchor_drag:
                for view in self._views.values():
                    for ptr, capture in tuple(view.captures.items()):
                        if capture.handle is self._anchor_drag:
                            del view.captures[ptr]
                self._anchor_drag = None

    @serialized
    def reduce_motion(self, operator, value):
        self._owner(operator)
        if type(value) is not bool:
            raise ValueError("Choose a motion preference.")
        self.reduced = value
        if value and self.phase == "running":
            self.phase = "paused"

    @serialized
    def capture(self, who, pointer, target, frame):
        if target == "avatar" and (who is not self.human or not self.avatar.visible):
            raise ValueError("Only the human can drag the visible avatar.")
        if self.phase == "running" and who is not self.human:
            raise ValueError("Pause the practice flight before a virtual drag.")
        drag = super().capture(who, pointer, target, frame)
        if self.phase == "running":
            self.pause(who)
        if target == "avatar":
            self._clear_auto()
            self.avatar.begin_drag("avatar")
            self._anchor_drag = drag
        return drag

    def _permit(self, who, target, prop):
        super()._permit(who, target, prop)
        if target == "avatar" and prop == "position" and who is not self.human:
            raise ValueError("The operator controls avatar placement.")

    def _release_drag(self):
        if self._anchor_drag and not any(c.handle is self._anchor_drag for v in self._views.values()
                                         for c in v.captures.values()):
            self.avatar.end_drag()
            self._anchor_drag = None

    def _cancel(self, who, pointer, now):
        super()._cancel(who, pointer, now)
        self._release_drag()

    @serialized
    def camera(self, who, center, zoom):
        frame = super().camera(who, center, zoom)
        self._release_drag()
        return frame

    def _normalize(self, binding, value):
        value = super()._normalize(binding, value)
        if binding.target == "zone" and binding.prop == "position" and not (.10 <= value[0] <= .90 and .60 <= value[1] <= .90):
            raise ValueError("Move the landing zone within the lower landing strip.")
        return value

    def _apply(self, who, key, binding, value, fingerprint, now, *, drop=None):
        receipt = super()._apply(who,key,binding,value,fingerprint,now,drop=drop)
        self._release_drag()
        if receipt.status == "edited" and binding.target == "zone" and binding.prop == "position":
            if self.phase != "ready":
                self.abort(self.human)
        return receipt

    def _mark(self, who, kind, target, caption, duration, now, viewport_point, event_id):
        if kind not in ("ring","arrow") or type(duration) not in (int,float) or not .1 <= duration <= 8:
            raise ValueError("Choose a ring or arrow lasting 0.1 to 8 seconds.")
        _text(caption, 64)
        if target is not None:
            self._target(who, target)
            if target == "scene" or target == "avatar" and not self.avatar.visible:
                raise ValueError("Choose a visible object to mark.")
        if len(self._marks) >= 16 or sum(m.origin == who.origin for m in self._marks.values()) >= 6:
            raise ValueError("Clear or wait for an earlier mark to expire.")
        self._mark_seq += 1
        mark = Mark(self._mark_seq, kind, who.origin, self.frame(who), target, caption, now+duration,
                    viewport_point, self._sample, event_id)
        self._marks[mark.number] = mark
        return mark

    @serialized
    def mark(self, who, kind, *, target=None, caption="", duration=3., frame=None, viewport_point=None):
        """Object annotations follow their anchor. View-relative points are private."""
        self._view(who, active=True)
        if (target is None) == (viewport_point is None):
            raise ValueError("Choose an object or a view point.")
        if viewport_point is not None:
            if type(frame) is not Frame or frame != self.frame(who):
                raise ValueError("Refresh the viewport before pointing.")
            viewport_point = point(viewport_point)
        elif frame is not None and frame != self.frame(who):
            raise ValueError("Refresh the object before pointing.")
        now = self._now()
        self._prune(now)
        return self._mark(who, kind, target, caption, duration, now, viewport_point, None)

    @serialized
    def clear_marks(self, operator):
        self._owner(operator)
        self._marks.clear()
        self._pending.clear()
        self._last_cue.clear()
        self._clear_clip()

    @serialized
    def resized(self, who):
        """Fence old view points and drags after a surface size change."""
        view = self._view(who)
        now = self._now()
        for pointer in tuple(view.captures):
            self._cancel(who, pointer, now)
        view.inputs = replace(view.inputs, transform=view.inputs.transform+1)

    def _prune(self, now):
        self._expire(now)
        active = {who.origin:who for who in self._views}
        for number, mark in tuple(self._marks.items()):
            who = active.get(mark.origin)
            if (now >= mark.expires or not who or mark.frame.generation != self._views[who].generation
                    or self._events.listeners[mark.origin].gap
                    or mark.target is not None and mark.target not in self._nodes
                    or mark.target is None and (mark.frame != self.frame(who) or mark.sample != self._sample)):
                del self._marks[number]
        if self._clip:
            who = active.get(self._clip.origin)
            if (not who or self._events.listeners[who.origin].gap or now >= self._clip.end
                    or self.avatar.revision != self._clip.avatar_revision
                    or self._views[who].generation != self._clip.generation):
                self._clear_clip()
                if len(self._events.journal) < self._events.retained:
                    self._emit(now, "cues", "clip_end", "avatar")
        for who, cue in tuple(self._pending.items()):
            if now >= cue.expires or self._events.listeners[who.origin].gap:
                del self._pending[who]

    @serialized
    def start(self, operator):
        self._owner(operator)
        if self._takeover:
            raise ValueError("Release takeover before starting a practice flight.")
        if self.phase == "running":
            return
        self._prune(self._now())
        if any(v.captures for v in self._views.values()):
            raise ValueError("Release the active drag before starting.")
        if self.phase == "paused":
            self.phase = "paused" if self.reduced else "running"
            return
        now = self._now()
        self._events.reserve(1)
        self._clear_auto()
        self._marks.clear()
        self._hinted = False
        self._zone = self._nodes["zone"].position
        self._position = self._start
        self.round_id += 1
        self.elapsed = 0.
        self.phase = "paused" if self.reduced else "running"
        self._emit(now, "control", "reset", "scene")

    @serialized
    def pause(self, operator):
        self._owner(operator)
        if self.phase == "running":
            self.phase = "paused"

    @serialized
    def abort(self, operator):
        self._owner(operator)
        if self.phase == "aborted":
            return
        self.phase = "aborted"
        self.round_id += 1
        self._clear_auto()
        self._marks.clear()
        if len(self._events.journal) + 2 <= self._events.retained:
            now = self._now()
            self._emit(now,"flight","abort","diver")
            self._emit(now,"cues","clear","avatar")

    @serialized
    def advance(self, operator, seconds, *, manual=False):
        """Advance only local simulation time. Explicit stepping can span a phase."""
        self._owner(operator)
        if type(manual) is not bool or type(seconds) not in (int,float) or not 0 <= seconds <= (DURATION if manual else .25):
            raise ValueError("Use a bounded local simulation step.")
        now = self._now()
        self._prune(now)
        if not seconds or self.phase not in ("running","paused") or self.phase == "paused" and not manual:
            return
        if any(v.captures for v in self._views.values()):
            raise ValueError("Release the active drag before stepping.")
        elapsed = min(DURATION, self.elapsed + seconds)
        landed = elapsed >= DURATION - 1e-8
        approach = not landed and not self._hinted and elapsed >= DURATION*.52
        if landed or approach:
            self._events.reserve(2)
        self.elapsed = DURATION if landed else elapsed
        self._position = flight_position(self.elapsed / DURATION, self._start, self._zone)
        self._sample += 1
        self._emit(now, "flight", "position", "diver", position=self._position, sample=self._sample)
        if landed:
            self.phase = "landed"
            self._clear_auto()
            self._emit(now, "flight", "touchdown", "diver")
            self._emit(now, "cues", "celebrate", "zone")
        elif approach:
            self._hinted = True
            self._emit(now, "flight", "approach", "zone")
            self._emit(now, "cues", "point", "zone")

    @serialized
    def receive(self, who):
        """Turn a delivered hint into a short-lived offer. No automatic authority."""
        events = self.drain(who)
        now = self._now()
        offers = []
        for event in events:
            if (self._actors.get(who.role) is not who or not self.avatar.visible or self.avatar.dragging
                    or event is not self._last_cue.get(event.source)
                    or event.kind not in ("approach","point","celebrate")
                    or now >= event.observed+.5):
                continue
            cue = Cue(event.event_id, event.kind, who.origin, self._views[who].generation,
                      self.round_id, self.avatar.revision, event.observed+.5)
            self._pending[who] = cue
            offers.append(cue)
        return events, tuple(offers)

    @serialized
    def perform(self, who, cue):
        """Single-use scripted response. A late, duplicated or cancelled cue is inert."""
        self._view(who)
        if self._pending.get(who) is not cue or type(cue) is not Cue:
            return False
        del self._pending[who]
        now = self._now()
        self._prune(now)
        listener = self._events.listeners[who.origin]
        if (listener.muted or listener.gap or cue.expires <= now or cue.round_id != self.round_id
                or self._views[who].generation != cue.generation
                or self.phase not in (("landed",) if cue.kind == "celebrate" else ("running","paused"))
                or self.avatar.dragging or not self.avatar.visible):
            return False
        if cue.kind == "approach":
            self._mark(who, "ring", "zone", "Aim here", 2., now, None, cue.event_id)
            return True
        pose = "grin" if cue.kind == "celebrate" else (
            "point_right" if self._zone[0] >= self._nodes["avatar"].position[0] else "point_left")
        if not self.avatar.simulated_pose(pose, expected_revision=cue.avatar_revision)["applied"]:
            return False
        self._clip = Clip(cue.kind, now, cue.event_id, self.avatar.revision, who.origin, cue.generation)
        return True

    @serialized
    def project(self, who):
        """Return only this view's visible shapes, projected markup and local pose."""
        self._view(who)
        now = self._now()
        self._prune(now)
        snapshot = self._snapshot(who)
        visible = snapshot["objects"]
        for target,position in self.previews(who).items():
            if target in visible:
                visible[target] = replace(visible[target], position=position)
        marks = tuple(m for m in self._marks.values() if m.target in visible
                      or m.target is None and m.origin == who.origin)
        clip = self._clip if "avatar" in visible else None
        pose = clip.sample(now, reduced=self.reduced) if clip else GesturePose()
        caption = {"point":"Look toward the landing zone", "celebrate":"Touchdown!"}.get(
            clip.kind if clip else None, "")
        return dict(snapshot, marks=marks, pose=pose, caption=caption,
                    gesture=clip.kind if clip else None,
                    progress=self.elapsed / DURATION if "diver" in visible else None,
                    phase=self.phase if "diver" in visible else None)

    @serialized
    def next_update(self, operator):
        """Return an idle-safe timer delay in ms, or None when nothing is moving."""
        self._owner(operator)
        now = self._now()
        self._prune(now)
        if self.phase == "running" or self._clip and not self.reduced:
            return 16
        deadlines = [m.expires for m in self._marks.values()]
        deadlines += [c.handle.expires for v in self._views.values() for c in v.captures.values()]
        deadlines += [c.expires for c in self._pending.values()]
        if self._clip:
            deadlines.append(self._clip.end)
        return max(1, math.ceil((min(deadlines)-now)*1000)) if deadlines else None

    @serialized
    def close(self, operator):
        super().close(operator)
        self._clear_auto()
        self._marks.clear()
        self._last_fact = None
        self.avatar.close()

    @serialized
    def service(self, operator):
        """Run only the two predefined visual reactions. Never replay old events."""
        self._owner(operator)
        records = []
        for role, who in self.actors(operator).items():
            listener = self._events.listeners[who.origin]
            if listener.muted or listener.gap:
                continue
            events, offers = self.receive(who)
            for event in events:
                records.append((role, event))
            for cue in offers:
                if cue.kind == "approach" and len(self._marks) >= 16:
                    continue
                if cue.kind == "approach" and sum(m.origin == who.origin for m in self._marks.values()) >= 6:
                    continue
                self.perform(who, cue)
        return tuple(records)


def rehearsal():
    """Deterministic headless walk through the same public practice controls."""
    now = 0.
    scene = LandingPractice(clock=lambda: now)
    user = scene.human
    try:
        actors = scene.actors(user)
        scene.start(user)
        gestures = []
        event_kinds = {role:set() for role in actors}
        for _ in range(360):
            now += 1/60
            scene.advance(user,1/60)
            for role, event in scene.service(user):
                event_kinds[role].add(event.kind)
            frame = scene.project(user)
            if frame["gesture"] and frame["gesture"] not in gestures:
                gestures.append(frame["gesture"])
        listeners = {}
        for role, who in actors.items():
            info = scene.describe(who)
            listeners[role] = dict(events=sorted(event_kinds[role]),
                                   **{k:info[k] for k in ("delivered","peak","coalesced","dropped","gaps")})
        scene.takeover(user)
        return dict(scene="LandingPractice", source="synthetic", simulated_seconds=6, steps=360,
                    result=frame["phase"], gestures=gestures, listeners=listeners,
                    takeover_cleared=scene.next_update(user) is None and len(scene.actors(user))==1)
    finally:
        scene.close(user)


if __name__ == "__main__":
    import argparse
    import json
    parser = argparse.ArgumentParser(description="Rehearse the offline landing practice scene with no native input.")
    parser.add_argument("--demo", action="store_true", required=True, help="Print a bounded deterministic report.")
    parser.parse_args()
    print(json.dumps(rehearsal(), indent=2))
