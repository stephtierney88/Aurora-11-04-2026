"""Fixed-template tracking for bounded RGB practice frames. No capture or input APIs."""

from __future__ import annotations

from dataclasses import dataclass, field
import math

import numpy as np
from scipy.signal import fftconvolve

from aurora_buddy_targets import CoordinateMap, Element, Identity, Rect, Snapshot, TargetLost, View

HORIZON = 0.100
MAX_GAP = 0.150
MAX_FRAMES = 2048
MAX_SIDE = 96


@dataclass(frozen=True)
class PixelFrame:
    """An immutable, untitled RGB image. No candidate locations or scene metadata."""

    view: View
    revision: int
    sampled_at: float
    size: tuple[int, int]
    rgb: bytes = field(repr=False)

    def __post_init__(self):
        if type(self.view) is not View or type(self.revision) is not int or not 1 <= self.revision < 2**63:
            raise ValueError("Use the current view and a positive frame number.")
        if type(self.sampled_at) not in (float, int) or not 0 <= self.sampled_at <= 1e12:
            raise ValueError("Invalid monotonic frame time.")
        if (
            type(self.size) is not tuple
            or len(self.size) != 2
            or any(type(v) is not int or v < 16 or v > 2048 for v in self.size)
            or type(self.rgb) is not bytes
            or len(self.rgb) != self.size[0] * self.size[1] * 3
            or len(self.rgb) > 1920 * 1080 * 3
        ):
            raise ValueError("Supply one bounded, packed RGB frame.")

    def pixels(self):
        width, height = self.size
        return np.frombuffer(self.rgb, dtype=np.uint8).reshape(height, width, 3)


@dataclass(frozen=True)
class Match:
    state: str
    bounds: Rect | None
    confidence: float
    rival: float
    uncertainty_px: float | None
    reason: str = ""


@dataclass(frozen=True)
class Forecast:
    """An estimate in source pixels. Never a registry observation or a cue."""

    revision: int
    sampled_at: float
    for_time: float
    center: tuple[float, float]
    uncertainty_px: float


def _crop(frame, box):
    if type(box) is not Rect or any(type(n) is not int for n in box.xyxy):
        raise ValueError("Select an integer rectangle on the first frame.")
    a, b, c, d = box.xyxy
    if not (
        0 <= a < c <= frame.size[0]
        and 0 <= b < d <= frame.size[1]
        and 16 <= c - a <= MAX_SIDE
        and 16 <= d - b <= MAX_SIDE
    ):
        raise ValueError("Select a fully visible patch, 16 to 96 pixels on each side.")
    patch = frame.pixels()[b:d, a:c].astype(np.float32)
    if float(patch.std(axis=(0, 1)).max()) < 18:
        raise ValueError("Choose a patch with more visible detail.")
    patch.setflags(write=False)
    return patch


def _distances(region, patch):
    """RGB RMS error for every whole patch without an area × patch-size tensor."""
    h, w = patch.shape[:2]
    values = region.astype(np.float32)
    sq = np.einsum("ijk,ijk->ij", values, values)
    integral = np.pad(sq.cumsum(axis=0, dtype=np.float64).cumsum(axis=1), ((1, 0), (1, 0)))
    energy = integral[h:, w:] - integral[:-h, w:] - integral[h:, :-w] + integral[:-h, :-w]
    cross = fftconvolve(values, patch[::-1, ::-1, :], mode="valid", axes=(0, 1)).sum(
        axis=2, dtype=np.float64
    )
    sse = energy + np.square(patch).sum(dtype=np.float64) - 2 * cross
    return np.sqrt(np.maximum(sse, 0) / patch.size)


