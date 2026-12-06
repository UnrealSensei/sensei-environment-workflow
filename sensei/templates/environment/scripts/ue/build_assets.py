"""This environment -> Unreal, part 1: assets. Runs INSIDE the Unreal Editor (Python remote execution):
    python sensei/scripts/unreal/ue_py.py file environments/<env-id>/scripts/ue/build_assets.py <step> [start] [count]
(set UE_ROOT first, or let the .sh scripts do it: `python environments/<env-id>/scripts/env_config.py engine_root`)

Reads export/ue/manifest.json (and bakes.json) from export_ue.py; assets go under scripts/ue_config.json's
content root (default /Game/<EnvId>): Textures/, Meshes/, Materials/ (parents), Materials/Instances/.

Steps (each re-runnable; assets are replaced or updated in place):
  textures <start> <count>   import the maps the materials use, by kind: colour (sRGB), data (linear masks:
                             roughness, metallic, alpha, packed channels), normal (flip green: Blender/glTF/Marso
                             write OpenGL normals). In-engine size capped at 2K (HERO_TEX: 4K); sources stay full size.
  meshes <start> <count> [defer]
                             import export/ue/meshes/SM_*.fbx (legacy FBX importer so the options apply; parts
                             combined; normals imported; no materials/textures/lightmap UVs). Nanite per
                             wants_nanite(); with `defer`, no Nanite yet (finish_builds turns it on once at the end).
  finish_builds              Nanite on, in one pass, for every mesh that wants it (after a deferred import); builds
                             the Nanite data, not only the flag
  parents [force|stamp]      the shared parents from sensei/scripts/unreal/rs_parents.py at its VERSION: skipped when
                             current; when rebuilt, instances + assign are redone automatically. `stamp` tags
                             parents already built from the same code without rebuilding.
  instances                  one Material Instance per Blender material (manifest materials), plus bake variants
                             (`<MI>__B###`); parent per marso_route(): Marso's M_Marso_Base(_Displaced) for plain
                             PBR, the M_RS_* parents for the rest; decals under one master switch (see _ensure_decal)
  assign                     material instances onto the mesh slots by (sanitised) Blender material name
  object_materials           component overrides for instances whose object carries other materials than their mesh
  sync <mesh,mesh,...>       partial sync of a few changed meshes (after export_ue.update_assets / add_assets in
                             Blender): their FBX, new textures, instances and slots only; then the asset zoo
  sync_file <json>           sync the meshes listed in a json file (e.g. export/ue/uv_reordered.json) plus any not
                             imported yet
  pilot_select               pick one mesh per risk category -> export/ue/pilot.json (see step_pilot_select)
  pilot_import               import only those meshes, their textures, parents (if needed), instances and slots
  nearclip                   depth-clip child instances for the objects in export/ue/nearclip.json
  new_textures, new_meshes, textures_like <text>, uvbake_textures, bake_meshes, full_fallback, count, zoo
                             narrower variants of the above (see main())
Settings read from brief.md: ⚙ ue_nanite (all | dense), ⚙ asset_zoo (off | on).
Writes a line per step to export/ue/build_assets.log. Phase 9 order: sensei/pipeline/PIPELINE.md (Unreal pass).
"""
import importlib
import importlib.util
import json
import os
import re
import struct
import sys
import zlib

import unreal

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = os.path.dirname(os.path.dirname(HERE))
PROJECT = os.path.dirname(os.path.dirname(ENV))


def _module(name, path):
    """Load by path: Unreal's Python keeps modules between runs, possibly another environment's copy of the name."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


cfg = _module("env_config", os.path.join(ENV, "scripts", "env_config.py"))
level_guard = cfg.module("level_guard", os.path.join(HERE, "level_guard.py"))
sys.path.insert(0, os.path.join(PROJECT, "scripts", "unreal"))
import rs_parents  # noqa: E402
importlib.reload(rs_parents)   # Unreal's Python keeps modules between runs
import user_edits  # noqa: E402  (material instances and level actors the user edited keep the user's values)
importlib.reload(user_edits)

LEVEL_TAG = "rs_built"      # the tag build_level.py puts on its actors
MAN = json.load(open(os.path.join(ENV, "export", "ue", "manifest.json"), encoding="utf-8"))
_BP = os.path.join(ENV, "export", "ue", "bakes.json")
BAKES = [b for b in (json.load(open(_BP, encoding="utf-8"))["pairs"] if os.path.exists(_BP) else [])
         if b.get("files") and not b.get("error")]
BAKE_ROLE = {"base": "albedo", "rough": "roughness", "metal": "metallic", "transm": "roughness", "normal": "objnormal"}
ROOT = cfg.content_root()
PREFIX = cfg.prefix()
AT = unreal.AssetToolsHelpers.get_asset_tools()
EAL = unreal.EditorAssetLibrary
MEL = unreal.MaterialEditingLibrary
NANITE_MODE = cfg.setting("ue_nanite", "all")     # ⚙ ue_nanite: "all" (default) or "dense" (NANITE_MIN_FACES)
NANITE_MIN_FACES = 20000
ASSET_ZOO = cfg.setting("asset_zoo", "off") == "on"
# texture names (substrings) of hero props closest to the camera that keep 4K in-engine (texture tiers: hero 4K,
# everything else is capped at 2K here)
HERO_TEX = ()
NEARCLIP_SCALE = 1.04
OUT = []


def log(*a):
    s = " ".join(str(x) for x in a)
    OUT.append(s)
    print(s)


def ensure_dir(p):
    if not EAL.does_directory_exist(p):
        EAL.make_directory(p)


def safe(name, n=60):
    s = re.sub(r"[^A-Za-z0-9_]", "_", name)
    return re.sub(r"_+", "_", s).strip("_")[:n]


# ---- texture bookkeeping ----------------------------------------------------------------------------------------
KIND = {"albedo": "color", "emissive": "color", "roughness": "data", "metallic": "data", "alpha": "data",
        "normal": "normal", "objnormal": "objnormal", "displacement": "data"}


def tex_slots(m):
    """(param key, texture dict) for every map of a manifest material."""
    p = m["params"]
    out = []
    for k in ("base_tex", "rough_tex", "metal_tex", "alpha_tex", "emis_tex", "normal_tex", "emissive_tex",
              "translucent_tex", "disp_tex"):
        if isinstance(p.get(k), dict):
            out.append((k, p[k]))
    return out


def tex_kind(t):
    return KIND.get(t["role"], "color")


def tex_asset_name(t):
    stem = safe(os.path.splitext(os.path.basename(t["path"]))[0], 56)
    return "T_" + stem + {"color": "", "data": "_D", "normal": "_N", "objnormal": "_ON"}[tex_kind(t)]


def all_textures():
    seen = {}
    for m in MAN["materials"]:
        for _, t in tex_slots(m):
            seen.setdefault(tex_asset_name(t), t)
    for b in BAKES:
        for ch, path in b["files"].items():
            t = {"path": path, "role": BAKE_ROLE[ch]}
            seen.setdefault(tex_asset_name(t), t)
    return sorted(seen.items())


def _unsaved(paths):
    """Save each loaded asset that is still dirty and return those whose save failed. With a second editor open on
    the project, every save of a package that editor has loaded fails ("MoveFile was unable to move ... Error
    saving"): the imports are live in this editor and on disk nothing changed. The sync names them."""
    bad = []
    for path in paths:
        if not EAL.does_asset_exist(path):
            continue
        a = unreal.load_asset(path)
        if a is not None and not EAL.save_loaded_asset(a, only_if_is_dirty=True):
            bad.append(path)
    if bad:
        log("SAVE FAILED: these stay changed only in this editor's memory (another editor on the project holding "
            "the files? close it without saving, then save again):", bad)
    return bad


def step_textures(start, count, only_new=False, only=None):
    ensure_dir(f"{ROOT}/Textures")
    items = all_textures()
    if only is not None:
        items = [(n, t) for n, t in items if n in only]
    if only_new:
        items = [(n, t) for n, t in items if not EAL.does_asset_exist(f"{ROOT}/Textures/{n}")]
    items = items[start:start + count]
    tasks = []
    for name, t in items:
        task = unreal.AssetImportTask()
        task.filename = os.path.join(ENV, t["path"])
        task.destination_path = f"{ROOT}/Textures"
        task.destination_name = name
        task.replace_existing = True
        task.automated = True
        task.save = False
        tasks.append(task)
    AT.import_asset_tasks(tasks)
    bad, mips_back, no_mips = [], [], []
    for name, t in items:
        a = unreal.load_asset(f"{ROOT}/Textures/{name}")
        if a is None:
            bad.append(name)
            continue
        k = tex_kind(t)
        if k == "normal":
            a.set_editor_property("srgb", False)
            a.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP)
            a.set_editor_property("flip_green_channel", True)
        elif k == "objnormal":
            a.set_editor_property("srgb", False)
            a.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_VECTOR_DISPLACEMENTMAP)
        elif k == "data":
            a.set_editor_property("srgb", False)
            a.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_MASKS)
        else:
            a.set_editor_property("srgb", True)
        a.set_editor_property("max_texture_size", 4096 if any(h in name for h in HERO_TEX) else 2048)
        # Unreal imports a texture whose sides aren't powers of two without mipmaps (TMGS_NO_MIPMAPS) and keeps that
        # setting when the file is replaced by a square one, so a fine pattern aliases into coarse noise. A
        # power-of-two texture gets its mips back; the others are listed.
        sx, sy = a.blueprint_get_size_x(), a.blueprint_get_size_y()
        if sx & (sx - 1) == 0 and sy & (sy - 1) == 0:
            if a.get_editor_property("mip_gen_settings") == unreal.TextureMipGenSettings.TMGS_NO_MIPMAPS:
                a.set_editor_property("mip_gen_settings", unreal.TextureMipGenSettings.TMGS_FROM_TEXTURE_GROUP)
                mips_back.append(name)
        else:
            no_mips.append(f"{name} {sx}x{sy}")
        EAL.save_loaded_asset(a, only_if_is_dirty=False)
    if mips_back:
        log("textures mips turned back on (power of two now)", mips_back)
    if no_mips:
        log("textures WITHOUT mips (sides not powers of two: a fine pattern aliases)", len(no_mips), no_mips[:12])
    log("textures", start, len(items), "of", len(all_textures()), "failed", bad)
    _unsaved([f"{ROOT}/Textures/{name}" for name, _ in items])


