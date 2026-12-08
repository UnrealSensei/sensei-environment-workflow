"""Generated-asset intake (pipeline/generated-intake.md, steps 1-8). Runs inside Blender (Blender MCP).

  intake(raw, asset_id, env_prefix, size=(axis, metres), tier_px=2048, tri_budget=None, rot_z_deg=0,
         textures_dir="textures", hero_reason=None)
  budget_report()            # every working copy in 30_Generated against its size class
  route="marso-retopo"       # a Marso Retopology working copy: checked against RETOPO_CEILING (small 10K, medium 20K)
                             # ("tripo-retopo", the old name, is still accepted)

  1. Moves the raw import (object `raw`, as the Marso add-on imported it) to 30_Generated_source and hides it.
  2. Makes a working copy `<env_prefix>_gen_<asset_id>_v01` in 30_Generated with its own mesh data.
  3. Bakes the import rotation and scale into the mesh, then scales uniformly so the measured axis
     (size = ("z", 0.115) for the height, "x"/"y" for width/depth, or "max") hits the target.
  4. Optional rot_z_deg turns the asset so its front faces -Y. Origin = bottom-centre, placed at the world origin.
  5. Cleans by deletion only: removes loose fragments under 0.5 % of the vertex count (islands found on a welded
     scratch copy, deleted from the unwelded mesh). **It never welds, merges or decimates the mesh**:
     welding by distance scrambles the imported shading normals and swirls the texture (seen on a woven basket and
     a chair); decimating does the same. The generator's mesh is kept as delivered; a lighter
     version only comes from Marso Retopology (clean topology and clean UVs, done by Marso, never in Blender).
  6. No polygon reduction, but the count is checked against the prop's size: the report
     carries `size_class` (largest side: small up to 0.5 m, medium up to 1.5 m, large above), `tri_ceiling` and
     `over_budget`. Props of every size are generated at the lowest polygon option the model offers
     (LOWEST_OPTION_TRIS, 40K today: read the live catalogue and update it when that changes); large props too
     (they aim low and go higher only when the prop is a major element of the scene).
     `tri_budget` raises the ceiling for a hero prop or a major element whose shape needs more, and only together
     with `hero_reason` (the same reason goes in the manifest). **An over-budget prop is generated again at a lower option, within the regeneration
     limit; it is never reduced here.**
  7. Textures: every packed or external image the material uses is saved as an external PNG at tier_px
     (longest side) in <env>/textures/<asset_id>/ with a relative path and unpacked from the .blend.
     Materials are renamed <asset_id>__photoreal__<n>__v01.
  8. UV islands (scripts/blender/uv_islands.py): the report carries `uv_islands` (islands, share of faces in islands of
     3 faces or fewer, overlapping faces) and the object `uv_fragmented` / `uv_overlapping`. **Per-face UVs are never
     acceptable**; a fragmented or overlapping map is repaired with uv_islands.repair_folds(), which keeps the
     generator's islands, before Marso PBR or export.
  Returns a report with dims, tris before/after, fragments removed, texture files and the UV island figures.

    ns = {"__name__": "generated_intake"}
    exec(open(r"<project>/sensei/scripts/blender/generated_intake.py", encoding="utf-8").read(), ns)
    ns["intake"]("<raw object name>", "mug", "<env>", size=("z", 0.115), tier_px=2048)
"""
import math
import os

import bmesh
import bpy
from mathutils import Matrix, Vector

SRC = "30_Generated_source"
OUT = "30_Generated"

# Polygon count by prop size (full text in sensei/pipeline/rules.md, Polygon budget).
SIZE_CLASSES = (("small", 0.5), ("medium", 1.5), ("large", None))     # by the largest side in metres
LOWEST_OPTION_TRIS = 40_000     # the lowest polygon option of Tripo H3.1 and Hunyuan 3D 3.1 Pro in the Marso
                                # catalogue at the time of writing; update it from the live catalogue when that changes
