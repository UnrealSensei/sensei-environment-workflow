"""This environment -> Unreal (phase 9, step 2): bake the procedural looks Unreal can't rebuild from parameters.
Runs inside Blender after export_ue.prepare() (needs its PLAN), with Unreal closed; the long bakes run headless
through bake_job.py on a snapshot.

Which materials: those whose Base Color / Roughness / Metallic / Transmission is driven by procedural nodes
(noise, Voronoi, AO, object-coordinate masks, two-input mixes) that export_ue.material_entry flags as
`procedural` or `approximated`. Baked per (mesh, material) pair, because a material shared by several meshes
bakes differently on each (object-space noise, different UVs). A Marso tileable's breakup mask is folded to its mean
by the exporter, not flagged, so tiles stay real-scale tiling textures.

What: base colour, roughness, metallic and transmission as EMIT bakes of whatever feeds the BSDF input (the
output is temporarily rewired to an Emission shader), and the shading normal (incl. normal / box-projected maps)
as an OBJECT-space normal bake; Unreal converts it to tangent space in the material, so the bake UV channel's
tangents don't matter. Images: textures/_baked/<material>__<mesh>__<channel>.png, sRGB for base colour, linear
for the rest; 2K for objects over 1 m, 1K over 15 cm, else 512.

Where (UVs): the mesh's first UV layer when every image in the material already samples it (generated and
Marso-UV'd assets); otherwise a new `UE_bake` layer from Smart UV Project (structural objects with box-projected
or object-space textures, meshes without UVs). Only UV layers and temporary nodes are added; the Blender
render is unchanged. Results go to export/ue/bakes.json, which ue/build_assets.py reads (never reorder it: bake
variants are numbered by their position in it).

    ns = exec(export_ue) ; ns["prepare"]() ; b = exec(bake_ue)
    b["plan_bakes"](ns) ; b["ensure_all_uvs"]() ; save the .blend ; then bake_job.py on a snapshot
    (or in the live session: b["bake_next"](10) ... until left == 0 ; b["save_bakes"]())
"""
import json
import math
import os
import re

import bpy

BAKES = {"pairs": [], "done": []}
SRC = {"base": "Base Color", "rough": "Roughness", "metal": "Metallic", "transm": "Transmission Weight",
       "normal": "Normal"}


def _env():
    f = globals().get("__file__")
    if f and os.path.basename(os.path.dirname(os.path.abspath(f))) == "scripts":
        return os.path.dirname(os.path.dirname(os.path.abspath(f)))
    return os.path.dirname(os.path.dirname(os.path.abspath(bpy.data.filepath)))


def _safe(s, n):
    return re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9_]", "_", s)).strip("_")[:n]


def _bsdf(mat):
    return next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)


def _flags_need(entry, mat):
    fl = " ".join(entry["flags"])
    need = []
    if "Base Color: procedural" in fl or "Base Color: approximated" in fl:
        need.append("base")
    if "Roughness: procedural" in fl or "Roughness: approximated" in fl:
        need.append("rough")
    if "Metallic: approximated" in fl or "Metallic: procedural" in fl:
        need.append("metal")
    b = _bsdf(mat) if mat.use_nodes else None
    if b is not None and entry["kind"] == "glass" and b.inputs["Transmission Weight"].is_linked:
        need.append("transm")
    return need


def _uses_only_uv0(mat, me):
    """True if every image texture in `mat` samples the mesh's first UV layer with no mapping/box."""
    first = me.uv_layers[0].name if me.uv_layers else None
    if first is None:
        return False
    for n in mat.node_tree.nodes:
        if n.type != "TEX_IMAGE":
            continue
        if n.projection != "FLAT":
            return False
        v = n.inputs["Vector"]
        if not v.is_linked:
            continue
        src = v.links[0].from_node
        if src.type == "UVMAP":
            if src.uv_map not in ("", first):
                return False
        elif src.type == "TEX_COORD":
            if v.links[0].from_socket.name != "UV":
                return False
        else:
            return False
    return True


def plan_bakes(ns):
    """ns: the export_ue namespace (PLAN, material_entry)."""
    plan = ns["PLAN"]
    BAKES["pairs"].clear()
    BAKES["done"].clear()
    seen = set()
    for m in plan["meshes"]:
        o = bpy.data.objects[m["rep"]]
        if o.type != "MESH":
            continue
        for s in o.material_slots:
            mat = s.material
            if mat is None or not mat.use_nodes or (o.data.name, mat.name) in seen:
                continue
            e = ns["material_entry"](mat, plan["materials"][mat.name])
            need = _flags_need(e, mat)
            if not need:
                continue
            seen.add((o.data.name, mat.name))
            b = _bsdf(mat)
            # once a pair is baked, bake every textured/linked input so all its maps share one UV layout
            for k in ("base", "rough", "metal"):
                if k not in need and b.inputs[SRC[k]].is_linked:
                    need.append(k)
            if b.inputs["Normal"].is_linked:
                need.append("normal")
            BAKES["pairs"].append({"sm": m["name"], "object": o.name, "mesh": o.data.name, "material": mat.name,
                                   "channels": need, "uv": None, "files": {}})
    return {"pairs": len(BAKES["pairs"]),
            "bakes": sum(len(p["channels"]) for p in BAKES["pairs"])}


