"""Asset-pass review sheet (PIPELINE phase 4d): renders one asset master as PBR and as wireframe from the
front, a three-quarter view and the back, and stitches them into renders/review/asset_<id>.png.
Runs inside Blender (EEVEE, quick). Every other object is hidden from render while it runs and restored after.

    ns = {"__name__": "asset_review"}
    exec(open(r"<project>/sensei/scripts/blender/asset_review.py", encoding="utf-8").read(), ns)
    ns["review"]("<env>_gen_apple_v01", "apple")
    ns["raw_vs_final"]("<raw import in 30_Generated_source>", "<env>_gen_apple_v01", "apple")
"""
import math
import os

import bpy
import numpy as np
from mathutils import Vector


def _env_root():
    d = os.path.dirname(os.path.abspath(bpy.data.filepath))
    for _ in range(5):
        if os.path.exists(os.path.join(d, "brief.md")):
            return d
        d = os.path.dirname(d)
    return d


def _hier(root):
    return [root] + list(root.children_recursive)


def _bounds(objs):
    dg = bpy.context.evaluated_depsgraph_get()
    lo, hi = Vector((1e9,) * 3), Vector((-1e9,) * 3)
    for o in objs:
        if o.type != "MESH":
            continue
        ev = o.evaluated_get(dg)
        for c in ev.bound_box:
            w = ev.matrix_world @ Vector(c)
            lo, hi = Vector(map(min, lo, w)), Vector(map(max, hi, w))
    return lo, hi


def _pixels(path):
    img = bpy.data.images.load(path, check_existing=False)
    w, h = img.size
    a = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(a)
    bpy.data.images.remove(img)
    return a.reshape(h, w, 4)


def review(obj_name, asset_id, size=640):
    s = bpy.context.scene
    root = bpy.data.objects[obj_name]
    objs = _hier(root)
    keep = set(objs)
    saved = {o.name: o.hide_render for o in bpy.data.objects}
    for o in bpy.data.objects:
        if o not in keep and o.type != "CAMERA":
            o.hide_render = True
    lo, hi = _bounds(objs)
    c = (lo + hi) / 2
    r = max((hi - lo).length / 2, 0.02)
    cam = bpy.data.objects.new("cam_asset_review", bpy.data.cameras.new("cam_asset_review"))
    s.collection.objects.link(cam)
    cam.data.lens = 50
    sun = bpy.data.objects.new("review_sun", bpy.data.lights.new("review_sun", "SUN"))
    sun.data.energy = 3.0
    sun.rotation_euler = (math.radians(50), 0, math.radians(30))
    s.collection.objects.link(sun)
    prev = dict(camera=s.camera, engine=s.render.engine, rx=s.render.resolution_x, ry=s.render.resolution_y,
                exp=s.view_settings.exposure, path=s.render.filepath, shading=s.display.shading.type,
                wire=s.display.shading.show_object_outline)
    out_dir = os.path.join(_env_root(), "renders", "review")
    os.makedirs(out_dir, exist_ok=True)
    tiles = []
    try:
        s.camera = cam
        s.render.resolution_x = s.render.resolution_y = size
        s.view_settings.exposure = 0.0
        dist = r / math.tan(cam.data.angle / 2) * 1.15
        views = [("front", -90), ("three_quarter", -45), ("back", 90)]
        for mode in ("pbr", "wire"):
            for name, az in views:
                a = math.radians(az)
                el = math.radians(20)
                loc = c + Vector((math.cos(a) * math.cos(el), math.sin(a) * math.cos(el), math.sin(el))) * dist
                cam.location = loc
                cam.rotation_euler = (c - loc).to_track_quat("-Z", "Y").to_euler()
                p = os.path.join(out_dir, f"_tmp_{asset_id}_{mode}_{name}.png")
                s.render.filepath = p
                if mode == "pbr":
                    s.render.engine = "BLENDER_EEVEE"
                else:
                    s.render.engine = "BLENDER_WORKBENCH"
                    s.display.shading.light = "STUDIO"
                    s.display.shading.color_type = "SINGLE"
                    s.display.shading.single_color = (0.8, 0.8, 0.8)
                    for o in objs:  # overlays don't render: show the topology with a temporary Wireframe modifier
                        if o.type == "MESH" and "review_wire" not in o.modifiers:
                            md = o.modifiers.new("review_wire", "WIREFRAME")
                            md.thickness = r * 0.0035
                            md.use_replace = True
                            md.use_even_offset = False
                bpy.ops.render.render(write_still=True)
                tiles.append(p)
        for o in objs:
            if o.type == "MESH" and "review_wire" in o.modifiers:
                o.modifiers.remove(o.modifiers["review_wire"])
    finally:
        s.camera = prev["camera"]
        s.render.engine = prev["engine"]
        s.render.resolution_x, s.render.resolution_y = prev["rx"], prev["ry"]
        s.view_settings.exposure = prev["exp"]
        s.render.filepath = prev["path"]
        s.display.shading.color_type = "MATERIAL"
        bpy.data.objects.remove(cam, do_unlink=True)
        bpy.data.objects.remove(sun, do_unlink=True)
        for n, h in saved.items():
            if n in bpy.data.objects:
                bpy.data.objects[n].hide_render = h
    rows = [np.concatenate([_pixels(p) for p in tiles[i * 3:(i + 1) * 3]], axis=1) for i in range(2)]
    sheet = np.concatenate(rows[::-1], axis=0)  # images are bottom-up: put PBR on top
    h, w = sheet.shape[:2]
    img = bpy.data.images.new(f"asset_{asset_id}", width=w, height=h, alpha=False)
    img.pixels.foreach_set(np.ascontiguousarray(sheet).ravel())
    path = os.path.join(out_dir, f"asset_{asset_id}.png")
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    for p in tiles:
        os.remove(p)
    return path


