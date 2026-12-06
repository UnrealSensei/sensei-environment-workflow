"""Smooth bevels on modelled hard-surface parts: shading that bends over the arris and a texture that runs over it.
Runs inside Blender (Blender MCP, or a background job).

Why (seen on Unreal close-ups of door jambs, kerbs and steps, whose bevels looked unsmoothed): many meshes carried a
Weighted Normal modifier on faces that were all flat-shaded. Since Blender 4.1 a flat face (`sharp_face`) ignores custom normals, so the modifier did nothing
and every bevel exported faceted. And box-projected real-scale UVs split each rounded arris down its middle (half
takes the top's projection, half the front's, both stretched), so the texture showed a light band along every edge.

  smooth_bevels(materials, narrow=0.04, sharp_deg=60, dry_run=False)
      For every closed mesh carrying one of `materials` (names or Material datablocks; meshes made by
      tile_displacement.open_joins() are skipped, it remakes them from their source):
        - the faces of those slots shade smooth; edges sharper than `sharp_deg` (an unbevelled corner) and edges where
          the material changes stay sharp, so broad faces stay flat under the Weighted Normal modifier
        - each narrow face (no wider than `narrow` across its longest edge: a bevel segment, a chamfer, a corner
          patch) takes its UVs unfolded from a neighbour across a smooth edge, starting at the broad faces: the
          broadest chart first (an upward chart wins a near tie, tops are seen most), so the texture runs on over the
          arris at true scale and the one seam a turn needs lands on the far crease; broad faces never move
        - every object using the mesh gets a Weighted Normal modifier (face area, keep sharp) if it has none
      UVs are unfolded only on `uv_layer` (the real-scale tile layer, `UV_real`). A mesh without it (an atlas such as
      `MarsoUV`, where a Retexture's paint lives: a bevel face moved there would sample another part's paint) only
      shades smooth. Returns counts per mesh (`uv`: the layer unfolded, or None) and in total.
  flat_weighted(objects=None)
      Meshes with a Weighted Normal modifier and no smooth face: the modifier does nothing there (the bug above).
      audit_normals.gate() lists them.

Blocks (the seams should not be noticeable, and a stone's sides should continue the texture of its front rather than
show entirely different areas of the tile): a dressed stone
whose faces are box-projected one by one shows the front, the soffit, the bed and each joint as unrelated patches of the
tile, so every arris reads as a cut. A block is unwrapped as one net from its show face instead.

  unfold_blocks(objects, front=(0, -1, 0), uv_layer="UV_real", show_dot=0.9, crease_deg=12, narrow=0.04,
                tag_material=True, dry_run=False)
      For every loose part (one stone) of the meshes of `objects` (names or objects; open_joins() variants are
      skipped, rerun it after): the show face is the part's faces turned toward `front` (local axis; kit parts face
      -Y), at least `show_dot`, grown from the largest; it keeps the planar projection along `front` it already had,
      so the stones' fronts still sample the tile where they sit. Every other face is laid out from a placed neighbour
      by folding it flat about the shared edge (`_unfold`, no stretch): fewest creases from the show face first, a
      smooth panel (turns under `crease_deg`) before a crease, so each side continues the front over its own arris
      and a slightly curved soffit stays one piece; a bevel strip is entered only across its long edge. The seams
      land on the side-to-side corners and the back. Tags the mesh `block_unwrap` (smooth_bevels() then leaves its
      UVs alone) and, with `tag_material`, its materials, so block_seams() checks every mesh that uses them.
  block_seams(objects=None, uv_layer="UV_real", min_share=0.75)
      Meshes using a material tagged `block_unwrap`, with the stones whose largest seamless UV piece covers less than
      `min_share` of the stone (box projection: about a third; a net: all of it). audit_normals.gate() lists them.
"""
import heapq
import math

import bmesh
import bpy

UV_EPS = 1e-4


def _mats(materials):
    out = set()
    for m in materials:
        m = bpy.data.materials.get(m) if isinstance(m, str) else m
        if m is not None:
            out.add(m.name)
    return out