def _speed(history):
    """Fit a local line using measured times, including uneven frame delivery."""
    if len(history) < 3 or history[-1][0] - history[0][0] < 0.02:
        return None
    data = np.asarray(history, dtype=np.float64)
    times = data[:, 0] - data[-1, 0]
    centered = times - times.mean()
    v = centered @ data[:, 1:] / (centered @ centered)
    residual = data[:, 1:] - data[-1, 1:] - times[:, None] * v
    return float(v[0]), float(v[1]), float(np.max(np.linalg.norm(residual, axis=1)))


def _estimate(history, seconds, box, size, confidence):
    velocity = _speed(history)
    if velocity is None or not 0 < seconds <= HORIZON:
        return None
    dx, dy, noise = velocity
    _, x, y = history[-1]
    u, v = x + dx * seconds, y + dy * seconds
    half_w = (box.right - box.left) / 2
    half_h = (box.bottom - box.top) / 2
    # An engineering allowance, not a statistical confidence interval.
    span = history[-1][0] - history[0][0]
    radius = 1.0 + (noise + 1.0) * (seconds / span) + noise + 6 * (1 - confidence)
    if (
        not half_w <= u <= size[0] - half_w
        or not half_h <= v <= size[1] - half_h
        or math.hypot(u - x, v - y) > min(half_w, half_h)
        or radius > min(half_w, half_h) * 0.6
    ):
        return None
    return (u, v), radius


def _score(error):
    return max(0.0, 1.0 - float(error) / 96.0)