def _size(o):
    d = max(o.dimensions)
    return 2048 if d > 1.0 else (1024 if d > 0.15 else 512)


def _select_only(o):
    for x in bpy.context.view_layer.objects:
        x.select_set(False)
    o.hide_viewport = False
    o.hide_set(False)
    o.select_set(True)
    bpy.context.view_layer.objects.active = o


def _ensure_bake_uv(o, mat):
    me = o.data
    if _uses_only_uv0(mat, me):
        return me.uv_layers[0].name
    lay = me.uv_layers.get("UE_bake")
    if lay is None:
        prev_active = me.uv_layers.active.name if me.uv_layers.active else None
        prev_render = next((u.name for u in me.uv_layers if u.active_render), None)
        lay = me.uv_layers.new(name="UE_bake")
        me.uv_layers.active = lay
        _select_only(o)
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.004, area_weight=0.0,
                                 scale_to_bounds=False)
        bpy.ops.object.mode_set(mode="OBJECT")
        if prev_active:
            me.uv_layers.active = me.uv_layers[prev_active]
        if prev_render:
            me.uv_layers[prev_render].active_render = True
    return "UE_bake"


def _bake_one(o, mat, channel, uv_name, size):
    nt = mat.node_tree
    b = _bsdf(mat)
    out = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output)
    orig_from = out.inputs["Surface"].links[0].from_socket if out.inputs["Surface"].is_linked else None
    name = f"{_safe(mat.name, 40)}__{_safe(o.data.name, 32)}__{channel}"
    img = bpy.data.images.new(name, size, size, alpha=False, float_buffer=False)
    img.colorspace_settings.name = "sRGB" if channel == "base" else "Non-Color"
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    uvn = nt.nodes.new("ShaderNodeUVMap")
    uvn.uv_map = uv_name
    nt.links.new(uvn.outputs["UV"], tex.inputs["Vector"])
    added = [tex, uvn]
    for n in nt.nodes:
        n.select = False
    tex.select = True
    nt.nodes.active = tex
    # every other material on the object needs an active image node or the bake refuses to run
    dummies = []
    for s in o.material_slots:
        m2 = s.material
        if m2 is None or m2 == mat or not m2.use_nodes:
            continue
        d = m2.node_tree.nodes.new("ShaderNodeTexImage")
        d.image = bpy.data.images.get("_ue_bake_dummy") or bpy.data.images.new("_ue_bake_dummy", 8, 8)
        m2.node_tree.nodes.active = d
        dummies.append((m2, d))
    scene = bpy.context.scene
    try:
        if channel == "normal":
            scene.render.bake.normal_space = "OBJECT"
            scene.render.bake.normal_r, scene.render.bake.normal_g, scene.render.bake.normal_b = "POS_X", "POS_Y", "POS_Z"
            scene.cycles.samples = 1
            bpy.ops.object.bake(type="NORMAL", margin=BAKES.get("margin", 8), use_clear=True)
        else:
            sock = b.inputs[SRC[channel]]
            em = nt.nodes.new("ShaderNodeEmission")
            added.append(em)
            if sock.is_linked:
                nt.links.new(sock.links[0].from_socket, em.inputs["Color"])
            else:
                v = sock.default_value
                em.inputs["Color"].default_value = (list(v)[:3] + [1.0]) if hasattr(v, "__len__") else (v, v, v, 1.0)
            nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
            scene.cycles.samples = BAKES.get("samples", 16)
            bpy.ops.object.bake(type="EMIT", margin=BAKES.get("margin", 8), use_clear=True)
        path = os.path.join(_env(), "textures", "_baked", name + ".png")
        img.filepath_raw = path
        img.file_format = "PNG"
        img.save()
        return os.path.relpath(path, _env()).replace("\\", "/")
    finally:
        if orig_from is not None:
            nt.links.new(orig_from, out.inputs["Surface"])
        for n in added:
            nt.nodes.remove(n)
        for m2, d in dummies:
            m2.node_tree.nodes.remove(d)
        bpy.data.images.remove(img)