def _width(f):
    """Extent of face `f` across its longest edge (a bevel strip: its width)."""
    e = max(f.edges, key=lambda x: x.calc_length())
    a = e.verts[0].co
    d = (e.verts[1].co - a)
    if d.length < 1e-9:
        return 0.0
    d.normalize()
    return max(((v.co - a) - d * (v.co - a).dot(d)).length for v in f.verts)


def _loop(f, v):
    return next(l for l in f.loops if l.vert is v)


def _seam(e, uvl):
    fa, fb = e.link_faces
    return any((_loop(fa, v)[uvl].uv - _loop(fb, v)[uvl].uv).length > UV_EPS for v in e.verts)


def _charts(bm, uvl, slots):
    """Chart id per face (faces joined across edges whose UVs agree), and each chart's area and mean normal z."""
    cid, area, upz = {}, [], []
    for f in bm.faces:
        if f.index in cid or f.material_index not in slots:
            continue
        k = len(area)
        cid[f.index] = k
        stack, a, z = [f], 0.0, 0.0
        while stack:
            g = stack.pop()
            ga = g.calc_area()
            a += ga
            z += g.normal.z * ga
            for e in g.edges:
                if len(e.link_faces) != 2:
                    continue
                h = e.link_faces[0] if e.link_faces[1] is g else e.link_faces[1]
                if h.index in cid or h.material_index not in slots or _seam(e, uvl):
                    continue
                cid[h.index] = k
                stack.append(h)
        area.append(a)
        upz.append(z / a if a > 0 else 0.0)
    return cid, area, upz


def _unfold(f, g, e, uvl):
    """Lay face f's UVs out from face g across their shared edge e: f folds flat into g's plane about e and takes g's
    own 3D-to-UV mapping, so the texture runs on over the edge at g's scale, stretch and orientation (UVs can be
    stretched on purpose, e.g. roof tiles stretched 1.41 along the slope; a single scale taken along the edge would
    give their front faces another texture scale than the top). g's UVs at e's ends stay."""
    va, vb = e.verts
    a, b = va.co, vb.co
    el = (b - a).length
    if el < 1e-9:
        return False
    x3 = (b - a) / el
    side = lambda face: (lambda y: -y if (face.calc_center_median() - a).dot(y) < 0 else y)(face.normal.cross(x3))
    yg, yf = side(g), side(f)                # in each face's plane, perpendicular to e, pointing into that face
    ua, ub = _loop(g, va)[uvl].uv.copy(), _loop(g, vb)[uvl].uv.copy()
    # g's affine map from (along e, into g) to UV, from e's ends and the vertex of g farthest from e
    c = max((l for l in g.loops if l.vert not in (va, vb)), key=lambda l: abs((l.vert.co - a).dot(yg)), default=None)
    if c is None:
        return False
    dxc, dyc = (c.vert.co - a).dot(x3), (c.vert.co - a).dot(yg)
    if abs(dyc) < 1e-7:
        return False
    m0 = (ub - ua) / el
    m1 = (c[uvl].uv - ua - m0 * dxc) / dyc
    if m0.length < 1e-9 or m1.length < 1e-9:
        return False
    for l in f.loops:
        d = l.vert.co - a
        l[uvl].uv = ua + m0 * d.dot(x3) - m1 * d.dot(yf)    # folded flat: f lies on the far side of e from g
    return True


