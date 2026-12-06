"""Build a viewing .blend of Tripo route results: raw generation (back row) and retopologised final (front row)
per asset, at real size, front facing -Y, with labels. Headless; never touches an environment's main .blend.

    blender -b --factory-startup --python sensei/scripts/tripo/review_scene.py -- <out.blend> <route_dir>:<max_size_m> ...
"""
import json
import math
import os
import sys

import bpy
from mathutils import Matrix, Vector

argv = sys.argv[sys.argv.index("--") + 1:]
out, jobs = os.path.abspath(argv[0]), argv[1:]
ROT = -90.0      # Tripo exports the front along +X


def import_glb(path):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    if len(meshes) > 1:
        with bpy.context.temp_override(active_object=meshes[0], selected_editable_objects=meshes):
            bpy.ops.object.join()
    m = meshes[0]
    mw = m.matrix_world.copy()
    m.parent = None
    m.matrix_world = mw
    for o in new:
        if o.name in bpy.data.objects and o.type == "EMPTY":
            bpy.data.objects.remove(o, do_unlink=True)
    return m


def place(o, size, x, y):
    """Bake rotation + real-size scale into the object transform only (mesh data untouched), bottom-centre at (x, y, 0)."""
    o.matrix_world = Matrix.Rotation(math.radians(ROT), 4, "Z") @ o.matrix_world
    bpy.context.view_layer.update()
    bb = [o.matrix_world @ Vector(c) for c in o.bound_box]
    lo = Vector([min(v[i] for v in bb) for i in range(3)])
    hi = Vector([max(v[i] for v in bb) for i in range(3)])
    s = size / max(hi - lo)
    o.matrix_world = Matrix.Scale(s, 4) @ o.matrix_world
    bpy.context.view_layer.update()
    bb = [o.matrix_world @ Vector(c) for c in o.bound_box]
    lo = Vector([min(v[i] for v in bb) for i in range(3)])
    hi = Vector([max(v[i] for v in bb) for i in range(3)])
    o.location += Vector((x - (lo.x + hi.x) / 2, y - (lo.y + hi.y) / 2, -lo.z))
    for slot in o.material_slots:
        if slot.material:
            slot.material.use_backface_culling = True
    return hi - lo


def label(text, x, y, size=0.05):
    cu = bpy.data.curves.new(text, "FONT")
    cu.body = text
    cu.size = size
    cu.align_x = "CENTER"
    t = bpy.data.objects.new(f"label_{text[:20]}", cu)
    t.location = (x, y, 0.001)
    bpy.context.scene.collection.objects.link(t)
    return t


def tris(o):
    o.data.calc_loop_triangles()
    return len(o.data.loop_triangles)


bpy.ops.wm.read_factory_settings(use_empty=False)
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"
x = 0.0
summary = []
for job in jobs:
    d, size = job.rsplit(":", 1)
    size = float(size)
    rid = json.load(open(os.path.join(d, "route.json")))["asset_id"]
    raw = import_glb(os.path.join(d, f"{rid}_raw_model.glb"))
    fin = import_glb(os.path.join(d, f"{rid}_final_model.glb"))
    x += size / 2
    place(raw, size, x, 0.0)
    xf = x + size + 0.08
    place(fin, size, xf, 0.0)
    raw.name, fin.name = f"{rid}_RAW", f"{rid}_FINAL"
    tr, tf = tris(raw), tris(fin)
    name = rid.split("_gen_", 1)[-1]     # the label drops the "<env>_gen_" prefix
    label(f"{name} RAW", x, -size * 0.5 - 0.08, 0.05)
    label(f"{tr:,} tris", x, -size * 0.5 - 0.15, 0.04)
    label(f"{name} FINAL", xf, -size * 0.5 - 0.08, 0.05)
    label(f"{tf:,} tris", xf, -size * 0.5 - 0.15, 0.04)
    summary.append((rid, tr, tf))
    x = xf + size / 2 + 0.35
label("left of each pair: Tripo raw generation  |  right: Smart Retopology + Smart UV (re-baked PBR)", x / 2, -0.75, 0.07)

# light + world for Material Preview / Rendered views
sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
sun.data.energy = 3.0
sun.rotation_euler = (math.radians(50), 0, math.radians(30))
scene.collection.objects.link(sun)
cam = bpy.data.objects.new("cam_review", bpy.data.cameras.new("cam_review"))
scene.collection.objects.link(cam)
cx = x / 2
cam.location = (cx, -6.5, 1.8)
cam.rotation_euler = (Vector((cx, 0.0, 0.25)) - cam.location).to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 28
scene.camera = cam
scene.render.engine = "BLENDER_EEVEE"

for scr in bpy.data.screens:
    for area in scr.areas:
        if area.type == "VIEW_3D":
            sp = area.spaces[0]
            sp.shading.type = "MATERIAL"
            r3 = sp.region_3d
            r3.view_location = (cx, 0.0, 0.3)
            r3.view_distance = max(2.5, x * 1.0)
            r3.view_rotation = Vector((0, -1, 0.3)).to_track_quat("Z", "Y")
bpy.ops.wm.save_as_mainfile(filepath=out)
print("SUMMARY", summary)
