"""Placement validator: finds floating and intersecting objects exactly, which renders and screenshots can't.
Runs inside Blender (Blender MCP `execute_blender_code`, or a background job).

  validate_placement(check=("50_Dressing",), against=("40_Assembly", "50_Dressing"),
                     float_tol=0.01, contact_tol=0.005)

  * Units: each placed object together with its children (a chair and its parts) is one unit.
  * Floating: rays cast straight down from each unit's lowest points must hit a support (another object) within
    float_tol (default 1 cm). No hit at all = hovering over nothing.
  * Intersecting: triangle-exact overlap (BVH) between a unit and any other object in `check`/`against`.
    Overlaps whose depth (the smallest extent of the overlapping region) is within contact_tol (default 5 mm) are
    contact, e.g. a crate resting on the floor, and are ignored. Structure vs structure isn't checked.
  * Exemptions (custom properties on the unit's root object):
      mount = "wall" | "ceiling" | "hanging" | "free"   skip the floating check (record why)
      allow_overlap = True                              skip the intersection check (e.g. a cushion in a sofa)
      planted = "<reason>"                              the unit's foot is in the ground (a tree, a post): instead of
                                                        a support below its lowest point, the ground's surface must
                                                        lie above that point, within a third of the unit's height
                                                        (at least 1 m). A terrain sheet is open, so a foot under it
                                                        has nothing below (trees on a terrain sheet)
      planted_reach = <metres>                          with `planted`: the depth allowed instead of a third of
                                                        the height, for a unit bedded in a slope (a rock outcrop
                                                        whose back runs into the hillside); the builder sets it
                                                        from the ground it measured, so a unit sunk deeper than
                                                        that still fails
  * Hidden objects are skipped (so hidden proxies don't count).

Returns {"ok", "units_checked", "floating": [...], "intersections": [...], "exempt": [...], "summary"}.
The gate is "0 unexplained issues": fix each issue or give the unit an exemption with a reason.
"ok" is False when 0 units were checked: a check that checked nothing is not a pass.

    ns = {"__name__": "validate_placement"}
    exec(open(r"<project>/sensei/scripts/blender/validate_placement.py", encoding="utf-8").read(), ns)
    report = ns["validate_placement"]()
"""
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

MOUNT_EXEMPT = {"wall", "ceiling", "hanging", "free"}


def _root(o):
    while o.parent is not None:
        o = o.parent
    return o


def _visible_meshes(collection_names):
    seen, out = set(), []
    for name in collection_names:
        coll = bpy.data.collections.get(name)
        if coll is None:
            continue
        for o in coll.all_objects:
            if o.type == "MESH" and o.name not in seen and o.visible_get():
                seen.add(o.name)
                out.append(o)
    return out


class _Geo:
    """World-space BVH + AABB for one evaluated mesh object."""

    def __init__(self, obj, depsgraph):
        ev = obj.evaluated_get(depsgraph)
        mesh = ev.to_mesh()
        mw = ev.matrix_world
        self.verts = [mw @ v.co for v in mesh.vertices]
        mesh.calc_loop_triangles()
        tris = [tuple(t.vertices) for t in mesh.loop_triangles]
        ev.to_mesh_clear()
        self.obj = obj
        self.tree = BVHTree.FromPolygons(self.verts, tris) if tris else None
        if self.verts:
            self.lo = Vector(map(min, *self.verts)) if len(self.verts) > 1 else self.verts[0].copy()
            self.hi = Vector(map(max, *self.verts)) if len(self.verts) > 1 else self.verts[0].copy()
        else:
            self.lo = self.hi = Vector((0, 0, 0))


def _aabb_overlap(a_lo, a_hi, b_lo, b_hi):
    lo = Vector(map(max, a_lo, b_lo))
    hi = Vector(map(min, a_hi, b_hi))
    ext = hi - lo
    return (ext.x >= 0 and ext.y >= 0 and ext.z >= 0), ext


def _gap_below(point, unit_names, geo, max_dist=50.0):
    """Distance straight down from point to the first surface that isn't part of the unit (None = nothing below).

    Each other object is asked on its own (its BVH), so the unit never hides its support. The earlier version sent
    one ray through the whole scene and stepped past the unit's own faces: when the unit's underside lay exactly in
    its support's top face, the step landed under that face and the ray reported whatever was inside the support
    (a pavement plate over the ground gave "floats 12 cm")."""
    origin = point + Vector((0, 0, 0.002))
    down = Vector((0, 0, -1))
    best = None
    for g in geo.values():
        if g.tree is None or _root(g.obj).name in unit_names:
            continue
        if not (g.lo.x <= point.x <= g.hi.x and g.lo.y <= point.y <= g.hi.y) or g.lo.z > origin.z:
            continue
        loc, normal, _i, dist = g.tree.ray_cast(origin, down, max_dist)
        if loc is None:
            continue
        # a surface met from inside means the point is embedded in that object (reported as an intersection)
        gap = 0.0 if normal.dot(down) > 0 else max(0.0, point.z - loc.z)
        if best is None or gap < best:
            best = gap
    return best


