"""Close-up and low-angle check cameras in the main level (look where the reference view hides flaws). Runs INSIDE
the Unreal Editor:
    python sensei/scripts/unreal/ue_py.py file environments/<env-id>/scripts/ue/check_cameras.py

The cameras come from export/ue/check_cameras.json, {label: {"location_cm": [x, y, z], "look_at_cm": [x, y, z],
"focal_mm": f, "sensor_mm": [w, h] (optional, to match a Blender camera)}}. When the file doesn't exist it is
written with two defaults derived from cam_reference (edit it and run again to move them):
  cam_check_low      30 cm above the ground (Z 0) under cam_reference, looking along its view, 18 mm
  cam_check_closeup  60 % of the way from cam_reference to the nearest prop instance (not `<env>_struct_` / `_arch_` /
                     `_terrain_` / `_backdrop_`) more than 1 m ahead in its view, 35 mm
Cameras with the same label that Blender exports (cam_check_* / cam_view_* objects, placed by build_level.py) are
left to build_level.py. Only the builder's own actors (tag rs_built) of these labels are replaced. Saves the level.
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


cfg = _module("env_config", os.path.join(ENV, "scripts", "env_config.py"))
level_guard = cfg.module("level_guard", os.path.join(HERE, "level_guard.py"))
level_guard.require(what="check_cameras.py")      # it saves the open level
MAN = json.load(open(os.path.join(ENV, "export", "ue", "manifest.json"), encoding="utf-8"))
PATH = os.path.join(ENV, "export", "ue", "check_cameras.json")
TAG = "rs_built"
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
ML = unreal.MathLibrary


def defaults():
    cam = MAN["camera"]
    cx, cy, cz = cam["location_cm"]
    fx, fy, fz = cam["x_axis"]                      # the view direction
    h = math.hypot(fx, fy) or 1.0
    hx, hy = fx / h, fy / h
    out = {"cam_check_low": {"location_cm": [cx, cy, 30.0], "look_at_cm": [cx + hx * 600, cy + hy * 600, 100.0],
                             "focal_mm": 18.0}}
    best = None
    skip = tuple(f"{cfg.prefix()}_{k}_" for k in ("struct", "arch", "terrain", "backdrop"))   # structure isn't a prop
    for i in MAN["instances"]:
        if i.get("zoo_only") or not i.get("visible_camera", True) or i["name"].startswith(skip):
            continue
        d = [a - b for a, b in zip(i["location_cm"], cam["location_cm"])]
        dist = math.sqrt(sum(x * x for x in d))
        ahead = d[0] * fx + d[1] * fy + d[2] * fz
        if ahead > 100 and ahead > 0.85 * dist and (best is None or dist < best[0]):   # within ~30 deg of the view
            best = (dist, i["location_cm"])
    if best:
        t = best[1]
        out["cam_check_closeup"] = {"location_cm": [c + 0.6 * (p - c) for c, p in zip(cam["location_cm"], t)],
                                    "look_at_cm": list(t), "focal_mm": 35.0}
    return out


if os.path.exists(PATH):
    CAMS = json.load(open(PATH, encoding="utf-8"))
else:
    CAMS = defaults()
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    json.dump(CAMS, open(PATH, "w", encoding="utf-8"), indent=1)
from_blender = {c["name"] for c in MAN.get("extra_cameras", [])}
skipped = sorted(set(CAMS) & from_blender)
CAMS = {k: v for k, v in CAMS.items() if k not in from_blender}
for a in EAS.get_all_level_actors():
    if a.get_actor_label() in CAMS and TAG in [str(t) for t in a.tags]:
        EAS.destroy_actor(a)
for label, spec in CAMS.items():
    loc = unreal.Vector(*spec["location_cm"])
    rot = ML.find_look_at_rotation(loc, unreal.Vector(*spec["look_at_cm"]))
    a = EAS.spawn_actor_from_class(unreal.CineCameraActor, loc, rot)
    a.set_actor_label(label)
    a.set_folder_path("Level/Cameras")
    a.tags = list(a.tags) + [TAG]
    c = a.get_cine_camera_component()
    if spec.get("sensor_mm"):               # filmback (sensor width, height in mm), to match a Blender camera
        fb = c.get_editor_property("filmback")
        fb.set_editor_property("sensor_width", spec["sensor_mm"][0])
        fb.set_editor_property("sensor_height", spec["sensor_mm"][1])
        c.set_editor_property("filmback", fb)
    c.set_editor_property("current_focal_length", spec.get("focal_mm", 35.0))
    fs = c.get_editor_property("focus_settings")
    fs.set_editor_property("focus_method", unreal.CameraFocusMethod.DISABLE)
    c.set_editor_property("focus_settings", fs)
unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).save_current_level()
print("cams", list(CAMS), "left to build_level.py (exported from Blender)", skipped)
