"""This environment -> Unreal: the asset zoo (⚙ asset_zoo: on in brief.md). Runs INSIDE the Unreal Editor, on the
main level:
    python sensei/scripts/unreal/ue_py.py file environments/<env-id>/scripts/ue/zoo.py [readd <id,id>]
and on its own (zoo.update()) after build_assets.py sync / sync_file / new_meshes / zoo and replace_actors.py.

The zoo is a floor out of the reference camera's view with one copy of every asset, for the user to copy assets
from and place by hand; every new asset is added to it.

What it does
  - reads export/ue/zoo_assets.json (scripts/export_ue.py zoo_list(): one entry per asset, its parts relative to
    the asset's own frame, in Unreal cm) and export/ue/zoo.json (what the zoo already shows)
  - on the first run picks the zoo's place and stores it in zoo.json (`frame`): behind cam_reference, along the
    world axis closest to the camera's backward direction, starting ZOO_GAP beyond the farthest instance and the
    camera on that side, floor top at Z 0. Edit `frame` in zoo.json before the first run to put it elsewhere.
  - lays every entry it doesn't show yet onto that floor: one column per category (Props, Generated, Foliage, one
    per kit, Other), rows packed left to right as seen from the scene, each asset turned to show its front
    (Blender -Y) to the scene, standing on the floor; a sign at the head of each column
  - a multi-part asset is one locked actor group (click selects all of it, Alt-drag copies all of it)
  - each part copies the shadow and lighting-channel settings of its own actor in the scene, so a copy behaves the
    same out there; materials are the mesh's own
  - a column that grows past its floor gets another floor piece; a new category gets a new column
Strictly additive: it never moves, changes or deletes a zoo actor, a floor or a sign (the user takes copies from it
and may rearrange it), and an asset the user deleted from the zoo is not put back (zoo.json remembers it was placed;
`zoo.py readd <id,id>` puts named ones back). Zoo actors carry the tag rs_zoo, never the builder tag rs_built, so
build_level.py and user_edits.py leave them alone; an rs_zoo-tagged actor the state doesn't know (the user's
Alt-drag copy, out in the scene) loses rs_zoo, so it is plainly the user's. Retired assets stay in the zoo and are
listed. The level is not saved: the user saves it.
"""
import importlib.util
import json
import math
import os
import sys

import unreal

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = os.path.dirname(os.path.dirname(HERE))


def _module(name, path):
    """Load by path: Unreal's Python keeps modules between runs, possibly another environment's copy of the name."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


cfg = sys.modules.get("env_config") if getattr(sys.modules.get("env_config"), "ENV", None) == ENV else \
    _module("env_config", os.path.join(ENV, "scripts", "env_config.py"))
level_guard = cfg.module("level_guard", os.path.join(HERE, "level_guard.py"))
ROOT = cfg.content_root()
ZOO_TAG = "rs_zoo"
BUILDER_TAG = "rs_built"
FOLDER = "AssetZoo"
LIST = os.path.join(ENV, "export", "ue", "zoo_assets.json")
STATE = os.path.join(ENV, "export", "ue", "zoo.json")
MANIFEST = os.path.join(ENV, "export", "ue", "manifest.json")
# Placement (cm), in the zoo's own frame: +Y points away from the scene (behind the camera), columns run towards -X
# (left to right as seen from the scene). update() maps it into the world with the stored frame.
ZOO_GAP = 2400.0           # beyond the farthest instance / the camera: clear of the set and of most cast shadows
MARGIN = 200.0             # floor border around a column's assets
GAP = 150.0                # between assets in a row and between rows
TARGET_DEPTH = 3000.0      # a column's width is chosen so its assets fill about this depth
FIRST = ["Props", "Generated", "Foliage"]      # then one column per kit (alphabetical), then Other

EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
ML = unreal.MathLibrary
OUT = []
FRAME = {}


def log(*a):
    OUT.append(" ".join(str(x) for x in a))
    print(*a)


def _v(v):
    return unreal.Vector(*v)


def _order(col):
    if col in FIRST:
        return (0, FIRST.index(col), "")
    if col == "Other":
        return (2, 0, "")
    return (1, 0, col)


def _sign_text(col):
    return col[:-3] + " kit" if col.endswith("Kit") and col != "Kit" else col


def _xf(p):
    return unreal.Transform(location=_v(p["location_cm"]), rotation=ML.make_rot_from_xz(_v(p["x_axis"]), _v(p["z_axis"])),
                            scale=_v(p["scale"]))


def _turned(bounds):
    """The entry's bounds after the 180 degree turn (x, y -> -x, -y)."""
    (lx, ly, lz), (hx, hy, hz) = bounds
    return (-hx, -hy, lz), (-lx, -ly, hz)


