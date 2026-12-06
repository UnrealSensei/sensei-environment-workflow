"""User edits in a generated Unreal level win over the generator (project rule). Runs inside Unreal.

The level builders (environments/<id>/scripts/ue/build_level.py) clear and respawn the actors they placed, and
build_assets.py rewrites material instances in place. Without this module a rebuild would silently undo whatever
the user changed by hand (e.g. a directional light the user deleted would come back with the next rebuild). So:

  level actors   snapshot_level(env, tag)   after a build: every builder actor (tag) -> export/ue/level_state.json
                 collect_level(env, tag)    before a build: diff the level against that snapshot; deleted actors
                                            and changed values are merged into export/ue/user_overrides.json;
                                            a tagged actor the snapshot doesn't know (the user's copy of a builder
                                            actor) loses the tag, so it is the user's ("adopted")
                 apply_level(env, tag)      after a build: delete what the user deleted, re-apply changed values
  materials      snapshot_mis(env, paths)   after instances are written: their parameters -> export/ue/mi_state.json
                 collect_mis(env, paths)    before rewriting: instances the user changed are recorded and must be
                                            skipped (user_mi_paths(env) lists them)

Actors without the builder tag are never touched by the builders (the user's own additions). Overrides persist:
once deleted by the user, an actor stays deleted until the user removes the entry from user_overrides.json (or
asks the agent to). The agent never edits the level by hand; only the user does.
"""
import json
import os

import unreal

EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
MEL = unreal.MaterialEditingLibrary

# component properties that count as a user edit when they change
COMP_PROPS = {
    "LightComponent": ["intensity", "light_color", "use_temperature", "temperature", "cast_shadows", "indirect_lighting_intensity",
                       "specular_scale", "visible"],
    "PointLightComponent": ["attenuation_radius", "source_radius", "soft_source_radius"],
    "SpotLightComponent": ["inner_cone_angle", "outer_cone_angle"],
    "RectLightComponent": ["source_width", "source_height", "barn_door_angle", "barn_door_length"],
    "DirectionalLightComponent": ["light_source_angle"],
    "SkyLightComponent": ["intensity", "visible"],
    "StaticMeshComponent": ["static_mesh", "cast_shadow", "visible"],
    "ExponentialHeightFogComponent": ["fog_density", "fog_height_falloff", "enable_volumetric_fog"],
}


def _path(env, name):
    return os.path.join(env, "export", "ue", name)


def _load(env, name, default):
    p = _path(env, name)
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else default


def _save(env, name, data):
    with open(_path(env, name), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)


def _ser(v):
    if isinstance(v, (bool, int, float, str)) or v is None:
        return round(v, 4) if isinstance(v, float) else v
    if isinstance(v, unreal.Vector):
        return [round(v.x, 3), round(v.y, 3), round(v.z, 3)]
    if isinstance(v, unreal.Rotator):
        return [round(v.roll, 3), round(v.pitch, 3), round(v.yaw, 3)]
    if isinstance(v, unreal.LinearColor):
        return [round(v.r, 4), round(v.g, 4), round(v.b, 4), round(v.a, 4)]
    if isinstance(v, unreal.Color):
        return [v.r, v.g, v.b, v.a]
    if isinstance(v, unreal.Object):
        return v.get_path_name()
    return str(v)


def _deser(v, like):
    if isinstance(like, unreal.Vector):
        return unreal.Vector(*v)
    if isinstance(like, unreal.Rotator):
        return unreal.Rotator(roll=v[0], pitch=v[1], yaw=v[2])
    if isinstance(like, unreal.LinearColor):
        return unreal.LinearColor(*v)
    if isinstance(like, unreal.Color):
        return unreal.Color(r=v[0], g=v[1], b=v[2], a=v[3])
    if isinstance(like, unreal.Object) or (like is None and isinstance(v, str) and v.startswith("/")):
        return unreal.load_asset(v.split(".")[0]) if v else None
    return v


def _builder_actors(tag):
    return {a.get_actor_label(): a for a in EAS.get_all_level_actors() if tag in [str(t) for t in a.tags]}


