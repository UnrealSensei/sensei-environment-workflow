"""Import a Tripo route result into a SCRATCH .blend and run the generated-asset intake + raw-vs-final check.

Runs in a headless Blender, never in the live MCP session (another session may own the environment's .blend):

    blender -b --factory-startup --python sensei/scripts/tripo/pilot_import.py -- <route_dir> <asset_id> <env_prefix> <max_size_m> [rot_z_deg]

<route_dir> holds route.json and <route id>_raw_model.glb / <id>_final_model.glb from tripo_client.run_route().
Writes <route_dir>/scratch.blend (inside the environment folder, so the intake finds brief.md and writes textures to
<env>/textures/<asset_id>/ and the review sheets to <env>/renders/review/), and <route_dir>/intake.json.
"""
import json
import math
import os
import sys

import bpy
from mathutils import Matrix

argv = sys.argv[sys.argv.index("--") + 1:]
route_dir, asset_id, env_prefix, max_size = os.path.abspath(argv[0]), argv[1], argv[2], float(argv[3])
rot_z = float(argv[4]) if len(argv) > 4 else 0.0   # Tripo exports the front along +X (export_orientation +x): -90 turns it to -Y
here = os.path.dirname(os.path.abspath(__file__))
blender_dir = os.path.join(os.path.dirname(here), "blender")

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(route_dir, "scratch.blend"))
ns_setup = {"__name__": "setup_scene"}
try:
    exec(open(os.path.join(blender_dir, "setup_scene.py"), encoding="utf-8").read(), ns_setup)
    ns_setup["setup"]()
except Exception as e:      # collections are made by the intake anyway
    print("setup_scene skipped:", e)

gi = {"__name__": "generated_intake"}
exec(open(os.path.join(blender_dir, "generated_intake.py"), encoding="utf-8").read(), gi)
ar = {"__name__": "asset_review"}
exec(open(os.path.join(blender_dir, "asset_review.py"), encoding="utf-8").read(), ar)


def import_glb(path, name):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    if len(meshes) > 1:      # join multi-primitive imports into one object (no welding: join keeps every vertex)
        bpy.ops.object.select_all(action="DESELECT")
        for o in meshes:
            o.select_set(True)
        bpy.context.view_layer.objects.active = meshes[0]
        bpy.ops.object.join()
    m = meshes[0]
    mw = m.matrix_world.copy()
    m.parent = None
    m.matrix_world = mw
    for o in new:
        if o.name in bpy.data.objects and o.type == "EMPTY":
            bpy.data.objects.remove(o, do_unlink=True)
    m.name = name
    return m


def stats(o):
    me = o.data
    me.calc_loop_triangles()
    imgs = sorted({(n.image.name, n.image.size[0], n.image.size[1]) for s in o.material_slots if s.material
                   for n in s.material.node_tree.nodes if n.type == "TEX_IMAGE" and n.image})
    quads = sum(1 for p in me.polygons if len(p.vertices) == 4)
    return {"verts": len(me.vertices), "faces": len(me.polygons), "tris": len(me.loop_triangles),
            "quads": quads, "uv_layers": [u.name for u in me.uv_layers], "materials": len(o.material_slots),
            "images": [list(i) for i in imgs]}


rep = {}
stem = json.load(open(os.path.join(route_dir, "route.json")))["asset_id"]   # file names follow the route id
raw_glb = os.path.join(route_dir, f"{stem}_raw_model.glb")
fin_glb = os.path.join(route_dir, f"{stem}_final_model.glb")
raw = import_glb(raw_glb, f"{env_prefix}_tripo_raw_{asset_id}")
rep["raw"] = stats(raw)
fin = import_glb(fin_glb, f"{env_prefix}_tripo_final_{asset_id}")
rep["final_import"] = stats(fin)
# raw generation sits in the source collection as the untouched reference for the check
src = gi["_coll"](gi["SRC"], gi["_coll"](gi["OUT"]))
for c in list(raw.users_collection):
    c.objects.unlink(raw)
src.objects.link(raw)
# intake the retopologised mesh (its own raw import also goes to 30_Generated_source)
rep["intake"] = gi["intake"](fin, asset_id, env_prefix, size=("max", max_size), tier_px=1024,
                          rot_z_deg=rot_z, route="tripo-retopo")
work = bpy.data.objects[f"{env_prefix}_gen_{asset_id}_v01"]
raw.matrix_world = Matrix.Rotation(math.radians(rot_z), 4, "Z") @ raw.matrix_world   # object transform only (glTF imports rotate in quaternions)
# (mesh untouched): same views in the check
rep["working"] = stats(work)
rep["review"] = ar["review"](work.name, asset_id)
rep["raw_vs_final"] = ar["raw_vs_final"](raw.name, work.name, asset_id)
bpy.ops.wm.save_mainfile()
with open(os.path.join(route_dir, "intake.json"), "w") as f:
    json.dump(rep, f, indent=2, default=str)
print(json.dumps(rep, indent=2, default=str))
