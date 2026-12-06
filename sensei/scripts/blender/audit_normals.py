"""Normals audit and fix: catches inward-facing (flipped) faces before anything goes to a game engine.
Runs inside Blender (Blender MCP, or a background job).

Why: Blender (Cycles and EEVEE by default) renders both sides of every face, so a flipped face looks fine in
Blender. Unreal (and most real-time engines) cull back faces: a flipped surface disappears and you see through it
(e.g. a lathed pot showing the mesh behind it, a monitor stand you can see through).

  audit(objects=None)      every visible mesh (or the given ones), one entry per mesh datablock:
                             faces, flipped (faces whose winding disagrees with the outward direction Blender's
                             "Recalculate Outside" finds), closed (manifold), signed_volume (negative = inside out),
                             open_single_sided (planes etc.: their direction can't be inferred; checked by `expect`).
                             Faces whose material is tagged `two_sided` (alpha cards: leaf cards on a tree) are left
                             out: both their sides are drawn, and "Recalculate Outside" picks a side for each
                             loose card at random (tree masters made of loose leaf cards would be flagged for it).
                             Faces tagged `decal` (mesh decals) are left out the same way and checked by
                             decal_faces()
  decal_faces(objects=None)  mesh decals: each decal face must lie within 2 cm in front of one of its mesh's own
                           faces and face the same way
  fix(objects=None)        recalculates outward normals on meshes that audit() flags, keeping custom split normals'
                           shading where present; returns what it changed
  expect(obj, direction)   for open single-sided parts (a screen quad, a backplate): asserts the average face normal
                           points along `direction` in world space; returns the dot product
  facing_surfaces(objs)    open flat meshes (banners, signs, decals) whose faces point INTO the wall they hang on:
                           invisible in Unreal, which culls back faces
  flip_plane(obj)          reverse such a mesh's winding (UVs unchanged)
  topology(objects=None)   per mesh datablock: degenerate faces (zero area: no normal, so broken shading and
                           tangents in Unreal), zero-length edges, non-manifold edges (more than two faces on one
                           edge: "Recalculate Outside" can't decide a side there), wire edges and loose vertices
                           (adopted from EL4CTEO/blender-skills' asset QA)
  fix_topology(objects=None)  dissolves degenerate faces / zero-length edges and deletes loose wires and vertices
                           on the meshes topology() flags; never on generated meshes (they're kept as delivered)
  concave_quads(objects=None)  quads that are concave or twisted (a corner turns the wrong way): Blender draws them
                           split along the inside diagonal, Unreal triangulates the FBX quad itself and may take the
                           other one, so a triangle folds out past the face (e.g. a sliver of stone sticking out of
                           an arch's springer stones)
  split_concave(objects=None, dry_run=False, passes=4)  a quad with one reflex corner is split along the diagonal
                           through that corner (UVs kept, the new edge smooth); a bow-tie (two sides crossing) has no
                           good diagonal, so the short edge between its two reversed corners is collapsed (UVs merged)
                           and it becomes one triangle. Never undo it by merging triangle pairs by their normals (that
                           paired triangles of neighbouring quads in 8 meshes): restore from the previous .blend
  gate(objects=None)       audit + facing_surfaces + topology (degenerate faces, non-manifold edges) + decal_faces +
                           concave_quads, raise if anything fails (call at every geometry gate)

    ns = {"__name__": "audit_normals"}
    exec(open(r"<project>/sensei/scripts/blender/audit_normals.py", encoding="utf-8").read(), ns)
    print(ns["audit"]())
"""
import bmesh
import bpy
from mathutils import Vector


def _meshes(objects=None):
    objs = objects if objects is not None else [o for o in bpy.data.objects if o.type == "MESH"]
    seen, out = set(), []
    for o in objs:
        o = bpy.data.objects[o] if isinstance(o, str) else o
        if o.type == "MESH" and o.data.name not in seen and o.get("role") != "atmosphere":   # a volume's box has no surface
            seen.add(o.data.name)
            out.append(o)
    return out