def smooth_bevels(materials, narrow=0.04, sharp_deg=60.0, dry_run=False, objects=None, uv_layer="UV_real"):
    mats = _mats(materials)
    sharp = math.radians(sharp_deg)
    users = {}
    for o in (objects if objects is not None else bpy.data.objects):
        o = bpy.data.objects[o] if isinstance(o, str) else o
        if o.type != "MESH" or o.data.get("open_of"):
            continue
        if any(m is not None and m.name in mats for m in o.data.materials):
            users.setdefault(o.data.name, []).append(o)
    out = {"materials": sorted(mats), "meshes": 0, "faces_smoothed": 0, "sharp_edges": 0, "unfolded": 0,
           "seams_before": 0, "seams_after": 0, "modifiers_added": 0, "dry_run": dry_run, "per_mesh": {}}
    for mname, objs in users.items():
        me = bpy.data.meshes[mname]
        slots = {i for i, m in enumerate(me.materials) if m is not None and m.name in mats}
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        # unfold only on the real-scale tile layer: an atlas (MarsoUV, where a Retexture's paint lives) keeps its UVs,
        # since a bevel face moved on it would sample another part's paint; its faces only shade smooth. A mesh
        # unwrapped per block (unfold_blocks) keeps its nets too
        uvl = bm.loops.layers.uv.get(uv_layer) if uv_layer and not me.get("block_unwrap") else None
        inside = lambda e: len(e.link_faces) == 2 and all(f.material_index in slots for f in e.link_faces)
        soft = lambda e: inside(e) and e.calc_face_angle(math.pi) <= sharp
        seams0 = sum(1 for e in bm.edges if uvl and soft(e) and _seam(e, uvl))
        slen0 = sum(e.calc_length() for e in bm.edges if uvl and soft(e) and _seam(e, uvl))
        # shading
        nsm = nsh = 0
        for f in bm.faces:
            if f.material_index in slots and not f.smooth:
                f.smooth = True
                nsm += 1
        for e in bm.edges:
            if not any(f.material_index in slots for f in e.link_faces):
                continue
            want = soft(e)
            if e.smooth != want:
                e.smooth = want
            nsh += 0 if want else 1
        # UVs: narrow faces unfold from the broad side, broadest chart first
        wide = {f.index for f in bm.faces if f.material_index in slots and _width(f) > narrow}
        cid, area, upz = _charts(bm, uvl, slots) if uvl else ({}, [], [])
        rank = lambda f: (area[cid[f.index]] * (1.1 if upz[cid[f.index]] > 0.7 else 1.0))
        heap, n = [], 0
        for f in bm.faces:
            if uvl is None or f.index not in wide:
                continue
            for e in f.edges:
                if soft(e):
                    h = e.link_faces[0] if e.link_faces[1] is f else e.link_faces[1]
                    if h.index not in wide:
                        heapq.heappush(heap, (-rank(f), 0, n, h.index, f.index, e.index))
                        n += 1
        bm.edges.ensure_lookup_table()
        placed, moved, pairs = set(wide), 0, []
        while heap:
            r, depth, _, fi, gi, ei = heapq.heappop(heap)
            if fi in placed:
                continue
            f, g, e = bm.faces[fi], bm.faces[gi], bm.edges[ei]
            if _unfold(f, g, e, uvl):
                moved += 1
                pairs.append((f, g))
            placed.add(fi)
            # carry on only ACROSS the band: over the strip's opposite long edge, parallel to the one it came in by.
            # Going along a band or through a corner patch would chain the unfold round the whole stone (every face
            # then unfolds along its own path and none meets its neighbour: twice the seam length on a kerb)
            d_in = (e.verts[1].co - e.verts[0].co)
            if d_in.length < 1e-9:
                continue
            d_in.normalize()
            for e2 in f.edges:
                if e2 is e or not soft(e2):
                    continue
                d2 = (e2.verts[1].co - e2.verts[0].co)
                if d2.length < 1e-9 or abs(d2.normalized().dot(d_in)) < 0.9:
                    continue
                h = e2.link_faces[0] if e2.link_faces[1] is f else e2.link_faces[1]
                if h.index not in placed:
                    heapq.heappush(heap, (r, depth + 1, n, h.index, fi, e2.index))
                    n += 1
        seams1 = sum(1 for e in bm.edges if uvl and soft(e) and _seam(e, uvl))
        slen1 = sum(e.calc_length() for e in bm.edges if uvl and soft(e) and _seam(e, uvl))
        # stretch of the narrow faces: UV area over 3D area (1 on real-scale UVs), and against the face each took its
        # mapping from (0 when the texture runs on over the edge at the source's scale)
        def _ratio(f):
            a3 = f.calc_area()
            uv = [l[uvl].uv for l in f.loops]
            a2 = abs(sum(uv[i].x * uv[(i + 1) % len(uv)].y - uv[(i + 1) % len(uv)].x * uv[i].y
                         for i in range(len(uv)))) / 2
            return a2 / a3 if a3 > 1e-8 else None
        def _mean(v):
            v = [x for x in v if x is not None]
            return sum(v) / len(v) if v else 0.0
        stretch1 = _mean([abs(r - 1) if r is not None else None for r in map(_ratio, (f for f, _ in pairs))])
        vs_src = _mean([abs(rf / rg - 1) if rf is not None and rg else None
                        for rf, rg in ((_ratio(f), _ratio(g)) for f, g in pairs)])
        if not dry_run:
            bm.to_mesh(me)
            me.update()
        bm.free()
        added = 0
        if not dry_run:
            for o in objs:
                if not any(m.type == "WEIGHTED_NORMAL" for m in o.modifiers):
                    m = o.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
                    m.mode, m.weight, m.keep_sharp = "FACE_AREA", 50, True
                    added += 1
        out["meshes"] += 1
        out["faces_smoothed"] += nsm
        out["sharp_edges"] += nsh
        out["unfolded"] += moved
        out["seams_before"] += seams0
        out["seams_after"] += seams1
        out["seam_m_before"] = round(out.get("seam_m_before", 0.0) + slen0, 3)
        out["seam_m_after"] = round(out.get("seam_m_after", 0.0) + slen1, 3)
        out["modifiers_added"] += added
        out["per_mesh"][mname] = {"objects": len(objs), "uv": uv_layer if uvl else None,
                                  "smoothed": nsm, "unfolded": moved, "seams": [seams0, seams1],
                                  "seam_m": [round(slen0, 3), round(slen1, 3)], "narrow_stretch": round(stretch1, 4),
                                  "narrow_vs_source": round(vs_src, 4)}
    return out


