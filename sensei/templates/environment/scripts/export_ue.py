"""This environment -> Unreal (phase 9, Blender side). Runs inside Blender on the working .blend, through the Blender
MCP (exec this file with "__file__" set) or headless through export_job.py.

  prepare()         collects asset types (shared mesh data + modifier stack + object-linked materials), material
                    entries and collection instances into an in-memory plan (PLAN)
  material_entry(mat, ue_name)
                    one material as Unreal will rebuild it: kind, parameters, texture paths, and `flags` for what
                    Unreal can't rebuild from parameters (`procedural`, `approximated`): bake_ue.py bakes those
  export_meshes(n)  writes the next n asset types to export/ue/meshes/SM_<name>.fbx (representative object moved to the
                    origin, modifiers applied, one static mesh per type, slots named after Blender materials); call it
                    repeatedly until it reports 0 left (keeps each MCP call short)
  write_manifest()  export/ue/manifest.json: meshes, materials (kind + parameters + texture paths), instances, lights,
                    cameras, volumes, world, grade, light and shadow linking; ue/build_assets.py and ue/build_level.py
                    read it inside Unreal. Also writes the asset zoo list (zoo_list) and object materials.
  update_assets(objects)   partial sync: re-export a few changed objects and patch only their manifest entries
  add_assets(objects, retire=())
                    partial sync for NEW asset types: export them, add their entries, drop the retired instances
  update_light_links()     partial sync of Cycles light linking only
  zoo_list()        export/ue/zoo_assets.json, one entry per asset, for ue/zoo.py (⚙ asset_zoo)
  instance_materials()     instances whose object carries other materials than their mesh asset
  add_box_uvs(), reexport(mesh_names)
                    box-projected textures written into a UV layer `UE_box`, then those meshes exported again

What counts as scene content: visible, renderable meshes and curves in the standard collections 20_Props_Modelled,
30_Generated, 40_Assembly, 45_Backdrop, 50_Dressing and 60_Lighting. Left out: kit masters (10), proxies (05),
layout (00), the archive (90), objects tagged `helper` or `cycles_only`, objects hidden from the camera (unless they
are volumes), and masters: an object in 20/30 whose mesh is also used by an object in 40/45/50 is the data source for
those linked duplicates, not content of its own. An object's custom property `ue_export` (True/False) overrides the
choice; `zoo_only` objects are exported for the asset zoo but never placed by build_level.py.

Coordinates: Blender metres, Z up -> Unreal centimetres, Z up, Y mirrored: v_UE = 100 * S v_BL with
S = diag(1, -1, 1). An object's rotation R becomes S R S, given to Unreal as its X and Z axes (Unreal builds the
rotator with MakeRotFromXZ), so no Euler sign conventions are involved.
FBX: axis_forward -Z, axis_up Y, FBX_SCALE_NONE (FBX_SCALE_UNITS came in 100x too small).
"""
import json
import math
import os
import re

import bpy
from mathutils import Matrix, Vector

PLAN = {}
_CFG = {}


def env():
    """The environment folder: from this file's own path (environments/<id>/scripts/export_ue.py) when it is known,
    else from the open .blend (environments/<id>/blend/<file>.blend)."""
    f = globals().get("__file__")
    if f and os.path.basename(os.path.dirname(os.path.abspath(f))) == "scripts":
        return os.path.dirname(os.path.dirname(os.path.abspath(f)))
    return os.path.dirname(os.path.dirname(os.path.abspath(bpy.data.filepath)))


def _cfg():
    """scripts/env_config.py of this environment (the name prefix for the zoo categories)."""
    path = os.path.join(env(), "scripts", "env_config.py")
    if _CFG.get("path") != path:
        ns = {"__name__": "env_config", "__file__": path}
        exec(compile(open(path, encoding="utf-8").read(), path, "exec"), ns)
        _CFG.clear()
        _CFG.update(ns, path=path)
    return _CFG


def rel(p):
    return os.path.relpath(os.path.normpath(bpy.path.abspath(p)), env()).replace("\\", "/")


def safe(name, n=48):
    s = re.sub(r"[^A-Za-z0-9_]", "_", name)
    s = re.sub(r"_+", "_", s).strip("_")
    return s[:n].rstrip("_") or "x"