# ---- meshes -----------------------------------------------------------------------------------------------------
def _translucent_mats():
    # decal materials too: a mesh carrying decal faces must stay classic, Nanite can't draw them
    return {m["name"] for m in MAN["materials"] if m["kind"] in ("glass", "translucent", "decal")}


def _disp_mats():
    return {m["name"] for m in MAN["materials"] if m.get("params", {}).get("disp_tex")}


def wants_nanite(m, trans=None):
    """⚙ ue_nanite "all" (default): every mesh Nanite can draw. Left classic: meshes with a glass, translucent or
    decal material (Nanite draws none of them) and, in finish_builds, the near-clip meshes. "dense": 20K faces or
    more, or a displacement material (Nanite tessellation only runs on Nanite meshes)."""
    trans = _translucent_mats() if trans is None else trans
    if set(m.get("materials", [])) & trans:
        return False
    if NANITE_MODE == "all":
        return True
    return (m.get("faces") or 0) >= NANITE_MIN_FACES or bool(set(m.get("materials", [])) & _disp_mats())


def _full_fallback(names):
    """Openwork meshes (manifest `full_fallback`, from the Blender tag `ue_full_fallback`) keep every triangle in
    their Nanite fallback: Unreal's default fallback (relative error 1.0) closes cut-outs and gaps between balusters
    into a solid panel wherever the fallback is drawn (while the Nanite data builds, in views that don't draw Nanite,
    in Lumen's ray tracing, in collision)."""
    SMS_ = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
    want = {m["name"] for m in MAN["meshes"] if m.get("full_fallback")}
    done = []
    for n in names:
        if n not in want:
            continue
        sm = unreal.load_asset(f"{ROOT}/Meshes/{n}")
        if sm is None:
            continue
        ns = SMS_.get_nanite_settings(sm)
        full = unreal.NaniteFallbackTarget.PERCENT_TRIANGLES
        if not ns.enabled or (ns.fallback_target == full and ns.fallback_percent_triangles == 1.0):
            continue
        # the target must be set too: with AUTO (the default) UE 5.8 ignores the percent and the error
        ns.fallback_target = full
        ns.fallback_percent_triangles = 1.0
        ns.fallback_relative_error = 0.0
        SMS_.set_nanite_settings(sm, ns, apply_changes=True)
        EAL.save_loaded_asset(sm)
        done.append(n)
    if done:
        log("full fallback", len(done), done)
    return done


def step_meshes(start, count, only=None, defer=False):
    """defer=True imports without building Nanite (finish_builds turns it on once at the end)."""
    ensure_dir(f"{ROOT}/Meshes")
    unreal.SystemLibrary.execute_console_command(None, "Interchange.FeatureFlags.Import.FBX 0")
    trans = _translucent_mats()
    items = MAN["meshes"]
    if only is not None:
        items = [m for m in items if m["name"] in only]
    items = items[start:start + count]
    if defer:
        # a reimport into an existing mesh keeps that asset's Nanite setting and ignores build_nanite, so switch
        # it off first (the old mesh rebuilds without Nanite, which is cheap); finish_builds turns it back on
        for m in items:
            path = f"{ROOT}/Meshes/{m['name']}"
            sm = unreal.load_asset(path) if EAL.does_asset_exist(path) else None
            if sm is not None:
                ns = sm.get_editor_property("nanite_settings")
                if ns.enabled:
                    ns.enabled = False
                    sm.set_editor_property("nanite_settings", ns)
    tasks = []
    for m in items:
        ui = unreal.FbxImportUI()
        ui.set_editor_property("import_mesh", True)
        ui.set_editor_property("import_as_skeletal", False)
        ui.set_editor_property("import_materials", False)
        ui.set_editor_property("import_textures", False)
        ui.set_editor_property("import_animations", False)
        ui.set_editor_property("mesh_type_to_import", unreal.FBXImportType.FBXIT_STATIC_MESH)
        sd = ui.static_mesh_import_data
        sd.set_editor_property("combine_meshes", True)
        sd.set_editor_property("generate_lightmap_u_vs", False)
        sd.set_editor_property("auto_generate_collision", False)
        sd.set_editor_property("normal_import_method", unreal.FBXNormalImportMethod.FBXNIM_IMPORT_NORMALS)
        sd.set_editor_property("remove_degenerates", False)
        # vertex colours come over as painted in Blender (materials that read them, such as wind, need them as they
        # are); the M_RS_* and Marso parents don't read them, so they are harmless elsewhere
        sd.set_editor_property("vertex_color_import_option", unreal.VertexColorImportOption.REPLACE)
        sd.set_editor_property("build_nanite", wants_nanite(m, trans) and not defer)
        task = unreal.AssetImportTask()
        task.filename = os.path.join(ENV, m["fbx"])
        task.destination_path = f"{ROOT}/Meshes"
        task.destination_name = m["name"]
        task.replace_existing = True
        task.automated = True
        task.save = True
        task.options = ui
        tasks.append(task)
    AT.import_asset_tasks(tasks)
    bad = [m["name"] for m in items if unreal.load_asset(f"{ROOT}/Meshes/{m['name']}") is None]
    log("meshes", start, len(items), "of", len(MAN["meshes"]), "failed", bad, "deferred" if defer else "")
    if not defer:
        _full_fallback([m["name"] for m in items if m["name"] not in bad])