def flat_weighted(objects=None):
    """Mesh names whose objects carry a Weighted Normal modifier while no face shades smooth (the modifier then
    does nothing since Blender 4.1)."""
    seen, bad = set(), []
    for o in (objects if objects is not None else bpy.data.objects):
        o = bpy.data.objects[o] if isinstance(o, str) else o
        if o.type != "MESH" or o.data.name in seen:
            continue
        seen.add(o.data.name)
        if any(m.type == "WEIGHTED_NORMAL" for m in o.modifiers) and o.data.polygons and \
                not any(p.use_smooth for p in o.data.polygons):
            bad.append(o.data.name)
    return sorted(bad)


# ---------------------------------------------------------------------------------------------------------------------
# blocks: one net per stone, from its show face

def _parts(faces):
    """Loose parts (stones) among `faces`, joined across manifold edges."""
    pool, out = {f.index: f for f in faces}, []
    while pool:
        _, f = pool.popitem()
        part, stack = [f], [f]
        while stack:
            g = stack.pop()
            for e in g.edges:
                if len(e.link_faces) != 2:
                    continue
                h = e.link_faces[0] if e.link_faces[1] is g else e.link_faces[1]
                if h.index in pool:
                    del pool[h.index]
                    part.append(h)
                    stack.append(h)
        out.append(part)
    return out


def _share(part, uvl):
    """Largest seamless UV piece of a stone, as a share of its area."""
    ids = {f.index for f in part}
    total = sum(f.calc_area() for f in part) or 1.0
    seen, best = set(), 0.0
    for f in part:
        if f.index in seen:
            continue
        seen.add(f.index)
        stack, a = [f], 0.0
        while stack:
            g = stack.pop()
            a += g.calc_area()
            for e in g.edges:
                if len(e.link_faces) != 2:
                    continue
                h = e.link_faces[0] if e.link_faces[1] is g else e.link_faces[1]
                if h.index in ids and h.index not in seen and not _seam(e, uvl):
                    seen.add(h.index)
                    stack.append(h)
        best = max(best, a)
    return best / total


