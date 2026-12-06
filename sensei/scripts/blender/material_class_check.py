"""Material-class checks: the yes/no parts of PIPELINE.md § Material classes, made by a script instead of memory
(a check a script can make belongs in the script). Runs inside Blender (MCP or background).

Only one rule blocks (the gate); the others are warnings to read. Judgement calls (is a screen too bright?) stay
with the visual review. Tested on four environments (2–7 s each, file load included): the culling rule flagged 344
of 347 materials in an adopted scene, and Blender's culling flag doesn't reach Unreal, so it warns instead of
blocking.

  check()             every material used by a render-visible object:
                        fail  transparent_shadow  a transmissive material (Principled transmission, Glass or
                                                  Refraction BSDF) with no Transparent BSDF in its shader: Cycles
                                                  renders no caustics, so it blocks sun, sky and lamps behind it
                        warn  two_sided_tag       back-face culling off without the `two_sided` tag, or the tag with
                                                  culling still on (every material keeps culling on except the
                                                  alpha-card / single-plane class, which is tagged): untagged
                                                  culling-off materials hide flipped faces in EEVEE previews
                        warn  emissive_without_light  an emissive material on an object with no light within
                                                  `light_radius` m (fine for a sign that lights nothing; a lamp or
                                                  fire that should light its surroundings needs a real light)
                        fail  small_glass         TEMPORARY rule (to be retired): a small object
                                                  (largest side <= SMALL_MAX m: bottles, drinking glasses, cups,
                                                  jars, vials) with a transmissive material. Small props are solid
                                                  (glazed ceramic, wood, pewter, clay) because small glass needs
                                                  heavy per-object work in Unreal to look right. Thin panes (window
                                                  and lantern glazing, thinner than PANE_MAX) and large glass stay
                                                  glass. Off when the scene's `small_glass` property or
                                                  check(small_glass=...) is "glass"; default SMALL_GLASS_DEFAULT.
                        warn  displacement_in_blender  true displacement wired in Blender while the setting
                                                  `tile_displacement` is unreal-only (the default) and the material
                                                  isn't tagged `blender_displacement`: slow renders for no gain in
                                                  Unreal (tile_displacement.apply_setting() unwires it, keeping the
                                                  map for the export)
                        warn  displacement_undecided  a Marso tileable (image + Mapping node, `__marso__` in the
                                                  name) with no displacement decision recorded
                                                  (tile_displacement.decide(): needed or not, depth, reason)
                        fail  missing_texture     an image file a render-visible material or the world uses that
                                                  isn't on disk and isn't packed (pink in Blender, grey in Unreal,
                                                  and the exporter copies nothing); relink it or regenerate it
                        fail  data_map_srgb       an image that only feeds data inputs (roughness, metallic,
                                                  normal, bump, displacement, alpha, a Separate Color of a packed
                                                  ORM, a mask through a Fac or a ramp) but is tagged as a colour
                                                  space (sRGB): the gamma curve bends roughness and breaks normals,
                                                  and Unreal imports it with sRGB on. Images that also feed a colour
                                                  input directly (a colour map reused as a bump) are left alone.
                                                  Fix: fix_data_colorspace()
                        fail  flat_prop           a modelled prop (render-visible mesh in 20_Props_Modelled or
                                                  50_Dressing, not in 30_Generated) whose material has no image map
                                                  at all: a plain colour or bare procedural where the rule asks for
                                                  Marso Retexture and its full PBR set (spun
                                                  tableware can otherwise ship with flat colours). The
                                                  transmissive, emissive and metal classes are skipped (near-uniform
                                                  by rule). Fix: Retexture it (marso-blender-texture), or
                                                  exempt(materials, reason, check='flat_prop') for a material that
                                                  really is near-uniform (rubber, flat paint, wax, liquid)
                        warn  color_map_noncolor  an image tagged Non-Color that drives Base Color / Emission
                                                  directly (washed out); a mask through a Fac is fine
                      (the three image checks come from EL4CTEO/blender-skills' asset QA)
                        fail  displaced_join      where two parts' displaced tileables meet (tile_displacement.joins()):
                                                  the two sides displace more than STEP_TOL
                                                  apart (the tile doesn't run on through the join: a step and a slit),
                                                  or one side's edge is shared with its part's buried face and leans
                                                  off its own face (unsplit: split_buried()), or a face hidden in the
                                                  join keeps its edge where the visible face sinks into a joint and
                                                  stands out as a fin, a dark line down the join in Cycles and Unreal
                                                  (fin: tile_displacement.open_joins()). Only materials with a
                                                  decided height map (`disp_needed`) count
                        warn  displaced_edge      hard edges inside one part between two visible displaced faces: the
                                                  export splits them, each face moves along its own normal and the
                                                  arris opens by about angle x deepest offset (Cycles hides this; the
                                                  review in tile_displacement.review_on() shows it)
  gate()              check() + raise if anything fails (geometry-gate checkpoints and before an engine export)
  fix_transparent_shadow(mats=None)  the fix for the gate: shadow rays see a Transparent BSDF (colour = the
                      glass's base colour), camera rays still see the glass; default = every failing material
  solidify_small_glass(objects=None)  the fix for small_glass: each flagged object gets an opaque copy of its
                      glass material (`<name>_solid`: same hue, no transmission, glaze-like roughness), so glass
                      shared with panes or large objects stays glass there; assign a better material (wood,
                      pewter, clay) where the object calls for one
  fix_data_colorspace(images=None)  set the images data_map_srgb flags to Non-Color (per image: every material
                      sharing it changes). Re-run the reference comparison afterwards: roughness reads differently.
  image_issues(scene=None)  the three image checks on their own
  tag_two_sided(mats) tag materials as two-sided and switch their culling off (alpha cards, single-plane panes)
  exempt(mats, why)   record a reason on materials the gate should accept as they are (e.g. glass in a scene whose
                      lighting is locked, or an adopted scene whose reference was rendered with it); listed under
                      `exempt` in every report, like validate_placement's allow_overlap

    ns = {"__name__": "material_class_check"}
    exec(open(r"<project>/sensei/scripts/blender/material_class_check.py", encoding="utf-8").read(), ns)
    print(ns["check"]())
"""
import os