# ---- the zoo's frame --------------------------------------------------------------------------------------------
def _new_frame():
    """Behind cam_reference: the world axis (+-X / +-Y) closest to the camera's backward direction becomes the zoo's
    +Y; yaw turns the zoo's frame onto it (0: +Y, -90: +X, 180: -Y, 90: -X). y0 starts ZOO_GAP beyond the farthest
    instance and the camera along that axis; x_start is the scene's extent on the zoo's +X side."""
    man = json.load(open(MANIFEST, encoding="utf-8"))
    cam = man["camera"]
    bx, by = -cam["x_axis"][0], -cam["x_axis"][1]          # backward, in the ground plane
    yaw = {(0, 1): 0, (1, 0): -90, (0, -1): 180, (-1, 0): 90}[
        max(((0, 1), (1, 0), (0, -1), (-1, 0)), key=lambda a: a[0] * bx + a[1] * by)]
    pts = [i["location_cm"] for i in man["instances"]] + [cam["location_cm"]]
    loc = [_to_local(p[0], p[1], yaw) for p in pts]
    return {"yaw": yaw, "y0": round(max(q[1] for q in loc) + ZOO_GAP, 1),
            "x_start": round(max(q[0] for q in loc), 1), "z0": 0.0}


def _to_local(x, y, yaw):
    t = math.radians(yaw)
    c, s = math.cos(t), math.sin(t)
    return (x * c + y * s, -x * s + y * c)


def _world(lx, ly, z):
    t = math.radians(FRAME["yaw"])
    c, s = math.cos(t), math.sin(t)
    return unreal.Vector(lx * c - ly * s, lx * s + ly * c, FRAME.get("z0", 0.0) + z)


def _rot(yaw_local):
    return unreal.Rotator(roll=0.0, pitch=0.0, yaw=yaw_local + FRAME["yaw"])


# ---- state ------------------------------------------------------------------------------------------------------
def _load_state():
    if os.path.exists(STATE):
        st = json.load(open(STATE, encoding="utf-8"))
    else:
        st = {"map": level_guard.main_level(), "columns": {}, "floors": [], "signs": [], "placed": {}}
    if not st.get("frame"):
        st["frame"] = _new_frame()
        log("zoo frame", st["frame"])
    FRAME.clear()
    FRAME.update(st["frame"])
    return st


def _save_state(st):
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=1)


def _floor(st, col, y_from, y_to):
    c = st["columns"][col]
    xc = c["x_hi"] - c["width"] / 2
    cube = unreal.load_asset("/Engine/BasicShapes/Cube")
    a = EAS.spawn_actor_from_object(cube, _world(xc, (y_from + y_to) / 2, -5.0), _rot(0))
    a.set_actor_scale3d(unreal.Vector(c["width"] / 100.0, (y_to - y_from) / 100.0, 0.1))
    a.static_mesh_component.set_material(0, unreal.load_asset("/Engine/EngineMaterials/WorldGridMaterial"))
    a.static_mesh_component.set_editor_property("mobility", unreal.ComponentMobility.STATIC)
    label = f"zoo_floor_{col}_{len([f for f in st['floors'] if f['column'] == col]) + 1:02d}"
    a.set_actor_label(label)
    a.set_folder_path(FOLDER)
    a.tags = [ZOO_TAG]
    st["floors"].append({"label": label, "column": col, "y_from": round(y_from, 1), "y_to": round(y_to, 1)})
    c["floor_to"] = y_to


def _sign(st, col):
    c = st["columns"][col]
    a = EAS.spawn_actor_from_class(unreal.TextRenderActor, _world(c["x_hi"] - c["width"] / 2, c["y0"] - MARGIN + 20, 2.0),
                                   _rot(-90))           # read from the scene side
    t = a.text_render
    t.set_text(_sign_text(col))
    t.set_editor_property("world_size", 90.0)
    t.set_editor_property("horizontal_alignment", unreal.HorizTextAligment.EHTA_CENTER)
    t.set_editor_property("vertical_alignment", unreal.VerticalTextAligment.EVRTA_TEXT_BOTTOM)
    t.set_editor_property("text_render_color", unreal.Color(r=235, g=235, b=235, a=255))
    label = f"zoo_sign_{col}"
    a.set_actor_label(label)
    a.set_folder_path(FOLDER)
    a.tags = [ZOO_TAG]
    st["signs"].append(label)