def _strip(f, narrow):
    """A bevel strip's long direction (unit vector), or None for a broad face or a squarish corner patch."""
    w = _width(f)
    if w > narrow:
        return None
    e = max(f.edges, key=lambda x: x.calc_length())
    if e.calc_length() < 2.5 * max(w, 1e-6):
        return None
    return (e.verts[1].co - e.verts[0].co).normalized()


def _project(region, root, front, uvl):
    """Lay `region` out by projecting it along `front` onto the root face's plane and applying the root's own UV map
    (for a box-projected front this is the projection it already had)."""
    la, lb = root.loops[0], root.loops[1]
    a = la.vert.co
    x3 = lb.vert.co - a
    if x3.length < 1e-9:
        return False
    x3.normalize()
    n = root.normal
    y3 = n.cross(x3)
    c = max(root.loops, key=lambda l: abs((l.vert.co - a).dot(y3)))
    dx, dy = (c.vert.co - a).dot(x3), (c.vert.co - a).dot(y3)
    el = (lb.vert.co - a).length
    if abs(dy) < 1e-7 or el < 1e-9:
        return False
    ua = la[uvl].uv.copy()
    m0 = (lb[uvl].uv - ua) / el
    m1 = (c[uvl].uv - ua - m0 * dx) / dy
    fn = front.dot(n)
    if abs(fn) < 1e-6:
        return False
    for f in region:
        for l in f.loops:
            d = l.vert.co - a
            d = d - front * (d.dot(n) / fn)          # along `front` onto the root's plane
            l[uvl].uv = ua + m0 * d.dot(x3) + m1 * d.dot(y3)
    return True


def _net(part, uvl, front, show_dot, crease, narrow):
    """Unwrap one stone as a net from its show face. Returns (unfolded faces, fallback faces) or None (no show face)."""
    # the root comes from the faces that pass show_dot: a strongly pitched front's broadest faces can be its chamfers
    # (e.g. a window voussoir whose two 33° chamfers outweigh the flat centre)
    cands = [f for f in part if f.normal.dot(front) >= show_dot]
    if not cands:
        return None
    root = max(cands, key=lambda f: f.calc_area() * f.normal.dot(front))
    ids = {f.index for f in part}
    region, stack = {root.index: root}, [root]
    while stack:
        g = stack.pop()
        for e in g.edges:
            if len(e.link_faces) != 2:
                continue
            h = e.link_faces[0] if e.link_faces[1] is g else e.link_faces[1]
            if h.index in ids and h.index not in region and h.normal.dot(front) >= show_dot:
                region[h.index] = h
                stack.append(h)
    if not _project(region.values(), root, front, uvl):
        return None
    placed, heap, n = set(region), [], 0
    strips = {f.index: _strip(f, narrow) for f in part}

    def push(g, cost):
        nonlocal n
        for e in g.edges:
            if len(e.link_faces) != 2:
                continue
            h = e.link_faces[0] if e.link_faces[1] is g else e.link_faces[1]
            if h.index not in ids or h.index in placed:
                continue
            s = strips[h.index]
            if s is not None:                         # a bevel strip: only across its long edge
                d = e.verts[1].co - e.verts[0].co
                if d.length < 1e-9 or abs(d.normalized().dot(s)) < 0.9:
                    continue
            flat = e.calc_face_angle(math.pi) < crease
            heapq.heappush(heap, (cost + (0 if flat else 1), 0 if flat else 1, -g.calc_area(), n, h.index, g.index, e.index))
            n += 1

    for g in region.values():
        push(g, 0)
    faces = {f.index: f for f in part}
    edges = {e.index: e for f in part for e in f.edges}
    moved = 0
    while heap:
        cost, _, _, _, fi, gi, ei = heapq.heappop(heap)
        if fi in placed:
            continue
        if _unfold(faces[fi], faces[gi], edges[ei], uvl):
            moved += 1
        placed.add(fi)
        push(faces[fi], cost)
    # anything the strip rule left out (an odd patch): from its largest placed neighbour
    fallback = 0
    left = [f for f in part if f.index not in placed]
    while left:
        progress = False
        for f in left:
            cand = [(e, e.link_faces[0] if e.link_faces[1] is f else e.link_faces[1]) for e in f.edges
                    if len(e.link_faces) == 2]
            cand = [(e, g) for e, g in cand if g.index in placed]
            if not cand:
                continue
            e, g = max(cand, key=lambda c: c[1].calc_area())
            _unfold(f, g, e, uvl)
            placed.add(f.index)
            fallback += 1
            progress = True
        left = [f for f in left if f.index not in placed]
        if not progress:
            break
    return moved, fallback