# large: aims at the lowest option as well, higher only for a major element with a reason
TRI_CEILING = {"small": LOWEST_OPTION_TRIS, "medium": LOWEST_OPTION_TRIS, "large": LOWEST_OPTION_TRIS}
# Targets if the Tripo P2 pilot holds (then they replace the ceilings above for that model): not in force yet
P2_TARGET = {"small": 5_000, "medium": 20_000}
# poly_mode marso-retopo: the retopologised working copy's targets by size class.
# Composite piles take "medium" whatever their size: pass tri_budget=20000 with hero_reason="composite pile".
RETOPO_CEILING = {"small": 10_000, "medium": 20_000, "large": None}   # large: Marso's adaptive count
RETOPO_ROUTES = ("marso-retopo", "tripo-retopo")   # "tripo-retopo": the old name of the same check
BUDGET_TOLERANCE = 1.10         # a generator's count lands near its option, not on it


def _coll(name, parent=None):
    c = bpy.data.collections.get(name)
    if c is None:
        c = bpy.data.collections.new(name)
        (parent or bpy.context.scene.collection).children.link(c)
    return c


def _env_root():
    d = os.path.dirname(os.path.abspath(bpy.data.filepath))
    for _ in range(5):
        if os.path.exists(os.path.join(d, "brief.md")):
            return d
        d = os.path.dirname(d)
    return os.path.dirname(os.path.abspath(bpy.data.filepath))


def _tris(me):
    return sum(len(p.vertices) - 2 for p in me.polygons)


def _write(img, path, tier_px=None):
    """Write img's pixels to path (PNG), optionally downsized to tier_px on the longest side."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = img.copy()
    w, h = tmp.size
    if tier_px and max(w, h) > tier_px:
        s = tier_px / max(w, h)
        tmp.scale(max(1, round(w * s)), max(1, round(h * s)))
    tmp.filepath_raw = path
    tmp.file_format = "PNG"
    tmp.save()
    bpy.data.images.remove(tmp)


def _external(path, name, colorspace):
    img = bpy.data.images.load(path, check_existing=False)
    img.filepath = bpy.path.relpath(path)
    img.name = name
    img.colorspace_settings.name = colorspace
    return img


# Marso wires its ior map into Specular IOR Level; both sockets give the role "ior"
_SOCKET_ROLE = {"Base Color": "albedo", "Metallic": "metallic", "Roughness": "roughness", "IOR": "ior",
                "Specular IOR Level": "ior", "Normal": "normal", "Alpha": "alpha", "Emission Color": "emission"}


def map_role(tex_node, nt):
    """The map's role from what it feeds (BSDF input or Normal Map), following the graph forward; falls back to
    the image name. Names alone fail on re-intake (images renamed to *_source)."""
    frontier, seen = [tex_node], set()
    while frontier:
        n = frontier.pop()
        if n in seen:
            continue
        seen.add(n)
        for link in nt.links:
            if link.from_node != n:
                continue
            to = link.to_node
            if to.type == "NORMAL_MAP":
                return "normal"
            if to.type == "DISPLACEMENT":
                return "displacement"
            if to.type == "BSDF_PRINCIPLED":
                return _SOCKET_ROLE.get(link.to_socket.name, link.to_socket.name.lower().replace(" ", "_"))
            frontier.append(to)
    base = tex_node.image.name.split(".")[0]
    if base.endswith("_source"):
        base = base[: -len("_source")]
    return base.rsplit("_", 1)[-1]


def _same_picture(img, path, tol=0.01):
    """True when the file at path shows what img shows: same size and a mean difference under tol on a pixel sample."""
    import numpy as np
    other = bpy.data.images.load(path, check_existing=False)
    try:
        if tuple(other.size) != tuple(img.size):
            return False
        n = img.size[0] * img.size[1] * img.channels
        if n == 0 or other.channels != img.channels:
            return False
        pa, pb = np.empty(n, dtype=np.float32), np.empty(n, dtype=np.float32)
        img.pixels.foreach_get(pa)
        other.pixels.foreach_get(pb)
        step = max(1, n // 400000)
        return float(np.abs(pa[::step] - pb[::step]).mean()) < tol
    finally:
        bpy.data.images.remove(other)


def _save_texture(img, root, asset_id, role, tier_px):
    """Original (full res) -> textures/_source/<asset>/, tier copy -> textures/<asset>/; both external, relative.
    The raw import's image is repointed to the unpacked original; returns the tier image for the working copy."""
    cs = img.colorspace_settings.name
    src_path = os.path.join(root, "_source", asset_id, f"{asset_id}_{role}.png")
    if not os.path.exists(src_path):
        _write(img, src_path)
    elif os.path.normcase(os.path.abspath(bpy.path.abspath(img.filepath or ""))) != os.path.normcase(os.path.abspath(src_path)):
        # A source file of that name is there already and this image is not it. Reusing it silently puts an earlier
        # run's maps (other UVs) on the mesh. Same picture: fine; another one: refuse.
        if not _same_picture(img, src_path):
            raise RuntimeError(f"{os.path.relpath(src_path, _env_root())} exists and holds a different image than "
                               f"{img.name!r}: use a new asset id, or remove the stale files of the earlier run first")
    if img.packed_file:
        img.unpack(method="REMOVE")
    img.filepath = bpy.path.relpath(src_path)
    img.source = "FILE"
    img.reload()
    img.colorspace_settings.name = cs
    img.name = f"{asset_id}_{role}_source.png"
    tier_path = os.path.join(root, asset_id, f"{asset_id}_{role}.png")
    _write(img, tier_path, tier_px)
    return _external(tier_path, f"{asset_id}_{role}.png", cs), tier_path


