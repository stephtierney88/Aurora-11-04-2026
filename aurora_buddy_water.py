"""Render the bundled Blender foils in an isolated, offline WebGL2 context.

Only bundled code and validated numeric meshes are loaded. No websites, desktop
pixels, user scripts or personal profiles enter this path.
"""

from __future__ import annotations

import base64
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from io import BytesIO
import json
import math
import re
from pathlib import Path
import tempfile
import threading
import time

from PIL import Image

ASSETS = Path(__file__).resolve().parent / "assets" / "little_buddy"

_SETUP = """([asset, external]) => { window.turbine = Riverlight.create(document.querySelector("canvas"), asset, external); }"""
_FRAME = """([w,h,s]) => {
    turbine.resize(w,h);
    const points=turbine.render(s);
    const packet=[points, document.querySelector("canvas").toDataURL("image/png").split(",")[1]];
    if(s.trace)packet.push(turbine.probe());
    return packet;
}"""


def scale_model(image, size, *, split_dense=False):
    """Return the bilinear tile and left offset. A split RGBa tile still needs its vertical pass."""
    w, h = image.size
    width, height = size
    if size == image.size:
        return image, 0
    bilinear = Image.Resampling.BILINEAR
    if width < w or height < h or width * height < 160_000:
        return image.resize(size, bilinear), 0
    bounds = image.getbbox()
    if not bounds:
        return Image.new("RGBA", (1, 1)), 0
    x, top, right, bottom = bounds
    if (right - x) * 4 >= w * 3:
        if split_dense and width > w and height > h:
            # At medium sizes this leaves room in the worker's 33 ms budget.
            return image.convert("RGBa").resize((width, h), bilinear), 0
        return image.resize(size, bilinear), 0
    # Pillow resizes premultiplied RGBA horizontally, then vertically.
    # Skip empty rows only on the horizontal pass, and empty columns only
    # on the vertical pass. Cropping along the scaled axis shifts edge pixels.
    rows = image.crop((0, top, w, bottom)).convert("RGBa")
    if width != w:
        rows = rows.resize((width, rows.height), bilinear)
    extent = rows.getbbox()
    if not extent:
        return Image.new("RGBA", (1, 1)), 0
    left, _, end, _ = extent
    columns = Image.new("RGBa", (end - left, h))
    columns.paste(rows, (-left, top))
    if height != h:
        columns = columns.resize((columns.width, height), bilinear)
    return columns.convert("RGBA"), left


@dataclass(frozen=True)
class ModelFrame:
    settings: object
    bitmap: Image.Image
    points: dict
    sampled: float
    reduced: bool
    _tile: tuple | None = field(default=None, compare=False, repr=False)
    probe: tuple | None = None

    def tile(self, size):
        if self._tile:
            original, dims, result = self._tile
            if original is self.bitmap and dims == size:
                tile, left = result
                if tile.mode == "RGBa":
                    return tile.resize(size, Image.Resampling.BILINEAR).convert("RGBA"), left
                return result
        return scale_model(self.bitmap, size)

    def prepared(self, viewport):
        """Pre-scale a fixed-size tile off the UI thread, keeping the full projection."""
        scene = self.settings
        if (scene.origin and not self.reduced
                and scene.elapsed(self.sampled) < scene.glide_start + scene.glide_span):
            return self
        dims = scene.viewport(viewport, self.sampled, self.reduced)[2:]
        # A prepared tile can coexist with the displayed frame. Cap each at 24 MiB.
        pixels = dims[0] * dims[1]
        if dims == self.bitmap.size or not 160_000 <= pixels <= 6 * 1024 * 1024:
            return self
        tile = scale_model(self.bitmap, dims, split_dense=pixels < 1_000_000)
        return replace(self, _tile=(self.bitmap, dims, tile))

    def matches(self, scene, now, reduced):
        return (scene is not None and self.settings is scene and self.reduced == reduced
                and scene.frame_current(self.sampled, now, reduced))

    def anchor(self, viewport, now=None, *, name=None):
        key = self.settings.focus if name is None else name
        if key == "none" or key not in self.points:
            return None
        u, v = self.points[key]
        if not 0 <= u <= 1 or not 0 <= v <= 1:
            return None
        a, b, w, h = self.settings.viewport(viewport, now, self.reduced)
        return round(a + u * w), round(b + v * h)