import bpy
from mathutils import Vector

TAG = "two_sided"
EXEMPT_COLORSPACE = "mcc_exempt_colorspace"   # per image, for data_map_srgb
EXEMPT = "mcc_exempt"                     # per material, for transparent_shadow
EXEMPT_SMALL = "mcc_exempt_small_glass"   # per material, for small_glass
EXEMPT_FLAT = "mcc_exempt_flat"           # per material, for flat_prop
PROP_COLLECTIONS = ("20_Props_Modelled", "50_Dressing")
NOT_PROP_COLLECTIONS = ("30_Generated", "40_Assembly", "45_Backdrop", "60_Lighting", "70_Cameras", "00_Layout")
# TEMPORARY rule: small glass props are made solid. Retire it by setting this to "glass"
# (and removing the rule from WORKFLOW.md, PIPELINE.md § Material classes and settings.md `small_glass`).
SMALL_GLASS_DEFAULT = "solid"
SMALL_MAX = 0.6     # m, largest side of a "small" object
PANE_MAX = 0.006    # m, thinner than this = a pane (glazing), which stays glass
TRANSMISSIVE = {"BSDF_GLASS", "BSDF_REFRACTION"}


def _hidden_collections(scene):
    """Collections that don't render (hide_render, or a 90_Archive tree), including their children."""
    out = set()

    def walk(col, hidden):
        hidden = hidden or col.hide_render or col.name.startswith("90_Archive")
        if hidden:
            out.add(col.name)
        for c in col.children:
            walk(c, hidden)
    for c in scene.collection.children:
        walk(c, False)
    return out


def _render_objects(scene=None):
    scene = scene or bpy.context.scene
    hidden = _hidden_collections(scene)
    return [o for o in scene.objects if not o.hide_render
            and not any(c.name in hidden for c in o.users_collection)]


def _output(tree):
    outs = [n for n in tree.nodes if n.type in ("OUTPUT_MATERIAL", "GROUP_OUTPUT")]
    for n in outs:
        if getattr(n, "is_active_output", False) and getattr(n, "target", "ALL") in ("ALL", "CYCLES"):
            return n
    return outs[0] if outs else None