def externalize_material(mat, asset_id, tier_px=4096, textures_dir="textures", rename=None):
    """For Marso Retexture results (maps packed into the .blend): originals to textures/_source/<asset>/,
    tier copies to textures/<asset>/, relative paths, unpacked. Optionally renames the material."""
    root = os.path.join(_env_root(), textures_dir)
    files = []
    nt = mat.node_tree
    # Only maps the shader uses. A Marso Edit Texture on a generated mesh leaves the generator's own image nodes in
    # the material, unlinked; saving those too writes the old maps under the same role names, and the new maps are
    # then reloaded from the old files. Dead nodes are removed, and two live maps
    # with one role are refused instead of overwriting each other.
    live = [n for n in nt.nodes if n.type == "TEX_IMAGE" and n.image is not None and _reaches_shader(n, nt)]
    for n in [n for n in nt.nodes if n.type == "TEX_IMAGE" and n not in live]:
        nt.nodes.remove(n)
    roles = {}
    for n in live:
        if n.image.name.startswith(asset_id + "_"):
            continue
        role = map_role(n, nt)
        if role in roles and roles[role] != n.image:
            raise RuntimeError(f"{mat.name}: two different images feed the role {role!r} "
                               f"({roles[role].name}, {n.image.name}); not saving one over the other")
        roles[role] = n.image
    for n in live:
        if n.image.name.startswith(asset_id + "_"):
            continue
        role = map_role(n, nt)
        tier_img, path = _save_texture(n.image, root, asset_id, role, tier_px)
        n.image = tier_img
        files.append(os.path.relpath(path, _env_root()))
    if rename:
        mat.name = rename
    return files


def _reaches_shader(node, nt):
    """True when the node's output ends up in a shader node or the material output."""
    frontier, seen = [node], set()
    while frontier:
        n = frontier.pop()
        if n in seen:
            continue
        seen.add(n)
        for link in nt.links:
            if link.from_node != n:
                continue
            to = link.to_node
            # a Displacement node counts even when its output is unwired: tile_displacement keeps the height map
            # in the material for the Unreal export and only cuts the link to the output
            if to.type.startswith("BSDF") or to.type in ("OUTPUT_MATERIAL", "EMISSION", "PRINCIPLED_VOLUME", "DISPLACEMENT"):
                return True
            frontier.append(to)
    return False