def _new_column(st, col, entries):
    widest = max([_w(e) for e in entries] + [300.0])
    area = sum((_w(e) + GAP) * (_d(e) + GAP) for e in entries)
    width = max(widest + 2 * MARGIN, min(4000.0, area / TARGET_DEPTH + 2 * MARGIN))
    x_hi = min([c["x_hi"] - c["width"] for c in st["columns"].values()] + [FRAME["x_start"]])
    y0 = FRAME["y0"]
    st["columns"][col] = {"x_hi": round(x_hi, 1), "width": round(width, 1), "y0": y0,
                          "row_y": y0, "row_x": round(x_hi - MARGIN, 1), "row_depth": 0.0, "floor_to": None}
    log("zoo column", col, "x", round(x_hi - width), "to", round(x_hi), "width", round(width))


def _mesh_path(p):
    return f"{ROOT}/Meshes/{p['mesh']}"


def _w(e):
    lo, hi = e["bounds_cm"]
    return hi[0] - lo[0]


def _d(e):
    lo, hi = e["bounds_cm"]
    return hi[1] - lo[1]


def _slot(st, col, e):
    """Next free spot in the column for entry e: returns the asset frame's location in the zoo's frame (cm)."""
    c = st["columns"][col]
    (lx, ly, lz), (hx, hy, hz) = _turned(e["bounds_cm"])
    w, d = hx - lx, hy - ly
    x_lo = c["x_hi"] - c["width"] + MARGIN
    if c["row_depth"] > 0 and c["row_x"] - w < x_lo:
        c["row_y"] += c["row_depth"] + GAP
        c["row_x"] = c["x_hi"] - MARGIN
        c["row_depth"] = 0.0
    if c["row_x"] - w < x_lo:
        log("zoo WARNING", e["id"], "is wider than its column", col, round(w), "cm")
    loc = (c["row_x"] - hx, c["row_y"] - ly, -lz)
    c["row_x"] -= w + GAP
    c["row_depth"] = max(c["row_depth"], d)
    return loc


def _template(label_index, mesh_index, part):
    """The scene actor of this part (its own label, else any builder actor of the same mesh)."""
    a = label_index.get(part["rep"])
    if a is not None:
        return a
    return mesh_index.get(part["mesh"])


def _copy_settings(c, src):
    c.set_editor_property("mobility", unreal.ComponentMobility.STATIC)
    if src is None:
        return
    s = src.static_mesh_component
    for p in ("cast_shadow", "cast_hidden_shadow", "lighting_channels", "translucency_sort_priority"):
        c.set_editor_property(p, s.get_editor_property(p))


def _place(e, col, st, label_index, mesh_index, taken):
    loc = _slot(st, col, e)
    frame = unreal.Transform(location=_world(*loc), rotation=_rot(180), scale=unreal.Vector(1, 1, 1))
    made = []
    for p in e["parts"]:
        sm = unreal.load_asset(_mesh_path(p))
        t = ML.compose_transforms(_xf(p), frame)
        a = EAS.spawn_actor_from_object(sm, t.translation, t.rotation.rotator())
        a.set_actor_transform(t, False, True)
        base = f"zoo_{e['id']}" if len(e["parts"]) == 1 else f"zoo_{e['id']}__{p['mesh'][3:]}"
        label, n = base, 2
        while label in taken:
            label, n = f"{base}_{n}", n + 1
        taken.add(label)
        a.set_actor_label(label)
        a.set_folder_path(f"{FOLDER}/{col}")
        a.tags = [ZOO_TAG]
        _copy_settings(a.static_mesh_component, _template(label_index, mesh_index, p))
        made.append(a)
    group = None
    if len(made) > 1:
        g = unreal.ActorGroupingUtils.get()
        ga = g.group_actors(made)
        if ga is not None:
            EAS.set_selected_level_actors(made)
            g.lock_selected_groups()
            EAS.clear_actor_selection_set()
            group = f"zoo_{e['id']}"
            ga.set_actor_label(group)
            ga.set_folder_path(f"{FOLDER}/{col}")
            ga.tags = [ZOO_TAG]
        else:
            log("zoo WARNING", e["id"], "could not be grouped (actor grouping off in the editor?)")
    return {"labels": [a.get_actor_label() for a in made], "meshes": [p["mesh"] for p in e["parts"]],
            "group": group, "category": col, "frame": [round(v, 1) for v in loc]}