def _shader_nodes(tree, depth=0):
    """Nodes that feed the active output (inside node groups too)."""
    out = _output(tree)
    if out is None or depth > 8:
        return []
    seen, stack, nodes = set(), [out], []
    while stack:
        n = stack.pop()
        if n.name in seen:
            continue
        seen.add(n.name)
        nodes.append(n)
        if n.type == "GROUP" and n.node_tree:
            nodes += _shader_nodes(n.node_tree, depth + 1)
        for s in n.inputs:
            for link in s.links:
                if link.is_valid and not link.is_muted:
                    stack.append(link.from_node)
    return nodes


def _input(node, *names):
    for nm in names:
        s = node.inputs.get(nm)
        if s is not None:
            return s
    return None


def _nonzero(sock):
    if sock is None:
        return False
    if sock.is_linked:
        return True
    v = sock.default_value
    try:
        return any(abs(x) > 1e-4 for x in v[:3])
    except TypeError:
        return abs(v) > 1e-4


def classify(mat):
    """Detected traits of a material (not its recorded class): transmissive, has_transparent, emissive."""
    t = {"transmissive": False, "has_transparent": False, "emissive": False}
    if not (mat.use_nodes and mat.node_tree):
        return t
    for n in _shader_nodes(mat.node_tree):
        if n.type == "BSDF_PRINCIPLED":
            if _nonzero(_input(n, "Transmission Weight", "Transmission")):
                t["transmissive"] = True
            if _nonzero(_input(n, "Emission Strength")) and _nonzero(_input(n, "Emission Color", "Emission")):
                t["emissive"] = True
        elif n.type in TRANSMISSIVE:
            t["transmissive"] = True
        elif n.type == "BSDF_TRANSPARENT":
            t["has_transparent"] = True
        elif n.type == "EMISSION" and _nonzero(_input(n, "Strength")) and _nonzero(_input(n, "Color")):
            t["emissive"] = True
    return t


def _bbox_world(o):
    pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
    return Vector([min(p[i] for p in pts) for i in range(3)]), Vector([max(p[i] for p in pts) for i in range(3)])


def _near_light(o, lights, radius):
    lo, hi = _bbox_world(o)
    lo, hi = lo - Vector((radius,) * 3), hi + Vector((radius,) * 3)
    return any(all(lo[i] <= p[i] <= hi[i] for i in range(3)) for p in lights)


def _small_glass_mode(scene=None, small_glass=None):
    scene = scene or bpy.context.scene
    return str(small_glass or scene.get("small_glass") or SMALL_GLASS_DEFAULT)


def small_glass_slots(scene=None):
    """(object, slot index, material) for every small, non-pane render object whose slot holds a transmissive
    material that isn't exempted from small_glass."""
    out, cache = [], {}
    for o in _render_objects(scene):
        if o.type != "MESH":
            continue
        dims = sorted(o.dimensions)
        if dims[2] > SMALL_MAX or dims[0] < PANE_MAX:
            continue
        for i, slot in enumerate(o.material_slots):
            m = slot.material
            if m is None or m.get(EXEMPT_SMALL):
                continue
            if m.name not in cache:
                cache[m.name] = classify(m)["transmissive"]
            if cache[m.name]:
                out.append((o, i, m))
    return out


# ---- image checks (missing files, colour space) ------------------------------------------------------------------
PRINCIPLED_COLOR = {"Base Color", "Emission Color", "Emission", "Specular Tint", "Sheen Tint", "Coat Tint",
                    "Subsurface Color"}
PRINCIPLED_DATA = {"Roughness", "Metallic", "Normal", "Alpha", "Specular IOR Level", "Specular", "Coat Weight",
                   "Coat Roughness", "Coat Normal", "Transmission Weight", "Transmission", "Subsurface Weight",
                   "Anisotropic", "Anisotropic Rotation", "Sheen Weight", "Sheen Roughness", "IOR", "Tangent",
                   "Thin Film Thickness", "Diffuse Roughness"}
DATA_NODES = {"NORMAL_MAP", "BUMP", "DISPLACEMENT", "VECTOR_DISPLACEMENT"}
# nodes whose output is a scalar or vector derived from the input: past them the image is used as data
SCALAR_NODES = {"VALTORGB", "MATH", "SEPARATE_COLOR", "SEPRGB", "SEPXYZ", "SEPARATE_XYZ", "RGBTOBW", "MAP_RANGE",
                "VECT_MATH", "CLAMP", "FLOAT_CURVE"}


