"""UV island check and fold repair for generated meshes. Runs inside Blender.

    report(obj, uv_name=None)        islands, faces per island, share of faces in tiny islands, overlapping faces
    check(objects=None, exempt=())   report() for every mesh; `fragmented` / `overlapping` lists
    gate(objects=None, exempt=())    check() + raise when a mesh is fragmented or overlaps, or nothing was checked
    repair_folds(obj, uv_name)       keep the generator's islands; re-unwrap only the islands that fold, inside their
                                     own seams; split off only faces that still fold; repack; verify 0 overlaps

**Per-face UVs are never acceptable.** A texture painted or baked onto islands of one to three faces shows a seam at
every polygon, bleeds at every mip level and cannot be painted or edited by hand. Even a plain Smart UV project is
better. The usual cause: a script that lowers Smart UV's angle limit until no face overlaps, then cuts every remaining
folded face out as its own island. Retopologised meshes arrive with usable islands (Tripo's Smart UV had well under 1 % of
faces in tiny islands; Marso Retopology's are checked the same way); keep them and repair only what folds.

Thresholds: a mesh is **fragmented** when more than MAX_SMALL (5 %) of its faces sit in islands of SMALL_FACES (3) faces
or fewer, and **overlapping** when any UV face overlaps another (Marso PBR refuses overlaps, bakes smear across them).
Meant for generated meshes; modelled, box-projected meshes legitimately carry many small islands (a plank's end caps)
and go through marso-blender-uv instead.

    ns = {"__name__": "uv_islands"}
    exec(open(r"<project>/sensei/scripts/blender/uv_islands.py", encoding="utf-8").read(), ns)
    ns["gate"]([bpy.data.objects["<env>_gen_<name>_v01"]])
"""
import bmesh
import bpy

MAX_SMALL = 0.05        # share of faces allowed in islands of SMALL_FACES faces or fewer
SMALL_FACES = 3
MARGIN = 0.002          # added UV-space gap: 4 px at 2K, 8 px at 4K (the bake margin fills it). With hundreds of
                        # islands the gap decides the fill: 0.004 left 40 % of the square used, 0.002 55 %


def _uv_layer(me, uv_name=None):
    if uv_name:
        return me.uv_layers.get(uv_name)
    return me.uv_layers.active_render if me.uv_layers.active_render else me.uv_layers.active