def _one_sided(bm, me):
    """The faces whose direction "Recalculate Outside" can judge: all but those with a material tagged `two_sided`
    (alpha cards) or `decal` (mesh decals: loose quads floating just in front of the surface, whose side
    "Recalculate Outside" picks at random; decal_faces() checks them instead)."""
    skip = {i for i, m in enumerate(me.materials) if m is not None and (m.get("two_sided") or m.get("decal"))}
    return [f for f in bm.faces if f.material_index not in skip] if skip else list(bm.faces)


def decal_faces(objects=None, reach=0.02):
    """Mesh decals (faces whose material is tagged `decal`, e.g. crevice grime and leaks inside a kit part's
    plaster body) must face the same way as the surface they sit on and lie just in front of it:
    a ray from each decal face's centre back along its normal has to meet one of the mesh's own other faces within
    `reach` metres, facing the same way. Returns {"checked": meshes with decals, "faces": n, "backwards": {mesh: n},
    "floating": {mesh: n}}: backwards faces vanish in Unreal (back-face culled), floating ones stand off the wall."""
    from mathutils.bvhtree import BVHTree
    rep = {"checked": 0, "faces": 0, "backwards": {}, "floating": {}}
    for o in _meshes(objects):
        me = o.data
        dec = {i for i, m in enumerate(me.materials) if m is not None and m.get("decal")}
        if not dec:
            continue
        rep["checked"] += 1
        verts = [v.co.copy() for v in me.vertices]
        base = [p for p in me.polygons if p.material_index not in dec]
        if not base:
            rep["floating"][me.name] = sum(1 for p in me.polygons if p.material_index in dec)
            continue
        tree = BVHTree.FromPolygons(verts, [list(p.vertices) for p in base])
        back = flo = 0
        for p in me.polygons:
            if p.material_index not in dec:
                continue
            rep["faces"] += 1
            n = p.normal
            hit = tree.ray_cast(p.center + n * 1e-4, -n, reach)
            if hit[0] is not None:
                if hit[1].dot(n) < 0.5:
                    back += 1
                continue
            front = tree.ray_cast(p.center - n * 1e-4, n, reach)
            if front[0] is not None:
                back += 1          # the surface is in FRONT of the decal: the decal faces into the wall
            else:
                flo += 1
        if back:
            rep["backwards"][me.name] = back
        if flo:
            rep["floating"][me.name] = flo
    return rep


def _analyse(me):
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.faces.ensure_lookup_table()
    faces = _one_sided(bm, me)
    before = [f.normal.copy() for f in faces]
    closed = all(e.is_manifold for e in bm.edges) and len(bm.edges) > 0
    vol = bm.calc_volume(signed=True) if closed else None
    single = len(bm.faces) > 0 and all(e.is_boundary for e in bm.edges if len(e.link_faces) == 1) and \
        sum(1 for e in bm.edges if e.is_boundary) == len([e for e in bm.edges if len(e.link_faces) == 1]) and \
        len(bm.faces) <= 2
    if faces:
        bmesh.ops.recalc_face_normals(bm, faces=faces)
    flipped = sum(1 for f, n in zip(faces, before) if f.normal.dot(n) < 0)
    n_faces = len(bm.faces)
    two_sided = n_faces - len(faces)
    bm.free()
    return {"faces": n_faces, "flipped": flipped, "closed": closed, "two_sided_faces": two_sided,
            "signed_volume": round(vol, 6) if vol is not None else None, "open_single_sided": single}


def _judged(me):
    """The mesh whose winding answers for `me`. A mesh opened at its joins (tile_displacement.open_joins())
    has only lost faces hidden between two parts and keeps the rest as they were, but
    "Recalculate Outside" can guess the wrong side of the open copy (a ridge run open at both ends read as flipped);
    its closed source is judged instead."""
    src = bpy.data.meshes.get(me.get("open_of") or "")
    return src if src is not None else me


def _flat_open(o, r, thin=0.005):
    """Open meshes thinner than `thin` (banners, signs, cut-out boards) are single-sided like lone planes: Blender's
    "Recalculate Outside" picks an arbitrary side for them, so their direction is checked by facing_surfaces()."""
    return not r["closed"] and min(o.dimensions) <= thin