def step_finish_builds(only=None):
    """Turn Nanite on, in one pass, for every mesh that wants it (after a deferred import). Meshes that must stay
    classic (nearclip.json objects when near_clip is on) are left alone. Distance fields are a project setting:
    sensei/scripts/unreal/heavy_builds.py restore + editor restart."""
    trans = _translucent_mats()
    keep_off = set()
    cal = os.path.join(ENV, "export", "ue", "ue_lighting.json")
    nc = os.path.join(ENV, "export", "ue", "nearclip.json")
    if os.path.exists(cal) and json.load(open(cal, encoding="utf-8")).get("near_clip") and os.path.exists(nc):
        objs = {o["object"] for o in json.load(open(nc, encoding="utf-8"))["objects"]}
        keep_off = {i["mesh"] for i in MAN["instances"] if i["blender"] in objs}
    changed = 0
    SMS_ = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
    for m in MAN["meshes"]:
        if only is not None and m["name"] not in only:
            continue
        sm = unreal.load_asset(f"{ROOT}/Meshes/{m['name']}")
        if sm is None:
            continue
        want = wants_nanite(m, trans) and m["name"] not in keep_off
        ns = SMS_.get_nanite_settings(sm)
        # a flag set through set_editor_property doesn't build Nanite data: the mesh then draws as a classic mesh
        # and never tessellates; apply_changes builds it
        stale = want and ns.enabled and sm.get_num_nanite_triangles() == 0
        if ns.enabled != want or stale:
            ns.enabled = want
            SMS_.set_nanite_settings(sm, ns, apply_changes=True)
            EAL.save_loaded_asset(sm)
            changed += 1
    log("finish_builds nanite changed", changed)
    _full_fallback([m["name"] for m in MAN["meshes"] if only is None or m["name"] in only])


# ---- parent materials (shared, versioned: sensei/scripts/unreal/rs_parents.py) ---------------------------------------
def _write_png(path, w, h, rgb):
    """A flat-colour RGB PNG, written with the standard library only (Unreal's Python has no PIL)."""
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(png)


def _default_kind_tex(kind):
    for name, t in all_textures():
        if tex_kind(t) == kind:
            a = unreal.load_asset(f"{ROOT}/Textures/{name}")
            if a:
                return a
    if kind == "objnormal":
        # nothing baked an object-space normal, but the parents still need a linear-colour texture in that sampler
        # slot; a 4x4 placeholder (never sampled: UseObjNormal stays off) fills it
        name = "T_default_objnormal_ON"
        if not EAL.does_asset_exist(f"{ROOT}/Textures/{name}"):
            src = os.path.join(ENV, "textures", "_baked", "default_objnormal.png")
            if not os.path.exists(src):
                _write_png(src, 4, 4, (128, 128, 255))
            task = unreal.AssetImportTask()
            task.filename = src
            task.destination_path = f"{ROOT}/Textures"
            task.destination_name = name
            task.replace_existing = True
            task.automated = True
            AT.import_asset_tasks([task])
            a = unreal.load_asset(f"{ROOT}/Textures/{name}")
            a.set_editor_property("srgb", False)
            a.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_VECTOR_DISPLACEMENTMAP)
            EAL.save_loaded_asset(a, only_if_is_dirty=False)
        return unreal.load_asset(f"{ROOT}/Textures/{name}")
    raise RuntimeError(f"no imported {kind} texture; import textures first")


def _default_data_tex():
    """A TC_MASKS texture to sit in the data-sampler slots of the parents (any imported data map will do)."""
    for name, t in all_textures():
        if tex_kind(t) == "data":
            a = unreal.load_asset(f"{ROOT}/Textures/{name}")
            if a:
                return a
    raise RuntimeError("import textures first")


def step_parents(force=False, stamp=False):
    """Shared parents at rs_parents.VERSION: skipped when already current; when rebuilt, the instances and slot
    assignments are redone at once (a rebuilt parent detaches every instance)."""
    folder = f"{ROOT}/Materials"
    if stamp:
        log("parents stamped", rs_parents.stamp(folder))
        return
    r = rs_parents.ensure_parents(folder, _default_data_tex(), _default_kind_tex("objnormal"), force=force)
    log("parents", "rebuilt" if r["rebuilt"] else "current", "version", r["version"], "found", r["found"])
    if r["rebuilt"]:
        step_instances()
        step_assign()


# ---- material instances -----------------------------------------------------------------------------------------
# Marso where it fits: plain PBR goes on the Marso plugin's own masters; the M_RS_* parents keep what Marso's can't do
# (tiling/offset, colour remaps, emissive, glass, masked, object-space bakes, displacement deeper than Marso's fixed
# +/-1 cm). marso_route() decides per material and writes the reason to export/ue/material_routes.json.
MARSO = {"marso_base": "/Marso/Materials/M_Marso_Base", "marso_disp": "/Marso/Materials/M_Marso_Base_Displaced"}
MARSO_DISP_DEPTH_CM, MARSO_DISP_MID = 2.0, 0.5       # M_Marso_Base_Displaced: magnitude 2 cm, centre 0.5, fixed


def _pure(t):
    if not isinstance(t, dict) or t.get("uv_index") or t.get("hsv") or t.get("unsupported") or t.get("breakup"):
        return False
    if t.get("channel", "Color") not in ("Color", "R"):
        return False
    if any(abs(x - 1.0) > 1e-3 for x in t.get("mul", [1, 1, 1])) or any(abs(x) > 1e-3 for x in t.get("add", [0, 0, 0])):
        return False
    mp = t.get("mapping") or {}
    if any(abs(x - 1.0) > 1e-3 for x in mp.get("tiling", [1, 1])) or any(abs(x) > 1e-3 for x in mp.get("offset", [0, 0])):
        return False
    return True


def marso_route(m, bake=None):
    """'marso_base', 'marso_disp' or None (keep the M_RS_* parent), with the reason."""
    p = m.get("params", {})
    if m.get("kind") != "opaque":
        return None, f"kind {m.get('kind')}"
    if bake:
        return None, "baked maps"
    if p.get("emissive_on"):
        return None, "emissive"
    for k in ("base_tex", "normal_tex", "rough_tex", "metal_tex"):
        if not _pure(p.get(k)):
            return None, f"{k} missing or not a plain map (tiling, remap or channel)"
    if abs(p.get("normal_strength", 1.0) - 1.0) > 0.05:
        return None, "normal strength"
    if p.get("disp_tex"):
        if not _pure(p["disp_tex"]):
            return None, "height map tiled or remapped"
        if abs(p.get("disp_depth_cm", 0) - MARSO_DISP_DEPTH_CM) > 0.25 or abs(p.get("disp_mid", 0.5) - MARSO_DISP_MID) > 0.05:
            return None, f"displacement {p.get('disp_depth_cm')} cm / mid {p.get('disp_mid')} outside Marso's fixed 2 cm / 0.5"
        return "marso_disp", "plain PBR + height within Marso's range"
    return "marso_base", "plain PBR"


PARENT = {"opaque": "M_RS_Opaque", "constant_fallback": "M_RS_Opaque", "emissive": "M_RS_Opaque",
          "masked": "M_RS_Masked", "glass": "M_RS_Glass", "translucent": "M_RS_Glass", "paper": "M_RS_Paper",
          "decal": "M_RS_Decal", "opaque_disp": rs_parents.DISP_NAME}
MASK = {"R": (1, 0, 0, 0), "G": (0, 1, 0, 0), "B": (0, 0, 1, 0), "Alpha": (0, 0, 0, 1), "Color": (1, 0, 0, 0)}
DECAL_ALL = f"MI_{PREFIX}_decal_all"   # every decal's switch: Enable off here turns off all of them


def make_mi(name, parent):
    path = f"{ROOT}/Materials/Instances/{name}"
    if EAL.does_asset_exist(path):
        # update in place: deleting forces a reference scan over every mesh (slow; an interrupted run would leave
        # meshes pointing at deleted instances)
        mi = unreal.load_asset(path)
        MEL.clear_all_material_instance_parameters(mi)
        MEL.set_material_instance_parent(mi, parent)
        return mi
    mi = AT.create_asset(name, f"{ROOT}/Materials/Instances", unreal.MaterialInstanceConstant,
                         unreal.MaterialInstanceConstantFactoryNew())
    MEL.set_material_instance_parent(mi, parent)
    return mi


def _lin(c):
    c = list(c) if isinstance(c, (list, tuple)) else [c, c, c]
    return unreal.LinearColor(*(c + [1.0] * (4 - len(c)))[:4])