def bake_next(n=5):
    os.makedirs(os.path.join(_env(), "textures", "_baked"), exist_ok=True)
    scene = bpy.context.scene
    prev = (scene.render.engine, scene.cycles.samples, scene.cycles.device)
    scene.render.engine = "CYCLES"
    scene.cycles.device = "GPU"
    errors = []
    todo = [p for p in BAKES["pairs"] if p["mesh"] + "|" + p["material"] not in BAKES["done"]]
    try:
        for p in todo[:n]:
            o = bpy.data.objects[p["object"]]
            mat = bpy.data.materials[p["material"]]
            hv, hg = o.hide_viewport, o.hide_get()
            try:
                p["uv"] = _ensure_bake_uv(o, mat)
                p["uv_index"] = [u.name for u in o.data.uv_layers].index(p["uv"])
                size = _size(o)
                # Bake in a scene holding only this object: a bake evaluates its whole scene at render settings
                # (tens of seconds even with everything else hidden); alone it takes about a second. AO nodes then
                # see only this object (contact darkening from neighbours is lost).
                if BAKES.get("full_scene"):
                    # AO nodes need the neighbours: bake in the real scene; slow (20+ s per map), so only for
                    # materials with AO nodes
                    prev_uv = o.data.uv_layers.active.name if o.data.uv_layers.active else None
                    o.data.uv_layers.active = o.data.uv_layers[p["uv"]]
                    _select_only(o)
                    try:
                        for ch in p["channels"]:
                            p["files"][ch] = _bake_one(o, mat, ch, p["uv"], size)
                    finally:
                        if prev_uv:
                            o.data.uv_layers.active = o.data.uv_layers[prev_uv]
                    continue
                bs = bpy.data.scenes.get("UE_BakeScene") or bpy.data.scenes.new("UE_BakeScene")
                bs.render.engine = "CYCLES"
                bs.cycles.device = "GPU"
                bs.render.bake.margin = 8
                bs.collection.objects.link(o)
                # Cycles bakes into the mesh's ACTIVE UV layer (not the one wired to the image node)
                prev_uv = o.data.uv_layers.active.name if o.data.uv_layers.active else None
                o.data.uv_layers.active = o.data.uv_layers[p["uv"]]
                try:
                    vl = bs.view_layers[0]
                    with bpy.context.temp_override(scene=bs, view_layer=vl, active_object=o, object=o,
                                                   selected_objects=[o], selected_editable_objects=[o]):
                        for x in vl.objects:
                            x.select_set(False)
                        o.select_set(True)
                        vl.objects.active = o
                        for ch in p["channels"]:
                            p["files"][ch] = _bake_one(o, mat, ch, p["uv"], size)
                finally:
                    bs.collection.objects.unlink(o)
                    if prev_uv:
                        o.data.uv_layers.active = o.data.uv_layers[prev_uv]
            except Exception as ex:
                p["error"] = str(ex)
                errors.append((p["object"], p["material"], str(ex)[:200]))
            finally:
                o.hide_viewport = hv
                o.hide_set(hg)
                BAKES["done"].append(p["mesh"] + "|" + p["material"])
    finally:
        scene.render.engine, scene.cycles.samples = prev[0], prev[1]
    return {"baked": min(n, len(todo)), "left": max(0, len(todo) - n), "errors": errors}


def ensure_all_uvs():
    """Create every pair's bake UV layer (no baking), so the live file and the FBX export get them before the
    background bake job runs on a snapshot."""
    made = []
    for p in BAKES["pairs"]:
        o = bpy.data.objects[p["object"]]
        mat = bpy.data.materials[p["material"]]
        had = o.data.uv_layers.get("UE_bake") is not None
        hv, hg = o.hide_viewport, o.hide_get()
        try:
            p["uv"] = _ensure_bake_uv(o, mat)
            p["uv_index"] = [u.name for u in o.data.uv_layers].index(p["uv"])
        finally:
            o.hide_viewport = hv
            o.hide_set(hg)
        if p["uv"] == "UE_bake" and not had:
            made.append(o.data.name)
    return {"new_layers": len(made), "meshes": made}


def isolate(o):
    """Background job only: hide everything else from render so each bake syncs one object, not the scene.
    (AO nodes then see only this object; contact darkening from neighbours is lost.)"""
    for x in bpy.context.scene.objects:
        x.hide_render = x is not o


def save_bakes():
    path = os.path.join(_env(), "export", "ue", "bakes.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"pairs": BAKES["pairs"]}, f, indent=1)
    new_uv = sorted({p["mesh"] for p in BAKES["pairs"] if p.get("uv") == "UE_bake"})
    return {"path": path, "pairs": len(BAKES["pairs"]), "errors": sum(1 for p in BAKES["pairs"] if p.get("error")),
            "meshes_with_new_uv": new_uv}