def read_mesh(path):
    """Accept numeric, fixed-pose data only. No materials with URLs or scene scripts."""
    from aurora_buddy_speech import read_object

    p = Path(path)
    limit = 8 * 1024 * 1024
    if p.suffix.lower() != ".json" or not p.is_file() or p.stat().st_size > limit:
        raise ValueError("Use a Cinder JSON mesh up to 8 MiB.")
    with p.open("rb") as f:
        data = read_object(f.read(limit + 1).decode("ascii"), limit=limit)
    if set(data) != {"format", "meshes"} or data["format"] != "cinder-mesh-v1":
        raise ValueError("Export with tools/export_buddy_mesh.py first.")
    items = data["meshes"]
    if not isinstance(items, list) or not 1 <= len(items) <= 192:
        raise ValueError("The model needs 1–192 mesh groups.")
    size = 0
    names = set()
    for part in items:
        if (
            not isinstance(part, dict)
            or set(part) != {"layer", "vertices", "normals", "indices", "color"}
            or not isinstance(part["layer"], str)
            or not re.fullmatch(r"[a-z0-9-]{1,26}", part["layer"])
            or part["layer"] in ("none", "all")
            or not isinstance(part["color"], str)
            or not re.fullmatch(r"#[a-fA-F0-9]{6}", part["color"])
        ):
            raise ValueError("Unexpected mesh properties.")
        names.add(part["layer"])
        v, n, i = part["vertices"], part["normals"], part["indices"]
        if not all(isinstance(a, list) and a and len(a) % 3 == 0 for a in (v, n, i)) or len(
            v
        ) != len(n):
            raise ValueError("Expected positions, normals and triangles.")
        size += len(i)
        if size > 240000 or len(names) > 32 or len(v) > 3 * len(i):
            raise ValueError("Use up to 32 parts and 80,000 triangles.")
        if (
            not all(type(k) is int and 0 <= k < len(v) // 3 for k in i)
            or not all(type(k) in (int, float) and -100000 <= k <= 100000 for k in v)
            or not all(type(k) in (int, float) and -1.001 <= k <= 1.001 for k in n)
            or not any(max(v[j::3]) - min(v[j::3]) > 1e-5 for j in range(3))
        ):
            raise ValueError("Invalid mesh geometry.")
    return data, tuple(sorted(names))


def mesh_centers(data, names):
    """Preserve the layer-only lookup for existing scenes and callers."""
    return mesh_layout(data, names)[0]


def mesh_layout(data, names):
    """Compute both layer centers and the original zero in Riverlight's normalized coordinates."""
    if not data:
        return (), None
    bounds = {name: [[math.inf, -math.inf] for _ in range(3)] for name in names}
    for part in data["meshes"]:
        for i, pair in enumerate(bounds[part["layer"]]):
            coords = part["vertices"][i::3]
            pair[0] = min(pair[0], min(coords))
            pair[1] = max(pair[1], max(coords))
    overall = [(min(a for a, b in axis), max(b for a, b in axis)) for axis in zip(*bounds.values())]
    unit = 100 / math.hypot(*(b - a for a, b in overall))
    centers = tuple(tuple((a + b - u - v) * unit for (a, b), (u, v) in zip(bounds[name], overall))
                    for name in names)
    return centers, tuple(-(u + v) * unit for u, v in overall)


class RiverRenderer:
    """One warm context per session, only needed while rendering the 3D model."""

    def __init__(self, mesh=None):
        self.mesh = mesh
        self.stop_event = None

    def _checkpoint(self):
        if self.stop_event is not None and self.stop_event.is_set():
            raise InterruptedError("3D startup cancelled.")

    def __enter__(self):
        self._checkpoint()
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError("Install Playwright for Python and Google Chrome for 3D.") from exc
        self.stack = ExitStack()
        try:
            tmp = self.stack.enter_context(tempfile.TemporaryDirectory(prefix="aurora-river-"))
            pw = self.stack.enter_context(sync_playwright())
            self._checkpoint()
            context = pw.chromium.launch_persistent_context(
                tmp,
                channel="chrome",
                headless=True,
                chromium_sandbox=True,
                offline=True,
                timeout=12000,
                accept_downloads=False,
                permissions=[],
                service_workers="block",
                args=[
                    "--no-first-run",
                    "--disable-sync",
                    "--disable-extensions",
                    "--disable-background-networking",
                ],
            )
            self.stack.callback(context.close)
            self._checkpoint()
            context.route("**/*", lambda route: route.abort())
            self.page = context.pages[0]
            self.page.set_default_timeout(3000)
            self.page.set_content("<!doctype html><meta charset=utf-8><canvas></canvas>")
            for file in ("three-186.min.js", "riverlight.js"):
                self._checkpoint()
                self.page.add_script_tag(content=(ASSETS / file).read_text(encoding="utf8"))
            self._checkpoint()
            self.page.evaluate(
                _SETUP, [json.loads((ASSETS / "foils.json").read_bytes()), self.mesh]
            )
            return self
        except BaseException:
            self.stack.close()
            raise

    def warm(self):
        """Compile the common materials before the operator starts an assembly."""
        from aurora_buddy_turbine import Turbine

        self.render(Turbine((50.0, 48.0, 60.0), 0.0), 0.0, (1280, 720))

    def render(self, settings, now, viewport, reduced=False, *, limit=768):
        # Render once at the larger endpoint, then translate and resize in the compositor.
        _, _, width, _ = settings.viewport(viewport)
        if settings.origin:
            width = max(width, round(viewport[0] * settings.origin[2] / 100))
        w = max(64, min(width, limit))
        h = round(w / 1.6)
        points, encoded, *extra = self.page.evaluate(_FRAME, [w, h, settings.model(now, reduced)])
        probe = None
        if settings.trace and settings.trace.part in points:
            if (len(extra) != 1 or type(extra[0]) is not list or len(extra[0]) != 3
                    or any(type(n) not in (int, float) or not math.isfinite(n) for n in extra[0])):
                raise RuntimeError("Incomplete 3D observation.")
            probe = tuple(extra[0])
        with Image.open(BytesIO(base64.b64decode(encoded, validate=True))) as image:
            if image.size != (w, h) or image.mode != "RGBA":
                raise RuntimeError("Incomplete turbine frame.")
            return ModelFrame(settings, image.copy(), points, now, reduced, probe=probe)

    def __exit__(self, *exc):
        try:
            if not self.page.is_closed():
                self.page.evaluate("turbine.dispose()")
        finally:
            self.stack.close()


class ModelWorker:
    """One replaceable request and one result. A slow frame never builds a queue."""

    def __init__(self, factory=RiverRenderer, *, warm_requested=False, prepare=False):
        self._stop = threading.Event()
        self._event = threading.Event()
        self._warm_requested = warm_requested
        self._prepare = prepare
        self._slot = threading.Lock()
        self._retired = 0
        self._request = None
        self._result = None
        self.failed = False
        self.ready = False
        self._thread = threading.Thread(target=self._run, args=(factory,), name="Cinder 3D")
        self._thread.start()

    def _wanted(self, job, retired):
        # The next animation sample may have arrived. A replacement scene,
        # resolution or Steady mode invalidates the entire in-flight result.
        current = self._request
        return (not self._stop.is_set() and current is not None and retired == self._retired
                and job[0] is current[0] and job[2:] == current[2:])

    def _run(self, factory):
        try:
            engine = factory()
            if isinstance(engine, RiverRenderer):
                engine.stop_event = self._stop
            with engine as renderer:
                if hasattr(renderer, "warm") and not self._stop.is_set():
                    # Explicit Warm 3D still primes the common turbine materials.
                    # A cold launch can compile the scene already being requested.
                    # Never publish that provisional frame or advance the build clock.
                    primer = self._request if self._warm_requested else None
                    if primer:
                        renderer.render(*primer)
                        del primer
                    else:
                        renderer.warm()
                if self._stop.is_set():
                    return
                self.ready = True
                while not self._stop.is_set():
                    self._event.wait()
                    self._event.clear()
                    with self._slot:
                        job, retired = self._request, self._retired
                    if not job or self._stop.is_set() or self._already_rendered(job):
                        continue
                    before = time.perf_counter()
                    frame = renderer.render(*job)
                    if self._prepare and self._wanted(job, retired):
                        frame = frame.prepared(job[2])
                    with self._slot:
                        if self._wanted(job, retired):
                            self._result = job[2], frame
                    del frame, job
                    self._stop.wait(max(0, 0.033 - (time.perf_counter() - before)))
        except InterruptedError:
            self.failed = not self._stop.is_set()
        except Exception:
            self.failed = True

    def _already_rendered(self, job):
        result = self._result
        if not result:
            return False
        size, frame = result
        return (frame.settings is job[0] and frame.sampled == job[1]
                and size == job[2] and frame.reduced == job[3])

    def discard(self):
        """Retire pending work and its bitmap without closing the warm context."""
        with self._slot:
            self._retired += 1
            self._request = self._result = None

    def request(self, settings, now, viewport, reduced):
        """Replace pending work. Rendering and publication stay on the worker."""
        with self._slot:
            if self._stop.is_set() or self.failed:
                return
            self._request = (settings, now, viewport, reduced)
        if not self._warm_requested or self.ready:
            self._event.set()

    def sample(self, settings, now, viewport, reduced):
        if self._stop.is_set():
            return None
        if self.failed:
            raise RuntimeError(
                "The offline 3D renderer stopped. Check Chrome, Playwright and WebGL2."
            )
        if self._warm_requested and not self.ready:
            # The controller restarts the scene clock on ready, then samples again.
            self.request(settings, now, viewport, reduced)
            return None
        frozen = reduced or not settings.moving(now)
        # Keep the final build frame. Sampling at the request's origin would rewind a completed sketch.
        moment = now
        if frozen and self._request:
            prior, stamp, port, mode = self._request
            if (
                prior is settings
                and port == viewport
                and mode == reduced
                and (reduced or not prior.moving(stamp))
            ):
                moment = stamp
        result = self._result
        frame = result[1] if result and result[0] == viewport else None
        if frame and not frame.matches(settings, now, reduced):
            frame = None
        previous = self._request
        if (not frame or frame.sampled != moment or not previous or previous[0] is not settings
                or previous[1:] != (moment, viewport, reduced)):
            self.request(settings, moment, viewport, reduced)
        return frame

    def close(self):
        self._stop.set()
        self._event.set()
        self._thread.join(16)
        if self._thread.is_alive():
            raise RuntimeError("The 3D renderer did not report closure in time.")
        self.discard()