def _uv(mi, t):
    mp = t.get("mapping") or {}
    if t.get("uv_index") == 1:
        MEL.set_material_instance_static_switch_parameter_value(mi, "UseUV1", True)
    s = mp.get("tiling", [1.0, 1.0])
    o = mp.get("offset", [0.0, 0.0])
    # Blender UV origin bottom-left, Unreal top-left (the FBX import flips V): t_ue.v = uv_ue.v*s + (1 - s - l)
    MEL.set_material_instance_vector_parameter_value(mi, "Tiling", unreal.LinearColor(s[0], s[1], 0, 0))
    MEL.set_material_instance_vector_parameter_value(mi, "Offset", unreal.LinearColor(o[0], 1 - s[1] - o[1], 0, 0))


def _scalar_tex(mi, t, prefix, sw_name, tex_param):
    if sw_name:
        MEL.set_material_instance_static_switch_parameter_value(mi, sw_name, True)
    MEL.set_material_instance_texture_parameter_value(mi, tex_param, unreal.load_asset(f"{ROOT}/Textures/{tex_asset_name(t)}"))
    MEL.set_material_instance_vector_parameter_value(mi, prefix + "Mask", unreal.LinearColor(*MASK.get(t.get("channel", "Color"), MASK["Color"])))
    MEL.set_material_instance_scalar_parameter_value(mi, prefix + "SrgbDecode", 1.0 if t.get("srgb") else 0.0)
    MEL.set_material_instance_scalar_parameter_value(mi, prefix + "Mul", t.get("mul", [1, 1, 1])[0])
    MEL.set_material_instance_scalar_parameter_value(mi, prefix + "Add", t.get("add", [0, 0, 0])[0])


def _two_sided(mi, m):
    """Blender's two-sided materials (alpha cards, single planes; manifest `two_sided`) get a two-sided override on
    their instance: the shared parents are one-sided, and Unreal culls back faces (holes otherwise). Glass stays
    one-sided (sorting)."""
    if m.get("two_sided") and m.get("kind") not in ("glass", "translucent"):
        ov = mi.get_editor_property("base_property_overrides")
        ov.set_editor_property("override_two_sided", True)
        ov.set_editor_property("two_sided", True)
        mi.set_editor_property("base_property_overrides", ov)
        MEL.update_material_instance(mi)


def _is_liquid(m):
    """A coloured liquid (beer-like: no texture, a saturated base colour, nearly full transmission)."""
    p = m["params"]
    bc, tw = p.get("base"), p.get("transmission")
    return (m["kind"] == "glass" and not p.get("base_tex") and isinstance(bc, list) and max(bc) - min(bc) > 0.3
            and isinstance(tw, (int, float)) and tw > 0.8)


def step_instances(only_materials=None):
    ensure_dir(f"{ROOT}/Materials/Instances")
    found = user_edits.collect_mis(ENV)
    protected = user_edits.user_mi_paths(ENV)
    saved = user_edits.capture_mis(protected)
    if found or protected:
        log("instances: user-edited, kept", sorted(protected), "new now", found)
    try:
        _step_instances(only_materials)
    finally:
        user_edits.restore_mis(saved)
        _follow_phase_copies(protected)
        user_edits.snapshot_mis(ENV, [p for p in user_edits.mi_paths(ROOT) if p not in protected])


# Phase copies of one tileable (`_ph1`, `_ph2`: the same maps shifted, so neighbouring parts don't repeat the same
# pattern) are one look on several instances. When the user edits exactly one copy of a family, the others take its
# scalar and colour values; only the shift (PHASE_OWN) stays each copy's own, so neighbours don't alternate in depth
# or tint. A family is the names that are equal once `_ph<n>` is removed.
PHASE_RE = re.compile(r"_ph\d+(?=_)")
PHASE_OWN = ("Offset",)


def _follow_phase_copies(protected):
    fam = {}
    for p in user_edits.mi_paths(ROOT):
        fam.setdefault(PHASE_RE.sub("", p), []).append(p)
    done = []
    for members in fam.values():
        src = [p for p in members if p in protected]
        if len(members) < 2 or len(src) != 1:
            continue                    # nothing edited, or several copies edited: each keeps its own values
        want = user_edits.capture_mis(src)[src[0]]
        for p in members:
            if p in protected:
                continue
            mi = unreal.load_asset(p)
            cur = user_edits.capture_mis([p])[p]
            ch = []
            for k, v in want.items():
                kind, _, name = k.partition(":")
                if kind not in ("s", "v") or name in PHASE_OWN or cur.get(k) == v:
                    continue
                if kind == "s":
                    MEL.set_material_instance_scalar_parameter_value(mi, name, v)
                else:
                    MEL.set_material_instance_vector_parameter_value(mi, name, unreal.LinearColor(*v))
                ch.append(name)
            if ch:
                MEL.update_material_instance(mi)
                EAL.save_loaded_asset(mi)
                done.append((p.split("/")[-1], src[0].split("/")[-1], ch))
    if done:
        log("instances: phase copies follow the user's edit", done)


def step_object_materials(baseline=True):
    """Component overrides on the actors whose Blender object carries other materials than their mesh asset (the
    manifest's instance "materials", from export_ue.instance_materials()). An actor whose materials the user changed
    is skipped. baseline: record the user's level edits first and re-baseline the snapshot after, so these overrides
    don't read as the user's."""
    if baseline:
        user_edits.collect_level(ENV, LEVEL_TAG)
    changed = user_edits._load(ENV, "user_overrides.json", {}).get("changed", {})
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    acts = {a.get_actor_label(): a for a in eas.get_all_level_actors()
            if isinstance(a, unreal.StaticMeshActor) and LEVEL_TAG in [str(t) for t in a.tags]}
    n, user, missing = 0, [], []
    for i in MAN["instances"]:
        want = i.get("materials")
        if not want:
            continue
        a = acts.get(i["name"])
        if a is None:
            missing.append(i["name"])
            continue
        if "materials" in changed.get(i["name"], {}):
            user.append(i["name"])
            continue
        c = a.static_mesh_component
        keys = {safe(k, 200).lower(): v for k, v in want.items()}
        for idx, s in enumerate(c.static_mesh.static_materials if c.static_mesh else []):
            ue = keys.get(safe(str(s.material_slot_name), 200).lower())
            mi = unreal.load_asset(f"{ROOT}/Materials/Instances/{ue}") if ue else None
            cur = c.get_material(idx)
            if mi is not None and (cur is None or cur.get_path_name() != mi.get_path_name()):
                c.set_material(idx, mi)
                n += 1
    log("object materials set", n, "kept (user changed)", user, "actor missing", len(missing), missing[:10])
    if baseline:
        user_edits.snapshot_level(ENV, LEVEL_TAG)


def _ensure_disp():
    """M_RS_OpaqueDisp (separate version tag; never rebuilds the shared parents) and the project switch Nanite
    tessellation needs, when the manifest carries any displacement material."""
    if not _disp_mats():
        return None
    r = rs_parents.ensure_disp_parent(f"{ROOT}/Materials", _default_data_tex(), _default_kind_tex("objnormal"))
    if unreal.SystemLibrary.get_console_variable_int_value("r.Nanite.Tessellation") != 1:
        log("WARNING r.Nanite.Tessellation is not 1: displacement won't show")
    log("displacement parent", "rebuilt" if r["rebuilt"] else "current", r["version"], len(_disp_mats()), "materials")
    return r


def _ensure_decal():
    """M_RS_Decal (own version tag) and the master instance DECAL_ALL, when the manifest has a decal material. Every
    decal instance (mesh decals here, Decal Actors placed by hand) is a child of DECAL_ALL, so its Enable switch
    turns every decal off; Enable on one instance turns off only that one. The master is made once and never reset:
    its Enable and Opacity are the user's."""
    if not any(m["kind"] == "decal" for m in MAN["materials"]):
        return None
    r = rs_parents.ensure_decal_parent(f"{ROOT}/Materials", _default_data_tex())
    path = f"{ROOT}/Materials/Instances/{DECAL_ALL}"
    if not EAL.does_asset_exist(path):
        mi = AT.create_asset(DECAL_ALL, f"{ROOT}/Materials/Instances", unreal.MaterialInstanceConstant,
                             unreal.MaterialInstanceConstantFactoryNew())
        MEL.set_material_instance_parent(mi, unreal.load_asset(f"{ROOT}/Materials/{rs_parents.DECAL_NAME}"))
        MEL.set_material_instance_static_switch_parameter_value(mi, "Enable", True)
        MEL.update_material_instance(mi)
        EAL.save_loaded_asset(mi)
    log("decal parent", "rebuilt" if r["rebuilt"] else "current", r["version"])
    return r


