"""This environment -> Unreal, part 2: level, lights, camera, fog, post process. Runs INSIDE the Unreal Editor:
    python sensei/scripts/unreal/ue_py.py file environments/<env-id>/scripts/ue/build_level.py [all|lights|pilot] [user_asked]

Opens (or creates) the main level named in scripts/ue_config.json (`level`, not world-partitioned) and fills it from
export/ue/manifest.json:
  - a StaticMeshActor per Blender instance (rotation from the exported Unreal X/Z axes; mirrored objects keep their
    negative scale; objects hidden from the camera in Blender stay hidden but keep casting shadows); `zoo_only`
    instances are never placed (they belong to the asset zoo)
  - the Blender lights that aren't Cycles helpers (manifest `helper`; brought over only when listed in
    ue_lighting.json keep_helpers, PIPELINE phase 9 rule 1); one factor turns Blender watts (sun: W/m^2) into
    lumens (sun: lux), so Blender's ratios hold
  - Blender's world as a real-time-capture sky light, with a sky atmosphere driven by the sun when the scene has one
  - cam_reference and the cam_view_* / cam_check_* cameras as CineCameras (same filmback, focal length, shift);
    Blender's clip start is applied as r.SetNearClipPlane in the render job only (render_ue.py), never in the editor
  - the largest volume (or the one whose object carries role = "height_fog") as exponential height fog, the other
    volumes as local fog volumes when local_fog_density > 0 (or role = "local_fog")
  - an unbound post-process volume: manual exposure, no vignette / grain / motion blur
  - Cycles light and shadow linking carried on lighting channels (one linking set each)
`lights` rebuilds only lights, fog, post and emissive scales (fast lighting iterations). `pilot` builds the pilot
level (<level>_Pilot) with only the pilot meshes (export/ue/pilot.json), the lights and a close-up camera per object.
Every tunable is in export/ue/ue_lighting.json (created with defaults on first run).

⚙ level_layout: user (brief.md): the level's arrangement is the user's; `all` and `lights` then stop unless the run
carries the flag `user_asked`. The builder only ever removes its own actors (tag rs_built); the user's hand edits
are recorded before and re-applied after every build (scripts/unreal/user_edits.py).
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
import user_edits  # noqa: E402  (the user's hand edits in this level win over the builder)
importlib.reload(user_edits)

MAN = json.load(open(os.path.join(ENV, "export", "ue", "manifest.json"), encoding="utf-8"))
CAL_PATH = os.path.join(ENV, "export", "ue", "ue_lighting.json")
DEFAULT_CAL = {
    # starting values for a first pass; tune them against the final Blender render with quick shots
    "lumens_per_watt": 100.0,     # Blender W (sun: W/m^2) -> UE lumens / lux; one factor keeps Blender's ratios
    "light_scale": {},            # per-light multipliers by Blender name (a key ending in "_" matches a prefix)
    "light_type_scale": {},       # per-type multipliers, e.g. {"SPOT": 0.8}
    "light_overrides": {},        # per-light component properties, e.g. {"Sun": {"light_source_angle": 1.0}}
    "keep_helpers": [],           # Cycles-only helper lights to rebuild anyway (only with the user's agreement)
    "sun_lux_scale": 1.0,
    "exposure_bias": -11.0,       # manual exposure EV (about right for a ~1300 lux sun; interiors need far less)
    "white_temp": 6500.0,
    "emissive_scale": 600.0,      # Blender emission strength -> UE emissive (exposure-dependent)
    "emissive_material_scale": {},
    "paper_glow": 0.0,
    "fog_density": 0.0,           # used when no volume sets it (fog_from_volume)
    "fog_from_volume": True,      # height fog density from the height-fog volume's density (1/m)
    "fog_density_scale": 1.0,     # UE fog density per Blender extinction (1/m); first guess
    "fog_height_falloff": 0.0005,
    "fog_scattering_scale": 1.0,
    "fog_albedo": [1.0, 1.0, 1.0],
    "fog_anisotropy": 0.3,
    "volumetric": False,          # volumetric fog (froxel volume): rooms and light shafts; off for large exteriors
    "local_fog_density": 0.0,     # > 0: the other volumes become local fog volumes with this extinction
    "local_fog_albedo": None,     # None: the volume's own colour
    "raytraced_shadows": "area",  # "area" | "all" | "none"
    "source_radius_scale": 1.0,
    "attenuation_radius": 1500.0,
    "bloom": 0.15,
    "saturation": 1.0,
    "contrast": 1.0,
    "highlight_saturation": 1.0,  # AgX desaturates bright colours; filmic doesn't
    "paper_cast_shadow": False,
    "paper_transmission_scale": 1.0,
    "sky_atmosphere": "auto",     # "auto": a sky atmosphere when the scene has a sun; True / False to force
    "skylight_intensity": 1.0,    # 0 = no sky light
    "light_linking": True,        # carry Cycles light linking (manifest light_links) on lighting channels
    "near_clip": False,           # depth-clip instances for nearclip.json objects (build_assets.py nearclip)
}
CAL = dict(DEFAULT_CAL, **(json.load(open(CAL_PATH, encoding="utf-8")) if os.path.exists(CAL_PATH) else {}))
if not os.path.exists(CAL_PATH):
    os.makedirs(os.path.dirname(CAL_PATH), exist_ok=True)
    json.dump(DEFAULT_CAL, open(CAL_PATH, "w", encoding="utf-8"), indent=1)
ROOT = cfg.content_root()
MODE = next((a for a in sys.argv[1:] if a in ("all", "lights", "pilot")), "all")
# the pilot gets its own map so it never disturbs the main level
MAP = cfg.pilot_level() if MODE == "pilot" else cfg.level()
PILOT_PATH = os.path.join(ENV, "export", "ue", "pilot.json")
TAG = "rs_built"
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
LES = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
EAL = unreal.EditorAssetLibrary
MEL = unreal.MaterialEditingLibrary
ML = unreal.MathLibrary


def vec(v):
    return unreal.Vector(*v)


def _srgb(x):
    x = max(0.0, min(1.0, x))
    return 12.92 * x if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055


def fcolor(rgb):
    """Blender linear RGB -> unreal.Color (sRGB bytes). By keyword: positional unreal.Color swaps R and B."""
    r, g, b = (int(round(_srgb(v) * 255)) for v in rgb[:3])
    return unreal.Color(r=r, g=g, b=b, a=255)


def open_map():
    if MODE != "pilot":
        level_guard.require_user_asked(f"build_level.py {MODE}", sys.argv)   # with level_layout: user
    folder = MAP.rsplit("/", 1)[0]
    if not EAL.does_directory_exist(folder):
        EAL.make_directory(folder)
    if EAL.does_asset_exist(MAP):
        LES.load_level(MAP)
    else:
        LES.new_level(MAP, False)


def clear(kinds):
    """Remove the builder's own actors (TAG) of the given folders. Actors without the tag are the user's and are
    never touched (a light the user added stays)."""
    n = 0
    for a in EAS.get_all_level_actors():
        tags = [str(t) for t in a.tags]
        folder = str(a.get_folder_path())
        if TAG in tags and any(folder.startswith(k) for k in kinds):
            EAS.destroy_actor(a)
            n += 1
    return n


def tag(a, folder, label):
    a.set_actor_label(label)
    a.set_folder_path(folder)
    a.tags = list(a.tags) + [TAG]
    return a


def rot_xz(x, z):
    return ML.make_rot_from_xz(vec(x), vec(z))


def paper_meshes():
    paper = {m["name"] for m in MAN["materials"] if m["kind"] == "paper"}
    glass = {m["name"] for m in MAN["materials"] if m["kind"] in ("glass", "translucent")}
    emis = {m["name"] for m in MAN["materials"] if m["kind"] == "emissive" or m["params"].get("emissive_on")}
    out_p, out_g = set(), set()
    for m in MAN["meshes"]:
        mats = set(m.get("materials", []))
        # a bulb filament / tube / LED around its light would shadow that light in Unreal (Cycles ignores it)
        if mats and mats <= (emis | glass | paper) and mats & emis:
            out_g.add(m["name"])
    for m in MAN["meshes"]:
        mats = set(m.get("materials", []))
        if mats and mats <= (paper | glass) and mats & paper:
            out_p.add(m["name"])
        if mats and mats <= glass:
            out_g.add(m["name"])
    return out_p, out_g


def liquid_meshes():
    """Meshes with a coloured liquid material (build_assets makes those dark glossy opaque)."""
    liq = set()
    for m in MAN["materials"]:
        p = m["params"]
        bc, tw = p.get("base"), p.get("transmission")
        if (m["kind"] == "glass" and not p.get("base_tex") and isinstance(bc, list) and max(bc) - min(bc) > 0.3
                and isinstance(tw, (int, float)) and tw > 0.8):
            liq.add(m["name"])
    return {mm["name"] for mm in MAN["meshes"] if set(mm.get("materials", [])) & liq}


def _nearclip():
    # off by default: Cycles clips by distance along the ray, nearclip_job.py by planar depth, so its list can
    # over-select and cut objects that Blender shows whole; check the list before turning near_clip on
    if not CAL.get("near_clip", False):
        return set()
    p = os.path.join(ENV, "export", "ue", "nearclip.json")
    return {o["object"] for o in json.load(open(p, encoding="utf-8"))["objects"]} if os.path.exists(p) else set()


def place_meshes(only=None):
    paper, glass = paper_meshes()
    liquids = liquid_meshes()
    near = _nearclip()
    cache, n, missing = {}, 0, set()
    for i in MAN["instances"]:
        name = i["mesh"]
        if only is not None and name not in only:
            continue
        if i.get("zoo_only"):       # an asset for the zoo and the user's own placing
            continue
        if name not in cache:
            cache[name] = unreal.load_asset(f"{ROOT}/Meshes/{name}")
        sm = cache[name]
        if sm is None:
            missing.add(name)
            continue
        a = EAS.spawn_actor_from_object(sm, vec(i["location_cm"]), rot_xz(i["x_axis"], i["z_axis"]))
        a.set_actor_scale3d(vec(i["scale"]))
        tag(a, "Level/Meshes", i["name"])
        c = a.static_mesh_component
        c.set_editor_property("mobility", unreal.ComponentMobility.STATIC)
        if not i.get("visible_camera", True):
            a.set_actor_hidden_in_game(True)
            c.set_editor_property("cast_hidden_shadow", True)
        if not i.get("visible_shadow", True):
            c.set_editor_property("cast_shadow", False)
        if name in paper and not CAL["paper_cast_shadow"]:
            c.set_editor_property("cast_shadow", False)
        if name in glass:
            c.set_editor_property("cast_shadow", False)
        if i["blender"] in near:
            # Blender's camera clip start cuts this object: use the depth-clip child instances (build_assets nearclip)
            for si in range(c.get_num_materials()):
                mi = c.get_material(si)
                nc = unreal.load_asset(f"{ROOT}/Materials/Instances/{mi.get_name()[:56]}__NC") if mi else None
                if nc:
                    c.set_material(si, nc)
        if name in liquids:
            # translucent surfaces don't depth-test each other and a glass and its liquid share one centre, so the
            # glass's far wall can draw over the liquid; draw liquids last
            c.set_editor_property("translucency_sort_priority", 1)
        n += 1
    return n, sorted(missing)


def _scale(name, kind=None):
    s = CAL.get("light_type_scale", {}).get(kind, 1.0) if kind else 1.0
    for k, v in CAL["light_scale"].items():
        if name == k or (k.endswith("_") and name.startswith(k)):
            s *= v
    return s


def _link_set():
    """The one Cycles light-linking set the lighting channels can carry (manifest `light_links`: receiver collection
    -> objects its lights don't light). Lights of the set use channel 1 only, lights without linking channels 0 and
    2, the set's unlit objects channel 0 only; everything else gets channels 0 and 1. Like Cycles, this cuts direct
    light only: the objects still shadow those lights and still get the bounce."""
    links = MAN.get("light_links") or {}
    if not CAL.get("light_linking", True) or not links:
        return None, set()
    name = max(links, key=lambda k: len(links[k]))
    unlit = set(links[name])                      # Blender object names; actors are labelled with the instance name
    return name, {i["name"] for i in MAN["instances"] if i["blender"] in unlit}


def _channels(c, ch0, ch1, ch2=False):
    lc = c.get_editor_property("lighting_channels")
    lc.set_editor_property("channel0", ch0)
    lc.set_editor_property("channel1", ch1)
    lc.set_editor_property("channel2", ch2)
    c.set_editor_property("lighting_channels", lc)


def _shadow_set():
    """Cycles shadow linking (manifest `shadow_links`: light -> objects that don't shadow it). The light with the
    longest list keeps channel 0 only; those objects move to channel 2 only, which every other light also has. They
    then neither shadow nor get lit by that light (in Cycles they were still lit by it)."""
    sl = MAN.get("shadow_links") or {}
    sl = {k: v for k, v in sl.items() if v}
    if not sl:
        return None, set()
    name = max(sl, key=lambda k: len(sl[k]))
    return name, {i["name"] for i in MAN["instances"] if i["blender"] in set(sl[name])}


def apply_light_links():
    """Lighting channels on the placed meshes (also in `lights` mode, which doesn't rebuild them). Channels: 0 =
    every object, 1 = the receivers of the linked set's lights, 2 = objects taken out of the shadow-linked light."""
    link, unlit = _link_set()
    shadow_light, own = _shadow_set()
    n = m = 0
    for a in EAS.get_all_level_actors():
        if not isinstance(a, unreal.StaticMeshActor) or TAG not in [str(t) for t in a.tags]:
            continue
        label = a.get_actor_label()
        if label in own:
            _channels(a.static_mesh_component, False, False, True)
            m += 1
            continue
        off = label in unlit
        _channels(a.static_mesh_component, True, (not off) if link else False)
        n += off
    others = [k for k in (MAN.get("light_links") or {}) if k != link]
    return {"set": link, "unlit_meshes": n, "sets_not_carried": others, "shadow_light": shadow_light, "channel2_meshes": m}


def _sky_atmosphere():
    v = CAL.get("sky_atmosphere", "auto")
    if v == "auto":
        return any(l["type"] == "SUN" and not l.get("helper") for l in MAN["lights"])
    return bool(v)


def light_actor(l):
    k = CAL["lumens_per_watt"] * _scale(l["name"], l["type"])
    if k <= 0:
        return None                      # switched off in ue_lighting.json (light_scale 0)
    loc = vec(l["location_cm"])
    d = vec(l["direction_ue"])
    link = _link_set()[0]
    if l["type"] == "SUN":
        # Blender sun strength is irradiance (W/m^2); one factor with the other lights keeps Blender's ratios:
        # lux = W/m^2 * lumens_per_watt * sun_lux_scale
        a = EAS.spawn_actor_from_class(unreal.DirectionalLight, loc, ML.make_rot_from_x(d))
        c = a.get_component_by_class(unreal.DirectionalLightComponent)
        c.set_editor_property("intensity", l["power_w"] * k * CAL.get("sun_lux_scale", 1.0))
        c.set_editor_property("light_source_angle", max(0.05, l.get("angle_deg", 0.5)))
        c.set_editor_property("atmosphere_sun_light", _sky_atmosphere())
        c.set_editor_property("light_color", fcolor(l["color"]))
        c.set_editor_property("use_temperature", False)
        c.set_editor_property("cast_shadows", bool(l.get("shadow", True)))
        c.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
        c.set_editor_property("specular_scale", l.get("specular", 1.0))
        if link and l.get("link") == link:
            _channels(c, False, True, False)     # a linked sun: its receivers only
        else:
            _channels(c, True, False, True)
        for prop, val in CAL.get("light_overrides", {}).get(l["name"], {}).items():
            c.set_editor_property(prop, val)
        return tag(a, "Level/Lighting", l["name"])
    if l["type"] == "AREA":
        a = EAS.spawn_actor_from_class(unreal.RectLight, loc, ML.make_rot_from_xy(d, vec(l["x_axis"])))
        c = a.rect_light_component
        c.set_editor_property("source_width", max(1.0, l["size_cm"][0]))
        c.set_editor_property("source_height", max(1.0, l["size_cm"][1]))
        c.set_editor_property("barn_door_angle", 90.0)
        c.set_editor_property("barn_door_length", 0.0)
    elif l["type"] == "SPOT":
        a = EAS.spawn_actor_from_class(unreal.SpotLight, loc, ML.make_rot_from_x(d))
        c = a.spot_light_component
        c.set_editor_property("outer_cone_angle", l["cone_outer_deg"])
        c.set_editor_property("inner_cone_angle", l["cone_inner_deg"])
        c.set_editor_property("source_radius", l.get("radius_cm", 0.5) * CAL["source_radius_scale"])
    elif l["type"] == "POINT":
        a = EAS.spawn_actor_from_class(unreal.PointLight, loc, unreal.Rotator())
        c = a.point_light_component
        c.set_editor_property("source_radius", l.get("radius_cm", 1.0) * CAL["source_radius_scale"])
    else:
        return None
    c.set_editor_property("intensity_units", unreal.LightUnits.LUMENS)
    c.set_editor_property("intensity", l["power_w"] * k)
    c.set_editor_property("light_color", fcolor(l["color"]))
    c.set_editor_property("use_temperature", False)
    c.set_editor_property("cast_shadows", bool(l.get("shadow", True)))
    rt = CAL["raytraced_shadows"]
    if rt == "all" or (rt == "area" and l["type"] == "AREA"):
        c.set_editor_property("cast_raytraced_shadow", unreal.CastRayTracedShadow.ENABLED)
    c.set_editor_property("attenuation_radius", CAL["attenuation_radius"])
    c.set_editor_property("specular_scale", l.get("specular", 1.0))
    c.set_editor_property("volumetric_scattering_intensity", l.get("volume", 1.0))
    c.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
    if l["name"] == _shadow_set()[0]:
        _channels(c, True, False, False)         # not channel 2: those objects don't shadow it
    elif link and l.get("link") == link:
        _channels(c, False, True, False)
    else:
        _channels(c, True, False, True)
    for prop, val in CAL.get("light_overrides", {}).get(l["name"], {}).items():
        c.set_editor_property(prop, val)
    return tag(a, "Level/Lighting", l["name"])


SKIPPED_HELPERS = []


def place_lights():
    """Every manifest light except Cycles-only helpers (manifest `helper`), which come over only when listed in
    ue_lighting.json keep_helpers."""
    keep = set(CAL.get("keep_helpers", []))
    out = []
    for l in MAN["lights"]:
        if l.get("helper") and l["name"] not in keep:
            SKIPPED_HELPERS.append({"light": l["name"], "why": l["helper"]})
            continue
        x = light_actor(l)
        if x:
            out.append(x.get_actor_label())
    return out


def directional_count():
    return sum(1 for a in EAS.get_all_level_actors() if isinstance(a, unreal.DirectionalLight))


def place_sky():
    """Blender's world as a real-time-capture sky light scaled by skylight_intensity (0 = none), with a sky
    atmosphere driven by the sun when the scene has one (sky_atmosphere "auto"). Without an atmosphere the sky light
    captures only what the level shows as sky: a plain world colour needs a backplate or a tuned intensity."""
    for n in ((MAN.get("world") or {}).get("unmapped") or []):
        # A real-time-capture sky light ignores lower_hemisphere_color, so a Blender ground fill is not rebuilt
        # here: say so instead of dropping it silently.
        print(f"WARN world light '{n['name']}' (strength {n['strength']:.3g}) is not rebuilt in Unreal: shade will be darker")
    if CAL.get("skylight_intensity", 0.0) <= 0 or (MAN.get("world") or {}).get("strength", 0) <= 0:
        return None
    if _sky_atmosphere():
        tag(EAS.spawn_actor_from_class(unreal.SkyAtmosphere, unreal.Vector(0, 0, 0), unreal.Rotator()), "Level/Lighting", "sky_atmosphere")
    a = EAS.spawn_actor_from_class(unreal.SkyLight, unreal.Vector(0, 0, 300), unreal.Rotator())
    c = a.get_component_by_class(unreal.SkyLightComponent)
    c.set_editor_property("real_time_capture", True)
    c.set_editor_property("intensity", CAL["skylight_intensity"])
    c.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
    return tag(a, "Level/Lighting", "sky_light")


def _fog_volumes():
    """(height-fog volume or None, the other volumes). A volume whose object carries role = "height_fog" is the
    height fog; otherwise the largest volume with a numeric density."""
    vols = MAN.get("volumes", [])
    hf = next((v for v in vols if v.get("role") == "height_fog"), None)
    if hf is None:
        cands = [v for v in vols if isinstance(v.get("density"), (int, float)) and v.get("role") != "local_fog"]
        size = lambda v: v["dims_cm"][0] * v["dims_cm"][1] * v["dims_cm"][2]
        hf = max(cands, key=size) if cands else None
    return hf, [v for v in vols if v is not hf]


def place_fog():
    """The height-fog volume (Principled Volume, density in 1/m) becomes exponential height fog at its base."""
    hf, _ = _fog_volumes()
    dens = CAL["fog_density"]
    loc = unreal.Vector(0, 0, 0)
    if hf is not None:
        if CAL.get("fog_from_volume", True) and isinstance(hf.get("density"), (int, float)):
            dens = hf["density"] * CAL["fog_density_scale"]
        x, y, z = hf["location_cm"]
        loc = unreal.Vector(x, y, z - hf["dims_cm"][2] / 2.0)
    a = EAS.spawn_actor_from_class(unreal.ExponentialHeightFog, loc, unreal.Rotator())
    c = a.component
    c.set_editor_property("fog_density", dens)
    c.set_editor_property("fog_height_falloff", CAL["fog_height_falloff"])
    c.set_editor_property("enable_volumetric_fog", bool(CAL["volumetric"]))
    c.set_editor_property("volumetric_fog_scattering_distribution", CAL["fog_anisotropy"])
    c.set_editor_property("volumetric_fog_albedo", fcolor(CAL["fog_albedo"]))
    c.set_editor_property("volumetric_fog_extinction_scale", CAL["fog_scattering_scale"])
    return tag(a, "Level/Lighting", hf["name"] if hf else "height_fog")


def place_local_fog():
    """The other volumes (steam, smoke, a local haze) as local fog volumes when local_fog_density > 0; a volume whose
    object carries role = "local_fog" uses its own density when local_fog_density is 0."""
    out = []
    _, others = _fog_volumes()
    for v in others:
        dens = CAL["local_fog_density"]
        if dens <= 0 and v.get("role") == "local_fog" and isinstance(v.get("density"), (int, float)):
            dens = v["density"] * CAL["fog_density_scale"]
        if dens <= 0:
            continue
        a = EAS.spawn_actor_from_class(unreal.LocalFogVolume, vec(v["location_cm"]), unreal.Rotator())
        # Local Fog Volume is a unit sphere of radius 100 cm scaled by the actor
        a.set_actor_scale3d(unreal.Vector(*[d / 200.0 for d in v["dims_cm"]]))
        c = a.get_component_by_class(unreal.LocalFogVolumeComponent)
        c.set_editor_property("radial_fog_extinction", dens)
        alb = CAL.get("local_fog_albedo")
        col = [alb] * 3 if alb is not None else (v.get("color") or [0.95] * 3)[:3]
        c.set_editor_property("fog_albedo", unreal.LinearColor(*col, 1))
        c.set_editor_property("height_fog_extinction", dens)
        tag(a, "Level/Lighting", v["name"])
        out.append(v["name"])
    return out


_BP = os.path.join(ENV, "export", "ue", "bakes.json")
_BAKES = [b for b in (json.load(open(_BP, encoding="utf-8"))["pairs"] if os.path.exists(_BP) else [])
          if b.get("files") and not b.get("error")]


def _all_mis(m):
    """The material's instance plus its per-mesh bake variants (build_assets names them <ue_name[:50]>__B###)."""
    names = [m["ue_name"]] + [f"{m['ue_name'][:50]}__B{i:03d}" for i, b in enumerate(_BAKES) if b["material"] == m["name"]]
    return [x for x in (unreal.load_asset(f"{ROOT}/Materials/Instances/{n}") for n in names) if x is not None]


def scale_emissives():
    s = CAL["emissive_scale"]
    n = 0
    written = []
    protected = user_edits.user_mi_paths(ENV)
    for m in MAN["materials"]:
        p = m["params"]
        if not (m["kind"] in ("emissive", "paper") or p.get("emissive_on")):
            continue
        for mi in _all_mis(m):
            if mi.get_class().get_name() != "MaterialInstanceConstant":
                continue
            if mi.get_path_name().split(".")[0] in protected:
                continue                       # the user edited this instance: its values are theirs
            k = CAL["emissive_material_scale"].get(m["ue_name"], 1.0)
            MEL.set_material_instance_scalar_parameter_value(mi, "EmissiveScale", s * k)
            if m["kind"] == "paper":
                tm = p.get("translucent_mix")
                tm = tm if isinstance(tm, (int, float)) else 0.5
                MEL.set_material_instance_scalar_parameter_value(mi, "PaperTransmission", tm * CAL["paper_transmission_scale"])
            if m["kind"] == "paper" and CAL["paper_glow"] > 0:
                c = p.get("translucent_color", [1, 0.85, 0.7])
                MEL.set_material_instance_vector_parameter_value(mi, "EmissiveColor", unreal.LinearColor(*c[:3], 1))
                MEL.set_material_instance_scalar_parameter_value(mi, "EmissiveStrength", CAL["paper_glow"] * k)
            EAL.save_loaded_asset(mi)
            written.append(mi.get_path_name().split(".")[0])
            n += 1
    # re-baseline the instances this step wrote, or the next build_assets.py instances run takes the builder's own
    # EmissiveScale for a user edit
    user_edits.snapshot_mis(ENV, written)
    return n


def place_extra_cameras():
    return [place_camera(c).get_actor_label() for c in MAN.get("extra_cameras", [])]


def place_camera(c=None):
    c = c or MAN["camera"]
    a = EAS.spawn_actor_from_class(unreal.CineCameraActor, vec(c["location_cm"]), rot_xz(c["x_axis"], c["z_axis"]))
    cc = a.get_cine_camera_component()
    fb = cc.get_editor_property("filmback")
    fb.set_editor_property("sensor_width", c["sensor_mm"][0])
    fb.set_editor_property("sensor_height", c["sensor_mm"][1])
    # Blender shift is a fraction of the larger sensor side; Unreal offsets are millimetres
    fb.set_editor_property("sensor_horizontal_offset", c["shift"][0] * c["shift_ref_mm"])
    fb.set_editor_property("sensor_vertical_offset", c["shift"][1] * c["shift_ref_mm"])
    cc.set_editor_property("filmback", fb)
    cc.set_editor_property("current_focal_length", c["focal_mm"])
    fs = cc.get_editor_property("focus_settings")
    fs.set_editor_property("focus_method", unreal.CameraFocusMethod.DISABLE)
    cc.set_editor_property("focus_settings", fs)
    return tag(a, "Level/Cameras", c.get("name", "cam_reference"))


def place_post():
    a = EAS.spawn_actor_from_class(unreal.PostProcessVolume, unreal.Vector(0, 0, 0), unreal.Rotator())
    a.set_editor_property("unbound", True)
    s = a.settings
    vals = {"auto_exposure_method": unreal.AutoExposureMethod.AEM_MANUAL,
            "auto_exposure_apply_physical_camera_exposure": False,
            "auto_exposure_bias": CAL["exposure_bias"],
            "white_temp": CAL["white_temp"],
            "dynamic_global_illumination_method": unreal.DynamicGlobalIlluminationMethod.LUMEN,
            "reflection_method": unreal.ReflectionMethod.LUMEN,
            "lumen_final_gather_quality": 2.0, "lumen_scene_lighting_quality": 2.0,
            "lumen_reflection_quality": 2.0, "lumen_front_layer_translucency_reflections": True,
            "vignette_intensity": 0.0, "bloom_intensity": CAL["bloom"], "film_grain_intensity": 0.0,
            "motion_blur_amount": 0.0, "scene_fringe_intensity": 0.0,
            "local_exposure_highlight_contrast_scale": 1.0, "local_exposure_shadow_contrast_scale": 1.0,
            "local_exposure_detail_strength": 1.0,
            "color_saturation": unreal.Vector4(1, 1, 1, CAL["saturation"]),
            "color_saturation_highlights": unreal.Vector4(1, 1, 1, CAL["highlight_saturation"]),
            "color_contrast": unreal.Vector4(1, 1, 1, CAL["contrast"])}
    for k, v in vals.items():
        try:
            s.set_editor_property("override_" + k, True)
        except Exception:
            pass
        try:
            s.set_editor_property(k, v)
        except Exception as ex:
            print("post setting skipped", k, ex)
    a.set_editor_property("settings", s)
    return tag(a, "Level/Lighting", "post_reference_grade")


def place_pilot_cameras(pilot):
    """One close-up per pilot category: a 35 mm camera on the reference camera's side of the instance nearest to
    it, framing the object's bounds. Labelled cam_pilot_<category>."""
    cam = MAN["camera"]["location_cm"]
    labels = []
    by_mesh = {}
    for a in EAS.get_all_level_actors():
        if TAG in [str(t) for t in a.tags] and isinstance(a, unreal.StaticMeshActor):
            sm = a.static_mesh_component.static_mesh
            if sm:
                by_mesh.setdefault(sm.get_name(), []).append(a)
    for p in pilot:
        acts = by_mesh.get(p["mesh"], [])
        if not acts:
            continue
        a = min(acts, key=lambda x: (x.get_actor_location() - vec(cam)).length())
        origin, ext = a.get_actor_bounds(False)
        radius = max(ext.length(), 5.0)
        d = vec(cam) - origin
        d = d / max(d.length(), 1e-3)
        dist = radius / 0.45 * 1.15          # 35 mm on a 36 mm sensor: half-angle ~27 deg, tan ~0.51
        loc = origin + d * dist + unreal.Vector(0, 0, radius * 0.25)
        c = EAS.spawn_actor_from_class(unreal.CineCameraActor, loc, ML.find_look_at_rotation(loc, origin))
        cc = c.get_cine_camera_component()
        cc.set_editor_property("current_focal_length", 35.0)
        fs = cc.get_editor_property("focus_settings")
        fs.set_editor_property("focus_method", unreal.CameraFocusMethod.DISABLE)
        cc.set_editor_property("focus_settings", fs)
        labels.append(tag(c, "Level/Cameras", "cam_pilot_" + p["category"]).get_actor_label())
    return labels


def main(mode):
    open_map()
    out = {"map": MAP, "mode": mode}
    if mode != "pilot":
        out["user_edits_found"] = user_edits.collect_level(ENV, TAG)   # before anything is cleared
    if mode in ("all", "pilot"):
        out["cleared"] = clear(["Level/"])
        only = None
        if mode == "pilot":
            pilot = json.load(open(PILOT_PATH, encoding="utf-8"))["pilot"]
            only = {p["mesh"] for p in pilot}
        out["meshes"], out["missing_meshes"] = place_meshes(only)
        out["camera"] = place_camera().get_actor_label()
        if mode != "pilot":
            out["extra_cameras"] = place_extra_cameras()
        if mode == "pilot":
            out["pilot_cameras"] = place_pilot_cameras(pilot)
    else:
        out["cleared"] = clear(["Level/Lighting"])
    out["lights"] = len(place_lights())
    out["sky"] = bool(place_sky())
    out["light_links"] = apply_light_links()
    out["height_fog"] = place_fog().get_actor_label()
    try:
        out["local_fog"] = place_local_fog()
    except Exception as ex:
        out["local_fog_error"] = str(ex)
    place_post()
    out["emissive_mis"] = scale_emissives()
    # no r.SetNearClipPlane here: it is editor-wide and slices every object near the viewport while navigating;
    # render_ue.py applies Blender's clip start to the cam_reference render only and restores it afterwards
    out["helper_lights_skipped"] = SKIPPED_HELPERS
    if mode != "pilot":
        out["user_edits_applied"] = user_edits.apply_level(ENV, TAG)
    n_dir = directional_count()
    if n_dir > 1:
        out["warning"] = f"{n_dir} directional lights in the level: Unreal uses one per sun (forward shading, atmosphere)"
    if mode != "pilot":
        # baseline after every build (user edits win), so the next diff only sees the user's own changes
        out["snapshot"] = user_edits.snapshot_level(ENV, TAG)
    LES.save_current_level()
    out["cal"] = CAL
    print(json.dumps(out))


main(MODE)