def audit(objects=None):
    rep = {}
    for o in _meshes(objects):
        r = _analyse(_judged(o.data))
        r["object"] = o.name
        if _flat_open(o, r):
            r["open_single_sided"] = True
        if r["open_single_sided"]:
            r["flipped"] = 0  # direction of a lone plane can't be inferred; use expect()
        rep[o.data.name] = r
    bad = {k: v for k, v in rep.items() if v["flipped"] or (v["signed_volume"] is not None and v["signed_volume"] < 0)}
    return {"checked": len(rep), "flagged": bad}


def fix(objects=None):
    changed = {}
    for o in _meshes(objects):
        me = o.data
        if _judged(me) is not me:
            continue          # an opened copy: fix its source, then tile_displacement.open_joins() makes it again
        r = _analyse(me)
        if r["open_single_sided"] or _flat_open(o, r) or not (r["flipped"] or (r["signed_volume"] is not None and r["signed_volume"] < 0)):
            continue
        bm = bmesh.new()
        bm.from_mesh(me)
        bmesh.ops.recalc_face_normals(bm, faces=_one_sided(bm, me))
        bm.to_mesh(me)
        bm.free()
        me.update()
        changed[me.name] = {"object": o.name, "faces_flipped_back": r["flipped"]}
    return changed


def expect(obj, direction):
    obj = bpy.data.objects[obj] if isinstance(obj, str) else obj
    rot = obj.matrix_world.to_3x3()
    n = Vector()
    for p in obj.data.polygons:
        n += (rot @ p.normal) * p.area
    return round(n.normalized().dot(Vector(direction).normalized()), 3)