def _step_instances(only_materials=None):
    _ensure_disp()
    _ensure_decal()
    parents = {k: (unreal.load_asset(f"{ROOT}/Materials/{v}") if EAL.does_asset_exist(f"{ROOT}/Materials/{v}")
                   else None) for k, v in PARENT.items()}
    parents.update({k: unreal.load_asset(v) for k, v in MARSO.items()})
    routes = {}
    S = MEL.set_material_instance_scalar_parameter_value
    V = lambda mi, n, c: MEL.set_material_instance_vector_parameter_value(mi, n, _lin(c))
    SW = MEL.set_material_instance_static_switch_parameter_value
    T = lambda mi, n, t: MEL.set_material_instance_texture_parameter_value(
        mi, n, unreal.load_asset(f"{ROOT}/Textures/{tex_asset_name(t)}"))

    def build_mi(m, name, bake=None):
        p, k = m["params"], m["kind"]
        if k == "decal":
            # mesh decal: a child of DECAL_ALL, so the master's Enable turns it off with the rest; its own Enable
            # (left unset here) turns off only this one
            routes[name] = ("rs_decal", f"decal (M_RS_Decal under {DECAL_ALL})")
            mi = make_mi(name, unreal.load_asset(f"{ROOT}/Materials/Instances/{DECAL_ALL}"))
            T(mi, "BaseTex", p["base_tex"])
            if isinstance(p.get("alpha_tex"), dict):
                T(mi, "AlphaTex", p["alpha_tex"])
            if isinstance(p.get("rough"), (int, float)):
                S(mi, "Roughness", p["rough"])
            MEL.update_material_instance(mi)
            EAL.save_loaded_asset(mi)
            return mi
        if not bake and _is_liquid(m):
            # coloured liquid: nearly opaque, glossy, in the darkened colour it shows through a glass in Cycles.
            # Opaque, not translucent: a two-sided translucent liquid sorts against itself (half of it lighter,
            # a jagged edge at its surface)
            bc = p["base"]
            routes[name] = ("rs", "coloured liquid as dark glossy opaque")
            mi = make_mi(name, parents["opaque"])
            V(mi, "BaseColor", [c * 0.2 for c in bc])
            S(mi, "RoughValue", 0.05)
            # two-sided for this instance only: liquid meshes often face inward, so one-sided culls their front
            ov = mi.get_editor_property("base_property_overrides")
            ov.set_editor_property("override_two_sided", True)
            ov.set_editor_property("two_sided", True)
            mi.set_editor_property("base_property_overrides", ov)
            MEL.update_material_instance(mi)
            EAL.save_loaded_asset(mi)
            return mi
        disp = (k == "opaque" and not bake and isinstance(p.get("disp_tex"), dict) and parents.get("opaque_disp"))
        route, why = marso_route(m, bake)
        routes[name] = (route or "rs", why)
        if route and parents.get(route):
            mi = make_mi(name, parents[route])
            T(mi, "BaseColor", p["base_tex"])
            T(mi, "Normal", p["normal_tex"])
            T(mi, "Roughness", p["rough_tex"])
            T(mi, "Metallic", p["metal_tex"])
            SW(mi, "UseORM", False)
            V(mi, "BaseColorTint", (1, 1, 1))
            S(mi, "RoughnessScale", 1.0)
            S(mi, "MetallicScale", 1.0)
            if isinstance(p.get("specular"), (int, float)):
                S(mi, "Specular", max(0.0, min(1.0, p["specular"])))
            if route == "marso_disp":
                T(mi, "Height", p["disp_tex"])
            MEL.update_material_instance(mi)
            _two_sided(mi, m)
            EAL.save_loaded_asset(mi)
            return mi
        mi = make_mi(name, parents["opaque_disp"] if disp else parents[k])
        uv_done = False
        if k == "emissive":
            V(mi, "BaseColor", (0, 0, 0))
            V(mi, "EmissiveColor", p.get("emissive_color", [1, 1, 1]))
            S(mi, "EmissiveStrength", p.get("emissive_strength", 1.0))
            if p.get("emissive_tex"):
                SW(mi, "UseEmisTex", True)
                T(mi, "EmisTex", p["emissive_tex"])
                _uv(mi, p["emissive_tex"])
        else:
            if p.get("base_tex"):
                t = p["base_tex"]
                SW(mi, "UseBaseTex", True)
                T(mi, "BaseTex", t)
                V(mi, "BaseMul", t.get("mul", [1, 1, 1]))
                V(mi, "BaseAdd", t.get("add", [0, 0, 0]))
                if t.get("hsv"):
                    h, s_, v_, f = t["hsv"]
                    S(mi, "Desaturate", (1 - s_) * f)
                    S(mi, "Value", 1 + (v_ - 1) * f)
                _uv(mi, t)
                uv_done = True
            V(mi, "BaseColor", p.get("base", [0.5, 0.5, 0.5]) if isinstance(p.get("base"), list) else p.get("base_color", [0.5] * 3))
            for key, prefix, swn, tp, cv in [("rough_tex", "Rough", "UseRoughTex", "RoughTex", "rough"),
                                             ("metal_tex", "Metal", "UseMetalTex", "MetalTex", "metal")]:
                if p.get(key):
                    _scalar_tex(mi, p[key], prefix, swn, tp)
                    if not uv_done:
                        _uv(mi, p[key])
                        uv_done = True
                v = p.get(cv)
                if isinstance(v, (int, float)):
                    S(mi, prefix + "Value", v)
            if p.get("normal_tex"):
                SW(mi, "UseNormalTex", True)
                T(mi, "NormalTex", p["normal_tex"])
                S(mi, "NormalStrength", min(1.0, p.get("normal_strength", 1.0)))
                if not uv_done:
                    _uv(mi, p["normal_tex"])
            if disp:
                # Marso height map: same UV layer and tiling as the other maps (one UV chain in the parent)
                T(mi, "DispTex", p["disp_tex"])
                S(mi, "DispDepth", p.get("disp_depth_cm", 2.0))
                S(mi, "DispMid", p.get("disp_mid", 0.5))
                if not uv_done:
                    _uv(mi, p["disp_tex"])
                    uv_done = True
            if isinstance(p.get("specular"), (int, float)):
                S(mi, "Specular", max(0.0, min(1.0, p["specular"])))
            if p.get("emissive_on"):
                V(mi, "EmissiveColor", p.get("emis", [1, 1, 1]) if isinstance(p.get("emis"), list) else [1, 1, 1])
                S(mi, "EmissiveStrength", p.get("emis_strength", 0.0))
                if p.get("emis_tex"):
                    SW(mi, "UseEmisTex", True)
                    T(mi, "EmisTex", p["emis_tex"])
            if k == "masked" and p.get("alpha_tex"):
                _scalar_tex(mi, p["alpha_tex"], "Alpha", None, "AlphaTex")
            if k == "glass":
                tw = p.get("transmission")
                S(mi, "Transmission", tw if isinstance(tw, (int, float)) else 1.0)
                # Unreal's translucency doesn't tint what's behind it the way Cycles' transmission does: coloured
                # glass needs far more opacity than clear glass to read its colour
                bc = p.get("base") if isinstance(p.get("base"), list) else [0.8, 0.8, 0.8]
                chroma = max(bc) - min(bc)
                S(mi, "OpacityGlass", 0.85 if chroma > 0.3 else (0.4 if chroma > 0.1 else 0.12))
            if k == "paper":
                if p.get("translucent_tex"):
                    SW(mi, "UsePaperTex", True)
                    T(mi, "PaperTex", p["translucent_tex"])
                else:
                    V(mi, "PaperColor", p.get("translucent_color", [1, 0.9, 0.8]))
                tm = p.get("translucent_mix")
                # the same value build_level.py sets (ue_lighting.json paper_transmission_scale): written unscaled
                # here, an `instances` run without a following `build_level.py lights` would blow lanterns out
                cal = os.path.join(ENV, "export", "ue", "ue_lighting.json")
                pts = json.load(open(cal, encoding="utf-8")).get("paper_transmission_scale", 1.0) if os.path.exists(cal) else 1.0
                S(mi, "PaperTransmission", (tm if isinstance(tm, (int, float)) else 0.5) * pts)
        if bake:
            # baked maps replace the traced ones; all share the bake UV layer at tiling 1
            f = bake["files"]
            ui = bake.get("uv_index", 0)
            for i in (1, 2, 3):
                SW(mi, f"UseUV{i}", ui == i)
            MEL.set_material_instance_vector_parameter_value(mi, "Tiling", unreal.LinearColor(1, 1, 0, 0))
            MEL.set_material_instance_vector_parameter_value(mi, "Offset", unreal.LinearColor(0, 0, 0, 0))
            if "base" in f:
                SW(mi, "UseBaseTex", True)
                T(mi, "BaseTex", {"path": f["base"], "role": "albedo"})
                V(mi, "BaseMul", [1, 1, 1])
                V(mi, "BaseAdd", [0, 0, 0])
                S(mi, "Desaturate", 0.0)
                S(mi, "Value", 1.0)
            for ch, prefix, swn, tp in [("rough", "Rough", "UseRoughTex", "RoughTex"),
                                        ("metal", "Metal", "UseMetalTex", "MetalTex")]:
                if ch in f:
                    _scalar_tex(mi, {"path": f[ch], "role": BAKE_ROLE[ch], "channel": "R", "srgb": False}, prefix, swn, tp)
            if "transm" in f and k == "glass":
                SW(mi, "UseTransmTex", True)
                T(mi, "TransmTex", {"path": f["transm"], "role": "roughness"})
                S(mi, "TransmPower", 8.0)   # a label at ~0.6 turns opaque, glass at ~0.98 stays clear
            if "normal" in f:
                SW(mi, "UseObjNormal", True)
                T(mi, "ObjNormalTex", {"path": f["normal"], "role": "objnormal"})
        _two_sided(mi, m)
        EAL.save_loaded_asset(mi)
        return mi

    n = 0
    for m in MAN["materials"]:
        if only_materials is not None and m["name"] not in only_materials:
            continue
        build_mi(m, m["ue_name"])
        n += 1
    by_name = {m["name"]: m for m in MAN["materials"]}
    nb = 0
    for i, b in enumerate(BAKES):
        m = by_name.get(b["material"])
        if m is None or (only_materials is not None and b["material"] not in only_materials):
            continue
        b["ue_variant"] = f"{m['ue_name'][:50]}__B{i:03d}"
        build_mi(m, b["ue_variant"], b)
        nb += 1
    log("instances", n, "bake variants", nb)
    # which parent each instance got, and why (export/ue/material_routes.json, merged across partial runs)
    rp = os.path.join(ENV, "export", "ue", "material_routes.json")
    old = json.load(open(rp, encoding="utf-8")) if os.path.exists(rp) else {}
    old.update({k: {"parent": v[0], "why": v[1]} for k, v in routes.items()})
    json.dump(old, open(rp, "w", encoding="utf-8"), indent=1, sort_keys=True)
    cnt = {}
    for v in routes.values():
        cnt[v[0]] = cnt.get(v[0], 0) + 1
    log("material routes", cnt)


