"""Build original axial-runner parts and a turnable Blender reference assembly.

Run with --background --factory-startup --disable-autoexec and pass one NEW
directory after --. No input asset, linked scene, script execution or add-on.
All dimensions are illustrative model units. These are not engineering drawings.
"""

from pathlib import Path
import json
from math import cos, sin, sqrt, radians, tau, pi
import sys


def blade(guide):
    """Closed, cambered foil swept on cylindrical sections. Axis X, radius Y."""
    spans, steps = 12, 18
    verts, faces = [], []
    for j in range(spans + 1):
        f = j / spans
        radius = (0.48 if guide else 0.47) + f * (0.985 if guide else 0.973)
        chord = (0.33 + 0.26 * f) if guide else (0.48 + 0.60 * f - 0.09 * f * f)
        pitch = radians((23 + 16 * f) if guide else (-35 - 28 * f))
        lean = -0.055 * f if guide else 0.145 * f * f - 0.06
        setback = 0.034 * f if guide else 0.105 * f**3
        for i in range(2 * steps):
            t = 0.5 - 0.5 * cos(i * pi / steps)
            thickness = (
                (1.0 if i < steps else -1.0)
                * (0.13 if guide else 0.16)
                * 5
                * (0.2969 * sqrt(t) - 0.1260 * t - 0.3516 * t * t + 0.2843 * t**3 - 0.1036 * t**4)
            )
            normal = chord * (thickness + (0.052 if guide else -0.063) * 4 * t * (1 - t))
            along = chord * (t - 0.5)
            x = setback + along * cos(pitch) - normal * sin(pitch)
            turn = (lean + along * sin(pitch) + normal * cos(pitch)) / radius
            verts.append((x, radius * cos(turn), radius * sin(turn)))
    n = steps * 2
    for j in range(spans):
        for i in range(n):
            a = j * n + i
            b = j * n + (i + 1) % n
            faces.append((a, b, b + n, a + n))
    faces.append(tuple(reversed(range(n))))
    faces.append(tuple(range(spans * n, (spans + 1) * n)))
    return verts, faces