# ---- scene selection --------------------------------------------------------------------------------------------
def _volume_only(o):
    mats = [s.material for s in o.material_slots if s.material]
    if not mats:
        return False
    for m in mats:
        if not m.use_nodes:
            return False
        out = next((n for n in m.node_tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
        if out is None or out.inputs["Surface"].is_linked or not out.inputs["Volume"].is_linked:
            return False
    return True


SCENE_COLLS = ("40_Assembly", "45_Backdrop", "50_Dressing", "60_Lighting", "20_Props_Modelled", "30_Generated")
PLACED_COLLS = ("40_Assembly", "45_Backdrop", "50_Dressing", "60_Lighting")


def _placed_data():
    """Names of the mesh and curve data used by objects in the placement collections."""
    out = set()
    for c in PLACED_COLLS:
        coll = bpy.data.collections.get(c)
        if coll is None:
            continue
        for o in coll.all_objects:
            if o.data is not None:
                out.add(o.data.name)
    return out


def _in_scene(o, placed):
    if not any(c.name in SCENE_COLLS for c in o.users_collection):
        return False
    if "ue_export" in o.keys():
        return bool(o["ue_export"])
    if o.get("zoo_only"):       # an asset for the zoo and the user's own placing, never placed by build_level.py
        return True
    if o.get("helper") or o.get("cycles_only"):
        return False
    if not o.visible_camera and not _volume_only(o):     # Cycles light-shaping helpers (gobos, blockers)
        return False
    if o.data is not None and o.data.name in placed and not any(c.name in PLACED_COLLS for c in o.users_collection):
        return False            # a master whose linked duplicates stand in the scene: their data source
    return True


def render_objects():
    s = bpy.context.scene
    placed = _placed_data()
    objs = [o for o in s.objects if o.visible_get() and not o.hide_render and o.type in ("MESH", "CURVE")
            and _in_scene(o, placed)]
    return [o for o in objs if not _volume_only(o)], [o for o in objs if _volume_only(o)]


# Empties that instance a collection (a variant collection excluded from the view layer, for example): each instanced
# object becomes an Unreal actor of the same static mesh, at  empty.matrix_world @ T(-instance_offset) @ object.matrix_world.
INST = {}      # instance name -> (object, world matrix)


def collection_instances():
    out = []
    for e in bpy.context.scene.objects:
        if e.instance_type != "COLLECTION" or e.instance_collection is None or e.hide_render or not e.visible_get():
            continue
        if not any(c.name in SCENE_COLLS for c in e.users_collection):
            continue
        coll = e.instance_collection
        off = Matrix.Translation(-Vector(coll.instance_offset))
        for o in coll.all_objects:
            if o.type not in ("MESH", "CURVE") or o.hide_render or _volume_only(o) or o.get("helper"):
                continue
            out.append((f"{e.name}__{o.name}", o, e.matrix_world @ off @ o.matrix_world))
    return out


def shear(o, mw=None):
    """Largest |cos| between the world matrix's axes: > 0 means shear (non-uniform scale under a rotated parent),
    which an Unreal transform (translation, rotation, scale) can't hold."""
    m3 = (mw if mw is not None else o.matrix_world).to_3x3()
    c = [m3.col[i] for i in range(3)]
    worst = 0.0
    for i in range(3):
        for j in range(i + 1, 3):
            li, lj = c[i].length, c[j].length
            if li > 1e-9 and lj > 1e-9:
                worst = max(worst, abs(c[i].dot(c[j])) / (li * lj))
    return worst


def asset_key(o, mw=None, iname=None):
    if shear(o, mw) > 1e-3:
        return ("SHEARED", iname or o.name)      # exported alone, world transform baked into the mesh
    # materials on OBJECT-linked slots are part of the key, so instances of one mesh that carry different object
    # materials export as separate meshes instead of all taking the representative's material
    objslots = tuple(s.material.name if s.material else "" for s in o.material_slots if s.link == "OBJECT")
    return (o.type, o.data.name, tuple((m.type, m.name) for m in o.modifiers if m.show_render), objslots)


# ---- transforms -------------------------------------------------------------------------------------------------
S = Matrix.Diagonal((1.0, -1.0, 1.0))


def ue_xform(mw):
    """Location (cm), the rotation as Unreal X/Z axes, and scale (one axis negative for mirrored objects)."""
    m3 = mw.to_3x3()
    sc = list(m3.to_scale())
    if m3.determinant() < 0:
        sc[0] = -sc[0]
    cols = [m3.col[i] / (sc[i] if abs(sc[i]) > 1e-9 else 1.0) for i in range(3)]
    r = Matrix((cols[0], cols[1], cols[2])).transposed()
    ru = S @ r @ S
    loc = mw.to_translation()
    return {"location_cm": [round(loc.x * 100, 3), round(-loc.y * 100, 3), round(loc.z * 100, 3)],
            "x_axis": [round(v, 6) for v in ru.col[0]], "z_axis": [round(v, 6) for v in ru.col[2]],
            "scale": [round(v, 6) for v in sc]}


def ue_dir(v):
    v = v.normalized()
    return [round(v.x, 6), round(-v.y, 6), round(v.z, 6)]


# ---- materials --------------------------------------------------------------------------------------------------
def _upstream(nt, socket):
    """(source node, list of node types passed through) for what feeds `socket`, skipping reroutes."""
    if not socket.is_linked:
        return None, []
    n = socket.links[0].from_node
    passed = []
    while n.type == "REROUTE" and n.inputs[0].is_linked:
        n = n.inputs[0].links[0].from_node
    return n, passed


def _find_image(nt, socket, limit=48):
    """First image texture upstream of `socket`; `pure` if it feeds the socket directly (via reroutes only)."""
    src, _ = _upstream(nt, socket)
    if src is None:
        return None
    if src.type == "TEX_IMAGE" and src.image is not None:
        return {"node": src, "pure": True, "via": [], "out": socket.links[0].from_socket.name}
    seen, frontier, via = set(), [src], []
    while frontier and len(seen) < limit:
        n = frontier.pop(0)
        if n in seen:
            continue
        seen.add(n)
        if n.type == "TEX_IMAGE" and n.image is not None:
            return {"node": n, "pure": False, "via": sorted(set(via)), "out": "Color"}
        via.append(n.type)
        for i in n.inputs:
            if i.is_linked:
                frontier.append(i.links[0].from_node)
    return {"node": None, "pure": False, "via": sorted(set(via))}


def _const(sock):
    v = sock.default_value
    try:
        return [round(float(c), 5) for c in v][:3]
    except TypeError:
        return round(float(v), 5)


def _mapping(img_node):
    """Tiling/offset from a Mapping node in front of the image texture (UV-based tileables)."""
    v = img_node.inputs["Vector"]
    if not v.is_linked:
        return None
    n = v.links[0].from_node
    if n.type != "MAPPING":
        return {"coords": n.type}
    sc = n.inputs["Scale"].default_value
    lo = n.inputs["Location"].default_value
    rot = n.inputs["Rotation"].default_value
    if any(abs(x) > 1e-5 for x in rot):
        # Unreal's tile parents take Tiling and Offset only: a turn here would be dropped and boards would run the
        # other way in Unreal. Move it into the UVs first.
        raise RuntimeError(f"{img_node.id_data.name}: Mapping node '{n.name}' is rotated "
                           f"({[round(x * 57.2958, 1) for x in rot]} deg), which Unreal drops. Run "
                           f"wood_grain_check.bake_mapping_rotation() (scripts/blender) before exporting.")
    src = n.inputs["Vector"].links[0].from_socket.name if n.inputs["Vector"].is_linked else "UV"
    return {"tiling": [round(sc[0], 5), round(sc[1], 5)], "offset": [round(lo[0], 5), round(lo[1], 5)], "coords": src}


def _leads_to_image(sock, depth=0):
    if not sock.is_linked or depth > 12:
        return False
    n = sock.links[0].from_node
    if n.type == "TEX_IMAGE" and n.image is not None:
        return True
    return any(_leads_to_image(i, depth + 1) for i in n.inputs if i.is_linked)


def _chain(socket):
    """Walk from a BSDF input back to its image texture and fold what's in between into something Unreal can
    reproduce per material instance: the image channel (Separate Color output or Alpha), a per-channel affine
    remap value*mul + add (Math multiply/add/subtract, Map Range, Invert, Mix with a constant), and a Hue/Sat/Value
    node. Anything else is listed in `unsupported`."""
    mul, add = [1.0, 1.0, 1.0], [0.0, 0.0, 0.0]
    out = {"channel": "Color", "unsupported": [], "hsv": None}
    sock = socket
    steps = []
    for _ in range(16):
        if not sock.is_linked:
            break
        link = sock.links[0]
        n, fs = link.from_node, link.from_socket
        if n.type == "REROUTE":
            sock = n.inputs[0]
            continue
        if n.type == "TEX_IMAGE":
            if fs.name == "Alpha":
                out["channel"] = "Alpha"
            break
        steps.append(n)
        if n.type in ("SEPARATE_COLOR", "SEPRGB", "SEPARATE_RGB"):
            out["channel"] = {"Red": "R", "Green": "G", "Blue": "B", "R": "R", "G": "G", "B": "B"}.get(fs.name, fs.name)
            sock = n.inputs[0]
            continue
        nxt = [i for i in n.inputs if i.is_linked and _leads_to_image(i)]
        if len(nxt) != 1:
            out["unsupported"].append(n.type + ("(2 inputs)" if len(nxt) > 1 else "(no image)"))
            break
        src = nxt[0]
        k = None
        if n.type == "MATH":
            other = [i for i in n.inputs[:2] if i is not src]
            c = other[0].default_value if other else 0.0
            if other and other[0].is_linked:
                out["unsupported"].append("MATH(linked)")
                break
            op = n.operation
            if op == "MULTIPLY":
                k = ([c] * 3, [0.0] * 3)
            elif op == "ADD":
                k = ([1.0] * 3, [c] * 3)
            elif op == "SUBTRACT":
                k = ([1.0] * 3, [-c] * 3) if src is n.inputs[0] else ([-1.0] * 3, [c] * 3)
            elif op == "DIVIDE" and src is n.inputs[0] and c:
                k = ([1.0 / c] * 3, [0.0] * 3)
            elif op == "MULTIPLY_ADD":
                a2, b2 = n.inputs[1].default_value, n.inputs[2].default_value
                k = ([a2] * 3, [b2] * 3) if src is n.inputs[0] else None
            if k is None:
                out["unsupported"].append(f"MATH({op})")
        elif n.type == "MAP_RANGE" and n.interpolation_type == "LINEAR":
            fmin, fmax = n.inputs["From Min"].default_value, n.inputs["From Max"].default_value
            tmin, tmax = n.inputs["To Min"].default_value, n.inputs["To Max"].default_value
            s = (tmax - tmin) / (fmax - fmin) if fmax != fmin else 0.0
            k = ([s] * 3, [tmin - fmin * s] * 3)
        elif n.type == "INVERT":
            f = n.inputs["Fac"].default_value
            k = ([1 - 2 * f] * 3, [f] * 3)
        elif n.type in ("MIX", "MIX_RGB"):
            fac_in = n.inputs[0]
            a_s, b_s = (n.inputs[6], n.inputs[7]) if n.type == "MIX" and len(n.inputs) > 7 else (n.inputs[1], n.inputs[2])
            # compare sockets by identifier: bpy makes a new wrapper on every access, so `is` is always False
            src_is_a = src.identifier == a_s.identifier
            if fac_in.is_linked and n.name.startswith("Breakup_Mix") and n.blend_type == "MULTIPLY" \
                    and fac_in.links[0].from_node.type == "MATH":
                # Marso tileable breakup (world-position noise -> Map Range 0..1 -> x strength) as a multiply over
                # the tile. Folded to its mean (mask mean 0.5) so the tile stays a tiling texture in Unreal; the lost
                # breakup is a logged engine difference
                st = fac_in.links[0].from_node
                k_st = next((i.default_value for i in st.inputs[:2] if not i.is_linked), 1.0)
                fbar = 0.5 * k_st
                c = list((b_s if src_is_a else a_s).default_value)[:3]
                k = ([1 - fbar + fbar * ci for ci in c], [0.0] * 3)
                out.setdefault("breakup_layers", []).append({"node": n.name, "mean_fac": round(fbar, 4),
                                                             "colour": [round(x, 4) for x in c]})
                out["breakup"] = {"layers": out["breakup_layers"], "mean": round(
                    sum(k[0]) / 3 * (out.get("breakup", {}).get("mean", 1.0)), 4)}
                add = [mul[i] * k[1][i] + add[i] for i in range(3)]
                mul = [mul[i] * k[0][i] for i in range(3)]
                sock = src
                continue
            if fac_in.is_linked:
                out["unsupported"].append("MIX(fac linked)")
                break
            f = fac_in.default_value
            other = b_s if src_is_a else a_s
            mask_s = next((x for x in (a_s, b_s) if x.is_linked and x.links[0].from_node.type == "MAP_RANGE"), None)
            if mask_s is not None and n.name == "mask_breakup_mix" and n.blend_type == "MULTIPLY":
                other = mask_s
                # low-frequency breakup mask over a tileable (object-space noise -> Map Range -> multiply): the
                # tile stays a tiling texture in Unreal and the mask is folded to its mean, not baked into a
                # whole-surface map (which would lose the tile's texel density). Recorded so a parent that
                # carries a mask can rebuild it.
                mr = other.links[0].from_node
                lo, hi = mr.inputs["To Min"].default_value, mr.inputs["To Max"].default_value
                mean = 1 - f + f * (lo + hi) / 2
                nz = next((x for x in n.id_data.nodes if x.name == "mask_breakup"), None)
                out["breakup"] = {"min": round(lo, 4), "max": round(hi, 4), "mean": round(mean, 4),
                                  "scale_per_m": round(nz.inputs["Scale"].default_value, 4) if nz else None}
                mul = [mul[i] * mean for i in range(3)]
                sock = src
                continue
            if other.is_linked:
                out["unsupported"].append("MIX(both linked)")
                break
            c = list(other.default_value)[:3]
            bt = n.blend_type
            if bt == "MULTIPLY":
                k = ([1 - f + f * ci for ci in c], [0.0] * 3)
            elif bt == "MIX":
                k = ([1 - f] * 3, [f * ci for ci in c]) if src_is_a else ([f] * 3, [(1 - f) * ci for ci in c])
            elif bt == "ADD":
                k = ([1.0] * 3, [f * ci for ci in c])
            else:
                out["unsupported"].append(f"MIX({bt})")
        elif n.type == "HUE_SAT":
            out["hsv"] = [round(n.inputs["Hue"].default_value, 4), round(n.inputs["Saturation"].default_value, 4),
                          round(n.inputs["Value"].default_value, 4), round(n.inputs["Fac"].default_value, 4)]
            k = ([1.0] * 3, [0.0] * 3)
        elif n.type == "BRIGHTCONTRAST":
            b_, c_ = n.inputs["Bright"].default_value, n.inputs["Contrast"].default_value
            a_ = 1 + c_
            k = ([a_] * 3, [b_ - c_ / 2] * 3)
        else:
            out["unsupported"].append(n.type)
        if k is not None:
            # outer = what we already folded (applied after this node): v = mul*(k_m*x + k_a) + add
            add = [mul[i] * k[1][i] + add[i] for i in range(3)]
            mul = [mul[i] * k[0][i] for i in range(3)]
        sock = src
    out["mul"] = [round(v, 5) for v in mul]
    out["add"] = [round(v, 5) for v in add]
    return out


def _tex(info, role, socket=None):
    if not info or info.get("node") is None:
        return None
    img = info["node"].image
    d = {"path": rel(img.filepath), "role": role,
         "srgb": img.colorspace_settings.name not in ("Non-Color", "Linear Rec.709", "Raw", "Linear"),
         "pure": info["pure"], "via": info["via"], "channel": "Alpha" if info.get("out") == "Alpha" else "Color",
         "size": list(img.size), "projection": info["node"].projection}
    if socket is not None and not info["pure"]:
        ch = _chain(socket)
        d.update(channel=ch["channel"], mul=ch["mul"], add=ch["add"])
        if ch["hsv"]:
            d["hsv"] = ch["hsv"]
        if ch["unsupported"]:
            d["unsupported"] = ch["unsupported"]
        if ch.get("breakup"):
            d["breakup"] = ch["breakup"]
    mp = _mapping(info["node"])
    if mp:
        d["mapping"] = mp
        if mp.get("coords") in ("Object", "Generated") and info["node"].projection == "BOX":
            d["uv_index"] = 1          # box mapping baked into the UE_box UV layer (add_box_uvs)
            d["mapping"] = {"tiling": [1.0, 1.0], "offset": [0.0, 0.0], "coords": "UE_box"}
    return d


def _principled(nt, shader):
    if shader is None:
        return None
    if shader.type == "BSDF_PRINCIPLED":
        return shader
    for i in shader.inputs:
        if i.is_linked:
            p = _principled(nt, i.links[0].from_node)
            if p:
                return p
    return None


def _alpha_map(img):
    """The alpha channel of `img` as a greyscale PNG in textures/_ue_alpha/ (written once per image); its env path."""
    stem = safe(os.path.splitext(os.path.basename(img.filepath or img.name))[0], 60)
    relp = f"textures/_ue_alpha/{stem}_alpha.png"
    out = os.path.join(env(), relp)
    if not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(bpy.path.abspath(img.filepath)):
        import numpy as np
        os.makedirs(os.path.dirname(out), exist_ok=True)
        w, h = img.size
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        a = px[3::4]
        tmp = bpy.data.images.new("_ue_alpha_tmp", w, h, alpha=False, float_buffer=False)
        try:
            tmp.colorspace_settings.name = "Non-Color"
            g = np.repeat(a, 4)
            g[3::4] = 1.0
            tmp.pixels.foreach_set(g)
            tmp.filepath_raw = out
            tmp.file_format = "PNG"
            tmp.save()
        finally:
            bpy.data.images.remove(tmp)
    return relp


def material_entry(mat, ue_name):
    e = {"name": mat.name, "ue_name": ue_name, "kind": "opaque", "params": {}, "flags": []}
    # alpha cards and single planes are two-sided in Blender (culling off or the `two_sided` tag); the shared M_RS_*
    # parents are one-sided, so build_assets.py overrides two-sided on these instances
    e["two_sided"] = bool(mat.get("two_sided")) or not mat.use_backface_culling
    if not mat.use_nodes:
        c = list(mat.diffuse_color)[:3]
        e["params"] = {"base_color": [round(x, 4) for x in c], "roughness": round(mat.roughness, 4),
                       "metallic": round(mat.metallic, 4)}
        return e
    nt = mat.node_tree
    out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
    shader = out.inputs["Surface"].links[0].from_node if out and out.inputs["Surface"].is_linked else None
    types = {n.type for n in nt.nodes}
    p = e["params"]
    if shader is not None and shader.type == "EMISSION":
        e["kind"] = "emissive"
        p["emissive_color"] = _const(shader.inputs["Color"])
        p["emissive_strength"] = _const(shader.inputs["Strength"])
        t = _tex(_find_image(nt, shader.inputs["Color"]), "emissive")
        if t:
            p["emissive_tex"] = t
        return e
    b = _principled(nt, shader)
    if b is None:
        e["kind"] = "constant_fallback"
        e["flags"].append(f"no principled ({shader.type if shader else 'none'})")
        p["base_color"] = [0.5, 0.5, 0.5]
        return e
    for sock, key, role in [("Base Color", "base", "albedo"), ("Roughness", "rough", "roughness"),
                            ("Metallic", "metal", "metallic"), ("Alpha", "alpha", "alpha"),
                            ("Emission Color", "emis", "emissive")]:
        i = b.inputs[sock]
        if i.is_linked:
            t = _tex(_find_image(nt, i), role, i)
            if t:
                p[key + "_tex"] = t
                if t.get("unsupported"):
                    e["flags"].append(f"{sock}: approximated (not reproduced: {'/'.join(t['unsupported'])})")
                if t.get("breakup"):
                    e["flags"].append(f"{sock}: breakup mask folded to its mean x{t['breakup']['mean']}")
            else:
                e["flags"].append(f"{sock}: procedural")
        p[key] = _const(i)
    # An alpha read from a colour image's Alpha channel arrives in Unreal as 0 in a TC_Masks copy of that image (every
    # alpha card clipped away): write the alpha into its own greyscale map and read channel R.
    at = p.get("alpha_tex")
    if isinstance(at, dict) and at.get("channel") == "Alpha":
        img = _find_image(nt, b.inputs["Alpha"])["node"].image
        p["alpha_tex"] = dict(at, path=_alpha_map(img), channel="R", srgb=False, source_alpha_of=at["path"])
    # normal map
    ni = b.inputs["Normal"]
    if ni.is_linked:
        n = ni.links[0].from_node
        if n.type == "NORMAL_MAP":
            t = _tex(_find_image(nt, n.inputs["Color"]), "normal")
            if t:
                p["normal_tex"] = t
                p["normal_strength"] = round(n.inputs["Strength"].default_value, 4)
        elif n.type == "BUMP":
            e["flags"].append("bump (not exported)")
            n2 = n.inputs["Normal"].links[0].from_node if n.inputs["Normal"].is_linked else None
            if n2 is not None and n2.type == "NORMAL_MAP":
                t = _tex(_find_image(nt, n2.inputs["Color"]), "normal")
                if t:
                    p["normal_tex"] = t
                    p["normal_strength"] = round(n2.inputs["Strength"].default_value, 4)
    # height map (Marso tileable displacement): carried to Unreal even when Blender leaves it unwired
    # (settings.md `tile_displacement`, default unreal-only; sensei/scripts/blender/tile_displacement.py)
    td = str(bpy.context.scene.get("tile_displacement") or "unreal-only")
    dn = next((n for n in nt.nodes if n.type == "DISPLACEMENT" and n.inputs["Height"].is_linked), None)
    # the agent's per-material decision (tile_displacement.decide) wins: "no" exports no height even if a map exists
    if dn is not None and td in ("unreal-only", "both") and mat.get("disp_needed", True):
        t = _tex(_find_image(nt, dn.inputs["Height"]), "displacement")
        if t:
            p["disp_tex"] = t
            p["disp_depth_cm"] = round(dn.inputs["Scale"].default_value * 100.0, 4)
            p["disp_mid"] = round(dn.inputs["Midlevel"].default_value, 4)
            p["disp_in_blender"] = bool(out and out.inputs["Displacement"].is_linked
                                        and mat.displacement_method in ("DISPLACEMENT", "BOTH"))
            e["flags"].append("displacement (Unreal: M_RS_OpaqueDisp, Nanite tessellation)")
    p["specular"] = _const(b.inputs["Specular IOR Level"])
    p["ior"] = _const(b.inputs["IOR"])
    p["emis_strength"] = _const(b.inputs["Emission Strength"])
    tw = b.inputs["Transmission Weight"]
    transm = tw.is_linked or tw.default_value > 0.01
    p["transmission"] = _const(tw)
    if "BSDF_TRANSLUCENT" in types:
        tr = next(n for n in nt.nodes if n.type == "BSDF_TRANSLUCENT")
        e["kind"] = "paper"
        p["translucent_color"] = _const(tr.inputs["Color"])
        t = _tex(_find_image(nt, tr.inputs["Color"]), "albedo")
        if t:
            p["translucent_tex"] = t
        mix = next((n for n in nt.nodes if n.type == "MIX_SHADER"), None)
        if mix is not None:
            p["translucent_mix"] = _const(mix.inputs["Fac"])
            if mix.inputs["Fac"].is_linked:
                e["flags"].append("paper mix factor driven")
        if "BSDF_TRANSPARENT" in types:
            e["flags"].append("transparent mix")
    elif transm:
        e["kind"] = "glass"
    elif b.inputs["Alpha"].is_linked or b.inputs["Alpha"].default_value < 0.999:
        e["kind"] = "masked" if "alpha_tex" in p or b.inputs["Alpha"].is_linked else "translucent"
    if mat.get("decal"):
        # mesh decals (decal faces inside a mesh, material tagged `decal`): M_RS_Decal in Unreal, one-sided,
        # colour + coverage (alpha map) + roughness; the meshes carrying them stay classic (no Nanite)
        e["kind"] = "decal"
        e["two_sided"] = False
    emis_on = (p["emis_strength"] or 0) > 0 and ("emis_tex" in p or sum(p.get("emis", [0, 0, 0])) > 0)
    if emis_on:
        e["flags"].append("emissive")
    p["emissive_on"] = bool(emis_on)
    if "TEX_NOISE" in types or "TEX_VORONOI" in types or "TEX_MUSGRAVE" in types:
        e["flags"].append("procedural noise in tree")
    return e


# ---- box-mapped textures ----------------------------------------------------------------------------------------
def _box_mapping(mat):
    """(scale, location) of the first box-projected, object-space image texture in `mat`, else None."""
    if mat is None or not mat.use_nodes:
        return None
    for n in mat.node_tree.nodes:
        if n.type == "TEX_IMAGE" and n.projection == "BOX" and n.inputs["Vector"].is_linked:
            m = n.inputs["Vector"].links[0].from_node
            if m.type == "MAPPING" and m.inputs["Vector"].is_linked and \
                    m.inputs["Vector"].links[0].from_socket.name in ("Object", "Generated"):
                return Vector(m.inputs["Scale"].default_value), Vector(m.inputs["Location"].default_value)
    return None


def add_box_uvs():
    """Unreal can't project textures in object space the way Blender's Image Texture `Box` projection does, so
    write that projection into a UV layer `UE_box` at index 1 (index 0 stays the mesh's own UVs, or a placeholder
    when it has none). Per face, the dominant object-space normal axis picks the plane, with Cycles' orientation
    (svm_node_tex_image_box); the material's Mapping scale/location is baked in, so Unreal samples it at tiling 1.
    Box blending isn't reproduced. Adds layers only; the Blender render is unchanged."""
    done = []
    meshes = {}
    for o in render_objects()[0]:
        if o.type != "MESH":
            continue
        maps = [_box_mapping(s.material) for s in o.material_slots]
        if any(maps):
            meshes.setdefault(o.data.name, (o.data, maps))
    for name, (me, maps) in meshes.items():
        if not me.uv_layers:
            me.uv_layers.new(name="UE_uv0")
        lay = me.uv_layers.get("UE_box") or me.uv_layers.new(name="UE_box")
        names = [u.name for u in me.uv_layers]
        if names.index("UE_box") != 1:
            done.append((name, "UE_box not at index 1", names))
            continue
        uv = lay.data
        verts = me.vertices
        for p in me.polygons:
            mp = maps[p.material_index] if p.material_index < len(maps) else None
            if mp is None:
                continue
            sc, lo = mp
            nx, ny, nz = p.normal
            ax, ay, az = abs(nx), abs(ny), abs(nz)
            for li in p.loop_indices:
                co = verts[me.loops[li].vertex_index].co
                c = Vector((co.x * sc.x + lo.x, co.y * sc.y + lo.y, co.z * sc.z + lo.z))
                if ax >= ay and ax >= az:
                    u, v = (1 - c.y if nx < 0 else c.y), c.z
                elif ay >= az:
                    u, v = (1 - c.x if ny > 0 else c.x), c.z
                else:
                    u, v = (1 - c.y if nz > 0 else c.y), c.x
                uv[li].uv = (u, v)
        done.append((name, "ok"))
    return {"meshes": len(done), "problems": [d for d in done if d[1] != "ok"]}


def reexport(mesh_names):
    """Export again the asset types whose mesh data is in `mesh_names` (e.g. after add_box_uvs)."""
    n = 0
    for m in PLAN["meshes"]:
        o = bpy.data.objects[m["rep"]]
        if o.data.name in mesh_names:
            _export_one(m)
            n += 1
    return n


# ---- plan / export ----------------------------------------------------------------------------------------------
def prepare():
    objs, volumes = render_objects()
    INST.clear()
    for o in objs:
        INST[o.name] = (o, o.matrix_world.copy())
    for iname, o, mw in collection_instances():
        INST[iname] = (o, mw)
    groups = {}
    for iname in sorted(INST):
        o, mw = INST[iname]
        groups.setdefault(asset_key(o, mw, iname), []).append(iname)
    meshes, names = [], set()
    for i, (k, inst) in enumerate(groups.items()):
        world = k[0] == "SHEARED"
        o0 = INST[inst[0]][0]
        base = "SM_" + safe(o0.data.name if not world else "W_" + inst[0], 44)
        name = base if base not in names else f"{base}_{i}"
        names.add(name)
        meshes.append({"name": name, "rep": o0.name, "rep_inst": inst[0], "objects": inst,
                       "fbx": f"export/ue/meshes/{name}.fbx", "done": False, "world": world,
                       "mesh_data": o0.data.name,
                       "modifiers": [md.type for md in o0.modifiers if md.show_render],
                       **({"full_fallback": True} if _full_fallback(o0) else {})})
    mats, mnames = {}, set()
    for o in {v[0] for v in INST.values()}:
        for s in o.material_slots:
            if s.material and s.material.name not in mats:
                base = "MI_" + safe(s.material.name, 52)
                n = base if base not in mnames else f"{base}_{len(mnames)}"
                mnames.add(n)
                mats[s.material.name] = n
    PLAN.clear()
    PLAN.update(meshes=meshes, materials=mats, volumes=[o.name for o in volumes])
    return {"asset_types": len(meshes), "instances": sum(len(m["objects"]) for m in meshes),
            "materials": len(mats), "volumes": PLAN["volumes"]}


def _full_fallback(o):
    """Openwork (pierced boards, balusters, grilles): Unreal's default Nanite fallback closes the cut-outs into a
    solid panel wherever the fallback is drawn. Tag the object or its mesh `ue_full_fallback` and build_assets.py
    keeps every triangle in that mesh's fallback."""
    return bool(o.get("ue_full_fallback") or (o.data is not None and o.data.get("ue_full_fallback")))


def _sampled_uv_layers(me, mats):
    """Names of the UV layers a mesh's image textures sample: a UV Map node's layer, else the active render layer
    (Texture Coordinate UV, a Mapping node on UV, or an unlinked vector)."""
    active = next((l.name for l in me.uv_layers if l.active_render), me.uv_layers[0].name if me.uv_layers else None)
    out = set()
    for mat in mats:
        if not mat or not mat.use_nodes:
            continue
        for n in mat.node_tree.nodes:
            if n.type != "TEX_IMAGE":
                continue
            src = n.inputs["Vector"]
            name = active
            for _ in range(6):
                if not src.is_linked:
                    break
                node = src.links[0].from_node
                if node.type == "UVMAP":
                    name = node.uv_map or active
                    break
                if node.type == "MAPPING":
                    src = node.inputs["Vector"]
                    continue
                break
            out.add(name)
    return out


def first_sampled_uv(o):
    """Unreal's materials sample UV channel 0 by default (PIPELINE: the tileable's layer is first on the mesh).
    When every texture on the mesh samples one layer that isn't first, move it to the front (read all layers,
    remove them, write them back in the new order). Returns the new order, or None if nothing changed.
    Run on export copies only (export_job.py, headless, never saved; update_assets uses a temporary copy)."""
    me = o.data
    if o.type != "MESH" or len(me.uv_layers) < 2:
        return None
    lay = _sampled_uv_layers(me, [s.material for s in o.material_slots])
    if len(lay) != 1:
        return None
    want = next(iter(lay))
    names = [l.name for l in me.uv_layers]
    if want not in names or names[0] == want:
        return None
    order = [want] + [n for n in names if n != want]
    data = {l.name: [d.uv.copy() for d in l.data] for l in me.uv_layers}
    while me.uv_layers:
        me.uv_layers.remove(me.uv_layers[0])
    for n in order:
        nl = me.uv_layers.new(name=n)
        for d, uv in zip(nl.data, data[n]):
            d.uv = uv
    me.uv_layers[0].active = True
    me.uv_layers[0].active_render = True
    return order


# Generated meshes (`<env>_gen_...`) are never written to an FBX with per-face (fragmented) or overlapping UVs:
# uv_islands.gate() runs in _export_one(). UV_ISLAND_EXEMPT holds mesh or object names of assets already exported with
# such UVs that are waiting for a re-UV (list them in the environment's log); remove a name once its asset is redone and
# never add a new asset.
UV_ISLAND_EXEMPT = ()
_UVI = {}


def _uv_islands_check(o):
    if o.type != "MESH" or not o.name.startswith(_cfg()["prefix"]() + "_gen_"):
        return None
    if not _UVI:
        for d in (os.path.join(env(), "scripts", "lib"),
                  os.path.join(os.path.dirname(os.path.dirname(env())), "sensei", "scripts", "blender")):
            f = os.path.join(d, "uv_islands.py")
            if os.path.exists(f):
                exec(open(f, encoding="utf-8").read(), _UVI)
                break
        else:
            raise RuntimeError("uv_islands.py not found (scripts/lib/ or the project's sensei/scripts/blender/)")
    return _UVI["gate"]([o], exempt=UV_ISLAND_EXEMPT)


def _export_one(m):
    o = bpy.data.objects[m["rep"]]
    _uv_islands_check(o)          # generated meshes: never per-face or overlapping UVs
    if PLAN.get("reorder_uv"):
        m["uv_reordered"] = first_sampled_uv(o)
    path = os.path.join(env(), m["fbx"])
    saved = o.matrix_world.copy()
    if not m.get("world"):
        o.matrix_world = Matrix.Identity(4)
    elif m.get("rep_inst") in INST:
        o.matrix_world = INST[m["rep_inst"]][1]      # a sheared collection instance: its own world matrix
    bpy.context.view_layer.update()
    for x in bpy.context.view_layer.objects:
        x.select_set(False)
    hv, hg, hs = o.hide_viewport, o.hide_get(), o.hide_select
    o.hide_viewport = False
    o.hide_set(False)
    o.hide_select = False        # an unselectable object would export as an empty FBX
    o.select_set(True)
    if not o.select_get():
        raise RuntimeError(f"{o.name}: could not be selected for export (empty FBX otherwise)")
    bpy.context.view_layer.objects.active = o
    try:
        bpy.ops.export_scene.fbx(filepath=path, use_selection=True, object_types={"MESH", "OTHER"},
                                 apply_unit_scale=True, apply_scale_options="FBX_SCALE_NONE",
                                 use_mesh_modifiers=True, mesh_smooth_type="FACE", add_leaf_bones=False,
                                 bake_anim=False, path_mode="STRIP", use_custom_props=False,
                                 axis_forward="-Z", axis_up="Y", use_triangles=False)
    finally:
        o.matrix_world = saved
        o.hide_viewport = hv
        o.hide_set(hg)
        o.select_set(False)
        o.hide_select = hs
    m["done"] = True
    m["materials"] = sorted({s.material.name for s in o.material_slots if s.material})
    m["uv_layers"] = [u.name for u in o.data.uv_layers] if o.type == "MESH" else []
    m["faces"] = len(o.data.polygons) if o.type == "MESH" else None


def export_meshes(n=40):
    os.makedirs(os.path.join(env(), "export", "ue", "meshes"), exist_ok=True)
    todo = [m for m in PLAN["meshes"] if not m["done"]]
    errors = []
    for m in todo[:n]:
        try:
            _export_one(m)
        except Exception as ex:  # keep going; report at the end
            m["done"] = True
            m["error"] = str(ex)
            errors.append((m["name"], str(ex)))
    return {"exported": min(n, len(todo)), "left": max(0, len(todo) - n), "errors": errors}


def lights():
    out = []
    for o in bpy.context.scene.objects:
        if o.type != "LIGHT" or not o.visible_get() or o.hide_render:
            continue
        l = o.data
        mw = o.matrix_world
        fwd = (mw.to_quaternion() @ Vector((0, 0, -1)))
        d = {"name": o.name, "type": l.type, "power_w": round(l.energy, 4), "color": [round(c, 4) for c in l.color],
             "location_cm": ue_xform(mw)["location_cm"], "direction_ue": ue_dir(fwd),
             "shadow": bool(l.use_shadow), "radius_cm": round(getattr(l, "shadow_soft_size", 0) * 100, 3),
             "specular": round(getattr(l, "specular_factor", 1.0), 3),
             "diffuse": round(getattr(l, "diffuse_factor", 1.0), 3),
             "volume": round(getattr(l, "volume_factor", 1.0), 3),
             "visible_camera": bool(getattr(o, "visible_camera", True))}
        if l.type == "SPOT":
            d["cone_outer_deg"] = round(math.degrees(l.spot_size) / 2, 3)
            d["cone_inner_deg"] = round(math.degrees(l.spot_size) / 2 * (1 - l.spot_blend), 3)
        if l.type == "AREA":
            sx = l.size
            sy = l.size_y if l.shape in ("RECTANGLE", "ELLIPSE") else l.size
            d["size_cm"] = [round(sx * 100, 3), round(sy * 100, 3)]
            d["shape"] = l.shape
            d["spread_deg"] = round(math.degrees(getattr(l, "spread", math.pi)), 2)
            # area light local X/Y in Unreal space (for the rect orientation)
            d["x_axis"] = ue_dir(mw.to_quaternion() @ Vector((1, 0, 0)))
        if l.type == "SUN":
            d["angle_deg"] = round(math.degrees(l.angle), 3)
        rc = o.light_linking.receiver_collection
        if rc is not None:
            d["link"] = rc.name             # Cycles light linking: see light_links()
        # Cycles-only helper lights are flagged here and not rebuilt as real Unreal lights unless listed in
        # ue_lighting.json keep_helpers (PIPELINE phase 9, rule 1): a light tagged `helper` or `cycles_only`, one
        # whose receiver collection INCLUDEs a few objects (it lights only those), and every sun after the strongest.
        # A light tagged `helper_linking` keeps its light but not its linking: its exclusions exist only because of
        # Cycles-only helpers that Unreal doesn't get.
        include_only = rc is not None and any(v == "INCLUDE" for v in _link_states(rc).values())
        if o.get("helper") or o.get("cycles_only"):
            d["helper"] = str(o.get("helper") or "tagged cycles_only")
        elif include_only:
            d["helper"] = "lights only its receiver collection (a Cycles light-linking trick)"
        elif o.get("helper_linking"):
            d.pop("link", None)
            d["no_link_in_unreal"] = "its exclusions exist for Cycles-only helper lights, which Unreal doesn't get"
        out.append(d)
    suns = sorted((d for d in out if d["type"] == "SUN" and not d.get("helper")), key=lambda d: -d["power_w"])
    for d in suns[1:]:
        d["helper"] = "a second sun (Unreal keeps one directional light per sun)"
    return out


def _link_states(coll, inherited=None, out=None):
    """{object name: 'INCLUDE' | 'EXCLUDE'} for a light-linking receiver collection (a child collection's state
    applies to everything inside it)."""
    out = {} if out is None else out
    for o, co in zip(coll.objects, coll.collection_objects):
        out[o.name] = inherited or co.light_linking.link_state
    for ch, cc in zip(coll.children, coll.collection_children):
        _link_states(ch, inherited or cc.light_linking.link_state, out)
    return out


def light_links(object_names):
    """Cycles light linking for Unreal: {receiver collection: [exported objects its lights do NOT light]}, for the
    collections the exported lights use. Blender's rule: an object listed as EXCLUDE is not lit; if the collection
    lists any INCLUDE, only those are lit; otherwise everything not listed is lit. Unreal has no per-light object
    lists, only three lighting channels: build_level.py puts the unlit objects on their own channel.
    Shadow linking (blocker collections) is in shadow_links()."""
    used = {}
    for o in bpy.context.scene.objects:
        if o.get("helper") or o.get("cycles_only") or o.get("helper_linking"):
            continue    # helpers aren't rebuilt, and a helper_linking light's exclusions exist only for them
        if o.type == "LIGHT" and o.visible_get() and not o.hide_render and o.light_linking.receiver_collection:
            used[o.light_linking.receiver_collection.name] = o.light_linking.receiver_collection
    out = {}
    for name, coll in used.items():
        st = _link_states(coll)
        only_listed = any(v == "INCLUDE" for v in st.values())
        out[name] = sorted(n for n in object_names
                           if st.get(n) == "EXCLUDE" or (only_listed and st.get(n) != "INCLUDE"))
    return out


def update_light_links():
    """Partial sync: write the lights' `link` and the top-level `light_links` into the existing manifest, nothing
    else. Then, in Unreal: build_level.py lights (which also sets the meshes' lighting channels)."""
    path = os.path.join(env(), "export", "ue", "manifest.json")
    man = json.load(open(path, encoding="utf-8"))
    for l in man["lights"]:
        o = bpy.data.objects.get(l["name"])
        rc = o.light_linking.receiver_collection if o else None
        l.pop("link", None)
        if rc is not None and not (o.get("helper_linking")):
            l["link"] = rc.name
    man["light_links"] = light_links([i["blender"] for i in man["instances"]])
    with open(path, "w", encoding="utf-8") as f:
        json.dump(man, f, indent=1)
    return {"lights_linked": {k: sum(1 for l in man["lights"] if l.get("link") == k) for k in man["light_links"]},
            "lights_unlinked": [l["name"] for l in man["lights"] if not l.get("link")],
            "unlit_objects": {k: len(v) for k, v in man["light_links"].items()}}


def camera(name="cam_reference"):
    s = bpy.context.scene
    cam = bpy.data.objects[name]
    c = cam.data
    rx, ry = s.render.resolution_x, s.render.resolution_y
    fit = c.sensor_fit if c.sensor_fit != "AUTO" else ("HORIZONTAL" if rx >= ry else "VERTICAL")
    if fit == "HORIZONTAL":
        sw, sh = c.sensor_width, c.sensor_width * ry / rx
    else:
        sh = c.sensor_height if c.sensor_fit == "VERTICAL" else c.sensor_width
        sw = sh * rx / ry
    q = cam.matrix_world.to_quaternion()
    return {"name": name, "location_cm": ue_xform(cam.matrix_world)["location_cm"],
            "x_axis": ue_dir(q @ Vector((0, 0, -1))), "z_axis": ue_dir(q @ Vector((0, 1, 0))),
            "focal_mm": c.lens, "sensor_mm": [round(sw, 4), round(sh, 4)],
            "shift": [c.shift_x, c.shift_y], "shift_ref_mm": max(sw, sh),
            "clip_start_cm": round(c.clip_start * 100, 2), "clip_end_cm": round(c.clip_end * 100, 2),
            "dof": c.dof.use_dof, "resolution": [rx, ry]}


def volumes_info():
    """Volume objects (haze, fog, steam): size, transform and the volume shader's values. build_level.py makes the
    largest one exponential height fog and, when local_fog_density is set, the others local fog volumes."""
    out = []
    for name in PLAN["volumes"]:
        o = bpy.data.objects[name]
        m = next(s.material for s in o.material_slots if s.material)
        nt = m.node_tree
        vol = next((n for n in nt.nodes if n.type in ("PRINCIPLED_VOLUME", "VOLUME_SCATTER", "VOLUME_ABSORPTION")), None)
        d = {"name": name, "material": m.name, "dims_cm": [round(v * 100, 2) for v in o.dimensions],
             **ue_xform(o.matrix_world), "node": vol.type if vol else None}
        if o.get("role"):
            d["role"] = str(o["role"])
        if vol is not None:
            for k in ("Density", "Color", "Anisotropy", "Absorption Color"):
                if k in vol.inputs:
                    d[k.lower().replace(" ", "_")] = _const(vol.inputs[k])
                    if vol.inputs[k].is_linked:
                        d.setdefault("driven", []).append(k)
        out.append(d)
    return out


def _fill_mesh_info(m):
    """Slot materials, UV layers and face count without exporting (manifest-only refresh)."""
    o = bpy.data.objects[m["rep"]]
    m.setdefault("materials", sorted({s.material.name for s in o.material_slots if s.material}))
    m.setdefault("uv_layers", [u.name for u in o.data.uv_layers] if o.type == "MESH" else [])
    m.setdefault("faces", len(o.data.polygons) if o.type == "MESH" else None)


def update_assets(object_names):
    """Partial sync after a few objects changed (materials, UVs): export their FBX again and patch only their
    mesh and material entries in the existing export/ue/manifest.json. Everything else in the manifest, and
    export/ue/bakes.json, is left as it is (bake variants are numbered by their position in bakes.json, so that
    file must not be reordered). Needs no prepare(). Then, in Unreal: build_assets.py sync <mesh names>."""
    path = os.path.join(env(), "export", "ue", "manifest.json")
    man = json.load(open(path, encoding="utf-8"))
    by_data = {m.get("mesh_data"): m for m in man["meshes"]}
    mats = {m["name"]: m for m in man["materials"]}
    taken = {m["ue_name"] for m in man["materials"]}
    done = {"meshes": [], "materials": [], "skipped": []}
    for name in object_names:
        o = bpy.data.objects[name]
        me = by_data.get(o.data.name)
        if me is None or me.get("world"):
            done["skipped"].append(name)        # a new asset type (add_assets) or a sheared one (full export)
            continue
        # The tile's UV layer must be first in the FBX (Unreal samples channel 0). The headless export reorders on
        # its never-saved copies; here in the live session, reorder a temporary copy instead (a live partial sync
        # in raw order scrambles every texture that samples a later layer)
        tmp = None
        if not PLAN.get("reorder_uv") and o.type == "MESH" and len(o.data.uv_layers) > 1:
            tmp = o.copy()
            tmp.data = o.data.copy()
            bpy.context.scene.collection.objects.link(tmp)
            if first_sampled_uv(tmp) is None:                     # already in the right order: export the original
                tdata = tmp.data
                bpy.data.objects.remove(tmp, do_unlink=True)
                bpy.data.meshes.remove(tdata, do_unlink=True)
                tmp = None
        m = {"name": me["name"], "rep": tmp.name if tmp else name, "fbx": me["fbx"], "world": False}
        try:
            _export_one(m)
        finally:
            if tmp is not None:
                tdata = tmp.data
                bpy.data.objects.remove(tmp, do_unlink=True)
                bpy.data.meshes.remove(tdata, do_unlink=True)
        me.update(materials=m["materials"], uv_layers=m["uv_layers"], faces=m["faces"])
        if _full_fallback(o):
            me["full_fallback"] = True
        else:
            me.pop("full_fallback", None)
        done["meshes"].append(me["name"])
        for s in o.material_slots:
            mat = s.material
            if mat is None:
                continue
            ue = mats[mat.name]["ue_name"] if mat.name in mats else None
            if ue is None:
                ue = "MI_" + safe(mat.name, 52)
                if ue in taken:
                    ue = f"{ue}_{len(taken)}"
                taken.add(ue)
            entry = material_entry(mat, ue)
            if mat.name in mats:
                man["materials"][man["materials"].index(mats[mat.name])] = entry
            else:
                man["materials"].append(entry)
            mats[mat.name] = entry
            if mat.name not in done["materials"]:
                done["materials"].append(mat.name)
    man["blend"] = os.path.basename(bpy.data.filepath)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(man, f, indent=1)
    done["flags"] = {n: mats[n]["flags"] for n in done["materials"]}
    done["instance_materials"] = len(instance_materials())
    return done


def add_assets(object_names, retire=()):
    """Partial sync for NEW asset types, which update_assets() skips: export each object's mesh (once per mesh
    data), add the mesh, material and instance entries to export/ue/manifest.json, drop the instance entries of the
    objects in `retire` (Blender object names or instance labels: the ones the new objects replace) and refresh the
    manifest's light and shadow links and the zoo list. Then, in Unreal: build_assets.py sync <new mesh names>, and
    place the actors with ue/replace_actors.py (build_level.py has no partial mode and would rebuild every builder
    actor)."""
    path = os.path.join(env(), "export", "ue", "manifest.json")
    man = json.load(open(path, encoding="utf-8"))
    by_data = {m.get("mesh_data"): m for m in man["meshes"]}
    names = {m["name"] for m in man["meshes"]}
    mats = {m["name"]: m for m in man["materials"]}
    taken = {m["ue_name"] for m in man["materials"]}
    labels = {i["name"] for i in man["instances"]}
    done = {"meshes": [], "materials": [], "instances": [], "retired": []}
    for name in object_names:
        o = bpy.data.objects[name]
        if shear(o) > 1e-3:
            raise RuntimeError(f"{name} is sheared: it needs the full export")
        me = by_data.get(o.data.name)
        if me is None:
            base = "SM_" + safe(o.data.name, 44)
            sm = base if base not in names else f"{base}_{len(names)}"
            names.add(sm)
            me = {"name": sm, "fbx": f"export/ue/meshes/{sm}.fbx", "world": False, "mesh_data": o.data.name,
                  "modifiers": [md.type for md in o.modifiers if md.show_render],
                  **({"full_fallback": True} if _full_fallback(o) else {})}
            m = {"name": sm, "rep": name, "fbx": me["fbx"], "world": False}
            if PLAN.get("reorder_uv") is None and o.type == "MESH" and len(o.data.uv_layers) > 1:
                raise RuntimeError(f"{name}: several UV layers; export it with the full export (UV order)")
            _export_one(m)
            me.update(materials=m["materials"], uv_layers=m["uv_layers"], faces=m["faces"])
            man["meshes"].append(me)
            by_data[o.data.name] = me
            done["meshes"].append(sm)
            for sl in o.material_slots:
                mat = sl.material
                if mat is None or mat.name in mats:
                    continue
                ue = "MI_" + safe(mat.name, 52)
                if ue in taken:
                    ue = f"{ue}_{len(taken)}"
                taken.add(ue)
                entry = material_entry(mat, ue)
                man["materials"].append(entry)
                mats[mat.name] = entry
                done["materials"].append(mat.name)
        # the object's own earlier entry is replaced below, so its label is free (a second call after moving the
        # object would otherwise rename its instance `<name>_<n>`)
        own = {i["name"] for i in man["instances"] if i["blender"] == name}
        an = safe(name, 60)
        if an in labels - own:
            an = f"{safe(name, 54)}_{len(labels)}"
        labels.add(an)
        man["instances"] = [i for i in man["instances"] if i["blender"] != name]
        man["instances"].append({"mesh": me["name"], "name": an, "blender": o.name, "instance": o.name,
                                 **ue_xform(o.matrix_world),
                                 "visible_camera": bool(getattr(o, "visible_camera", True)),
                                 "visible_shadow": bool(getattr(o, "visible_shadow", True)),
                                 **({"zoo_only": True} if o.get("zoo_only") else {})})
        done["instances"].append(an)
    keep = []
    for i in man["instances"]:
        if i["blender"] in retire or i["name"] in retire:      # Blender object names or instance labels
            done["retired"].append(i["name"])
        else:
            keep.append(i)
    man["instances"] = keep
    blender_names = [i["blender"] for i in man["instances"] if i["blender"] in bpy.data.objects]
    man["light_links"] = light_links(blender_names)
    man["shadow_links"] = shadow_links(blender_names)
    man["blend"] = os.path.basename(bpy.data.filepath)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(man, f, indent=1)
    done["zoo"] = zoo_list()
    return done


def instance_materials():
    """Give each manifest instance whose Blender object carries other materials than its mesh asset a "materials"
    map, {the mesh's slot material: the object's UE instance}; build_assets.py object_materials (run by every sync)
    sets them as component overrides on the actors. This covers instances of one mesh with different OBJECT-linked
    materials that an older export wrote to one mesh asset; a full export with the current asset_key splits them
    and leaves this empty. Returns {instance name: map} for the instances that differ."""
    path = os.path.join(env(), "export", "ue", "manifest.json")
    man = json.load(open(path, encoding="utf-8"))
    ue = {m["name"]: m["ue_name"] for m in man["materials"]}
    meshes = {m["name"]: m for m in man["meshes"]}
    out = {}
    for i in man["instances"]:
        i.pop("materials", None)
        o = bpy.data.objects.get(i["blender"])
        mesh = meshes.get(i["mesh"])
        if o is None or mesh is None or o.type != "MESH" or mesh.get("world"):
            continue
        # compared as sets: the manifest lists a mesh's materials in FBX order, not in Blender's slot order. Exactly
        # one material missing on each side is a clear swap; anything less clear is left to a full export
        have = mesh.get("materials", [])
        want = [s.material.name for s in o.material_slots if s.material]
        gone = [h for h in have if h not in want]
        extra = [w for w in dict.fromkeys(want) if w not in have and w in ue]
        diff = {gone[0]: ue[extra[0]]} if len(gone) == 1 and len(extra) == 1 else {}
        if diff:
            i["materials"] = diff
            out[i["name"]] = diff
    with open(path, "w", encoding="utf-8") as f:
        json.dump(man, f, indent=1)
    return out


# ---- asset zoo (⚙ asset_zoo) -----------------------------------------------------------------------------------
# The zoo is a floor out of cam_reference's view in the Unreal level with one copy of every asset on it, for the user
# to copy and place by hand (ue/zoo.py places it). This side writes what it shows: export/ue/zoo_assets.json.
# An asset is a top-level object in the scene (a kit part's or prop's root Empty, or a lone mesh object) with the
# meshes under it; each distinct set of meshes is one zoo entry (a kit part's finish variants are separate meshes, so
# every exported mesh stands in the zoo at least once). The site itself stays out: structure, arches, terrain and
# backdrops are made for their one place. The category comes from the object name's <kind> (`<env>_<kind>_...`).
ZOO_SKIP_KINDS = ("struct", "arch", "terrain", "backdrop")
ZOO_KINDS = {"prop": "Props", "dress": "Props", "gen": "Generated", "fol": "Foliage", "kit": "Kit"}


def _zoo_root(o):
    while o.parent:
        o = o.parent
    return o


def _zoo_category(key):
    """'Props', 'Generated', 'Foliage', '<Name>Kit' (for `<env>_<name>_kit_...`), 'Other', or None to leave out."""
    p = _cfg()["prefix"]() + "_"
    if not key.startswith(p):
        return "Other"
    rest = key[len(p):]
    kind = rest.split("_", 1)[0]
    if kind in ZOO_SKIP_KINDS:
        return None
    m = re.match(r"([a-z0-9]+(?:_[a-z0-9]+)*?)_kit_", rest)
    if m:
        return "".join(w.capitalize() for w in m.group(1).split("_")) + "Kit"
    return ZOO_KINDS.get(kind, "Other")


def zoo_list():
    """Write export/ue/zoo_assets.json from the manifest's instances and Blender's hierarchy. Called by
    write_manifest() and add_assets(), so a new asset type reaches the zoo list with its export; ue/zoo.py (run by
    build_assets.py sync and replace_actors.py when ⚙ asset_zoo is on) places whatever the zoo doesn't show yet."""
    man = json.load(open(os.path.join(env(), "export", "ue", "manifest.json"), encoding="utf-8"))
    rep = {}                                    # Blender object -> (mesh, the instance name of its own actor)
    for i in man["instances"]:
        if i["blender"] == i["instance"] or i["blender"] not in rep:
            rep[i["blender"]] = (i["mesh"], i["name"], i.get("visible_camera", True))
    groups = {}
    for n in rep:
        o = bpy.data.objects.get(n)
        if o is not None:
            groups.setdefault(_zoo_root(o).name, []).append(o)
    entries, seen = {}, set()
    for rname in sorted(groups):
        r = bpy.data.objects[rname]
        key = str(r.get("instance_of") or r.get("asset_id") or (r.data.name if r.type == "MESH" else rname))
        key = re.sub(r"\.\d+$", "", key)
        cat = _zoo_category(key)
        if cat is None:
            continue
        parts = [o for o in groups[rname] if rep[o.name][2]]           # camera-invisible helpers stay out
        meshes = tuple(sorted(rep[o.name][0] for o in parts))
        if not meshes or (key, meshes) in seen:
            continue
        seen.add((key, meshes))
        inv = r.matrix_world.inverted_safe()
        lo, hi = [1e9] * 3, [-1e9] * 3
        out = []
        for o in sorted(parts, key=lambda x: x.name):
            m = inv @ o.matrix_world
            if shear(o, m) > 1e-3:
                m = inv @ Matrix.LocRotScale(*o.matrix_world.decompose())
            for c in o.bound_box:
                p = m @ Vector(c)
                q = (p.x * 100, -p.y * 100, p.z * 100)
                lo = [min(a, b) for a, b in zip(lo, q)]
                hi = [max(a, b) for a, b in zip(hi, q)]
            out.append({"mesh": rep[o.name][0], "rep": rep[o.name][1], **ue_xform(m)})
        entries.setdefault(key, []).append({"key": key, "category": cat, "source": rname, "parts": out,
                                            "bounds_cm": [[round(v, 1) for v in lo], [round(v, 1) for v in hi]]})
    flat = []
    for key in sorted(entries):
        vs = entries[key]
        for k, e in enumerate(vs):
            e["id"] = key if len(vs) == 1 else f"{key}__{chr(97 + k)}"
            flat.append(e)
    path = os.path.join(env(), "export", "ue", "zoo_assets.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"blend": os.path.basename(bpy.data.filepath), "entries": flat}, f, indent=1)
    cats = {}
    for e in flat:
        cats[e["category"]] = cats.get(e["category"], 0) + 1
    return {"entries": len(flat), "categories": cats, "file": rel(path)}


def shadow_links(object_names):
    """Cycles shadow linking (a light's blocker collection): {light: [exported objects that don't shadow it]}.
    Unreal has no per-light blockers; build_level.py moves those objects to their own lighting channel, away from
    that light."""
    out = {}
    names = set(object_names)
    for o in bpy.context.scene.objects:
        if o.type != "LIGHT" or o.hide_render or o.get("helper") or o.get("cycles_only"):
            continue    # helper lights aren't rebuilt in Unreal, so their blockers don't matter
        bc = o.light_linking.blocker_collection
        if bc is None:
            continue
        states = _link_states(bc)
        inc = {k for k, v in states.items() if v == "INCLUDE"}
        if inc:
            out[o.name] = sorted(n for n in names if n not in inc)
        else:
            out[o.name] = sorted(n for n in names if states.get(n) == "EXCLUDE")
    return out


def _world_background(s):
    """The world's main Background node: the one named "Background", else one with "sky" in its name, else the first
    linked one (a Background named "...camera..." only lights camera rays and is skipped)."""
    if not (s.world and s.world.use_nodes):
        return None
    nodes = s.world.node_tree.nodes
    named = nodes.get("Background")
    if named is not None and named.bl_idname == "ShaderNodeBackground":
        return named
    bgs = [n for n in nodes if n.bl_idname == "ShaderNodeBackground" and n.outputs[0].is_linked
           and "camera" not in n.name.lower()]
    return next((n for n in bgs if "sky" in n.name.lower()), bgs[0] if bgs else None)


def write_manifest():
    s = bpy.context.scene
    for m in PLAN["meshes"]:
        _fill_mesh_info(m)
    instances, taken = [], set()
    for m in PLAN["meshes"]:
        if m.get("error"):
            continue
        for name in m["objects"]:
            o, mw = INST[name]
            xf = ue_xform(Matrix.Identity(4) if m.get("world") else mw)
            an = safe(name, 60)
            if an in taken:
                an = f"{safe(name, 54)}_{len(taken)}"
            taken.add(an)
            instances.append({"mesh": m["name"], "name": an, "blender": o.name, "instance": name, **xf,
                              "visible_camera": bool(getattr(o, "visible_camera", True)),
                              "visible_shadow": bool(getattr(o, "visible_shadow", True)),
                              **({"zoo_only": True} if o.get("zoo_only") else {})})
    mats = [material_entry(bpy.data.materials[k], v) for k, v in PLAN["materials"].items()]
    vs = s.view_settings
    world = _world_background(s)
    man = {"env": os.path.basename(env()), "blend": os.path.basename(bpy.data.filepath),
           "units": "UE centimetres; Blender (x,y,z) m -> UE 100*(x,-y,z); rotations as UE X/Z axes",
           "meshes": [{k: m[k] for k in ("name", "fbx", "materials", "uv_layers", "faces", "world", "mesh_data",
                                         "modifiers", "full_fallback") if k in m}
                      for m in PLAN["meshes"] if not m.get("error")],
           "mesh_errors": [{"name": m["name"], "error": m["error"]} for m in PLAN["meshes"] if m.get("error")],
           "materials": mats, "instances": instances, "lights": lights(), "camera": camera(),
           # view and check cameras go to Unreal too (build_level.py places them)
           "extra_cameras": [camera(o.name) for o in sorted(bpy.data.objects, key=lambda x: x.name)
                             if o.type == "CAMERA" and o.name.startswith(("cam_view_", "cam_check_"))],
           "volumes": volumes_info(), "light_links": light_links([i["blender"] for i in instances]),
           "shadow_links": shadow_links([i["blender"] for i in instances]),
           "world": {"color": [round(c, 5) for c in world.inputs["Color"].default_value][:3],
                     "strength": world.inputs["Strength"].default_value,
                     # every other lighting Background node (a ground fill, for example) is listed so build_level.py
                     # can warn about what it does not rebuild instead of losing it unseen
                     "unmapped": [{"name": n.name, "color": [round(c, 5) for c in n.inputs["Color"].default_value][:3],
                                   "strength": n.inputs["Strength"].default_value}
                                  for n in s.world.node_tree.nodes
                                  if n.bl_idname == "ShaderNodeBackground" and n != world
                                  and n.inputs["Strength"].default_value > 0 and n.outputs[0].is_linked
                                  and "camera" not in n.name.lower()]} if world else None,
           "grade": {"view": vs.view_transform, "look": vs.look, "exposure": vs.exposure, "gamma": vs.gamma,
                     "white_balance_k": vs.white_balance_temperature if getattr(vs, "use_white_balance", False) else None},
           "reference_render": "refs/reference.png"}
    path = os.path.join(env(), "export", "ue", "manifest.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(man, f, indent=1)
    zoo_list()
    instance_materials()
    kinds = {}
    for m in mats:
        kinds[m["kind"]] = kinds.get(m["kind"], 0) + 1
    return {"meshes": len(man["meshes"]), "mesh_errors": len(man["mesh_errors"]), "materials": len(mats),
            "kinds": kinds, "flagged": sum(1 for m in mats if m["flags"]), "instances": len(instances),
            "lights": len(man["lights"]), "volumes": len(man["volumes"]), "manifest": rel(path)}