def _uses(sock, depth=8, scalar=False):
    """How an image's Color output is used downstream: {"color"} for a colour input reached directly (through
    colour nodes), {"data"} for data inputs or anything reached through a Fac / scalar node, {"unknown"} past a
    node group. Follows the links of one node tree."""
    res = set()
    for lk in sock.links:
        if not lk.is_valid or lk.is_muted:
            continue
        n, s = lk.to_node, lk.to_socket
        sc = scalar or s.name in ("Fac", "Factor") or n.type in SCALAR_NODES
        if n.type == "BSDF_PRINCIPLED":
            if s.name in PRINCIPLED_COLOR:
                res.add("data" if sc else "color")
            elif s.name in PRINCIPLED_DATA:
                res.add("data")
            continue
        if n.type in DATA_NODES:
            res.add("data")
            continue
        if n.type.startswith("BSDF_") or n.type in ("EMISSION", "SUBSURFACE_SCATTERING", "BACKGROUND", "HOLDOUT"):
            res.add(("data" if sc else "color") if s.name == "Color" else "data")
            continue
        if n.type == "OUTPUT_MATERIAL":
            res.add("data" if (sc or s.name != "Surface") else "color")
            continue
        if n.type in ("GROUP", "GROUP_OUTPUT", "OUTPUT_WORLD"):
            res.add("unknown")
            continue
        if depth:
            for o in n.outputs:
                res |= _uses(o, depth - 1, sc)
    return res


def _image_nodes(tree, seen=None):
    """Every Image Texture / Environment Texture node in a tree, node groups included."""
    seen = seen if seen is not None else set()
    if tree is None or tree.name in seen:
        return []
    seen.add(tree.name)
    out = []
    for n in tree.nodes:
        if n.type in ("TEX_IMAGE", "TEX_ENVIRONMENT"):
            out.append(n)
        elif n.type == "GROUP" and n.node_tree:
            out += _image_nodes(n.node_tree, seen)
    return out


def _file_missing(img):
    if img.packed_file or img.source not in ("FILE", "SEQUENCE", "MOVIE", "TILED"):
        return False
    path = bpy.path.abspath(img.filepath, library=img.library)
    if img.source == "TILED":
        path = path.replace("<UDIM>", "1001").replace("<UVTILE>", "u1_v1")
    return not os.path.exists(path)


def _colour_tagged(img):
    cs = img.colorspace_settings
    return not cs.is_data and "linear" not in cs.name.lower() and cs.name not in ("Non-Color", "Raw")


def image_issues(scene=None):
    """missing_texture, data_map_srgb (fail) and color_map_noncolor (warn) for every image that a render-visible
    material or the world uses. One entry per image, with the materials that use it."""
    scene = scene or bpy.context.scene
    trees = {}
    for o in _render_objects(scene):
        for slot in getattr(o, "material_slots", []):
            m = slot.material
            if m and m.node_tree:
                trees.setdefault(m.name, m.node_tree)
    if scene.world and scene.world.node_tree:
        trees.setdefault(f"world:{scene.world.name}", scene.world.node_tree)
    imgs = {}
    for owner, tree in trees.items():
        for n in _image_nodes(tree):
            if n.image is None:
                continue
            e = imgs.setdefault(n.image.name, {"img": n.image, "uses": set(), "materials": set()})
            e["uses"] |= _uses(n.outputs["Color"])
            e["materials"].add(owner)
    missing, srgb, noncolor, exempt = [], [], [], []
    for name, e in sorted(imgs.items()):
        img = e["img"]
        mats = sorted(e["materials"])
        entry = {"image": name, "materials": len(mats), "example": mats[0]}
        if _file_missing(img):
            missing.append({**entry, "path": img.filepath})
        uses = e["uses"]
        if "data" in uses and not ({"color", "unknown"} & uses) and _colour_tagged(img):
            if img.get(EXEMPT_COLORSPACE):
                exempt.append({**entry, "check": "data_map_srgb", "reason": str(img[EXEMPT_COLORSPACE])})
            else:
                srgb.append({**entry, "colorspace": img.colorspace_settings.name})
        if "color" in uses and img.colorspace_settings.is_data:
            noncolor.append(entry)
    return {"images": len(imgs), "missing_texture": missing, "data_map_srgb": srgb,
            "color_map_noncolor": noncolor, "exempt": exempt}


