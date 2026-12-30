"""Optional asset builder. Run from a fresh Blender background process, never a user file."""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import time


def main():
    import bpy
    from mathutils import Vector

    if not bpy.app.background or bpy.data.filepath or "--" not in sys.argv:
        raise ValueError("Start Blender in the background with factory settings and no file.")
    args = sys.argv[sys.argv.index("--") + 1 :]
    if len(args) != 1:
        raise ValueError("Specify one new output directory after --.")
    dest = Path(args[0]).resolve()
    dest.mkdir(exist_ok=False)
    scene = bpy.data.scenes.new("Cinder | Brass orrery")
    bpy.context.window.scene = scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 48
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 3
    scene.cycles.use_adaptive_sampling = False
    scene.render.film_transparent = True
    scene.render.resolution_x = scene.render.resolution_y = 160
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.use_overwrite = False
    scene.render.use_persistent_data = True
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 3
    scene.view_settings.view_transform = "AgX"
    world = bpy.data.worlds.new("Blue bounce")
    scene.world = world
    world.color = (0.075, 0.13, 0.23)
    scene.render.image_settings.color_depth = "8"

    def metal(name, rgb, roughness, metallic, glow=0.0):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        shader = m.node_tree.nodes.get("Principled BSDF")
        shader.inputs["Base Color"].default_value = (*rgb, 1)
        shader.inputs["Roughness"].default_value = roughness
        shader.inputs["Metallic"].default_value = metallic
        shader.inputs["Emission Color"].default_value = (*rgb, 1)
        shader.inputs["Emission Strength"].default_value = glow
        return m

    brass = metal("Honey brass", (1.0, 0.45, 0.06), 0.25, 0.78, 0.05)
    edge = metal("Ink enamel", (0.012, 0.024, 0.058), 0.29, 0.28)
    aqua = metal("Sea glass", (0.018, 0.92, 0.85), 0.21, 0.35, 0.85)
    spark = metal("Spark", (1, 0.68, 0.18), 0.24, 0.35, 0.65)

    def assign(mat):
        ob = bpy.context.object
        ob.data.materials.append(mat)
        for face in ob.data.polygons:
            face.use_smooth = True
        return ob

    def circle(radius, tube, mat):
        bpy.ops.mesh.primitive_torus_add(
            major_radius=radius, minor_radius=tube, major_segments=96, minor_segments=12
        )
        return assign(mat)

    def sphere(pos, size, mat):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=28, ring_count=16, radius=size, location=pos)
        return assign(mat)

    def mount(name):
        node = bpy.data.objects.new(name, None)
        scene.collection.objects.link(node)
        return node

    bpy.ops.object.camera_add(location=(0, 0, 7))
    cam = bpy.context.object
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = 2.68
    scene.camera = cam
    for pos, power, size, color in [
        ((-3, 3, 5), 510, 4, (1, 0.88, 0.71)),
        ((3, -1, 3), 265, 2, (0.4, 0.85, 1)),
        ((0.5, -3, -2), 360, 3, (1, 0.45, 0.12)),
    ]:
        bpy.ops.object.light_add(type="AREA", location=pos)
        lamp = bpy.context.object
        lamp.rotation_euler = (-Vector(pos)).to_track_quat("-Z", "Y").to_euler()
        lamp.data.energy, lamp.data.size, lamp.data.color = power, size, color

    circle(1.03, 0.068, edge)
    circle(1.047, 0.038, brass).location.z = 0.047
    for i in range(16):
        a = math.tau * i / 16
        major = i % 4 == 0
        bead = sphere(
            (math.cos(a) * 1.033, math.sin(a) * 1.033, 0.07),
            0.08 if major else 0.033,
            aqua if major else spark,
        )
        if major:
            bead.scale = (2.28, 0.78, 0.72)
            bead.rotation_euler.z = a
    spindle, satellite = mount("Spindle"), mount("Satellite")
    for group, radius, tilt, mat in [
        (spindle, 0.815, 0.84, brass),
        (satellite, 0.668, -0.64, aqua),
    ]:
        ring = circle(radius, 0.042, mat)
        ring.rotation_euler.x = tilt
        ring.parent = group
        for sign in (1, -1):
            cap = sphere((sign * radius, 0, 0.015), 0.105 if sign > 0 else 0.066, edge)
            cap.parent = group
            dot = sphere(
                (sign * radius, 0, 0.068),
                0.083 if sign > 0 else 0.045,
                spark if mat == aqua else aqua,
            )
            dot.parent = group
    timings = []
    for i in range(24):
        start = time.perf_counter()
        a = math.tau * i / 24
        spindle.rotation_euler.z = a
        satellite.rotation_euler.z = math.pi / 2 - a
        scene.render.filepath = str(dest / f"phase-{i:02d}.png")
        bpy.ops.render.render(write_still=True, scene=scene.name)
        timings.append(round(1000 * (time.perf_counter() - start), 3))
    info = dict(
        blender=bpy.app.version_string,
        engine="Cycles CPU",
        samples=scene.cycles.samples,
        frame_ms=timings,
        frames=24,
        size=[160, 160],
        transparent=True,
        threads=3,
    )
    with (dest / "frames.json").open("x", encoding="utf8") as f:
        json.dump(info, f, indent=2)


if __name__ == "__main__":
    main()
