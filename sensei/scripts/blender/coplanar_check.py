"""Coplanar-overlap check: finds faces of different objects that lie in the same plane, face the same way and
overlap. Those Z-fight (the renderer can't decide which surface is in front: flickering, mixed textures),
in Blender's viewport and EEVEE, in Cycles at grazing angles, and in Unreal. Runs inside Blender.

Why it exists: a gallery's edge beam and floor slab can share their top and outer faces from the first layout
script. Out of the reference camera's frame that goes unnoticed until an expansion puts cameras on it. validate_placement() can't see it (it checks dressing against structure for floating and intersections, and
coplanar faces are only a touching contact to it).

    ns = {"__name__": "coplanar_check"}
    exec(open(r"<project>/sensei/scripts/blender/coplanar_check.py", encoding="utf-8").read(), ns)
    rep = ns["check"]()                 # every visible, renderable mesh
    rep = ns["check"](objects)          # or a list of objects / names
    ns["gate"]()                        # raise when anything overlaps (call at every geometry gate)

Each finding: the two objects, the overlap area (m^2), the plane (normal, offset) and a sample point. Faces are
compared as exact polygons (triangulated, triangles clipped against each other), not bounding boxes, so sloped or
staggered members that only share a plane don't count. Opposite-facing coincident faces (two solids touching face
to face) are hidden inside the pair and are not reported.

Overlaps are split into **exposed** (a point 2 mm in front of the shared faces is open air: you can see it
Z-fight) and **buried** (that point is inside another solid, e.g. the bottoms of a post and its collar standing on
the floor, or a gable end inside the roof slab: never visible). The gate fails on exposed overlaps only; buried ones
are listed so they can be cleaned up when convenient.

Tag an object `allow_coplanar` = "<reason>" (or its root) only for a deliberate case; the gate then lists it as
exempt instead of failing.

**Decal faces**: faces whose material is tagged `decal` float a
couple of millimetres in front of the surface they stain, on purpose (a mesh decal draws only where its own faces
pass the depth test, and its material blends, so it can't Z-fight). They are left out of the comparison and
counted under `decal_faces`.

**Inside one mesh** (adopted from EL4CTEO/blender-skills' asset QA): loose parts of the same mesh are
checked too (a joined builder output with two boards sharing a face, one per mesh datablock, so instances count
once; generated meshes are skipped, they're kept as delivered). Same-facing overlaps between parts that share no
vertex Z-fight exactly like two objects and are reported and gated the same way (a = b = the object). **Back-to-back
faces** inside one mesh (coincident, facing opposite ways: boxes glued face to face) are hidden faces, never seen
but wasted triangles, bake and distance-field noise: listed under `back_to_back`, never blocking. Between different
objects back-to-back is just two solids touching (a crate on the floor) and stays unreported.
"""
import math
from bisect import bisect_left
from collections import defaultdict

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import tessellate_polygon

NORMAL_DECIMALS = 3       # normals equal to ~0.06 deg
PLANE_TOL = 0.0015        # metres between planes still treated as one (z-fighting starts below a few mm)
MIN_AREA = 2e-4           # m^2 (about 1.4 x 1.4 cm); smaller slivers are ignored


def _objects(objects):
    if objects is None:
        objs = [o for o in bpy.context.scene.objects if o.type == "MESH" and o.visible_get() and not o.hide_render]
    else:
        objs = [bpy.data.objects[o] if isinstance(o, str) else o for o in objects]
        objs = [o for o in objs if o.type == "MESH"]
    # a volume's box (haze, fog: role "atmosphere") has no surface: its faces are not coplanar with anything that shows
    return [o for o in objs if o.get("role") != "atmosphere"]


def _exempt(o):
    while o is not None:
        if o.get("allow_coplanar"):
            return str(o["allow_coplanar"])
        o = o.parent
    return None


def _basis(n):
    t1 = n.orthogonal().normalized()
    return t1, n.cross(t1)


def _clip(subject, clipper):
    """Sutherland-Hodgman: subject polygon clipped by a convex CCW clipper (2D tuples)."""
    out = subject
    for i in range(len(clipper)):
        a, b = clipper[i], clipper[(i + 1) % len(clipper)]
        inp, out = out, []
        if not inp:
            break
        def inside(p):
            return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) >= -1e-12
        def cross(p, q):
            x1, y1, x2, y2 = a[0], a[1], b[0], b[1]
            x3, y3, x4, y4 = p[0], p[1], q[0], q[1]
            den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
            if abs(den) < 1e-15:
                return q
            t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den
            return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))
        s = inp[-1]
        for e in inp:
            if inside(e):
                if not inside(s):
                    out.append(cross(s, e))
                out.append(e)
            elif inside(s):
                out.append(cross(s, e))
            s = e
    return out