def _surface_above(point, unit_names, geo, max_dist):
    """Distance straight up from point to the first surface that isn't part of the unit (None = none within max_dist)."""
    origin = point - Vector((0, 0, 0.002))
    up = Vector((0, 0, 1))
    best = None
    for g in geo.values():
        if g.tree is None or _root(g.obj).name in unit_names:
            continue
        if not (g.lo.x <= point.x <= g.hi.x and g.lo.y <= point.y <= g.hi.y) or g.hi.z < origin.z:
            continue
        loc, _normal, _i, dist = g.tree.ray_cast(origin, up, max_dist)
        if loc is not None and (best is None or dist < best):
            best = dist
    return best


def validate_placement(check=("50_Dressing",), against=("40_Assembly", "50_Dressing"),
                       float_tol=0.01, contact_tol=0.005, rays_per_unit=8):
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    check_objs = _visible_meshes(check)
    against_objs = _visible_meshes(tuple(against) + tuple(check))
    geo = {o.name: _Geo(o, dg) for o in against_objs}
    check_names = {o.name for o in check_objs}

    units = {}
    for o in check_objs:
        units.setdefault(_root(o).name, []).append(o)

    floating, intersections, exempt = [], [], []
    for root_name, parts in units.items():
        root = bpy.data.objects[root_name]
        mount = str(root.get("mount", "")).lower()
        if mount in MOUNT_EXEMPT:
            exempt.append({"unit": root_name, "skipped": "floating", "reason": f"mount={mount}"})
            continue
        pts = sorted((v for p in parts for v in geo[p.name].verts), key=lambda v: v.z)
        if not pts:
            continue
        zmin = pts[0].z
        low = [v for v in pts if v.z <= zmin + 0.01][:2000]
        step = max(1, len(low) // rays_per_unit)
        sample = low[::step][:rays_per_unit]
        if root.get("planted"):
            reach = float(root.get("planted_reach") or 0.0) or max(1.0, (pts[-1].z - zmin) / 3.0)
            ups = [d for d in (_surface_above(v, {root_name}, geo, reach) for v in sample) if d is not None]
            if not ups:
                floating.append({"unit": root_name, "gap_m": None,
                                 "issue": f"planted, but no ground within {reach:.1f} m above its foot"})
            continue
        gaps = [_gap_below(v, {root_name}, geo) for v in sample]
        real = [g for g in gaps if g is not None]
        best = min(real) if real else None
        if best is None or best > float_tol:
            floating.append({"unit": root_name, "gap_m": None if best is None else round(best, 4),
                             "issue": "nothing below" if best is None else f"floats {best * 100:.1f} cm above its support"})

    pairs_done = set()
    for root_name, parts in units.items():
        root = bpy.data.objects[root_name]
        if root.get("allow_overlap"):
            exempt.append({"unit": root_name, "skipped": "intersections", "reason": "allow_overlap"})
            continue
        for p in parts:
            a = geo[p.name]
            if a.tree is None:
                continue
            for other_name, b in geo.items():
                other_root = _root(b.obj)
                if other_root.name == root_name or b.tree is None:
                    continue
                if other_root.get("allow_overlap"):
                    continue
                if other_name not in check_names and p.name not in check_names:
                    continue  # structure vs structure
                key = tuple(sorted((root_name, other_root.name)))
                hit, ext = _aabb_overlap(a.lo, a.hi, b.lo, b.hi)
                if not hit:
                    continue
                depth = min(ext.x, ext.y, ext.z)
                if depth <= contact_tol:
                    continue  # resting contact
                if not a.tree.overlap(b.tree):
                    continue
                if key in pairs_done:
                    continue
                pairs_done.add(key)
                intersections.append({"a": root_name, "b": other_root.name, "objects": [p.name, other_name],
                                      "depth_est_m": round(depth, 4),
                                      "issue": f"intersects {other_root.name} by about {depth * 100:.1f} cm"})

    n = len(floating) + len(intersections)
    summary = f"{n} unexplained issue(s) in {len(units)} unit(s); {len(exempt)} exemption(s)"
    if not units:
        # A check that checked nothing is not a pass: wrong or hidden collections, or nothing placed yet.
        summary = (f"0 units checked: no visible mesh in {tuple(check)}; pass check= with the collections that hold "
                   f"the placed objects (a check that checked nothing is not a pass)")
    return {"ok": n == 0 and bool(units), "units_checked": len(units), "floating": floating,
            "intersections": intersections, "exempt": exempt, "summary": summary}
