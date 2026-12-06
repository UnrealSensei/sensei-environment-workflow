"""Marso PBR on Tripo route results, keeping Tripo's own textures (project rule).

Headless Blender WITH the user's add-ons (no --factory-startup: the Marso add-on and its signed-in key are needed):

    blender -b --python sensei/scripts/tripo/marso_pbr.py -- <out.blend> <env_dir> <route_dir>:<asset_id>:<max_size_m> ...

Per asset it imports the retopologised GLB (<route id>_final_model.glb) and
  1. saves Tripo's maps unchanged to <env>/textures/_source/<asset_id>/tripo/ (never overwritten once there),
  2. keeps the Tripo material as `<asset_id>__tripo__orig__v01` with a fake user, on the object `<asset_id>_TRIPO`,
  3. makes a full copy `<asset_id>_MARSO` (own mesh and material) and runs Marso `pbr_generate` on all copies in one
     call (existing look kept, no condition image), pumping the add-on's main-thread queue (`run_until`),
  4. saves the .blend and writes <out>.json (job id, status, materials).
The two versions stand side by side (Tripo left, Marso right). Never run on an environment's main .blend.
"""
import importlib
import json
import math
import os
import shutil
import sys
import time

import bpy
from mathutils import Matrix, Vector

argv = sys.argv[sys.argv.index("--") + 1:]
out, env_dir, jobs = os.path.abspath(argv[0]), os.path.abspath(argv[1]), argv[2:]
ROT = -90.0


def addon(mod):
    for name in bpy.context.preferences.addons.keys():
        if name.endswith("marso"):
            return importlib.import_module(f"{name}.{mod}")
    raise RuntimeError("Marso add-on not enabled in the user preferences")


def import_glb(path):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    m = meshes[0]
    mw = m.matrix_world.copy()
    m.parent = None
    m.matrix_world = mw
    for o in new:
        if o.name in bpy.data.objects and o.type == "EMPTY":
            bpy.data.objects.remove(o, do_unlink=True)
    return m


def place(o, size, x):
    o.matrix_world = Matrix.Rotation(math.radians(ROT), 4, "Z") @ o.matrix_world
    bpy.context.view_layer.update()

    def bounds():
        bb = [o.matrix_world @ Vector(c) for c in o.bound_box]
        return (Vector([min(v[i] for v in bb) for i in range(3)]), Vector([max(v[i] for v in bb) for i in range(3)]))
    lo, hi = bounds()
    o.matrix_world = Matrix.Scale(size / max(hi - lo), 4) @ o.matrix_world
    bpy.context.view_layer.update()
    lo, hi = bounds()
    o.location += Vector((x - (lo.x + hi.x) / 2, -(lo.y + hi.y) / 2, -lo.z))


def keep_tripo_originals(obj, asset_id):
    """Rule: Tripo's maps saved unchanged (never overwritten) and the material kept with a fake user."""
    dst = os.path.join(env_dir, "textures", "_source", asset_id, "tripo")
    os.makedirs(dst, exist_ok=True)
    saved = []
    for slot in obj.material_slots:
        mat = slot.material
        if mat is None:
            continue
        mat.name = f"{asset_id}__tripo__orig__v01"
        mat.use_fake_user = True
        mat.use_backface_culling = True
        for n in mat.node_tree.nodes:
            if n.type == "TEX_IMAGE" and n.image is not None:
                img = n.image
                ext = ".png" if img.file_format == "PNG" else ".jpg"
                p = os.path.join(dst, bpy.path.clean_name(img.name) + ext)
                if not os.path.exists(p):           # never overwrite an original
                    if img.packed_file is not None:
                        with open(p, "wb") as f:
                            f.write(img.packed_file.data)
                    else:
                        img.save(filepath=p)
                saved.append(os.path.relpath(p, env_dir))
    return saved


bpy.ops.wm.read_homefile(use_empty=True)
bpy.ops.wm.save_as_mainfile(filepath=out)
report = {"assets": []}
names = []
x = 0.0
for job in jobs:
    d, asset_id, size = job.rsplit(":", 2)
    size = float(size)
    rid = json.load(open(os.path.join(d, "route.json")))["asset_id"]
    tri = import_glb(os.path.join(d, f"{rid}_final_model.glb"))
    tri.name = f"{asset_id}_TRIPO"
    saved = keep_tripo_originals(tri, asset_id)
    mar = tri.copy()
    mar.data = tri.data.copy()
    mar.name = f"{asset_id}_MARSO"
    bpy.context.scene.collection.objects.link(mar)
    for slot in mar.material_slots:          # own material, so Marso can never touch the Tripo original
        if slot.material:
            slot.link = "OBJECT" if slot.link == "OBJECT" else "DATA"
            slot.material = slot.material.copy()
            slot.material.name = f"{asset_id}__marso_pbr_input__v01"
            slot.material.use_fake_user = False
    x += size / 2
    place(tri, size, x)
    place(mar, size, x + size + 0.08)
    x += size * 1.5 + 0.4
    names.append(mar.name)
    report["assets"].append({"asset_id": asset_id, "tripo_object": tri.name, "marso_object": mar.name,
                             "tripo_textures_kept": saved})

bpy.ops.wm.save_mainfile()
commands = addon("bridge.commands")
main_thread = addon("bridge.main_thread")
commands.load()
main_thread.bind_main_thread()
res = commands.execute("pbr_generate", {"object_names": names, "condition_image_path": ""})
job_id = res.get("job_id") or (res.get("job") or {}).get("job_id")
report["submit"] = res
print("SUBMITTED", json.dumps(res, default=str)[:500], flush=True)
snap = {}


def done():
    global snap
    snap = commands.execute("get_job", {"job_id": job_id})
    return snap.get("status") in ("succeeded", "failed", "cancelled", "done", "error", "completed")


t0 = time.time()
last = 0
while not main_thread.run_until(done, timeout_s=30):
    if time.time() - last > 60:
        print("WAIT", round(time.time() - t0), snap.get("status"), snap.get("progress"), snap.get("message"), flush=True)
        last = time.time()
    if time.time() - t0 > 3600:
        break
report["job"] = {k: snap.get(k) for k in ("status", "progress", "message", "result")}
report["seconds"] = round(time.time() - t0)
for a in report["assets"]:
    o = bpy.data.objects[a["marso_object"]]
    a["marso_materials"] = [s.material.name for s in o.material_slots if s.material]
    a["marso_images"] = sorted({(n.image.name, n.image.size[0]) for s in o.material_slots if s.material
                                for n in s.material.node_tree.nodes if n.type == "TEX_IMAGE" and n.image})
bpy.ops.wm.save_mainfile()
with open(out.replace(".blend", ".json"), "w") as f:
    json.dump(report, f, indent=2, default=str)
print("REPORT", json.dumps(report, indent=2, default=str), flush=True)