def _default_clay():
    """Blender's default grey (0.8) for meshes with no Blender material (closure masses, for example)."""
    name = f"MI_{PREFIX}_default_clay"
    path = f"{ROOT}/Materials/Instances/{name}"
    if EAL.does_asset_exist(path):
        return unreal.load_asset(path)
    mi = make_mi(name, unreal.load_asset(f"{ROOT}/Materials/M_RS_Opaque"))
    MEL.set_material_instance_vector_parameter_value(mi, "BaseColor", unreal.LinearColor(0.8, 0.8, 0.8, 1))
    MEL.set_material_instance_scalar_parameter_value(mi, "RoughValue", 0.5)
    EAL.save_loaded_asset(mi)
    return mi


def step_assign(only_meshes=None):
    by = {}
    for m in MAN["materials"]:
        by[safe(m["name"], 200).lower()] = m["ue_name"]
    by_name = {m["name"]: m for m in MAN["materials"]}
    over = {}
    for i, bk in enumerate(BAKES):
        if bk["material"] in by_name:
            v = f"{by_name[bk['material']]['ue_name'][:50]}__B{i:03d}"
            over[(bk["sm"], safe(bk["material"], 200).lower())] = v
            # sheared objects get their own mesh asset; match their bake by Blender mesh data instead
            over[("data:" + bk["mesh"], safe(bk["material"], 200).lower())] = v
    missing, n, nv = [], 0, 0
    for mm in MAN["meshes"]:
        if only_meshes is not None and mm["name"] not in only_meshes:
            continue
        sm = unreal.load_asset(f"{ROOT}/Meshes/{mm['name']}")
        if sm is None:
            missing.append((mm["name"], "mesh"))
            continue
        for i, s in enumerate(sm.static_materials):
            slot = str(s.material_slot_name)
            key = safe(slot, 200).lower()
            ue = by.get(key)
            if ue is None:  # importer may append _skinN or trim; try prefix matches
                ue = next((v for k, v in by.items() if key.startswith(k) or k.startswith(key)), None)
            if ue is None and slot == "WorldGridMaterial" and not mm.get("materials"):
                sm.set_material(i, _default_clay())
                n += 1
                continue
            if ue is None:
                missing.append((mm["name"], slot))
                continue
            mname = next((m["name"] for m in MAN["materials"] if m["ue_name"] == ue), None)
            v = (over.get((mm["name"], safe(mname, 200).lower())) or
                 over.get(("data:" + mm.get("mesh_data", ""), safe(mname, 200).lower()))) if mname else None
            if v:
                ue = v
                nv += 1
            sm.set_material(i, unreal.load_asset(f"{ROOT}/Materials/Instances/{ue}"))
            n += 1
        EAL.save_loaded_asset(sm)
    log("assigned", n, "baked variants", nv, "missing", missing[:40], "n_missing", len(missing))


def step_nearclip():
    """Masked child instances (<mi>__NC) with UseDepthClip for the materials of objects that cross Blender's
    camera clip start (export/ue/nearclip.json, from scripts/nearclip_job.py). build_level puts them on those
    objects' components while ue_lighting.json near_clip is true."""
    path = os.path.join(ENV, "export", "ue", "nearclip.json")
    nc = json.load(open(path, encoding="utf-8"))
    names = {o["object"] for o in nc["objects"]}
    mesh_of = {i["blender"]: i["mesh"] for i in MAN["instances"]}
    done, n = set(), 0
    for obj in names:
        sm_name = mesh_of.get(obj)
        sm = unreal.load_asset(f"{ROOT}/Meshes/{sm_name}") if sm_name else None
        if sm is None:
            continue
        nan = sm.get_editor_property("nanite_settings")
        if nan.enabled:
            # the per-pixel depth mask misbehaves on Nanite (the clipped object can vanish): render these classic
            nan.enabled = False
            sm.set_editor_property("nanite_settings", nan)
            EAL.save_loaded_asset(sm)
            log("nanite off", sm_name)
        for s in sm.static_materials:
            mi = s.material_interface
            if mi is None or mi.get_name() in done:
                continue
            done.add(mi.get_name())
            root = mi
            while isinstance(root, unreal.MaterialInstance):
                root = root.get_editor_property("parent")
            if root.get_name() not in ("M_RS_Opaque", "M_RS_Masked"):
                continue
            name = mi.get_name()[:56] + "__NC"
            child = make_mi(name, mi)
            # overriding one static switch in a child resets the others to their defaults: copy the parent's
            for sw_name in ("UseUV1", "UseUV2", "UseUV3", "UseBaseTex", "UseRoughTex", "UseMetalTex", "UseNormalTex",
                            "UseObjNormal", "UseEmisTex"):
                MEL.set_material_instance_static_switch_parameter_value(
                    child, sw_name, MEL.get_material_instance_static_switch_parameter_value(mi, sw_name))
            MEL.set_material_instance_static_switch_parameter_value(child, "UseDepthClip", True)
            # Unreal's pixel depth runs about 4 % short of Blender's clip distance for the same geometry
            # (calibrated against a reference's cut edge)
            MEL.set_material_instance_scalar_parameter_value(child, "ClipDist", float(nc["clip_cm"]) * NEARCLIP_SCALE)
            ov = child.get_editor_property("base_property_overrides")
            ov.set_editor_property("override_blend_mode", True)
            ov.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED)
            # Blender renders the back faces a clip exposes; Unreal culls them and shows what is behind
            ov.set_editor_property("override_two_sided", True)
            ov.set_editor_property("two_sided", True)
            child.set_editor_property("base_property_overrides", ov)
            MEL.update_material_instance(child)
            EAL.save_loaded_asset(child)
            n += 1
    log("nearclip instances", n, "objects", len(names))