def build():
    import bpy
    import bmesh
    from mathutils import Vector

    if not bpy.app.background or bpy.data.filepath or "--" not in sys.argv:
        raise ValueError("Use a fresh background Blender with no file loaded.")
    (dest,) = sys.argv[sys.argv.index("--") + 1 :]
    dest = Path(dest).resolve()
    dest.mkdir(exist_ok=False)
    # Drop only factory objects in this new unsaved scene.
    for ob in list(bpy.context.scene.objects):
        bpy.data.objects.remove(ob, do_unlink=True)
    scene = bpy.context.scene
    scene.name = "Riverlight | Axial water turbine"
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 24
    scene.cycles.max_bounces = 3
    scene.render.film_transparent = True
    scene.render.resolution_x = 1080
    scene.render.resolution_y = 670
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.frame_end = 96
    scene.render.fps = 24

    def surface(name, color, metal=0.65):
        m = bpy.data.materials.new(name)
        m.diffuse_color = (*color, 1)
        m.metallic = metal
        m.roughness = 0.29
        m.use_nodes = True
        node = m.node_tree.nodes.get("Principled BSDF")
        for key, val in (("Base Color", (*color, 1)), ("Metallic", metal), ("Roughness", 0.29)):
            node.inputs[key].default_value = val
        return m

    steel = surface("Cool steel", (0.43, 0.57, 0.68))
    bronze = surface("Rotor bronze", (0.97, 0.43, 0.093))
    graphite = surface("Dark steel", (0.035, 0.075, 0.12))
    enamel = surface("Guide vanes", (0.06, 0.58, 0.51))

    def node(name, x):
        parent = bpy.data.objects.new(name, None)
        scene.collection.objects.link(parent)
        parent.location.x = x
        return parent

    runner = node("Runner", 0.22)
    guide = node("Distributor", -1.26)

    def cylinder(name, r, length, x, mat, parent=None):
        bpy.ops.mesh.primitive_cylinder_add(
            vertices=64, radius=r, depth=length, rotation=(0, pi / 2, 0), location=(x, 0, 0)
        )
        ob = bpy.context.object
        ob.name = name
        ob.parent = parent
        ob.data.materials.append(mat)
        bevel = ob.modifiers.new(name="Machined edges", type="BEVEL")
        bevel.width = min(0.042, length * 0.19)
        bevel.segments = 3
        for face in ob.data.polygons:
            face.use_smooth = len(face.vertices) == 4
        return ob

    cylinder("Shaft", 0.19, 5.5, 0.24, steel)
    cylinder("Drive end", 0.32, 0.46, 2.34, graphite)
    cylinder("Bearing", 0.36, 0.12, 2.46, bronze)
    cylinder("Nose", 0.50, 1.32, -1.90, steel)
    cylinder("Runner hub", 0.51, 0.98, 0, bronze, runner)
    cylinder("Runner rim", 0.527, 0.08, 0.38, graphite, runner)
    cylinder("Guide hub", 0.50, 0.77, 0, graphite, guide)
    parts = {}
    for name, is_guide, count, holder, material in [
        ("runner", False, 6, runner, bronze),
        ("guide", True, 12, guide, enamel),
    ]:
        coords, faces = blade(is_guide)
        mesh = bpy.data.meshes.new(name + " | foil")
        mesh.from_pydata(coords, [], faces)
        mesh.update()
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        assert all(edge.is_manifold for edge in bm.edges)
        volume = bm.calc_volume(signed=True)
        assert volume > 0
        bm.to_mesh(mesh)
        bm.free()
        mesh.update()
        mesh.calc_loop_triangles()
        mesh.materials.append(material)
        for p in mesh.polygons:
            p.use_smooth = len(p.vertices) == 4
        parts[name] = dict(
            blades=count,
            hub=holder.location.x,
            positions=[round(x, 6) for p in mesh.vertices for x in p.co],
            normals=[round(x, 6) for v in mesh.vertices for x in v.normal],
            indices=[i for t in mesh.loop_triangles for i in t.vertices],
        )
        for i in range(count):
            ob = bpy.data.objects.new(name + " %02d" % (i + 1), mesh)
            scene.collection.objects.link(ob)
            ob.parent = holder
            ob.rotation_euler.x = tau * i / count
    for x in (-1.86, 0.91):
        bpy.ops.mesh.primitive_torus_add(
            major_radius=1.56,
            minor_radius=0.042,
            major_segments=80,
            minor_segments=10,
            location=(x, 0, 0),
            rotation=(0, pi / 2, 0),
        )
        bpy.context.object.name = "Casing rim"
        bpy.context.object.data.materials.append(steel)
    runner.rotation_euler.x = 0
    runner.keyframe_insert(data_path="rotation_euler", index=0, frame=1)
    runner.rotation_euler.x = -tau
    runner.keyframe_insert(data_path="rotation_euler", index=0, frame=97)
    action = runner.animation_data.action
    for layer in action.layers:
        for strip in layer.strips:
            for channel in strip.channelbags:
                for curve in channel.fcurves:
                    for k in curve.keyframe_points:
                        k.interpolation = "LINEAR"
    scene.frame_set(1)
    bpy.ops.object.camera_add(location=(-5, -10, 3.6))
    cam = bpy.context.object
    cam.rotation_euler = (-cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = 7.65
    scene.camera = cam
    for pos, power, size, color in [
        ((-3, 0, 5), 660, 4, (1, 0.89, 0.73)),
        ((5, -4, 3), 700, 3, (0.48, 0.84, 1)),
        ((0, 4, -1), 800, 3, (1, 0.82, 0.55)),
    ]:
        bpy.ops.object.light_add(type="AREA", location=pos)
        light = bpy.context.object
        light.rotation_euler = (-Vector(pos)).to_track_quat("-Z", "Y").to_euler()
        light.data.energy = power
        light.data.size = size
        light.data.color = color
    with (dest / "foils.json").open("x", encoding="utf8") as f:
        json.dump(
            dict(format="cinder-foil-v1", blender=bpy.app.version_string, parts=parts),
            f,
            separators=(",", ":"),
        )
    bpy.ops.wm.save_as_mainfile(filepath=str(dest / "Riverlight.blend"), compress=True)
    scene.render.filepath = str(dest / "reference.png")
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    build()