def _area(poly):
    return 0.5 * sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1] for i in range(len(poly)))


def _ccw(tri):
    return tri if _area(tri) >= 0 else tri[::-1]


DECAL_FACES = [0]


def _faces(objs):
    """(normal key, plane offset) buckets of (object, triangles in the plane's 2D basis, 2D bbox, world point)."""
    buckets = defaultdict(list)
    for o in objs:
        mw = o.matrix_world
        rot = mw.to_3x3()
        me = o.data
        verts = [mw @ v.co for v in me.vertices]
        decal = {i for i, m in enumerate(me.materials) if m is not None and m.get("decal")}
        for p in me.polygons:
            if p.material_index in decal:
                DECAL_FACES[0] += 1
                continue
            n = rot @ p.normal
            if n.length < 1e-9:
                continue
            n.normalize()
            key = tuple(round(c, NORMAL_DECIMALS) for c in n)
            pts = [verts[i] for i in p.vertices]
            d = sum(n.dot(q) for q in pts) / len(pts)
            nk = Vector(key).normalized()
            t1, t2 = _basis(nk)
            pts2 = [(q.dot(t1), q.dot(t2)) for q in pts]
            tris = [_ccw([pts2[i] for i in t]) for t in tessellate_polygon([[Vector((x, y, 0)) for x, y in pts2]])]
            xs, ys = [q[0] for q in pts2], [q[1] for q in pts2]
            buckets[key].append((d, o, tris, (min(xs), max(xs), min(ys), max(ys)), pts[0], frozenset(p.vertices),
                                 pts))
    return buckets


def _generated(o):
    """Generator output (kept as delivered, so its inner overlaps aren't ours to fix); same test as audit_normals."""
    if str(o.get("role", "")).startswith("generated") or o.get("gen_instance_of"):
        return True
    if "_gen_" in o.data.name or "_Texture_v" in o.data.name or "_Texture_v" in o.name:
        return True
    return any(c.name.startswith("30_Generated") for c in o.users_collection)


def _self_objects(objs):
    """One object per mesh datablock (instances share their inner faces), generated meshes and meshes neither the
    camera nor reflections see (light blockers, gobos) left out."""
    seen, out = set(), set()
    for o in objs:
        if o.data.name in seen or _generated(o) or not (o.visible_camera or o.visible_glossy):
            continue
        seen.add(o.data.name)
        out.add(o.name)
    return out


def _overlap_area(pts_a, pts_b, n):
    """Exact overlap area (m^2) of two planar polygons (world points) projected on the plane with normal n."""
    t1, t2 = _basis(n)
    def tris(pts):
        p2 = [(q.dot(t1), q.dot(t2)) for q in pts]
        return [_ccw([p2[i] for i in t]) for t in tessellate_polygon([[Vector((x, y, 0)) for x, y in p2]])]
    area = 0.0
    for a in tris(pts_a):
        for b in tris(pts_b):
            c = _clip(a, b)
            if len(c) >= 3:
                area += abs(_area(c))
    return area


def back_to_back(objects=None, plane_tol=PLANE_TOL, min_area=MIN_AREA):
    """Coincident, opposite-facing faces inside one mesh that share no vertex (hidden faces). Listed, never gated."""
    objs = _objects(objects)
    selfs = _self_objects(objs)
    buckets = _faces([o for o in objs if o.name in selfs])
    found = {}
    for key, faces in buckets.items():
        neg = tuple(0.0 if c == 0 else -c for c in key)
        if neg not in buckets or key < neg:
            continue      # each opposite pair of directions once
        per = defaultdict(list)            # object -> opposite faces sorted by (negated) plane offset
        for f in buckets[neg]:
            per[f[1].name].append((-f[0],) + f[1:])
        for lst in per.values():
            lst.sort(key=lambda f: f[0])
        offs = {k: [f[0] for f in v] for k, v in per.items()}
        nk = Vector(key).normalized()
        for d, o, _t, b, _p, vs, pts in faces:
            lst = per.get(o.name)
            if not lst:
                continue
            lo3 = [min(q[i] for q in pts) for i in range(3)]
            hi3 = [max(q[i] for q in pts) for i in range(3)]
            for k in range(bisect_left(offs[o.name], d - plane_tol), len(lst)):
                d2, o2, _t2, b2, _p2, vs2, pts2 = lst[k]
                if d2 - d > plane_tol:
                    break
                if vs & vs2:
                    continue
                if any(min(q[i] for q in pts2) >= hi3[i] - 1e-5 or max(q[i] for q in pts2) <= lo3[i] + 1e-5
                       for i in range(3) if abs(nk[i]) < 0.9):
                    continue
                a = _overlap_area(pts, pts2, nk)
                if a > 1e-7:
                    rec = found.setdefault(o.name, {"object": o.name, "mesh": o.data.name, "pairs": 0, "area_m2": 0.0})
                    rec["pairs"] += 1
                    rec["area_m2"] += a
    out = [dict(r, area_m2=round(r["area_m2"], 5)) for r in found.values() if r["area_m2"] >= min_area]
    return sorted(out, key=lambda r: -r["area_m2"])


