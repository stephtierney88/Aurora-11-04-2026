"""Time-based gesture clips and expiring, non-destructive practice markup."""
from __future__ import annotations

from dataclasses import dataclass
import math

from aurora_environment_sessions import Frame


@dataclass(frozen=True)
class GesturePose:
    gaze: float = 0.
    reach: float = 0.
    lift: float = 0.
    arms: float = 0.
    smile: float = .6
    tilt: float = 0.


# Seconds, gaze, arm extension, rise, both arms, expression and head tilt.
TRACKS = {
    "point": (
        (0., 0., 0., 0., 0., .6, 0.),
        (.16, 1., .1, .02, 0., .45, .075),
        (.38, 1., 1., .12, 0., .8, -.10),
        (1.55, 1., 1., .12, 0., .8, -.10),
        (1.84, .9, .15, .01, 0., .65, .035),
        (2., 0., 0., 0., 0., .6, 0.),
    ),
    "celebrate": (
        (0., 0., 0., 0., 0., .6, 0.),
        (.10, 0., 0., -.1, -.1, .7, -.06),
        (.34, 0., 0., .40, 1., 1., .16),
        (.61, 0., 0., 0., .6, 1., -.08),
        (.87, 0., 0., .24, 1., 1., -.15),
        (1.17, 0., 0., 0., .9, 1., .07),
        (1.72, 0., 0., 0., .82, 1., .07),
        (2.1, 0., 0., 0., 0., .6, 0.),
    ),
}


@dataclass(frozen=True)
class Clip:
    kind: str
    start: float
    event_id: str
    avatar_revision: int
    origin: str
    generation: int

    @property
    def end(self):
        return self.start + TRACKS[self.kind][-1][0]

    def sample(self, now, *, reduced=False):
        """Interpolate the local pose independently of event or renderer cadence."""
        if not math.isfinite(now) or not self.start <= now < self.end:
            return GesturePose()
        frames = TRACKS[self.kind]
        if reduced:
            return GesturePose(
                gaze=frames[2][1], reach=frames[2][2], arms=frames[2][4], smile=frames[2][5])
        elapsed = now-self.start
        for a,b in zip(frames,frames[1:]):
            if elapsed < b[0]:
                u = (elapsed-a[0])/(b[0]-a[0])
                mix = u*u*(3-2*u)
                return GesturePose(*(v+(w-v)*mix for v,w in zip(a[1:], b[1:])))
        return GesturePose()


@dataclass(frozen=True)
class Mark:
    number: int
    kind: str
    origin: str
    frame: Frame
    target: str | None
    caption: str
    expires: float
    viewport_point: tuple | None
    sample: int
    event_id: str | None


@dataclass(frozen=True)
class Cue:
    """Only the current delivered cue can produce a clip or automatic mark."""
    event_id: str
    kind: str
    origin: str
    generation: int
    round_id: int
    avatar_revision: int
    expires: float


def flight_position(progress, begin, end):
    """Smooth freefall, canopy braking and final glide in normalized scene units."""
    t = min(1., max(0., progress))
    if t == 1:
        return end
    # Integrate a triangular speed ramp followed by a low-speed glide.
    if t < .32:
        d = 3.125*t*t
    elif t < .56:
        u = t-.32
        d = .32 + 2*u - 2.5*u*u
    else:
        u = t-.56
        d = .656 + .8*u - (.008/.1936)*u*u
    x = begin[0] + (end[0]-begin[0]) * (t*t*(3-2*t))
    drift = .055*math.sin(t*math.tau)*math.sin(t*math.pi)
    return min(1., max(0., x+drift)), begin[1]+(end[1]-begin[1])*d