def _props(a):
    out = {"class": a.get_class().get_name(),
           "location": _ser(a.get_actor_location()), "rotation": _ser(a.get_actor_rotation()),
           "scale": _ser(a.get_actor_scale3d()), "hidden_in_game": a.get_editor_property("hidden")}
    for comp in a.get_components_by_class(unreal.ActorComponent):
        cls = comp.get_class()
        for base, names in COMP_PROPS.items():
            if not isinstance(comp, getattr(unreal, base)):
                continue
            for n in names:
                try:
                    out[f"{comp.get_name()}.{n}"] = _ser(comp.get_editor_property(n))
                except Exception:
                    pass
    if isinstance(a, unreal.StaticMeshActor):
        c = a.static_mesh_component
        out["materials"] = [_ser(c.get_material(i)) for i in range(c.get_num_materials())]
    return out


def _differs(a, b):
    if isinstance(a, list) and isinstance(b, list):
        return len(a) != len(b) or any(_differs(x, y) for x, y in zip(a, b))
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(a) - float(b)) > 1e-3 * max(1.0, abs(float(a)))
        except Exception:
            return a != b
    return a != b


def _map_path():
    try:
        return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world().get_path_name().split(".")[0]
    except Exception:
        return None


def snapshot_level(env, tag):
    state = {label: _props(a) for label, a in _builder_actors(tag).items()}
    state["__map__"] = _map_path()       # a snapshot belongs to one map
    _save(env, "level_state.json", state)
    return len(state) - 1


def collect_level(env, tag):
    """Merge the user's changes since the last snapshot into user_overrides.json. Returns what was found now."""
    state = _load(env, "level_state.json", None)
    ov = _load(env, "user_overrides.json", {"deleted": [], "changed": {}, "materials": []})
    found = {"deleted": [], "changed": {}}
    if state is None:
        return found
    now = _builder_actors(tag)
    # a blockout map's snapshot compared against a new full level makes every blockout actor read as "deleted by the
    # user", and the next build then deletes the real actors that share those names. A snapshot of another map (or a legacy one that matches less than half the builder's actors here) is skipped.
    smap = state.pop("__map__", None)
    if (smap and smap != _map_path()) or (smap is None and state and
                                          sum(1 for k in state if k in now) < 0.5 * len(state)):
        found["skipped"] = f"snapshot is of another map ({smap or 'legacy, mostly unmatched'})"
        return found
    for label, before in state.items():
        a = now.get(label)
        if a is None:
            if label not in ov["deleted"]:
                ov["deleted"].append(label)
                found["deleted"].append(label)
            continue
        cur = _props(a)
        for k, v in cur.items():
            if k in before and _differs(v, before[k]):
                ov["changed"].setdefault(label, {})[k] = v
                found["changed"].setdefault(label, {})[k] = v
    # the user moves and copies assets in the level: a copy made in the editor (Alt-drag,
    # Ctrl+D) keeps the builder's tag, and the next rebuild's clear() would delete it as the builder's. Every builder
    # run ends with a snapshot, so a tagged actor the snapshot doesn't know is the user's: its tag comes off.
    for label, a in now.items():
        if label not in state:
            a.tags = [t for t in a.tags if str(t) != tag]
            if label not in ov.setdefault("adopted", []):     # the same copy can come back (a second editor, a reload)
                ov["adopted"].append(label)
            found.setdefault("adopted", []).append(label)
    _save(env, "user_overrides.json", ov)
    return found


def apply_level(env, tag):
    """After a rebuild: remove what the user deleted, put back what the user changed."""
    ov = _load(env, "user_overrides.json", {"deleted": [], "changed": {}, "materials": []})
    acts = _builder_actors(tag)
    deleted = 0
    for label in ov.get("deleted", []):
        a = acts.pop(label, None)
        if a is not None:
            EAS.destroy_actor(a)
            deleted += 1
    changed = 0
    for label, props in ov.get("changed", {}).items():
        a = acts.get(label)
        if a is None:
            continue
        comps = {c.get_name(): c for c in a.get_components_by_class(unreal.ActorComponent)}
        for k, v in props.items():
            try:
                if k == "location":
                    a.set_actor_location(unreal.Vector(*v), False, False)
                elif k == "rotation":
                    a.set_actor_rotation(unreal.Rotator(roll=v[0], pitch=v[1], yaw=v[2]), False)
                elif k == "scale":
                    a.set_actor_scale3d(unreal.Vector(*v))
                elif k == "hidden_in_game":
                    a.set_actor_hidden_in_game(bool(v))
                elif k == "materials" and isinstance(a, unreal.StaticMeshActor):
                    for i, p in enumerate(v):
                        if p:
                            a.static_mesh_component.set_material(i, unreal.load_asset(p.split(".")[0]))
                elif "." in k:
                    cname, prop = k.split(".", 1)
                    c = comps.get(cname)
                    if c is not None:
                        c.set_editor_property(prop, _deser(v, c.get_editor_property(prop)))
                changed += 1
            except Exception as ex:
                print("user_edits: could not re-apply", label, k, ex)
    return {"deleted": deleted, "values_reapplied": changed}