# ---- pilot: a handful of representative objects before the bulk import --------------------------------------
PILOT_PATH = os.path.join(ENV, "export", "ue", "pilot.json")


def step_pilot_select():
    """Pick one mesh per risk category, so a few close-ups catch what otherwise surfaces only after the bulk import
    (wrong bake layout, inverted normals on solidified sheets, glass sorting, bulbs shadowing their lights, tile UVs
    in the wrong layer...). The categories follow the material routes, material classes and light types THIS scene
    has (PIPELINE phase 9, rule 3); categories without a candidate are skipped. Writes export/ue/pilot.json."""
    mats = {m["name"]: m for m in MAN["materials"]}
    count = {}
    for i in MAN["instances"]:
        count[i["mesh"]] = count.get(i["mesh"], 0) + 1
    meshes = MAN["meshes"]
    by_kind = lambda m, kinds: [x for x in m.get("materials", []) if mats.get(x, {}).get("kind") in kinds]
    baked = {b["sm"]: b for b in BAKES}
    lights = [l["location_cm"] for l in MAN["lights"]]
    inst_locs = {}
    for i in MAN["instances"]:
        inst_locs.setdefault(i["mesh"], []).append(i["location_cm"])

    def near_light(name, r=15.0):
        return any(sum((a - b) ** 2 for a, b in zip(p, l)) ** 0.5 < r for p in inst_locs.get(name, []) for l in lights)

    def params(m):
        return [v for x in m.get("materials", []) for v in mats.get(x, {}).get("params", {}).values()]

    def box(m):
        return any(isinstance(v, dict) and v.get("uv_index") == 1 for v in params(m))

    def tiled(m):
        """A tileable at real scale (mapping tiling != 1) on a mesh with more than one UV layer: the tile layer must
        be first in Unreal."""
        return len(m.get("uv_layers") or []) > 1 and any(
            isinstance(v, dict) and (v.get("mapping") or {}).get("tiling", [1, 1]) != [1, 1] for v in params(m))

    rules = [
        ("tileable", "tileable surface on a modelled mesh (tile UV layer first, real-scale tiling)", tiled),
        ("generated", "generated mesh (scale, generator texture, normal map green channel)", lambda m: "_gen_" in m["name"]),
        ("baked", "mesh with a baked map (bake layout, variant material)", lambda m: m["name"] in baked),
        ("custom_shader", "material the shared parents can't rebuild (no principled BSDF / constant fallback)",
         lambda m: any(mats.get(x, {}).get("kind") == "constant_fallback" for x in m.get("materials", []))),
        ("baked_new_uv", "baked into a new UV layer (bake layout / UV channel)",
         lambda m: m["name"] in baked and baked[m["name"]].get("uv") == "UE_bake" and "base" in baked[m["name"]]["files"]),
        ("solidified", "flat sheet given thickness with a baked normal (inward normals)",
         lambda m: "SOLIDIFY" in m.get("modifiers", []) and m["name"] in baked and "normal" in baked[m["name"]]["files"]),
        ("box_mapped", "box-projected texture (UE_box layer)", lambda m: box(m) and m["name"] not in baked),
        ("glass", "translucent glass (sorting, opacity)",
         lambda m: by_kind(m, ("glass", "translucent")) and not any(_is_liquid(mats[x]) for x in m.get("materials", []) if x in mats)),
        ("liquid", "coloured liquid", lambda m: any(_is_liquid(mats[x]) for x in m.get("materials", []) if x in mats)),
        ("paper", "paper / lantern (light transmission)", lambda m: by_kind(m, ("paper",))),
        ("emissive_light", "emissive mesh around a light (self-shadowing)",
         lambda m: any(mats.get(x, {}).get("kind") == "emissive" or mats.get(x, {}).get("params", {}).get("emissive_on")
                       for x in m.get("materials", [])) and near_light(m["name"])),
        ("displaced", "displaced tileable (Nanite tessellation, joins and arrises)",
         lambda m: bool(set(m.get("materials", [])) & _disp_mats())),
        ("masked_card", "alpha card (masked, two-sided)", lambda m: by_kind(m, ("masked",))),
        ("decal", "mesh decal (deferred decal, classic mesh, master switch)", lambda m: by_kind(m, ("decal",))),
        ("breakup_folded", "tile whose breakup mask was folded to its mean (colour level vs Blender)",
         lambda m: any(isinstance(v, dict) and v.get("breakup") for v in params(m))),
        ("uv_offset", "tile with a mapping offset (a shifted copy): Offset parameter",
         lambda m: any(isinstance(v, dict) and any(abs(o) > 1e-4 for o in (v.get("mapping") or {}).get("offset", [0, 0]))
                       for v in params(m))),
        ("collection_instance", "part placed through a collection instance (transform chain)",
         lambda m: any(i.get("instance") != i.get("blender") for i in MAN["instances"] if i["mesh"] == m["name"])),
        ("dense", "densest mesh (Nanite)", lambda m: wants_nanite(m)),
    ]
    # rank by what the reference view shows: the nearest instance in front of cam_reference wins
    cam = MAN["camera"]
    cl, fw = cam["location_cm"], cam["x_axis"]

    def view_dist(name):
        best = 1e9
        for p in inst_locs.get(name, []):
            d = [a - b for a, b in zip(p, cl)]
            ahead = sum(a * b for a, b in zip(d, fw))
            if ahead > 50:                                   # in front, beyond 0.5 m
                best = min(best, sum(x * x for x in d) ** 0.5)
        return best

    picked, used = [], set()
    for cat, why, ok in rules:
        cands = [m for m in meshes if m["name"] not in used and ok(m)]
        if not cands and cat == "box_mapped":                # every box-mapped mesh baked: take a baked one
            cands = [m for m in meshes if m["name"] not in used and box(m)]
        if not cands:
            log("pilot: no candidate for", cat)
            continue
        if cat == "dense":   # densest among what's within 6 m in front
            near = [m for m in cands if view_dist(m["name"]) < 600] or cands
            m = max(near, key=lambda m: m.get("faces") or 0)
        else:
            m = min(cands, key=lambda m: view_dist(m["name"]))
        used.add(m["name"])
        picked.append({"category": cat, "why": why, "mesh": m["name"], "materials": m.get("materials", [])})
    light_types = sorted({l["type"] for l in MAN["lights"] if not l.get("helper")})
    json.dump({"pilot": picked, "light_types": light_types,
               "note": "the pilot level carries every exported light; check each light type reads right"},
              open(PILOT_PATH, "w", encoding="utf-8"), indent=1)
    log("pilot", [(p["category"], p["mesh"]) for p in picked], "light types", light_types)


def step_pilot_import():
    """Import only the pilot meshes, their textures (traced + baked), parents (if not current), their instances and
    slots. Nanite is built as normal here so the pilot shows the final look."""
    pil = json.load(open(PILOT_PATH, encoding="utf-8"))["pilot"]
    names = {p["mesh"] for p in pil}
    matset = {x for p in pil for x in p["materials"]}
    tex = set()
    for m in MAN["materials"]:
        if m["name"] in matset:
            tex |= {tex_asset_name(t) for _, t in tex_slots(m)}
    for b in BAKES:
        if b["material"] in matset:
            tex |= {tex_asset_name({"path": f, "role": BAKE_ROLE[ch]}) for ch, f in b["files"].items()}
    step_textures(0, 100000, only=tex)
    step_meshes(0, 100000, only=names)
    r = rs_parents.ensure_parents(f"{ROOT}/Materials", _default_data_tex(), _default_kind_tex("objnormal"))
    log("parents", "rebuilt" if r["rebuilt"] else "current", r["version"])
    step_instances(only_materials=matset)
    step_assign(only_meshes=names)