def update(readd=()):
    main = level_guard.main_level()
    cur = level_guard.open_level()
    if cur != main:          # exact: a level whose name merely starts like the main one is not it
        log("zoo: skipped, the open level is", cur, "not", main)
        return {"skipped": True}
    if not os.path.exists(LIST):
        log("zoo: skipped, no export/ue/zoo_assets.json (run export_ue.write_manifest() or zoo_list() in Blender)")
        return {"skipped": True}
    lst = json.load(open(LIST, encoding="utf-8"))["entries"]
    st = _load_state()
    for rid in readd:
        st["placed"].pop(rid, None)
    known = {lab for r in st["placed"].values() for lab in r["labels"]} | \
            {r["group"] for r in st["placed"].values() if r.get("group")} | \
            {f["label"] for f in st["floors"]} | set(st["signs"])
    label_index, mesh_index, taken, adopted = {}, {}, set(), []
    for a in EAS.get_all_level_actors():
        lab = a.get_actor_label()
        taken.add(lab)
        tags = [str(t) for t in a.tags]
        if ZOO_TAG in tags and lab not in known:
            a.tags = [t for t in a.tags if str(t) != ZOO_TAG]          # the user's copy of a zoo asset
            adopted.append(lab)
        if BUILDER_TAG in tags and isinstance(a, unreal.StaticMeshActor):
            label_index[lab] = a
            sm = a.static_mesh_component.static_mesh
            if sm is not None:
                mesh_index.setdefault(sm.get_name(), a)
    todo, missing, grown = [], [], []
    for e in lst:
        rec = st["placed"].get(e["id"])
        if rec is None:
            todo.append(e)
        elif set(p["mesh"] for p in e["parts"]) - set(rec["meshes"]):
            grown.append(e["id"])
    gone = sorted(set(st["placed"]) - {e["id"] for e in lst})
    by_col = {}
    for e in todo:
        if not all(unreal.EditorAssetLibrary.does_asset_exist(_mesh_path(p)) for p in e["parts"]):
            missing.append(e["id"])
            continue
        by_col.setdefault(e.get("category") or "Other", []).append(e)
    placed = []
    try:
        _lay_out(st, by_col, placed, label_index, mesh_index, taken)
    finally:
        _save_state(st)                 # what was spawned is recorded even if a later column fails
    res = {"placed": len(placed), "placed_ids": placed[:20], "not_imported": missing, "adopted_copies": adopted,
           "changed_not_updated": grown, "retired_still_in_zoo": gone, "total_in_zoo": len(st["placed"])}
    log("zoo", res)
    with open(os.path.join(ENV, "export", "ue", "build_level.log"), "a", encoding="utf-8") as f:
        f.write("zoo: " + json.dumps(res) + "\n")
    return res


def _lay_out(st, by_col, placed, label_index, mesh_index, taken):
    for col in sorted(by_col, key=_order):
        es = by_col[col]
        fresh = col not in st["columns"]
        if fresh:
            _new_column(st, col, es)
        for e in es:
            st["placed"][e["id"]] = _place(e, col, st, label_index, mesh_index, taken)
            placed.append(e["id"])
        c = st["columns"][col]
        end = c["row_y"] + c["row_depth"] + MARGIN
        if fresh or c["floor_to"] is None:
            _floor(st, col, c["y0"] - MARGIN - 150, end)
            _sign(st, col)
        elif end > c["floor_to"]:
            _floor(st, col, c["floor_to"], end)


if os.path.basename(sys.argv[0] if sys.argv else "") == "zoo.py":
    if cfg.setting("asset_zoo", "off") != "on":
        log("zoo: asset_zoo is off (brief.md Settings overrides; default off): nothing placed")
    else:
        update(readd=sys.argv[2].split(",") if len(sys.argv) > 2 and sys.argv[1] == "readd" else ())