def fix_data_colorspace(images=None):
    """Tag the images data_map_srgb flags (or the given ones) Non-Color. Per image datablock, so every material
    sharing the image changes with it. Returns the names changed."""
    if images is None:
        images = [x["image"] for x in image_issues()["data_map_srgb"]]
    done = []
    for img in images:
        img = bpy.data.images[img] if isinstance(img, str) else img
        if not img.colorspace_settings.is_data:
            img.colorspace_settings.name = "Non-Color"
            done.append(img.name)
    return done


def _collection_paths(scene):
    """Collection name -> names of it and every ancestor (so a nested 50_Dressing/tables counts as dressing)."""
    out = {}

    def walk(col, chain):
        chain = chain + [col.name]
        out[col.name] = chain
        for c in col.children:
            walk(c, chain)
    for c in scene.collection.children:
        walk(c, [])
    return out


def _is_prop(o, paths):
    if o.type != "MESH":
        return False
    names = [n for c in o.users_collection for n in paths.get(c.name, [c.name])]
    if any(n.startswith(NOT_PROP_COLLECTIONS) for n in names):
        return False
    return any(n.startswith(PROP_COLLECTIONS) for n in names)


def _is_metal(m):
    b = next((n for n in _shader_nodes(m.node_tree) if n.type == "BSDF_PRINCIPLED"), None) if m.node_tree else None
    if b is None:
        return False
    s = b.inputs.get("Metallic")
    return s is not None and not s.is_linked and s.default_value >= 0.5


def flat_props(scene=None):
    """Materials on modelled props with no image map at all (the flat_prop check), one entry per material."""
    scene = scene or bpy.context.scene
    paths = _collection_paths(scene)
    per, exempt = {}, []
    for o in _render_objects(scene):
        if not _is_prop(o, paths):
            continue
        for slot in o.material_slots:
            m = slot.material
            if m is None or m.name in per:
                if m is not None and m.name in per:
                    per[m.name]["objects"] += 1
                continue
            t = classify(m)
            if t["transmissive"] or t["emissive"] or _is_metal(m) or (m.use_nodes and _image_nodes(m.node_tree)):
                continue
            per[m.name] = {"material": m.name, "objects": 1, "example": o.name}
    fail = []
    for name, e in per.items():
        m = bpy.data.materials[name]
        if m.get(EXEMPT_FLAT):
            exempt.append({**e, "check": "flat_prop", "reason": str(m[EXEMPT_FLAT])})
        else:
            fail.append(e)
    return {"flat_prop": fail, "exempt": exempt}


_HERE = globals().get("__file__")


def _td():
    """tile_displacement.py from next to this file (or the project's scripts/blender)."""
    ns = globals().get("_TD")
    if ns:
        return ns
    cands = [os.path.join(os.path.dirname(_HERE), "tile_displacement.py")] if _HERE else []
    if bpy.data.filepath:
        d = os.path.dirname(bpy.data.filepath)
        for _ in range(5):
            cands.append(os.path.join(d, "sensei", "scripts", "blender", "tile_displacement.py"))
            cands.append(os.path.join(d, "scripts", "lib", "tile_displacement.py"))
            d = os.path.dirname(d)
    for p in cands:
        if os.path.exists(p):
            ns = {"__name__": "tile_displacement", "__file__": p}
            exec(compile(open(p, encoding="utf-8").read(), p, "exec"), ns)
            globals()["_TD"] = ns
            return ns
    raise FileNotFoundError("tile_displacement.py not found")