def unfold_blocks(objects, front=(0.0, -1.0, 0.0), uv_layer="UV_real", show_dot=0.9, crease_deg=12.0, narrow=0.04,
                  tag_material=True, dry_run=False):
    from mathutils import Vector
    fr = Vector(front).normalized()
    crease = math.radians(crease_deg)
    meshes, skipped = {}, []
    for o in objects:
        o = bpy.data.objects[o] if isinstance(o, str) else o
        if o.type != "MESH":
            continue
        if o.data.get("open_of"):
            skipped.append(o.data.name)
            continue
        meshes[o.data.name] = o.data
    out = {"meshes": 0, "stones": 0, "no_show_face": 0, "unfolded": 0, "fallback": 0, "dry_run": dry_run,
           "skipped_open_variants": sorted(set(skipped)), "per_mesh": {}}
    for name, me in meshes.items():
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        uvl = bm.loops.layers.uv.get(uv_layer)
        if uvl is None:
            out["per_mesh"][name] = {"error": f"no {uv_layer} layer"}
            bm.free()
            continue
        parts = _parts(list(bm.faces))
        before = [_share(p, uvl) for p in parts]
        moved = fb = none = 0
        for p in parts:
            r = _net(p, uvl, fr, show_dot, crease, narrow)
            if r is None:
                none += 1
                continue
            moved += r[0]
            fb += r[1]
        after = [_share(p, uvl) for p in parts]
        if not dry_run:
            bm.to_mesh(me)
            me.update()
            me["block_unwrap"] = list(fr)
            if tag_material:
                for m in me.materials:
                    if m is not None:
                        m["block_unwrap"] = True
        bm.free()
        out["meshes"] += 1
        out["stones"] += len(parts)
        out["no_show_face"] += none
        out["unfolded"] += moved
        out["fallback"] += fb
        out["per_mesh"][name] = {"stones": len(parts), "no_show_face": none, "unfolded": moved, "fallback": fb,
                                 "share_before": [round(min(before), 3), round(sum(before) / len(before), 3)],
                                 "share_after": [round(min(after), 3), round(sum(after) / len(after), 3)]}
    return out


def block_seams(objects=None, uv_layer="UV_real", min_share=0.75):
    """Meshes using a material tagged `block_unwrap` whose stones are not unwrapped as one net (box-projected faces:
    the front, soffit and joints show unrelated patches of the tile). {mesh: {"stones", "bad", "min_share"}}."""
    seen, bad, checked = set(), {}, 0
    for o in (objects if objects is not None else bpy.data.objects):
        o = bpy.data.objects[o] if isinstance(o, str) else o
        if o.type != "MESH" or o.data.name in seen or o.data.get("open_of"):
            continue
        seen.add(o.data.name)
        me = o.data
        slots = {i for i, m in enumerate(me.materials) if m is not None and m.get("block_unwrap")}
        if not slots or uv_layer not in me.uv_layers:
            continue
        checked += 1
        bm = bmesh.new()
        bm.from_mesh(me)
        uvl = bm.loops.layers.uv[uv_layer]
        shares = [_share(p, uvl) for p in _parts([f for f in bm.faces if f.material_index in slots])]
        bm.free()
        low = [s for s in shares if s < min_share]
        if low:
            bad[me.name] = {"stones": len(shares), "bad": len(low), "min_share": round(min(low), 3)}
    return {"checked": checked, "bad": bad}