def islands(me, uv_name=None):
    """Union-find over faces through edges whose two loops share UVs. Returns the stats dict, or None (no UVs)."""
    bm = bmesh.new()
    bm.from_mesh(me)
    uvl = bm.loops.layers.uv.get(uv_name) if uv_name else bm.loops.layers.uv.active
    if uvl is None:
        bm.free()
        return None
    parent = list(range(len(bm.faces)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for e in bm.edges:
        ll = e.link_loops
        if len(ll) != 2:
            continue
        a, b = ll
        # a and b run opposite ways along the edge: a.uv == b.next.uv and a.next.uv == b.uv when it is not a seam
        if (a[uvl].uv - b.link_loop_next[uvl].uv).length < 1e-5 and \
                (a.link_loop_next[uvl].uv - b[uvl].uv).length < 1e-5:
            ra, rb = find(a.face.index), find(b.face.index)
            if ra != rb:
                parent[ra] = rb
    sizes = {}
    for f in bm.faces:
        r = find(f.index)
        sizes[r] = sizes.get(r, 0) + 1
    n = len(bm.faces)
    bm.free()
    if not n:
        return None
    s = sorted(sizes.values())
    small = sum(v for v in s if v <= SMALL_FACES)
    return {"faces": n, "islands": len(s), "faces_per_island": round(n / len(s), 1),
            "single_face_islands": sum(1 for v in s if v == 1), "small_share": round(small / n, 4),
            "largest": s[-1]}


def _temp(me, name="uv_islands_tmp"):
    """A visible, selectable stand-in object in the scene's master collection for `me`: edit-mode operators refuse
    hidden objects and objects in excluded collections, and the real object's state stays untouched."""
    t = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(t)
    return t


def _drop(t):
    if t.mode == "EDIT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.data.objects.remove(t, do_unlink=True)


def _edit(obj):
    if bpy.context.object is not None and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    for o in bpy.context.view_layer.objects:
        if o.select_get():
            o.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    ts = bpy.context.scene.tool_settings
    ts.use_uv_select_sync = True
    ts.mesh_select_mode = (False, False, True)


def _selected_faces(obj):
    bpy.ops.object.mode_set(mode="OBJECT")
    sel = [f.index for f in obj.data.polygons if f.select]
    bpy.ops.object.mode_set(mode="EDIT")
    return sel


def _overlaps_in_edit(obj):
    bpy.ops.mesh.select_all(action="DESELECT")
    bpy.ops.uv.select_overlap()
    return _selected_faces(obj)


def overlap_faces(obj, uv_name=None):
    """Indices of faces whose UVs overlap another face (Blender's uv.select_overlap on the given or render layer),
    measured on a throwaway copy of the mesh: the object and its mesh are not changed."""
    lay = _uv_layer(obj.data, uv_name)
    if lay is None:
        return []
    me = obj.data.copy()
    me.uv_layers.active = me.uv_layers[lay.name]
    t = _temp(me)
    try:
        _edit(t)
        sel = _overlaps_in_edit(t)
    finally:
        _drop(t)
        bpy.data.meshes.remove(me)
    return sel


def report(obj, uv_name=None):
    me = obj.data
    lay = _uv_layer(me, uv_name)
    if lay is None:
        return {"object": obj.name, "uv": None, "fragmented": True, "overlapping": False, "reason": "no UV layer"}
    name = lay.name
    r = islands(me, name) or {"faces": 0}
    r.update(object=obj.name, uv=name)
    r["overlap_faces"] = len(overlap_faces(obj, name)) if r.get("faces") else 0
    r["fragmented"] = r.get("small_share", 1.0) > MAX_SMALL
    r["overlapping"] = r["overlap_faces"] > 0
    return r


def check(objects=None, exempt=()):
    """report() for every mesh object (default: the selection). Shared meshes are measured once. `exempt` holds
    object or mesh names (or prefixes ending in '*') that are known and listed elsewhere, e.g. assets waiting for a
    re-UV; they are reported but do not fail."""
    objs = [o for o in (objects if objects is not None else bpy.context.selected_objects) if o.type == "MESH"]

    def is_exempt(o):
        for e in exempt:
            if e.endswith("*") and (o.name.startswith(e[:-1]) or o.data.name.startswith(e[:-1])):
                return True
            if e in (o.name, o.data.name):
                return True
        return False

    seen, reps = set(), []
    for o in objs:
        if o.data.name in seen:
            continue
        seen.add(o.data.name)
        r = report(o)
        r["exempt"] = is_exempt(o)
        reps.append(r)
    bad_f = [r["object"] for r in reps if r["fragmented"] and not r["exempt"]]
    bad_o = [r["object"] for r in reps if r["overlapping"] and not r["exempt"]]
    summary = (f"uv_islands: {len(reps)} meshes, {len(bad_f)} fragmented (> {MAX_SMALL:.0%} of faces in islands of "
               f"<= {SMALL_FACES} faces), {len(bad_o)} with overlapping UVs, "
               f"{sum(1 for r in reps if r['exempt'])} exempt")
    return {"checked": len(reps), "reports": reps, "fragmented": bad_f, "overlapping": bad_o, "summary": summary}


def gate(objects=None, exempt=()):
    rep = check(objects, exempt)
    if rep["checked"] == 0:
        raise RuntimeError("uv_islands checked 0 meshes: a gate that checked nothing is not a pass")
    if rep["fragmented"] or rep["overlapping"]:
        det = [f"{r['object']} ({r.get('small_share', '?')} in tiny islands, {r.get('overlap_faces', '?')} overlapping)"
               for r in rep["reports"] if (r["fragmented"] or r["overlapping"]) and not r["exempt"]]
        raise RuntimeError(rep["summary"] + ": " + ", ".join(det[:12]) +
                           ". Repair with uv_islands.repair_folds() (keeps the generator's islands); never cut "
                           "faces out one by one")
    return rep


def repair_folds(obj, uv_name=None, rounds=3):
    """Make `uv_name` (default: the active layer) overlap-free while keeping its islands.

    1. seams from the existing islands, so every unwrap stays inside an island's own borders
    2. the islands that hold a folded face are unwrapped again (angle based) as whole islands
    3. faces still folded after a repack: only that region is split off along its own boundary and unwrapped
       (repeated up to `rounds`); every other island keeps the generator's layout
    4. islands averaged to one texel density and repacked with MARGIN; overlaps measured again
    Returns before/after stats. Raises if overlaps remain or the result is fragmented."""
    me = obj.data
    lay = _uv_layer(me, uv_name)
    if lay is None:
        raise RuntimeError(f"{obj.name}: no UV layer to repair")
    name = lay.name           # a name, not the layer: edit mode reallocates the layers and references dangle
    me.uv_layers.active = lay
    before = islands(me, name)
    real, obj = obj, _temp(me)      # edits go to the shared mesh; the real object's visibility and selection stay
    _edit(obj)
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.mark_seam(clear=True)
    bpy.ops.uv.seams_from_islands(mark_seams=True, mark_sharp=False)
    folded0 = _overlaps_in_edit(obj)
    log = [{"step": "start", "overlap_faces": len(folded0)}]

    def repack():
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.select_all(action="SELECT")
        bpy.ops.uv.average_islands_scale()
        for _ in range(2):       # a second pass starts from the first's order and packs tighter (0.47 -> 0.49)
            bpy.ops.uv.pack_islands(rotate=True, margin_method="ADD", margin=MARGIN)

    if folded0:
        # step 2: whole islands that fold, unwrapped within their seams
        bpy.ops.mesh.select_linked(delimit={"SEAM"})
        n_isl = len(_selected_faces(obj))
        bpy.ops.uv.unwrap(method="ANGLE_BASED", margin=MARGIN)
        repack()
        folded = _overlaps_in_edit(obj)
        log.append({"step": "islands re-unwrapped", "faces": n_isl, "overlap_faces": len(folded)})
        # step 3: split off only the faces that still fold, along their region's boundary
        for i in range(rounds):
            if not folded:
                break
            bpy.ops.mesh.region_to_loop()          # the folded faces' outer boundary only
            bpy.ops.mesh.mark_seam(clear=False)
            bpy.context.scene.tool_settings.mesh_select_mode = (False, False, True)
            _overlaps_in_edit(obj)                 # seams leave UVs alone: the same faces are selected again
            bpy.ops.mesh.select_linked(delimit={"SEAM"})
            bpy.ops.uv.unwrap(method="ANGLE_BASED", margin=MARGIN)
            repack()
            folded = _overlaps_in_edit(obj)
            log.append({"step": f"split round {i + 1}", "overlap_faces": len(folded)})
    else:
        repack()
    final = _overlaps_in_edit(obj)
    bpy.ops.mesh.select_all(action="DESELECT")
    _drop(obj)
    obj = real
    after = islands(me, name)
    out = {"object": obj.name, "uv": name, "before": before, "after": after, "log": log,
           "overlap_faces": len(final)}
    if final:
        raise RuntimeError(f"{obj.name}: {len(final)} faces still overlap after repair_folds: {out}")
    if after["small_share"] > MAX_SMALL:
        raise RuntimeError(f"{obj.name}: repair left {after['small_share']:.1%} of faces in tiny islands: {out}")
    return out