def displaced_joins(scene=None):
    """The displaced_join fails and displaced_edge warnings (tile_displacement.joins()); empty when no placed object
    carries a material with a decided height map."""
    scene = scene or bpy.context.scene
    td = _td()
    if not any(td["_disp_slots"](o) for o in td["_placed"](scene)):
        return {"fail": [], "warn": [], "joins": 0}
    j = td["joins"](scene)
    mat_of = lambda name: next((s.material.name for s in bpy.data.objects[name].material_slots
                                if s.material and s.material.get("disp_needed")), "?")
    fail = [{"material": s["materials"][0], "objects": s["objects"], "step_mm": s["step_mm"], "at": s["at"],
             "kind": "step"} for s in j["steps"]]
    fail += [{"material": mat_of(u["object"]), "object": u["object"], "edges": u["edges"],
              "moves_mm": u["moves_mm"], "kind": "unsplit"} for u in j["unsplit"]]
    fail += [{"material": mat_of(u["object"]), "object": u["object"], "edges": u["edges"],
              "stands_out_mm": u["stands_out_mm"], "kind": "fin"} for u in j["fins"]]
    warn = [{"material": mat_of(e["object"]), **e} for e in j["exposed"]]
    return {"fail": fail, "warn": warn, "joins": j["joins"]}


def check(light_radius=1.0, scene=None, small_glass=None):
    objs = _render_objects(scene)
    lights = [o.matrix_world.translation for o in objs if o.type == "LIGHT"]
    users = {}
    for o in objs:
        for slot in getattr(o, "material_slots", []):
            if slot.material:
                users.setdefault(slot.material.name, []).append(o)
    fail = {"transparent_shadow": [], "small_glass": []}
    warn = {"two_sided_tag": [], "emissive_without_light": [], "displacement_in_blender": [],
            "displacement_undecided": []}
    td_mode = str((scene or bpy.context.scene).get("tile_displacement") or "unreal-only")
    exempt = []
    for name, obs in sorted(users.items()):
        m = bpy.data.materials[name]
        t = classify(m)
        if t["transmissive"] and not t["has_transparent"]:
            entry = {"material": name, "objects": len(obs), "example": obs[0].name}
            if m.get(EXEMPT):
                exempt.append({**entry, "check": "transparent_shadow", "reason": str(m[EXEMPT])})
            else:
                fail["transparent_shadow"].append(entry)
        tagged = bool(m.get(TAG))
        if tagged == m.use_backface_culling:
            warn["two_sided_tag"].append({"material": name, "culling": m.use_backface_culling, "tagged": tagged,
                                          "example": obs[0].name})
        if td_mode in ("unreal-only", "off") and not m.get("blender_displacement") and m.use_nodes and m.node_tree                 and m.displacement_method in ("DISPLACEMENT", "BOTH"):
            o = _output(m.node_tree)
            if o is not None and o.type == "OUTPUT_MATERIAL" and o.inputs["Displacement"].is_linked:
                warn["displacement_in_blender"].append({"material": name, "objects": len(obs), "example": obs[0].name})
        if "__marso__" in name and m.use_nodes and m.node_tree and "disp_needed" not in m:
            types = {n.type for n in m.node_tree.nodes}
            if "TEX_IMAGE" in types and "MAPPING" in types:
                warn["displacement_undecided"].append({"material": name, "objects": len(obs), "example": obs[0].name})
        if t["emissive"]:
            # backdrops deliberately light nothing (45_Backdrop, backdrop.py)
            lonely = [o.name for o in obs if not _near_light(o, lights, light_radius)
                      and not any(c.name.startswith("45_Backdrop") for c in o.users_collection)]
            if lonely:
                warn["emissive_without_light"].append({"material": name, "objects": len(lonely),
                                                       "example": lonely[0]})
    mode = _small_glass_mode(scene, small_glass)
    if mode == "solid":
        per = {}
        for o, _i, m in small_glass_slots(scene):
            e = per.setdefault(m.name, {"material": m.name, "objects": 0, "example": o.name, "largest_m": 0.0})
            e["objects"] += 1
            e["largest_m"] = round(max(e["largest_m"], max(o.dimensions)), 3)
        fail["small_glass"] = list(per.values())
        for name, obs in sorted(users.items()):
            m = bpy.data.materials[name]
            if m.get(EXEMPT_SMALL) and classify(m)["transmissive"]:
                exempt.append({"material": name, "objects": len(obs), "example": obs[0].name,
                               "check": "small_glass", "reason": str(m[EXEMPT_SMALL])})
    imgs = image_issues(scene)
    fail["missing_texture"] = imgs["missing_texture"]
    fail["data_map_srgb"] = imgs["data_map_srgb"]
    warn["color_map_noncolor"] = imgs["color_map_noncolor"]
    exempt += imgs["exempt"]
    fp = flat_props(scene)
    fail["flat_prop"] = fp["flat_prop"]
    exempt += fp["exempt"]
    dj = displaced_joins(scene)
    fail["displaced_join"] = dj["fail"]
    warn["displaced_edge"] = dj["warn"]
    return {"checked": len(users), "lights": len(lights), "small_glass_rule": mode,
            "fail": {k: v for k, v in fail.items() if v}, "warn": {k: v for k, v in warn.items() if v},
            "exempt": exempt, "counts": {**{k: len(v) for k, v in {**fail, **warn}.items()}, "exempt": len(exempt)}}