class _Solids:
    """Point-inside tests against every mesh in the scene (ray parity on a world-space BVH per object)."""

    def __init__(self, objs):
        self.objs = objs
        self.bvh = {}
        self.box = {}
        for o in objs:
            pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
            self.box[o.name] = ([min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)])

    def _tree(self, o):
        t = self.bvh.get(o.name)
        if t is None:
            mw = o.matrix_world
            verts = [mw @ v.co for v in o.data.vertices]
            t = BVHTree.FromPolygons(verts, [tuple(p.vertices) for p in o.data.polygons])
            self.bvh[o.name] = t
        return t

    def inside_any(self, q):
        for o in self.objs:
            lo, hi = self.box[o.name]
            if not all(lo[i] - 1e-4 <= q[i] <= hi[i] + 1e-4 for i in range(3)):
                continue
            t = self._tree(o)
            votes = 0
            for d in (Vector((1, 0.0013, 0.0007)), Vector((-0.0011, 1, 0.0009)), Vector((0.0008, -0.0012, 1))):
                d.normalize()
                hits, origin = 0, q.copy()
                for _ in range(64):
                    loc, nrm, idx, dist = t.ray_cast(origin, d)
                    if loc is None:
                        break
                    hits += 1
                    origin = loc + d * 1e-5
                votes += hits % 2
            if votes >= 2:
                return o.name
        return None


def check(objects=None, plane_tol=PLANE_TOL, min_area=MIN_AREA):
    objs = _objects(objects)
    selfs = _self_objects(objs)
    DECAL_FACES[0] = 0
    buckets = _faces(objs)
    n_decal = DECAL_FACES[0]
    pairs = {}
    for key, faces in buckets.items():
        faces.sort(key=lambda f: f[0])
        for i in range(len(faces)):
            di, oi, ti, bi, pi, vi, _wi = faces[i]
            j = i + 1
            while j < len(faces) and faces[j][0] - di <= plane_tol:
                dj, oj, tj, bj, pj, vj, _wj = faces[j]
                j += 1
                if oi is oj:
                    # loose parts of one mesh: once per mesh datablock, never neighbouring faces of one surface
                    if oi.name not in selfs or vi & vj:
                        continue
                elif oi.data is oj.data and oi.matrix_world == oj.matrix_world:
                    continue
                if min(bi[1], bj[1]) - max(bi[0], bj[0]) <= 1e-4 or min(bi[3], bj[3]) - max(bi[2], bj[2]) <= 1e-4:
                    continue
                area = 0.0
                for a in ti:
                    for b in tj:
                        c = _clip(a, b)
                        if len(c) >= 3:
                            area += abs(_area(c))
                if area < 1e-7:
                    continue
                k = tuple(sorted((oi.name, oj.name))) + (key, round(di, 3))
                rec = pairs.setdefault(k, {"a": k[0], "b": k[1], "area_m2": 0.0, "normal": key, "plane": round(di, 4),
                                           "at": [round(v, 3) for v in pi], "_samples": []})
                rec["area_m2"] += area
                if len(rec["_samples"]) < 6:
                    nk = Vector(key).normalized()
                    t1, t2 = _basis(nk)
                    for a in ti:
                        for b in tj:
                            c = _clip(a, b)
                            if len(c) >= 3 and abs(_area(c)) > 1e-6:
                                cx = sum(p[0] for p in c) / len(c)
                                cy = sum(p[1] for p in c) / len(c)
                                rec["_samples"].append(t1 * cx + t2 * cy + nk * di)
                                break
    solids = _Solids(_objects(None))
    found, buried, exempt = [], [], []
    for rec in pairs.values():
        samples = rec.pop("_samples")
        rec["area_m2"] = round(rec["area_m2"], 5)
        if rec["area_m2"] < min_area:
            continue
        n = Vector(rec["normal"]).normalized()
        covers = [solids.inside_any(p + n * 0.002) for p in samples]
        rec["exposed_samples"] = f"{sum(c is None for c in covers)}/{len(covers)}"
        why = _exempt(bpy.data.objects[rec["a"]]) or _exempt(bpy.data.objects[rec["b"]])
        if why:
            exempt.append({**rec, "exempt": why})
        elif covers and all(c is not None for c in covers):
            buried.append({**rec, "buried_in": sorted({c for c in covers})})
        else:
            found.append(rec)
    found.sort(key=lambda r: -r["area_m2"])
    buried.sort(key=lambda r: -r["area_m2"])
    b2b = back_to_back(objects, plane_tol, min_area)
    return {"checked": len(objs), "overlaps": found, "buried": buried, "exempt": exempt, "back_to_back": b2b,
            "decal_faces": n_decal,
            "summary": f"{len(found)} exposed coplanar overlap(s) in {len(objs)} meshes; {len(buried)} buried; "
                       f"{len(exempt)} exempt; {len(b2b)} mesh(es) with back-to-back faces (listed only)"}