def _is_volume(o):
    """Volume-only objects (haze boxes) don't count as a surface a plane is mounted on."""
    for s in getattr(o, "material_slots", []):
        m = s.material
        if m and m.use_nodes:
            out = next((n for n in m.node_tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
            if out and out.inputs["Volume"].is_linked and not out.inputs["Surface"].is_linked:
                return True
    return "haze" in o.name.lower()


def _cast(scene, dg, origin, direction, dist, skip):
    o = origin.copy()
    for _ in range(8):
        hit, loc, _n, _i, ob, _m = scene.ray_cast(dg, o, direction, distance=dist)
        if not hit:
            return None
        ob = ob.original
        if ob in skip or _is_volume(ob) or ob.hide_render:
            o = loc + direction * 1e-4
            continue
        return ob, (loc - origin).length
    return None


def facing_surfaces(objects=None, near=0.15, clear=0.3, thin=0.005):
    """Open flat meshes (banners, signs, decals, cut-out boards: one side only, thinner than `thin`) whose faces point
    INTO the surface they are mounted on: a solid lies within `near` m along the normal while the other side is open
    for `clear` m. Blender draws both sides so it looks right; Unreal culls the back and the object disappears
    (a hanging banner can stay invisible in Unreal for a whole sync cycle). Materials tagged `two_sided` are skipped.
    Returns {object: {"hits": surface, "dist": m}}."""
    scene = bpy.context.scene
    dg = bpy.context.evaluated_depsgraph_get()
    out = {}
    objs = objects if objects is not None else [o for o in bpy.data.objects if o.type == "MESH"]
    for o in objs:
        o = bpy.data.objects[o] if isinstance(o, str) else o
        if o.type != "MESH" or o.hide_render or not o.data.polygons or not o.visible_get():
            continue
        if min(o.dimensions) > thin:
            continue
        mats = [s.material for s in o.material_slots if s.material]
        if mats and all(m.get("two_sided") for m in mats):
            continue
        bm = bmesh.new(); bm.from_mesh(o.data)
        closed = all(e.is_manifold for e in bm.edges) and len(bm.edges) > 0
        bm.free()
        if closed:
            continue
        rot = o.matrix_world.to_3x3()
        n = Vector()
        for p in o.data.polygons:
            n += (rot @ p.normal) * p.area
        if n.length < 1e-9:
            continue
        n.normalize()
        votes, info = 0, None
        polys = sorted(o.data.polygons, key=lambda p: -p.area)[:5]
        for p in polys:
            c = o.matrix_world @ p.center
            front = _cast(scene, dg, c + n * 1e-3, n, near, {o})
            back = _cast(scene, dg, c - n * 1e-3, -n, clear, {o})
            if front and not back:
                votes += 1
                info = {"hits": front[0].name, "dist": round(front[1], 3)}
        if votes * 2 > len(polys):
            out[o.name] = info
    return out


def flip_plane(obj):
    """Reverse the winding of an open single-sided mesh (UVs and the image stay where they are)."""
    obj = bpy.data.objects[obj] if isinstance(obj, str) else obj
    bm = bmesh.new(); bm.from_mesh(obj.data)
    bmesh.ops.reverse_faces(bm, faces=bm.faces)
    bm.to_mesh(obj.data); bm.free(); obj.data.update()
    return obj.name


DEGENERATE_AREA = 1e-10   # m^2 in object space
ZERO_EDGE = 1e-7          # m


def _topology(me):
    bm = bmesh.new()
    bm.from_mesh(me)
    r = {"degenerate_faces": sum(1 for f in bm.faces if f.calc_area() < DEGENERATE_AREA),
         "zero_length_edges": sum(1 for e in bm.edges if e.calc_length() < ZERO_EDGE),
         "nonmanifold_edges": sum(1 for e in bm.edges if len(e.link_faces) > 2),
         "wire_edges": sum(1 for e in bm.edges if not e.link_faces),
         "loose_verts": sum(1 for v in bm.verts if not v.link_edges)}
    bm.free()
    return r


def topology(objects=None):
    """{"checked", "flagged": {mesh: counts}, "blocking": {mesh: counts}}. Blocking = degenerate faces, zero-length
    edges or non-manifold edges (they break normals and tangents); wire edges and loose vertices are listed only
    (no faces, so nothing renders, but they're junk in an export)."""
    flagged, blocking = {}, {}
    ms = _meshes(objects)
    for o in ms:
        r = _topology(o.data)
        if any(r.values()):
            r["object"] = o.name
            flagged[o.data.name] = r
            if r["degenerate_faces"] or r["zero_length_edges"] or r["nonmanifold_edges"]:
                blocking[o.data.name] = r
    return {"checked": len(ms), "flagged": flagged, "blocking": blocking}


def fix_topology(objects=None):
    """Clean what topology() flags on modelled meshes: dissolve degenerate faces and zero-length edges, delete wire
    edges and loose vertices. Non-manifold edges need a look (a fin, or two parts welded on one edge): reported,
    not touched. Generated meshes are skipped (kept as delivered: no welding or reduction)."""
    changed = {}
    for o in _meshes(objects):
        if _generated(o):
            continue
        me = o.data
        before = _topology(me)
        if not (before["degenerate_faces"] or before["zero_length_edges"] or before["wire_edges"]
                or before["loose_verts"]):
            continue
        bm = bmesh.new()
        bm.from_mesh(me)
        bmesh.ops.dissolve_degenerate(bm, dist=ZERO_EDGE * 10, edges=bm.edges[:])
        wires = [e for e in bm.edges if not e.link_faces]
        if wires:
            bmesh.ops.delete(bm, geom=wires, context="EDGES")
        loose = [v for v in bm.verts if not v.link_edges]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")
        bm.to_mesh(me)
        bm.free()
        me.update()
        changed[me.name] = {"object": o.name, "before": before, "after": _topology(me)}
    return changed


def gate(objects=None):
    rep = audit(objects)
    if rep["checked"] == 0:
        # A gate that checked nothing is not a pass (an empty selection can hide hundreds of inside-out meshes).
        raise RuntimeError("audit_normals checked 0 meshes: the selection is empty (gate(modelled()) on a scene with "
                           "no scripted meshes, or a wrong collection); pass the meshes the gate is meant to cover")
    if rep["flagged"]:
        raise RuntimeError(f"flipped normals on {len(rep['flagged'])} mesh(es): {sorted(rep['flagged'])}; "
                           f"run audit_normals.fix() and check them")
    topo = topology(objects)
    if topo["blocking"]:
        names = sorted(topo["blocking"])
        raise RuntimeError(f"{len(names)} mesh(es) with degenerate faces, zero-length edges or non-manifold edges: "
                           f"{ {k: topo['blocking'][k] for k in names[:8]} }; run audit_normals.fix_topology() and "
                           f"look at the non-manifold edges by hand")
    rep["topology_listed"] = len(topo["flagged"])
    walls = facing_surfaces(objects)
    if walls:
        raise RuntimeError(f"{len(walls)} single-sided mesh(es) face the surface they are mounted on (invisible in "
                           f"Unreal): {walls}; flip them with audit_normals.flip_plane(), or tag the material two_sided")
    rep["facing_surfaces"] = 0
    dec = decal_faces(objects)
    if dec["backwards"] or dec["floating"]:
        raise RuntimeError(f"mesh decals: {sum(dec['backwards'].values())} face(s) facing into their surface "
                           f"{dec['backwards']}, {sum(dec['floating'].values())} with no surface of their own mesh "
                           f"within 2 cm behind them {dec['floating']}; rebuild them with the script that "
                           f"placed them")
    rep["decal_faces"] = dec["faces"]
    cq = concave_quads(objects)
    if cq:
        raise RuntimeError(f"{sum(cq.values())} concave or twisted quad(s) in {len(cq)} mesh(es) (Unreal may split them "
                           f"along the outside diagonal: a triangle folds out past the face): "
                           f"{dict(sorted(cq.items())[:8])}; run audit_normals.split_concave()")
    rep["concave_quads"] = 0
    # listed, not blocking: a Weighted Normal modifier on all-flat faces does nothing since Blender 4.1, so the bevels
    # export faceted; bevel_shading.smooth_bevels() is the fix
    try:
        import bevel_shading
        rep["flat_weighted"] = bevel_shading.flat_weighted(objects)
        # dressed stones box-projected face by face: front, soffit and joints show unrelated patches of the tile
        # bevel_shading.unfold_blocks() is the fix
        rep["block_seams"] = bevel_shading.block_seams(objects)["bad"]
    except ImportError:
        rep["flat_weighted"] = "bevel_shading.py not on the path"
    return rep


def cull_previews(on=True):
    """Back-face culling on every material: EEVEE previews and the viewport then hide inward faces exactly like
    Unreal does, so flips show up during normal reviews. Cycles ignores it (finals are unaffected).
    Materials tagged `two_sided` (alpha cards, single-plane panes; material_class_check.tag_two_sided) keep culling
    off: culling them hides flames and leaves drawn on cards."""
    n = 0
    for m in bpy.data.materials:
        if on and m.get("two_sided"):
            continue
        if m.use_backface_culling != on:
            m.use_backface_culling = on
            n += 1
    return n


def _generated(o):
    """Meshes that came from a generator or a Marso Retexture import (open, unwelded: the audit gives false
    positives on them; check them with a culled render instead)."""
    if str(o.get("role", "")).startswith("generated") or o.get("gen_instance_of"):
        return True
    if "_gen_" in o.data.name or "_Texture_v" in o.data.name or "_Texture_v" in o.name:
        return True
    return any(c.name.startswith("30_Generated") for c in o.users_collection)


def modelled(objects=None):
    """Every scripted (modelled or repaired) mesh: their winding is ours, so the gate is strict.

    It takes every mesh that isn't generated (see _generated), plus anything with a material_role. Taking only
    meshes that carry a `material_role` property is not enough: most builders never set it, and the gate then
    checks nothing while meshes are inside out."""
    return [o for o in _meshes(objects) if o.get("material_role") or not _generated(o)]


def _concave(me, p):
    """True when quad `p` has a corner turning against its normal (concave, or twisted into a bow-tie)."""
    if p.loop_total != 4 or p.area < 1e-8:
        return False
    vs = [me.vertices[me.loops[p.loop_start + i].vertex_index].co for i in range(4)]
    n = p.normal
    return min(((vs[i] - vs[i - 1]).cross(vs[(i + 1) % 4] - vs[i])).dot(n) for i in range(4)) < -1e-12


def concave_quads(objects=None):
    """{mesh name: count} of concave or twisted quads, one entry per mesh datablock."""
    out, seen = {}, set()
    for o in _meshes(objects):
        me = o.data
        if me.name in seen:
            continue
        seen.add(me.name)
        n = sum(1 for p in me.polygons if _concave(me, p))
        if n:
            out[me.name] = n
    return out


def _repairs(bm):
    """(splits, collapses, odd) for the concave quads of `bm`: a quad with one reflex corner is split along the
    diagonal through that corner; a bow-tie (two neighbouring corners turning against the normal, so two sides
    cross) gets the edge between those corners collapsed; anything else is reported."""
    splits, collapses, odd, used = [], [], [], set()
    for f in bm.faces:
        if len(f.verts) != 4 or f.calc_area() < 1e-8:
            continue
        vs = [l.vert.co for l in f.loops]
        c = [((vs[i] - vs[i - 1]).cross(vs[(i + 1) % 4] - vs[i])).dot(f.normal) for i in range(4)]
        neg = [i for i in range(4) if c[i] < -1e-12]
        if not neg:
            continue
        if len(neg) == 1:
            i = neg[0]
            splits.append((f, f.loops[i].vert, f.loops[(i + 2) % 4].vert))
        elif len(neg) == 2 and neg[1] - neg[0] in (1, 3):
            e = f.loops[neg[0] if neg[1] - neg[0] == 1 else neg[1]].edge
            if not (set(e.verts) & used):        # collapses that touch would merge into one point: next pass
                used |= set(e.verts)
                collapses.append(e)
        else:
            odd.append(f.index)
    return splits, collapses, odd


def split_concave(objects=None, dry_run=False, passes=4):
    """Repair every concave or twisted quad so no triangulation can fold a triangle out past the face.

    Unreal triangulates the FBX quads itself and may cut a concave quad along its outside diagonal; Blender draws
    the inside one, so the sliver only shows in the engine. A quad with one reflex corner is split along the diagonal
    through that corner (the only cut that keeps both triangles inside the outline). A bow-tie has no good diagonal:
    either cut leaves two back-to-back triangles overlapping (coplanar_check fails them), so the short edge between its
    two reversed corners is collapsed to its midpoint, UVs merged, and the face becomes one triangle. Runs up to
    `passes` times, since a collapse can bend a neighbour. Returns {mesh: {object, concave, split, collapsed, left,
    odd}}."""
    done, seen = {}, set()
    for o in _meshes(objects):
        me = o.data
        if me.name in seen:
            continue
        seen.add(me.name)
        n0 = sum(1 for p in me.polygons if _concave(me, p))
        if not n0:
            continue
        rec = done[me.name] = {"object": o.name, "concave": n0, "split": 0, "collapsed": 0, "odd": 0}
        for _ in range(1 if dry_run else passes):
            bm = bmesh.new()
            bm.from_mesh(me)
            bm.normal_update()
            splits, collapses, odd = _repairs(bm)
            rec["odd"] = len(odd)
            if dry_run:
                rec["split"], rec["collapsed"] = len(splits), len(collapses)
                bm.free()
                break
            if not splits and not collapses:
                bm.free()
                break
            for f, va, vb in splits:
                r = bmesh.utils.face_split(f, va, vb)
                if r and r[1] is not None:
                    r[1].edge.smooth = True
            if collapses:
                bmesh.ops.collapse(bm, edges=[e for e in collapses if e.is_valid], uvs=True)
            rec["split"] += len(splits)
            rec["collapsed"] += len(collapses)
            bm.to_mesh(me)
            bm.free()
            me.update()
        rec["left"] = sum(1 for p in me.polygons if _concave(me, p))
    return done