def gate(light_radius=1.0, scene=None, small_glass=None):
    rep = check(light_radius, scene, small_glass)
    if rep["checked"] == 0:
        raise RuntimeError("material_class_check checked 0 materials: nothing render-visible found")
    if rep["fail"]:
        msg = "; ".join(f"{k}: {len(v)} ({', '.join(x.get('material') or x['image'] for x in v[:5])}"
                        f"{', …' if len(v) > 5 else ''})" for k, v in rep["fail"].items())
        raise RuntimeError(f"material-class gate failed: {msg}. transparent_shadow: mix a Transparent BSDF in for "
                           f"shadow rays (fix_transparent_shadow), or exempt(materials, reason) when the look is "
                           f"approved and locked as it is. small_glass (temporary rule): small glass props are "
                           f"solid; solidify_small_glass() or give them a wood / ceramic / pewter / clay material, "
                           f"or exempt(materials, reason, check='small_glass') when the user asks for real glass. "
                           f"missing_texture: relink the file (or regenerate the map). data_map_srgb: "
                           f"fix_data_colorspace(), or exempt(images, reason, check='data_map_srgb') when the look "
                           f"is locked as it is. flat_prop: Retexture the modelled prop for a full PBR set "
                           f"(marso-blender-texture), or exempt(materials, reason, check='flat_prop') when the "
                           f"material really is near-uniform (rubber, flat paint, wax, liquid). displaced_join: run "
                           f"the tile on through the join (the UVs, a course variant or a variant's shift) so both "
                           f"sides read the same height, split_buried() for an edge that leans toward a buried "
                           f"face, and open_joins() for a fin (a hidden face's edge standing out of the join; run it "
                           f"again after any build or move) (tile_displacement.joins() lists them).")
    return rep


def fix_transparent_shadow(materials=None, color=None):
    """Make transmissive materials pass light in Cycles: shadow rays see a Transparent BSDF instead of the
    refractive shader (Light Path › Is Shadow Ray drives a Mix Shader in front of the output). Camera, glossy and
    diffuse rays still see the original shader, so the glass looks the same; what changes is the light behind it.
    The Transparent colour filters the light: `color`, else the Principled base colour (a green bottle casts a green
    shadow). Idempotent (nodes named mcc_shadow_*). The Unreal exporter still finds the Principled behind the mix.

    materials: names or materials; default = every material check() fails for transparent_shadow."""
    if materials is None:
        materials = [x["material"] for x in check()["fail"].get("transparent_shadow", [])]
    done = []
    for m in materials:
        m = bpy.data.materials[m] if isinstance(m, str) else m
        nt = m.node_tree
        if nt is None or "mcc_shadow_mix" in nt.nodes:
            continue
        out = _output(nt)
        if out is None or not out.inputs["Surface"].is_linked:
            continue
        src = out.inputs["Surface"].links[0].from_socket
        c = color
        if c is None:
            b = next((n for n in _shader_nodes(nt) if n.type == "BSDF_PRINCIPLED"), None)
            c = tuple(b.inputs["Base Color"].default_value) if b is not None else (1, 1, 1, 1)
        lp = nt.nodes.new("ShaderNodeLightPath"); lp.name = "mcc_shadow_path"
        tr = nt.nodes.new("ShaderNodeBsdfTransparent"); tr.name = "mcc_shadow_clear"
        tr.inputs["Color"].default_value = (c[0], c[1], c[2], 1.0)
        mix = nt.nodes.new("ShaderNodeMixShader"); mix.name = "mcc_shadow_mix"
        x, y = out.location
        lp.location, tr.location, mix.location = (x - 400, y + 260), (x - 400, y - 160), (x - 180, y)
        out.location = (x + 40, y)
        nt.links.new(lp.outputs["Is Shadow Ray"], mix.inputs["Fac"])
        nt.links.new(src, mix.inputs[1])
        nt.links.new(tr.outputs["BSDF"], mix.inputs[2])
        nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
        done.append(m.name)
    return done


