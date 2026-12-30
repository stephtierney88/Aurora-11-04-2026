"""Export a fixed-pose, data-only mesh for Aurora. Use only with a trusted Blender file.

blender -b --factory-startup --disable-autoexec scene.blend --python-exit-code 2 --python tools/export_buddy_mesh.py -- NEW.json
Use --selected after NEW.json to limit the export to selected visible mesh objects.
Local names become public layer IDs. Inspect IDs before sharing the exported file.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys


def build():
    import bpy

    if not bpy.app.background or "--" not in sys.argv:
        raise ValueError("Supply a new JSON path to a background Blender process.")
    args = sys.argv[sys.argv.index("--") + 1 :]
    if len(args) not in (1, 2) or len(args) == 2 and args[1] != "--selected":
        raise ValueError("Specify NEW.json and optionally --selected.")
    output = Path(args[0])
    if output.suffix.lower() != ".json" or output.exists():
        raise ValueError("Choose a new .json file.")

    def xyz(v):
        return [round(v.x, 6), round(v.z, 6), round(-v.y, 6)]

    def srgb(v):
        k = max(0.0, min(1.0, v))
        return round(255 * (12.92 * k if k <= 0.0031308 else 1.055 * k ** (1 / 2.4) - 0.055))

    def material(obj, index):
        if index < len(obj.material_slots):
            m = obj.material_slots[index].material
            if m:
                return "#%02x%02x%02x" % tuple(srgb(k) for k in m.diffuse_color[:3])
        return "#a9cfdb"

    source = bpy.context.selected_objects if len(args) == 2 else bpy.context.scene.objects
    objects = [o for o in source if o.type == "MESH" and o.visible_get() and not o.hide_render]
    if not 1 <= len(objects) <= 128:
        raise ValueError("Select 1–128 visible mesh objects.")
    graph = bpy.context.evaluated_depsgraph_get()
    result = []
    layers = {}
    count = 0
    for obj in objects:
        parent = obj
        while parent.parent:
            parent = parent.parent
        if parent.name not in layers:
            ident = re.sub(r"[^a-z0-9]+", "-", parent.name.lower()).strip("-")[:20] or "piece"
            key = ident
            suffix = 1
            while key in layers.values() or key in ("none", "all"):
                suffix += 1
                key = ident + "-" + str(suffix)
            layers[parent.name] = key
        if len(layers) > 32:
            raise ValueError("Use at most 32 named roots. Parent related pieces under an empty.")
        evaluated = obj.evaluated_get(graph)
        mesh = evaluated.to_mesh()
        if mesh is None:
            raise ValueError("One selected object has no evaluated mesh.")
        try:
            mesh.calc_loop_triangles()
            count += len(mesh.loop_triangles)
            if count > 80000:
                raise ValueError("Export a lower-detail version under 80,000 triangles.")
            transform = evaluated.matrix_world
            normal = transform.to_3x3().inverted().transposed()
            mirrored = transform.determinant() < 0
            batches = {}
            for tri in mesh.loop_triangles:
                store = batches.setdefault(tri.material_index, ({}, [], [], []))
                index, positions, normals, indices = store
                order = tuple(reversed(tri.loops)) if mirrored else tri.loops
                for loop in order:
                    vert = mesh.loops[loop].vertex_index
                    n = xyz((normal @ mesh.corner_normals[loop].vector).normalized())
                    tag = vert, *n
                    if tag not in index:
                        index[tag] = len(index)
                        positions.extend(xyz(transform @ mesh.vertices[vert].co))
                        normals.extend(n)
                    indices.append(index[tag])
            for m, (_, positions, normals, indices) in batches.items():
                result.append(
                    dict(
                        layer=layers[parent.name],
                        color=material(evaluated, m),
                        vertices=positions,
                        normals=normals,
                        indices=indices,
                    )
                )
        finally:
            evaluated.to_mesh_clear()
    if not result or len(result) > 192:
        raise ValueError("Use 1–192 mesh and material groups.")
    raw = json.dumps(
        dict(format="cinder-mesh-v1", meshes=result), allow_nan=False, separators=(",", ":")
    )
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("Reduce the mesh below 8 MiB.")
    with output.open("x", encoding="ascii") as f:
        f.write(raw)
    print("Exported", len(result), "draw groups,", count, "triangles,", len(layers), "layers.")


if __name__ == "__main__":
    build()