def gate(objects=None):
    rep = check(objects)
    if rep["checked"] == 0:
        raise RuntimeError("coplanar_check checked 0 objects: nothing camera-visible was selected; a gate that "
                           "checked nothing is not a pass")
    if rep["overlaps"]:
        raise RuntimeError(rep["summary"] + ": " + ", ".join(f"{r['a']} / {r['b']} ({r['area_m2']} m2)" for r in rep["overlaps"][:12]))
    return rep


def resolve(rep=None, depth=0.002, objects=None):
    """Recess one side of every exposed overlap by `depth` (default 2 mm, invisible at any viewing distance):
    the faces of the smaller object (by bounding-box volume) that lie in the shared plane move inward along the
    plane's normal. Meshes shared by instances change for every instance, which is what a master fix should do.
    Fix big, visible design overlaps by hand first (trim the part that shouldn't be there); this is for flush
    joints between members. Returns what moved; run check() again afterwards."""
    rep = rep or check(objects)
    moved, done = [], set()

    def vol(o):
        d = o.dimensions
        return d.x * d.y * d.z

    def thickness(o, n):
        mw = o.matrix_world
        ds = [n.dot(mw @ v.co) for v in o.data.vertices]
        return max(ds) - min(ds) if ds else 0.0

    skipped, shifted = [], set()
    for r in rep["overlaps"]:
        a, b = bpy.data.objects[r["a"]], bpy.data.objects[r["b"]]
        n = Vector(r["normal"]).normalized()
        if a is b:
            # two loose parts of one mesh: which part to recess is a modelling choice; fix it in the builder
            skipped.append({"a": r["a"], "b": r["b"], "why": "inside one mesh: fix the builder (trim or recess "
                            "one part)", "plane": r["plane"]})
            continue
        if a.data is b.data:
            # two instances of one mesh: editing the shared mesh moves both, so shift one object instead
            # alternate along a chain of instances (plates in a rack): shift b only if a stayed put this pass
            if b.name not in shifted and a.name not in shifted:
                shifted.add(b.name)
                delta = -n * depth
                if b.parent is not None:
                    delta = b.parent.matrix_world.inverted().to_3x3() @ delta
                b.location += delta
                moved.append({"object": b.name, "shifted_m": depth, "normal": r["normal"]})
            continue
        # recess the smaller part, but never one thinner than 4x the recess along the normal (a 2 mm move can turn
        # an 8 mm plate inside out)
        cands = sorted((a, b), key=vol)
        cands = [o for o in cands if thickness(o, n) >= 4 * depth]
        if not cands:
            skipped.append({"a": r["a"], "b": r["b"], "why": "both parts too thin to recess", "plane": r["plane"]})
            continue
        t = cands[0]
        mw = t.matrix_world
        rot = mw.to_3x3()
        local = (mw.inverted().to_3x3() @ (-n * depth))
        me = t.data
        verts = set()
        for p in me.polygons:
            if (me.name, p.index) in done:
                continue
            wn = (rot @ p.normal).normalized()
            if wn.dot(n) < 0.9995:
                continue
            d = sum(n.dot(mw @ me.vertices[i].co) for i in p.vertices) / len(p.vertices)
            if abs(d - r["plane"]) > PLANE_TOL:
                continue
            done.add((me.name, p.index))
            verts.update(p.vertices)
        for i in verts:
            me.vertices[i].co += local
        if verts:
            me.update()
            moved.append({"object": t.name, "mesh": me.name, "verts": len(verts), "normal": r["normal"], "plane": r["plane"]})
    if skipped:
        moved.append({"skipped": skipped})
    bpy.context.view_layer.update()   # shifted objects' matrix_world is stale until the depsgraph updates
    return moved