def exempt(materials, reason, check="transparent_shadow"):
    """Accept materials as they are for one gate check ("transparent_shadow", "small_glass" or "flat_prop"), or images for
    "data_map_srgb", with a reason (shown in every report). An empty reason removes the exemption."""
    key = {"transparent_shadow": EXEMPT, "small_glass": EXEMPT_SMALL, "data_map_srgb": EXEMPT_COLORSPACE,
           "flat_prop": EXEMPT_FLAT}[check]
    pool = bpy.data.images if check == "data_map_srgb" else bpy.data.materials
    done = []
    for m in materials:
        m = pool[m] if isinstance(m, str) else m
        if reason:
            m[key] = str(reason)
        elif key in m:
            del m[key]
        done.append(m.name)
    return done


def _solid_copy(m, roughness):
    name = f"{m.name}_solid"
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    c = m.copy()
    c.name = name
    c["mcc_solid_from"] = m.name
    nt = c.node_tree
    if nt is not None:
        mix = nt.nodes.get("mcc_shadow_mix")      # undo fix_transparent_shadow: a solid object casts shadows
        if mix is not None:
            out = _output(nt)
            if mix.inputs[1].is_linked and out is not None:
                nt.links.new(mix.inputs[1].links[0].from_socket, out.inputs["Surface"])
            for nm in ("mcc_shadow_mix", "mcc_shadow_path", "mcc_shadow_clear"):
                if nm in nt.nodes:
                    nt.nodes.remove(nt.nodes[nm])
        for n in list(nt.nodes):
            if n.type == "BSDF_PRINCIPLED":
                sk = _input(n, "Transmission Weight", "Transmission")
                if sk is not None and not sk.is_linked:
                    sk.default_value = 0.0
                r = n.inputs.get("Roughness")
                if r is not None and not r.is_linked:
                    r.default_value = max(r.default_value, roughness)
                a = n.inputs.get("Alpha")
                if a is not None and not a.is_linked:
                    a.default_value = 1.0
            elif n.type in TRANSMISSIVE:
                p = nt.nodes.new("ShaderNodeBsdfPrincipled")
                p.location = n.location
                p.inputs["Base Color"].default_value = n.inputs["Color"].default_value
                p.inputs["Roughness"].default_value = roughness
                for link in list(n.outputs[0].links):
                    nt.links.new(p.outputs[0], link.to_socket)
                nt.nodes.remove(n)
    if hasattr(c, "surface_render_method"):
        c.surface_render_method = "DITHERED"
    return c


def solidify_small_glass(objects=None, roughness=0.35, scene=None):
    """Fix for the small_glass check (temporary rule): give each flagged object an opaque copy of its glass
    material (`<name>_solid`). Per slot, so the original glass stays on panes and large objects that share it.
    Instances sharing mesh data change together. objects: names or objects to limit it to; default = all flagged.
    Returns {material: solid copy name}. A wood, pewter or clay material may suit the object better: assign it."""
    want = None if objects is None else {o if isinstance(o, str) else o.name for o in objects}
    done = {}
    for o, i, m in small_glass_slots(scene):
        if want is not None and o.name not in want:
            continue
        c = _solid_copy(m, roughness)
        o.material_slots[i].material = c
        done[m.name] = c.name
    return done


def tag_two_sided(materials, on=True):
    """Tag materials of the alpha-card / single-plane class (and switch their culling off), or untag them."""
    done = []
    for m in materials:
        m = bpy.data.materials[m] if isinstance(m, str) else m
        if on:
            m[TAG] = True
        elif TAG in m:
            del m[TAG]
        m.use_backface_culling = not on
        done.append(m.name)
    return done
