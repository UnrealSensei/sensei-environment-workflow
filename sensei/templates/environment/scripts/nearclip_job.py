"""Which render objects cross cam_reference's clip start inside the frame. Blender clips them; Movie Render Queue
ignores r.SetNearClipPlane for some of them, so ue/build_assets.py nearclip gives their materials depth-clip child
instances (`<MI>__NC`) and build_level.py puts those on them while ue_lighting.json `near_clip` is true. These meshes
also stay classic (no Nanite: the per-pixel depth mask misbehaves on Nanite). Writes export/ue/nearclip.json.

    blender -b blend/<env-id>_v###.blend --python-exit-code 1 --python scripts/nearclip_job.py

Cycles clips by distance along the ray, this check by planar depth, so it can over-select: look at the list before
turning near_clip on.
"""
import json
import os

import bpy

ENV = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
s = bpy.context.scene
cam = bpy.data.objects["cam_reference"]
clip = cam.data.clip_start
inv = cam.matrix_world.inverted()
tr, br, bl, tl = cam.data.view_frame(scene=s)
fx, fy, fz = abs(tr.x), abs(tr.y), abs(tr.z)        # frame half-size at depth fz
dg = bpy.context.evaluated_depsgraph_get()
out = []
for o in s.objects:
    if o.type not in ("MESH", "CURVE") or not o.visible_get() or o.hide_render:
        continue
    ev = o.evaluated_get(dg)
    try:
        me = ev.to_mesh()
    except RuntimeError:
        continue
    mw = inv @ o.matrix_world
    near = far = 0
    for v in me.vertices:
        p = mw @ v.co
        d = -p.z
        if d <= 0:
            continue
        if abs(p.x) / d > fx / fz * 1.05 or abs(p.y) / d > fy / fz * 1.05:
            continue
        if d < clip:
            near += 1
        else:
            far += 1
    ev.to_mesh_clear()
    if near:
        out.append({"object": o.name, "near_vertices": near, "far_vertices": far})
path = os.path.join(ENV, "export", "ue", "nearclip.json")
os.makedirs(os.path.dirname(path), exist_ok=True)
json.dump({"clip_cm": clip * 100, "objects": out}, open(path, "w", encoding="utf-8"), indent=1)
print("NEARCLIP", len(out), [x["object"] for x in out])