def raw_vs_final(raw_name, final_name, asset_id, size=480):
    """Raw-vs-final check (generated-intake step 8): renders the untouched raw import (30_Generated_source) and the
    working copy the same way (PBR, front / three-quarter / back, each framed by its own bounds, so scale and
    origin changes don't matter) and stacks them: raw on top, final below, in renders/review/asset_<id>_raw_vs_final.png.
    Anything the intake did to the asset (decimation, retopo + bake, re-unwrap, Retexture, repairs) shows up as a
    difference. Returns the path and the mean absolute difference per view in 0-255 levels: a rough flag only
    (silhouettes shift slightly after cleanup); the gate is looking at the sheet."""
    raw = bpy.data.objects[raw_name]
    hidden = {o.name: o.hide_render for o in _hier(raw)}
    for o in _hier(raw):
        o.hide_render = False
    try:
        p_raw = review(raw_name, f"{asset_id}__cmp_raw", size)
    finally:
        for n, h in hidden.items():
            bpy.data.objects[n].hide_render = h
    p_fin = review(final_name, f"{asset_id}__cmp_final", size)
    a, b = _pixels(p_raw), _pixels(p_fin)
    h = a.shape[0] // 2
    pa, pb = a[h:], b[h:]  # bottom-up storage: the PBR row is the upper half
    w = pa.shape[1] // 3
    diff = {name: round(float(np.abs(pa[:, i * w:(i + 1) * w, :3] - pb[:, i * w:(i + 1) * w, :3]).mean() * 255), 1)
            for i, name in enumerate(("front", "three_quarter", "back"))}
    sheet = np.concatenate([pb, pa], axis=0)  # raw on top
    out = os.path.join(os.path.dirname(p_raw), f"asset_{asset_id}_raw_vs_final.png")
    img = bpy.data.images.new(f"asset_{asset_id}_raw_vs_final", width=sheet.shape[1], height=sheet.shape[0], alpha=False)
    img.pixels.foreach_set(np.ascontiguousarray(sheet).ravel())
    img.filepath_raw = out
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    for p in (p_raw, p_fin):
        os.remove(p)
    return {"sheet": out, "mean_abs_diff": diff}
