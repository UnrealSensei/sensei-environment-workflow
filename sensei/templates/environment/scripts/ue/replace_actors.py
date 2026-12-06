"""This environment -> Unreal: swap a few builder actors for new ones without rebuilding the level. Runs INSIDE the
Unreal Editor (after build_assets.py sync has imported the new meshes):
    python sensei/scripts/unreal/ue_py.py file environments/<env-id>/scripts/ue/replace_actors.py <old,old> <new,new> [user_asked] [keep]
(with `level_layout: user` in brief.md it runs only with user_asked, for a swap the user asked for)

  old   labels of the builder actors that go (the first is the anchor)
  new   instance names from export/ue/manifest.json (export_ue.add_assets wrote them)
  keep  the old actors stay; the new ones are placed beside the anchor as they sit beside it in Blender: the
        anchor's CURRENT transform x (its manifest transform inverted x the new one's). For a part split off an
        asset whose actor stays, so any move or lift the anchor has in Unreal carries over exactly.

Why a separate script: build_level.py has no partial mode; a full build clears and respawns every builder actor and
re-applies lighting, while the user may be lighting and arranging the level by hand (their edits win,
sensei/scripts/unreal/user_edits.py). So:
  1. user_edits.collect_level first, so the user's own changes since the last build are recorded as theirs
  2. if the user moved the anchor, the new actors take the same move (anchor's current transform x its transform in
     the last snapshot, inverted); otherwise they sit where Blender has them
  3. the new actors copy the anchor's mobility, lighting channels, shadow casting and hidden state, get the builder
     tag, label and folder, like build_level.place_meshes
  4. the old actors are destroyed, then user_edits.snapshot_level re-baselines (the swap is the builder's, not a user
     deletion or addition)
The level is not saved: the user saves it (their lighting edits are in the same level).
Afterwards, with ⚙ asset_zoo on, zoo.update() puts any asset the zoo doesn't show yet onto the zoo floor (ue/zoo.py).
"""
import importlib
import importlib.util
import json
import os
import sys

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
import user_edits  # noqa: E402
importlib.reload(user_edits)

ROOT = cfg.content_root()
TAG = "rs_built"
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
ML = unreal.MathLibrary
MAN = json.load(open(os.path.join(ENV, "export", "ue", "manifest.json"), encoding="utf-8"))
OUT = []


def log(*a):
    OUT.append(" ".join(str(x) for x in a))
    print(*a)


def vec(v):
    return unreal.Vector(*v)


def _snap_transform(entry):
    loc = vec(entry["location"])
    r = entry["rotation"]                       # user_edits._ser: [roll, pitch, yaw]
    rot = unreal.Rotator(roll=r[0], pitch=r[1], yaw=r[2])
    return unreal.Transform(location=loc, rotation=rot, scale=vec(entry["scale"]))


def replace(old_labels, new_names):
    level_guard.require(what="replace_actors.py")
    level_guard.require_user_asked("replace_actors.py", sys.argv)   # level_layout: user
    found = user_edits.collect_level(ENV, TAG)
    log("user edits recorded first", {k: (len(v) if isinstance(v, (list, dict)) else v) for k, v in found.items()})
    acts = {a.get_actor_label(): a for a in EAS.get_all_level_actors() if TAG in [str(t) for t in a.tags]}
    olds = [acts[n] for n in old_labels if n in acts]
    if not olds:
        raise RuntimeError(f"none of {old_labels} is a builder actor in the open level (deleted or adopted by the "
                           "user?): place the new actors by hand or ask the user")
    anchor = olds[0]
    sp = os.path.join(ENV, "export", "ue", "level_state.json")
    state = json.load(open(sp, encoding="utf-8")) if os.path.exists(sp) else {}
    delta = None
    if anchor.get_actor_label() in state:
        snap = _snap_transform(state[anchor.get_actor_label()])
        cur = anchor.get_actor_transform()
        delta = ML.compose_transforms(ML.invert_transform(snap), cur)
        moved = (cur.translation - snap.translation).length() > 0.5
        log("anchor", anchor.get_actor_label(), "moved by the user" if moved else "where the builder put it")
    src = anchor.static_mesh_component
    inst = {i["name"]: i for i in MAN["instances"]}

    def man_t(i):
        return unreal.Transform(location=vec(i["location_cm"]), rotation=ML.make_rot_from_xz(vec(i["x_axis"]), vec(i["z_axis"])),
                                scale=vec(i["scale"]))
    keep = "keep" in sys.argv
    if keep:
        a_inst = inst.get(anchor.get_actor_label())
        if a_inst is None:
            raise RuntimeError(f"keep: {anchor.get_actor_label()} is not an instance in export/ue/manifest.json")
        to_anchor = ML.invert_transform(man_t(a_inst))
    made = []
    for n in new_names:
        if n not in inst:
            raise RuntimeError(f"{n} is not an instance in export/ue/manifest.json (run export_ue.add_assets first)")
        i = inst[n]
        sm = unreal.load_asset(f"{ROOT}/Meshes/{i['mesh']}")
        if sm is None:
            raise RuntimeError(f"{i['mesh']} is not imported: run build_assets.py sync first")
        t = man_t(i)
        if keep:
            t = ML.compose_transforms(ML.compose_transforms(t, to_anchor), anchor.get_actor_transform())
        elif delta is not None:
            t = ML.compose_transforms(t, delta)
        a = EAS.spawn_actor_from_object(sm, t.translation, t.rotation.rotator())
        a.set_actor_transform(t, False, True)
        a.set_actor_label(n)
        a.set_folder_path(str(anchor.get_folder_path()) or "Level/Meshes")
        a.tags = list(a.tags) + [TAG]
        c = a.static_mesh_component
        c.set_editor_property("mobility", src.get_editor_property("mobility"))
        c.set_editor_property("lighting_channels", src.get_editor_property("lighting_channels"))
        c.set_editor_property("cast_shadow", src.get_editor_property("cast_shadow"))
        c.set_editor_property("cast_hidden_shadow", src.get_editor_property("cast_hidden_shadow"))
        a.set_actor_hidden_in_game(anchor.get_editor_property("hidden"))
        made.append(n)
    gone = []
    for a in ([] if keep else olds):
        gone.append(a.get_actor_label())
        EAS.destroy_actor(a)
    log("kept" if keep else "replaced", gone or [anchor.get_actor_label()], "and placed" if keep else "with", made)
    log("level snapshot", user_edits.snapshot_level(ENV, TAG))


replace(sys.argv[1].split(","), sys.argv[2].split(","))
if cfg.setting("asset_zoo", "off") == "on":
    # a new asset also goes into the asset zoo (a no-op when build_assets.py sync already placed it)
    zoo = cfg.module("zoo", os.path.join(HERE, "zoo.py"))
    log("zoo", {k: v for k, v in zoo.update().items() if k != "placed_ids"})
with open(os.path.join(ENV, "export", "ue", "build_level.log"), "a", encoding="utf-8") as f:
    f.write("replace_actors: " + " | ".join(OUT) + "\n")