def _loose_fragments(me, frac=0.005, dist=0.00005):
    """Vertex indices of small floating pieces. Islands are found on positions welded in a scratch copy (so UV-seam
    splits don't count as separate pieces); the mesh itself is not changed."""
    key = {}
    rep = []
    for v in me.vertices:
        k = tuple(round(c / dist) for c in v.co)
        rep.append(key.setdefault(k, v.index))
    parent = list(range(len(me.vertices)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for e in me.edges:
        a, b = find(rep[e.vertices[0]]), find(rep[e.vertices[1]])
        if a != b:
            parent[a] = b
    groups = {}
    for i in range(len(me.vertices)):
        groups.setdefault(find(rep[i]), []).append(i)
    total = len(me.vertices)
    small = [i for g in groups.values() if len(g) < frac * total for i in g]
    return len(groups), small


def size_class(dims):
    """small / medium / large by the largest side in metres."""
    m = max(dims)
    for name, top in SIZE_CLASSES:
        if top is None or m <= top:
            return name


def poly_budget(dims, tris, tri_budget=None, hero_reason=None, route=None):
    """The size-class check of one generated prop: {"size_class", "tri_ceiling", "over_budget", "budget_note"}.
    `tri_budget` above the class ceiling counts only with `hero_reason`. route="marso-retopo" checks against the
    retopology targets (RETOPO_CEILING) instead of the generation option."""
    cls = size_class(dims)
    retopo = route in RETOPO_ROUTES
    ceiling, note = (RETOPO_CEILING if retopo else TRI_CEILING)[cls], ""
    if tri_budget:
        if ceiling is None or tri_budget <= ceiling:
            ceiling = tri_budget
        elif hero_reason:
            ceiling, note = tri_budget, f"hero budget {tri_budget:,}: {hero_reason}"
        else:
            note = (f"tri_budget {tri_budget:,} is above the {cls} ceiling {ceiling:,} and has no hero_reason: "
                    "the class ceiling stands")
    over = ceiling is not None and tris > ceiling * BUDGET_TOLERANCE
    if over:
        note = (note + "; " if note else "") + (
            f"{tris:,} triangles on a {cls} prop (largest side {max(dims):.2f} m), ceiling {ceiling:,}: " + (
                "run Marso retopology again at a lower face_limit" if retopo else
                "generate it again at a lower polygon option (within the regeneration limit)") +
            ", never reduce it in Blender")
    elif ceiling is None and not note:
        note = "large prop on Marso retopology: Marso's adaptive count; record it in the manifest"
    return {"size_class": cls, "tri_ceiling": ceiling, "over_budget": bool(over), "budget_note": note}


def budget_report(collection=OUT):
    """Every generated working copy against its size class. An object tagged `poly_exempt` (with the reason) is
    listed but not counted as over budget. Returns {"over_budget": [names], "assets": [...]}."""
    col = bpy.data.collections.get(collection)
    rows, over = [], []
    for o in (col.objects if col else []):
        if o.type != "MESH" or o.get("role") != "generated_working":
            continue
        dims = [round(d, 4) for d in o.dimensions]
        r = {"object": o.name, "dims": dims, "tris": _tris(o.data)}
        r.update(poly_budget(dims, r["tris"], o.get("tri_budget"), o.get("hero_reason"), o.get("route")))
        if o.get("poly_exempt"):
            r["exempt"] = str(o["poly_exempt"])
        elif r["over_budget"]:
            over.append(o.name)
        rows.append(r)
    return {"over_budget": over, "assets": rows}


def intake(raw, asset_id, env_prefix, size=("max", 0.1), tier_px=2048, tri_budget=None, rot_z_deg=0.0,
           textures_dir="textures", hero_reason=None, route=None):
    raw = bpy.data.objects[raw] if isinstance(raw, str) else raw
    if raw.type != "MESH":
        raise ValueError("raw import must be a mesh object")
    rep = {"raw": raw.name}
    # 1. raw import -> source collection, hidden
    src = _coll(SRC, _coll(OUT))
    for c in list(raw.users_collection):
        c.objects.unlink(raw)
    src.objects.link(raw)
    raw.hide_viewport = True
    raw.hide_render = True
    raw["asset_id"] = asset_id
    raw["role"] = "generated_source"
    # 2. working copy
    name = f"{env_prefix}_gen_{asset_id}_v01"
    old = bpy.data.objects.get(name)
    if old is not None:
        bpy.data.objects.remove(old, do_unlink=True)
    obj = raw.copy()
    obj.data = raw.data.copy()
    obj.data.name = name
    obj.name = name
    _coll(OUT).objects.link(obj)
    obj.hide_viewport = False
    obj.hide_render = False
    obj["role"] = "generated_working"
    # 3/4. bake transform, turn, scale, bottom-centre origin at the world origin
    me = obj.data
    mw = obj.matrix_world.copy()
    me.transform(Matrix.Rotation(math.radians(rot_z_deg), 4, "Z") @ mw)
    obj.matrix_world = Matrix.Identity(4)
    co = [v.co for v in me.vertices]
    lo = Vector((min(c.x for c in co), min(c.y for c in co), min(c.z for c in co)))
    hi = Vector((max(c.x for c in co), max(c.y for c in co), max(c.z for c in co)))
    dims = hi - lo
    axis, target = size
    meas = max(dims) if axis == "max" else dims["xyz".index(axis)]
    s = target / meas
    bc = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z))
    me.transform(Matrix.Scale(s, 4) @ Matrix.Translation(-bc))
    rep["raw_dims"] = [round(v, 3) for v in dims]
    rep["scale_factor"] = round(s, 4)
    # 5. clean by deletion only: never weld or decimate (both scramble the imported normals and texture)
    rep["tris_raw"] = _tris(me)
    rep["islands"], small = _loose_fragments(me)
    if small:
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.verts.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.verts[i] for i in small], context="VERTS")
        bm.to_mesh(me)
        bm.free()
    rep["fragment_verts_removed"] = len(small)
    rep["tris"] = _tris(me)
    co = [v.co for v in me.vertices]
    rep["dims"] = [round(max(c[i] for c in co) - min(c[i] for c in co), 4) for i in range(3)]
    # 6. the count against the prop's size: reported and tagged, never acted on here
    rep.update(poly_budget(rep["dims"], rep["tris"], tri_budget, hero_reason, route))
    if route:
        obj["route"] = route
    obj["size_class"], obj["over_budget"] = rep["size_class"], rep["over_budget"]
    if tri_budget:
        obj["tri_budget"] = int(tri_budget)
    if hero_reason:
        obj["hero_reason"] = hero_reason
    # 7. textures and material names
    root = os.path.join(_env_root(), textures_dir)
    files = []
    for mi, slot in enumerate(obj.material_slots):
        mat = slot.material
        if mat is None:
            continue
        mat = mat.copy()
        slot.link = "DATA"
        slot.material = mat
        mat.name = f"{asset_id}__photoreal__m{mi}__v01"
        mat.use_backface_culling = True    # project rule: culling on (imports arrive with it off)
        # only the maps the shader uses: Marso PBR on a Tripo mesh leaves Tripo's own image nodes in the material,
        # unlinked (they stay on the `_TRIPO` source object); saved too, they land in the asset's folder as
        # extra roles. The working copy's material drops them.
        for n in [n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and not _reaches_shader(n, mat.node_tree)]:
            mat.node_tree.nodes.remove(n)
        for n in mat.node_tree.nodes:
            if n.type == "TEX_IMAGE" and n.image is not None:
                role = map_role(n, mat.node_tree)
                if len(obj.material_slots) > 1:
                    role = f"m{mi}_{role}"
                tier_img, path = _save_texture(n.image, root, asset_id, role, tier_px)
                n.image = tier_img
                files.append(os.path.relpath(path, _env_root()))
    rep["textures"] = files
    obj["asset_id"] = asset_id
    # 8. UV islands: per-face UVs are never acceptable. Reported here and tagged on the object;
    # a fragmented or overlapping map is repaired with uv_islands.repair_folds() before Marso PBR or any export.
    uvi = _uv_islands()
    if uvi is not None:
        u = uvi["report"](obj)
        rep["uv_islands"] = {k: u.get(k) for k in ("uv", "islands", "faces_per_island", "small_share", "overlap_faces",
                                                   "fragmented", "overlapping")}
        obj["uv_fragmented"], obj["uv_overlapping"] = bool(u["fragmented"]), bool(u["overlapping"])
    else:
        rep["uv_islands"] = "not checked: uv_islands.py not found"
    return rep


def _uv_islands():
    """sensei/scripts/blender/uv_islands.py: beside this file, in the environment's scripts/lib/ snapshot, or in the project."""
    here = os.path.dirname(os.path.abspath(globals().get("__file__", "") or "."))
    env = _env_root()
    for d in (here, os.path.join(env, "scripts", "lib"),
              os.path.join(os.path.dirname(os.path.dirname(env)), "sensei", "scripts", "blender")):
        f = os.path.join(d, "uv_islands.py")
        if os.path.exists(f):
            ns = {"__name__": "uv_islands"}
            exec(open(f, encoding="utf-8").read(), ns)
            return ns
    return None