def _match(frame, patch, prior, history):
    h, w = patch.shape[:2]
    side = min(h, w)
    # Always look around the last measurement. A forecast cannot pull the
    # search to a distant impostor or disambiguate two convincing matches.
    radius = min(144, math.ceil(1.65 * max(h, w)))
    a, b, c, d = prior.xyxy
    x0, y0 = max(0, a - radius), max(0, b - radius)
    region = frame.pixels()[y0 : d + radius, x0 : c + radius]
    distances = _distances(region, patch)
    y, x = map(int, np.unravel_index(np.argmin(distances), distances.shape))
    tile = region[y : y + h, x : x + w].astype(np.float32)
    errors = np.abs(tile - patch)
    rms = float(np.sqrt(np.mean(errors**2)))
    # Adjacent peaks of one patch are a single candidate. Remove only that
    # neighborhood before checking for a second independent appearance.
    rx, ry = max(2, w // 2), max(2, h // 2)
    distances[max(y - ry, 0) : y + ry + 1, max(x - rx, 0) : x + rx + 1] = np.inf
    second = float(distances.min())
    rival = _score(second)
    if rms > 24 or float((errors.max(axis=2) > 56).mean()) > 0.045:
        return Match(
            "lost", None, 0.0, rival, None, "The selected image disappeared. Select again once visible."
        )
    if second <= max(18.0, rms + 9.0):
        return Match(
            "ambiguous", None, 0.0, rival, None, "Two images matched. Select again once they separate."
        )
    if not history:
        return Match("selected", prior, 1.0, rival, 0.5)
    box = Rect(x0 + x, y0 + y, x0 + x + w, y0 + y + h)
    center = box.at(0.5, 0.5)
    elapsed = frame.sampled_at - history[-1][0]
    expected = _estimate(history, elapsed, prior, frame.size, 1.0)
    if math.dist(center, prior.at(0.5, 0.5)) > side * 0.55 or (
        expected and math.dist(center, expected[0]) > side * 0.23 + expected[1]
    ):
        return Match("lost", None, 0.0, rival, None, "Movement exceeded the short tracking range.")
    confidence = _score(rms) * min(1.0, (second - rms) / 25.0)
    if confidence < 0.65:
        return Match("lost", None, 0.0, rival, None, "The image match is too weak.")
    return Match("measured", box, confidence, rival, 0.5 + (1 - confidence) * side * 0.15)


class VisualTargets:
    """An explicit seed starts one unbroken practice track. Loss requires a new selection."""

    def __init__(self, registry, *, owner="little-buddy", view="visual-practice"):
        self.registry = registry
        self.view = registry.open("synthetic.rgb", owner, view)
        self.key = Identity(self.view, "image", "patch")
        self.closed = False
        self.frame = self.match = self._patch = self._packet = self._selection = None
        self._history = []
        self.count = 0

    def identity(self, key):
        if key != "patch":
            raise ValueError("Use the selected patch only.")
        return self.key

    def close(self):
        self.registry.close(self.view)
        self.closed = True
        self.frame = self.match = None
        self._packet = self._patch = self._selection = None
        self._history.clear()

    def _accept(self, packet, match, selection):
        viewport = Rect(0, 0, *packet.size)
        mapping = CoordinateMap("rgb-pixels", "practice", viewport, viewport, viewport)
        items = (Element("patch", "image", self.view.generation, match.bounds),) if match.bounds else ()
        ambiguous = (self.key,) if match.state == "ambiguous" else ()
        frame = Snapshot(self.view, packet.revision, packet.sampled_at, mapping, items, True, ambiguous)
        if self.registry.publish(frame) != "accepted":
            raise TargetLost("The visual source revision was already used.")
        self.frame, self.match = frame, match
        self._packet, self._selection = packet, selection
        self.count += 1
        if match.bounds:
            self._history.append((packet.sampled_at, *match.bounds.at(0.5, 0.5)))
            del self._history[:-4]
        else:
            self._history.clear()
            self._patch = None
        return match.state

    def submit(self, packet, *, selection=None):
        """Refuse reordering or revision conflicts before advancing state or velocity."""
        if self.closed:
            raise TargetLost("Visual practice stopped.")
        if type(packet) is not PixelFrame or packet.view != self.view:
            raise ValueError("Frame belongs to a different practice view.")
        previous = self._packet
        if previous is not None:
            if packet.revision == previous.revision:
                if packet == previous and selection == self._selection:
                    return "duplicate"
                raise ValueError("Frame revision already used with different content.")
            if packet.revision < previous.revision or packet.sampled_at <= previous.sampled_at:
                raise ValueError("Out-of-order visual frame.")
            if selection is not None:
                raise ValueError("Start a new track to change the selection.")
            if not self.match.bounds:
                raise TargetLost("Tracking ended. Select the image explicitly.")
        try:
            if not 0 <= self.registry.clock() - packet.sampled_at < min(MAX_GAP, self.registry.ttl):
                raise TargetLost("The visual frame expired or came from another clock.")
            if previous is None:
                self._patch = _crop(packet, selection)
                match = _match(packet, self._patch, selection, ())
            elif (
                packet.size != previous.size
                or packet.revision != previous.revision + 1
                or packet.sampled_at - previous.sampled_at >= MAX_GAP
                or self.count >= MAX_FRAMES
            ):
                match = Match("lost", None, 0.0, 0.0, None, "Frame gap, size change or tracking limit.")
            else:
                self.registry.read(self.key)
                match = _match(packet, self._patch, self.match.bounds, self._history)
            return self._accept(packet, match, selection)
        except BaseException:
            self.close()
            raise

    def observe(self):
        if self.closed or self.frame is None:
            raise TargetLost("There is no current visual sample.")
        if self.match.bounds:
            self.registry.read(self.key)
        return self.frame

    def predict(self, seconds=HORIZON):
        """Short, read-only source-pixel forecast. Never publish or extend the guide."""
        if type(seconds) not in (float, int) or not 0 < seconds <= HORIZON:
            raise ValueError("Choose up to 100 ms of prediction.")
        if self.closed or self.match is None or not self.match.bounds:
            return None
        try:
            row = self.registry.read(self.key)
        except TargetLost:
            return None
        if self.registry.clock() >= row.sampled_at + seconds:
            return None
        estimate = _estimate(self._history, seconds, row.native, self._packet.size, self.match.confidence)
        if estimate is None:
            return None
        center, uncertainty = estimate
        return Forecast(row.revision, row.sampled_at, row.sampled_at + seconds, center, uncertainty)