# ---- material instances ------------------------------------------------------------------------------------------
def _mi_params(mi):
    out = {}
    for p in mi.get_editor_property("scalar_parameter_values") or []:
        out["s:" + str(p.parameter_info.name)] = round(p.parameter_value, 5)
    for p in mi.get_editor_property("vector_parameter_values") or []:
        out["v:" + str(p.parameter_info.name)] = _ser(p.parameter_value)
    for p in mi.get_editor_property("texture_parameter_values") or []:
        out["t:" + str(p.parameter_info.name)] = _ser(p.parameter_value)
    try:
        for n in MEL.get_static_switch_parameter_names(mi):
            out["w:" + str(n)] = MEL.get_material_instance_static_switch_parameter_value(mi, n)
    except Exception:
        pass
    o = mi.get_editor_property("base_property_overrides")
    out["two_sided"] = [o.get_editor_property("override_two_sided"), o.get_editor_property("two_sided")]
    out["parent"] = _ser(mi.get_editor_property("parent"))
    return out


def snapshot_mis(env, paths):
    st = _load(env, "mi_state.json", {})
    for p in paths:
        mi = unreal.load_asset(p)
        if mi is not None:
            st[p] = _mi_params(mi)
    _save(env, "mi_state.json", st)
    return len(st)


def collect_mis(env, paths=None):
    """Material instances whose parameters differ from the last snapshot were edited by the user: record them."""
    st = _load(env, "mi_state.json", {})
    ov = _load(env, "user_overrides.json", {"deleted": [], "changed": {}, "materials": []})
    found = []
    for p, before in st.items():
        if paths is not None and p not in paths:
            continue
        mi = unreal.load_asset(p)
        if mi is None:
            continue
        if _mi_params(mi) != before and p not in ov["materials"]:
            ov["materials"].append(p)
            found.append(p)
    _save(env, "user_overrides.json", ov)
    return found


def user_mi_paths(env):
    return set(_load(env, "user_overrides.json", {}).get("materials", []))


def capture_mis(paths):
    """The current parameters of material instances (the user's edited state), to put back after a rewrite."""
    out = {}
    for p in paths:
        mi = unreal.load_asset(p)
        if mi is not None:
            out[p] = _mi_params(mi)
    return out


def restore_mis(saved):
    """Put captured parameters back exactly (after build_assets rewrote the instance)."""
    n = 0
    for p, params in saved.items():
        mi = unreal.load_asset(p)
        if mi is None:
            continue
        parent = params.get("parent")
        if parent:
            MEL.set_material_instance_parent(mi, unreal.load_asset(parent.split(".")[0]))
        MEL.clear_all_material_instance_parameters(mi)
        for k, v in params.items():
            kind, _, name = k.partition(":")
            if kind == "s":
                MEL.set_material_instance_scalar_parameter_value(mi, name, v)
            elif kind == "v":
                MEL.set_material_instance_vector_parameter_value(mi, name, unreal.LinearColor(*v))
            elif kind == "t" and v:
                MEL.set_material_instance_texture_parameter_value(mi, name, unreal.load_asset(v.split(".")[0]))
            elif kind == "w":
                MEL.set_material_instance_static_switch_parameter_value(mi, name, bool(v))
        unreal.EditorAssetLibrary.save_loaded_asset(mi, only_if_is_dirty=False)
        n += 1
    return n


def mi_paths(root):
    """Every material instance under <root>/Materials/Instances (asset paths without the object suffix)."""
    return [a.split(".")[0] for a in unreal.EditorAssetLibrary.list_assets(f"{root}/Materials/Instances", recursive=False)]