def step_sync(names):
    """Partial sync after export_ue.update_assets() / add_assets(): import again only the named meshes, the
    textures of their materials that aren't in the project yet, their instances and their slots. Parents are
    checked, not rebuilt unless their version changed. Reports each mesh's slots so a slot that kept an old name
    shows up."""
    names = set(names)
    # record the user's level edits before the sync changes actor materials, and re-baseline afterwards; otherwise
    # the next build_level.py takes the sync's own material changes for user edits
    edits_found = user_edits.collect_level(ENV, LEVEL_TAG)
    log("sync user edits recorded first", len(edits_found.get("deleted", [])), len(edits_found.get("changed", {})))
    known = {m["name"] for m in MAN["meshes"]}
    if names - known:
        raise RuntimeError(f"not in the manifest: {sorted(names - known)}")
    matset = {x for m in MAN["meshes"] if m["name"] in names for x in m.get("materials", [])}
    tex = set()
    for m in MAN["materials"]:
        if m["name"] in matset:
            tex |= {tex_asset_name(t) for _, t in tex_slots(m)}
    for b in BAKES:
        if b["material"] in matset and b["sm"] in names:
            tex |= {tex_asset_name({"path": f, "role": BAKE_ROLE[ch]}) for ch, f in b["files"].items()}
    new = {n for n in tex if not EAL.does_asset_exist(f"{ROOT}/Textures/{n}")}
    step_textures(0, 100000, only=new)
    step_meshes(0, 100000, only=names)
    r = rs_parents.ensure_parents(f"{ROOT}/Materials", _default_data_tex(), _default_kind_tex("objnormal"))
    log("parents", "rebuilt" if r["rebuilt"] else "current", r["version"])
    # A reimport over an existing mesh doesn't reliably rename its slots when the FBX material changed: it either
    # keeps the old slot (and so the old instance) or adds the new one behind it. For one-material meshes, make
    # the slot list exactly the manifest's material; others are renamed only when the change is unambiguous.
    SMS = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
    for m in MAN["meshes"]:
        if m["name"] not in names:
            continue
        sm = unreal.load_asset(f"{ROOT}/Meshes/{m['name']}")
        want = m.get("materials", [])
        have = [str(s.material_slot_name) for s in sm.static_materials]
        if [safe(x, 200).lower() for x in have] == [safe(x, 200).lower() for x in want]:
            continue
        if len(want) == 1 and sm.get_num_sections(0) == 1:
            # keep the slot the section uses (its imported name is read-only) and give it the manifest's name
            slot = list(sm.static_materials)[SMS.get_lod_material_slot(sm, 0, 0)]
            slot.set_editor_property("material_slot_name", want[0])
            sm.set_editor_property("static_materials", [slot])
            SMS.set_lod_material_slot(sm, 0, 0, 0)
            EAL.save_loaded_asset(sm)
            log("sync slots reset", m["name"], have, "->", want)
        else:
            # a multi-material mesh whose one changed material kept its old slot: when exactly one slot name is not
            # in the manifest and exactly one manifest material has no slot, that slot is renamed to it; assign then
            # puts the right instance on it. Anything less clear is reported, not guessed.
            norm = lambda x: safe(x, 200).lower()
            extra = [i for i, h in enumerate(have) if norm(h) not in {norm(w) for w in want}]
            missing = [w for w in want if norm(w) not in {norm(h) for h in have}]
            if len(extra) == 1 and len(missing) == 1:
                slots = list(sm.static_materials)
                slots[extra[0]].set_editor_property("material_slot_name", missing[0])
                sm.set_editor_property("static_materials", slots)
                EAL.save_loaded_asset(sm)
                log("sync slot renamed", m["name"], have[extra[0]], "->", missing[0])
            else:
                log("sync slots DIFFER (not reset: several materials)", m["name"], have, "want", want)
    if not r["rebuilt"]:
        step_instances(only_materials=matset)
        step_assign(only_meshes=names)
    else:
        step_instances()
        step_assign()
    step_object_materials(baseline=False)    # recorded above, snapshot below
    log("sync level snapshot", user_edits.snapshot_level(ENV, LEVEL_TAG))
    _unsaved([f"{ROOT}/Meshes/{n}" for n in sorted(names)]
             + [f"{ROOT}/Materials/Instances/{m['ue_name']}" for m in MAN["materials"] if m["name"] in matset])
    for n in sorted(names):
        sm = unreal.load_asset(f"{ROOT}/Meshes/{n}")
        log("sync", n, "uv channels", SMS.get_num_uv_channels(sm, 0), "section 0 -> slot", SMS.get_lod_material_slot(sm, 0, 0),
            [(str(s.material_slot_name), s.material_interface.get_name() if s.material_interface else None)
             for s in sm.static_materials])


def step_zoo():
    """⚙ asset_zoo on: ue/zoo.py places whatever export/ue/zoo_assets.json lists and the zoo doesn't show yet (it
    never moves or removes anything)."""
    if not ASSET_ZOO:
        log("zoo: asset_zoo is off (brief.md Settings overrides; default off): nothing placed")
        return
    zoo = cfg.module("zoo", os.path.join(HERE, "zoo.py"))
    r = zoo.update()
    log("zoo", {k: v for k, v in r.items() if k != "placed_ids"})


def main(argv):
    step = argv[1] if len(argv) > 1 else "count"
    a = int(argv[2]) if len(argv) > 2 and argv[2].isdigit() else 0
    b = int(argv[3]) if len(argv) > 3 and argv[3].isdigit() else 100000
    baked_uv = {bk["sm"] for bk in BAKES if bk.get("uv") == "UE_bake"}
    uvbake_tex = {tex_asset_name({"path": f, "role": BAKE_ROLE[ch]}) for bk in BAKES if bk.get("uv") == "UE_bake"
                  for ch, f in bk["files"].items()}
    flags = set(argv[2:])
    if step in ("sync", "sync_file", "zoo", "object_materials"):
        # these record and re-baseline the user's level edits and add to the asset zoo: the main level only
        level_guard.require(what=f"build_assets.py {step}")
    steps = {
        "textures": lambda: step_textures(a, b), "meshes": lambda: step_meshes(a, b, defer="defer" in flags),
        "parents": lambda: step_parents(force="force" in flags, stamp="stamp" in flags),
        "finish_builds": step_finish_builds,
        "pilot_select": step_pilot_select, "pilot_import": step_pilot_import,
        "new_textures": lambda: step_textures(a, b, only_new=True),
        "nearclip": step_nearclip,
        "uvbake_textures": lambda: step_textures(a, b, only=uvbake_tex),
        # every texture whose asset name contains the text (a changed texture: a sync imports only new ones)
        "textures_like": lambda: step_textures(0, 100000, only={n for n, _ in all_textures() if argv[2] in n}),
        "bake_meshes": lambda: step_meshes(a, b, only=baked_uv),
        "new_meshes": lambda: step_meshes(0, 100000, only={m["name"] for m in MAN["meshes"]
                                                           if m.get("world") or not EAL.does_asset_exist(f"{ROOT}/Meshes/{m['name']}")}),
        "instances": step_instances, "assign": step_assign, "object_materials": step_object_materials,
        "sync": lambda: step_sync(argv[2].split(",")),
        "sync_file": lambda: step_sync(json.load(open(os.path.join(ENV, argv[2]), encoding="utf-8"))
                                       + [m["name"] for m in MAN["meshes"] if not EAL.does_asset_exist(f"{ROOT}/Meshes/{m['name']}")]),
        "count": lambda: log("textures", len(all_textures()), "meshes", len(MAN["meshes"])),
        "full_fallback": lambda: _full_fallback([m["name"] for m in MAN["meshes"]]),
        "zoo": lambda: None,
    }
    if step not in steps:
        raise RuntimeError(f"unknown step {step!r}; one of {sorted(steps)}")
    steps[step]()
    if step in ("sync", "sync_file", "new_meshes", "zoo"):
        # every new asset also goes into the asset zoo (⚙ asset_zoo on)
        step_zoo()
    with open(os.path.join(ENV, "export", "ue", "build_assets.log"), "a", encoding="utf-8") as f:
        f.write("\n".join(OUT) + "\n")


main(sys.argv)
