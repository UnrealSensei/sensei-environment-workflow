"""Displacement for Marso tileable materials (pipeline/settings.md `tile_displacement`).
Runs inside Blender (MCP or background).

Rule: the agent DECIDES per Marso tileable whether it needs displacement, and records it.
Displace when the relief changes the outline or casts its own shadow at the viewing distance, about 5 mm or more:
rubble and fieldstone, flagstones with deep joints, cobbles, brick with recessed mortar, rough bark, thatch, gravel,
roof tiles. Don't: stucco, plaster, painted walls, smooth concrete, fine-grained wood and plank floors, fabric,
leather, metal, tile with flush grout (the normal map carries their detail). Only a "yes" requests the height map
(image_material `displacement: true`, depth from the physical relief; Marso charges displacement as an extra).
The height is used in Unreal (Nanite tessellation: M_Marso_Base_Displaced when the relief fits Marso's fixed
+/-1 cm around 0.5, else rs_parents.M_RS_OpaqueDisp). In Blender it stays off unless the
environment asks for it: true displacement makes Cycles subdivide the surface, which is what slows Blender down.
"Off" means the Displacement node and its height texture stay in the material (so the exporter still finds the map,
scale and midlevel) but are not connected to the Material Output, and the material's method is Bump. Normal maps
are untouched, so the surface keeps its relief shading.

Setting (scene property `tile_displacement`, else brief.md's override, else the default `unreal-only`):
  unreal-only   request the map; Blender off; Unreal on            (default)
  both          request the map; Blender on (true displacement); Unreal on
  blender-only  request the map; Blender on; Unreal off
  off           don't request it
A single material can be switched on in Blender with the tag `blender_displacement` (a reason string): the
environment "specified" it there.

  decide(material, needed, depth_m, reason)  record the decision on the material (props disp_needed, disp_depth_m,
                               disp_reason); also mirror it in the manifest's surface-material table
  request_params(scale=0.02, needed=True)   the image_material arguments to merge in when needed:
                               {"displacement": True, "displacement_scale": s}; None when not needed or setting `off`
  undecided()                  Marso tileables (image + Mapping node, `__marso__` in the name) with no decision: the
                               material-class check warns on them
  mount_clearance(objects=None)  thin pieces (decals, soot and sign planes, banners: thinnest side < 1 cm) and objects
                               tagged `mount` that sit closer to a displaced surface than its largest outward offset
                               (depth x (1 - midlevel)): the relief would push through them in Unreal. Fails; fix by
                               moving the piece out, or tag `allow_overlap` with a reason
  apply_setting(materials=None)  wire/unwire every tileable displacement for the current setting; returns what changed
  blender_off(materials) / blender_on(materials)   force one state
  status(materials=None)       {material: {"map": path, "scale_m", "midlevel", "in_blender": bool, "tag": ...}}
  joins(scene=None, tol=0.002)  where two displaced parts meet: the two sides of each join
                               must displace alike (`steps`: the height map read through each side's UVs and
                               Tile_Mapping, in mm); a join's edge must not be shared with its part's buried face, or
                               it moves along a normal leaning towards that face and the parts pull apart (`unsplit`);
                               a face hidden in the join must not keep its edge where the visible face sinks into a
                               joint, or it stands out of the join as a fin, a dark line down it (`fins`); and
                               `exposed` lists edges inside one part between two visible displaced faces that the
                               export opens: split by normal (about the angle times the deepest offset) or a UV seam
                               (the two sides' offsets differ along it). Edges match end to end, or collinear along part of their length (a
                               wall's end against a door panel's cut-up end). material_class_check fails
                               `displaced_join` on steps, unsplit and fins and warns (`displaced_edge`) on exposed
  split_buried(scene=None)     split those edges on the meshes (a face counts as buried when it is buried in every
                               placed object that uses the mesh; kit masters are left out), marking them sharp
  open_joins(scene=None, dry_run=False)   the fix for fins: each object with a fin face gets a mesh without the faces
                               hidden in its joins (kit instances a mesh variant `open_<faces>` on the master's child,
                               so refresh_instances() keeps it; masters stay closed for free ends). Only where every
                               visible face next to the face is carried on by another part's coplanar face. Starts
                               from close_joins() each time: run it again after any build or move (the gate fails
                               on fins until then). Opened meshes hide (buried()) and are judged for normals
                               (audit_normals) by their closed source (`open_of`)
  close_joins(scene=None)      put every opened object back on its closed mesh
  soften_edges(materials=None, scene=None, found=None, dry_run=False)   the fix for exposed arrises,
                               for the materials tagged `td_soften` (naming them tags them): across an
                               arris between two displaced faces visible in every placement, the narrower face (at
                               most 0.35 m across it) takes the broader face's UVs unfolded over the edge, and the edge
                               turns smooth under a Weighted Normal modifier (face area), so the two faces share one
                               vertex at each end (one normal, one UV) and move together; broad faces still shade
                               flat. An unfold that would tear a UV run the face had with another visible face is
                               undone. Arrises between two broad faces (a roof's ridge) stay `left`: they need a cover
                               or a rounded build. Idempotent; open_joins() runs it first
  depth_mismatch(materials=None)  materials whose Displacement node's depth differs from the decision; decide()
                               writes the decided depth to the node, so this is empty after every decide()
  ue_enabled(scene=None)       whether the Unreal export should carry displacement
  review_on(materials=None, pixel=1.0, camera=None) / review_off()   a look at the relief as Unreal will build it,
                               to search the tileables for errors (seams, cracks at edges and part joins, pieces the
                               relief pushes through): displacement on at the recorded depth and midlevel, and a
                               Simple subdivision modifier with adaptive dicing on every object that carries one of
                               the materials, after an edge split where the export splits (`split=True`). Cycles
                               only. Meant for a render snapshot: switch on, save the snapshot, switch off again, so
                               the working file keeps the setting
  unreal_splits(obj)           the edges the export gives separate vertices (corner normals or first-layer UVs differ):
                               each side displaces on its own there; review_on() splits Cycles the same way, so the
                               review opens the arrises and UV seams Unreal opens (at flat-shaded boxes Cycles'
                               adaptive dicing already splits per face: frames with and without looked alike)

    ns = {"__name__": "tile_displacement"}
    exec(open(r"<project>/sensei/scripts/blender/tile_displacement.py", encoding="utf-8").read(), ns)
    params = {"filepath": swatch, "tiling_mode": "make_tileable", **ns["request_params"](0.02)}
    ... image_material(params) ...;  ns["apply_setting"]([material_name])
"""
import bpy

DEFAULT = "unreal-only"
MODES = ("unreal-only", "both", "blender-only", "off")
TAG = "blender_displacement"          # per material: use it in Blender too (the reason as the value)
SAVE = "td_link"                      # where the unwired link is remembered


def mode(scene=None):
    scene = scene or bpy.context.scene
    m = str(scene.get("tile_displacement") or DEFAULT)
    if m not in MODES:
        raise ValueError(f"tile_displacement must be one of {MODES}, not {m!r}")
    return m


def ue_enabled(scene=None):
    return mode(scene) in ("unreal-only", "both")


def request_params(scale=0.02, needed=True, scene=None):
    if mode(scene) == "off" or not needed:
        return None
    return {"displacement": True, "displacement_scale": float(scale)}


def decide(material, needed, depth_m=0.0, reason=""):
    m = bpy.data.materials[material] if isinstance(material, str) else material
    if not reason:
        raise ValueError("a displacement decision needs a reason (what the relief is and how deep)")
    m["disp_needed"] = bool(needed)
    m["disp_depth_m"] = float(depth_m) if needed else 0.0
    m["disp_reason"] = str(reason)
    # the node carries the decided depth: a variant is a copy of its base, node and all, so a material can otherwise
    # stand with one depth on record and another on the Displacement node (e.g. cobble 16 mm recorded, 8 mm on the
    # node), and Blender's review and the Unreal export could each read a different one
    d = _disp_node(m)
    if needed and d is not None and depth_m > 0:
        d.inputs["Scale"].default_value = float(depth_m)
    return {"material": m.name, "needed": bool(needed), "depth_m": m["disp_depth_m"], "reason": m["disp_reason"]}


def depth_mismatch(materials=None, tol=1e-4):
    """Materials whose Displacement node's Scale differs from the recorded decision (disp_depth_m)."""
    out = {}
    for m in _materials(materials):
        d = _disp_node(m)
        if d is None or not m.get("disp_needed"):
            continue
        s = d.inputs["Scale"].default_value
        if abs(s - m.get("disp_depth_m", 0.0)) > tol:
            out[m.name] = {"node_m": round(s, 5), "decided_m": round(m["disp_depth_m"], 5)}
    return out


def _is_marso_tile(m):
    if not (m and m.use_nodes and m.node_tree) or "__marso__" not in m.name:
        return False
    types = {n.type for n in m.node_tree.nodes}
    return "TEX_IMAGE" in types and "MAPPING" in types


def undecided(scene=None):
    scene = scene or bpy.context.scene
    used = {s.material for o in scene.objects if not o.hide_render for s in getattr(o, "material_slots", []) if s.material}
    return sorted(m.name for m in used if _is_marso_tile(m) and "disp_needed" not in m)


def _max_out(m):
    d = _disp_node(m)
    if d is None:
        return 0.0
    return max(0.0, d.inputs["Scale"].default_value * (1.0 - d.inputs["Midlevel"].default_value))


def mount_clearance(objects=None, scene=None, thin=0.01, slack=0.002):
    """See the module notes. Returns {"checked", "fail": [{object, surface, gap_m, needs_m}], "exempt"}."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    scene = scene or bpy.context.scene
    dg = bpy.context.evaluated_depsgraph_get()
    surf = []
    for o in scene.objects:
        if o.type != "MESH" or o.hide_render:
            continue
        out = max((_max_out(s.material) for s in o.material_slots if s.material), default=0.0)
        if out > 0:
            me = o.evaluated_get(dg).to_mesh()
            surf.append((o, out, BVHTree.FromPolygons([o.matrix_world @ v.co for v in me.vertices],
                                                       [p.vertices[:] for p in me.polygons])))
            o.evaluated_get(dg).to_mesh_clear()
    if not surf:
        return {"checked": 0, "fail": [], "exempt": [], "note": "no displaced surface in Blender's materials"}
    cands = objects if objects is not None else [o for o in scene.objects if o.type == "MESH" and not o.hide_render
                                                 and (min(o.dimensions) < thin or o.get("mount")
                                                      or (o.parent and o.parent.get("mount")))]
    fail, exempt, n = [], [], 0
    for o in cands:
        o = bpy.data.objects[o] if isinstance(o, str) else o
        if any(o is s[0] for s in surf):
            continue
        n += 1
        pts = [o.matrix_world @ v.co for v in o.data.vertices]
        for so, out, tree in surf:
            gap = min((tree.find_nearest(p)[3] for p in pts if tree.find_nearest(p)[0] is not None), default=None)
            if gap is None or gap > out + slack + 0.05:
                continue
            if gap < out + slack:
                entry = {"object": o.name, "surface": so.name, "gap_m": round(gap, 4), "needs_m": round(out + slack, 4)}
                if o.get("allow_overlap") or (o.parent and o.parent.get("allow_overlap")):
                    exempt.append(entry)
                else:
                    fail.append(entry)
    return {"checked": n, "fail": fail, "exempt": exempt}


def _output(nt):
    outs = [n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"]
    for n in outs:
        if n.is_active_output:
            return n
    return outs[0] if outs else None


def _disp_node(mat):
    """The Displacement node fed by an image (Marso names it `..displacement_node`)."""
    if not (mat and mat.use_nodes and mat.node_tree):
        return None
    for n in mat.node_tree.nodes:
        if n.type == "DISPLACEMENT" and n.inputs["Height"].is_linked:
            src = n.inputs["Height"].links[0].from_node
            if src.type == "TEX_IMAGE" and src.image is not None:
                return n
    return None


def _materials(materials):
    if materials is None:
        return [m for m in bpy.data.materials if _disp_node(m)]
    return [bpy.data.materials[m] if isinstance(m, str) else m for m in materials]


def status(materials=None):
    out = {}
    for m in _materials(materials):
        d = _disp_node(m)
        if d is None:
            continue
        out_node = _output(m.node_tree)
        linked = bool(out_node and out_node.inputs["Displacement"].is_linked
                      and out_node.inputs["Displacement"].links[0].from_node == d)
        img = d.inputs["Height"].links[0].from_node.image
        out[m.name] = {"map": bpy.path.abspath(img.filepath) if img.filepath else img.name,
                       "scale_m": round(d.inputs["Scale"].default_value, 5),
                       "midlevel": round(d.inputs["Midlevel"].default_value, 5),
                       "in_blender": linked and m.displacement_method in ("DISPLACEMENT", "BOTH"),
                       "tag": m.get(TAG)}
    return out


def blender_off(materials=None):
    done = []
    for m in _materials(materials):
        d = _disp_node(m)
        o = _output(m.node_tree) if d else None
        if o is None:
            continue
        for link in list(o.inputs["Displacement"].links):
            if link.from_node == d:
                m.node_tree.links.remove(link)
                m[SAVE] = d.name
        m.displacement_method = "BUMP"
        if hasattr(m, "cycles") and hasattr(m.cycles, "displacement_method"):
            m.cycles.displacement_method = "BUMP"
        done.append(m.name)
    return done


def blender_on(materials=None):
    done = []
    for m in _materials(materials):
        d = _disp_node(m)
        o = _output(m.node_tree) if d else None
        if o is None:
            continue
        if not o.inputs["Displacement"].is_linked:
            m.node_tree.links.new(d.outputs["Displacement"], o.inputs["Displacement"])
        m.displacement_method = "DISPLACEMENT"
        if hasattr(m, "cycles") and hasattr(m.cycles, "displacement_method"):
            m.cycles.displacement_method = "DISPLACEMENT"
        done.append(m.name)
    return done


def apply_setting(materials=None, scene=None):
    md = mode(scene)
    on, off = [], []
    for m in _materials(materials):
        if md in ("both", "blender-only") or m.get(TAG):
            on.append(m)
        else:
            off.append(m)
    return {"mode": md, "blender_on": blender_on(on) if on else [], "blender_off": blender_off(off) if off else []}


REVIEW_MOD = "td_review_dice"         # the review's subdivision modifier
REVIEW_KEY = "td_review_before"       # scene property: the dicing settings and materials before the review
SPLIT_MOD = "td_review_split"         # the review's edge split, before the dicing
SPLIT_ATTR = "td_review_split"        # edge attribute on the meshes: the edges the export splits
SPLIT_GROUP = "td_review_split_edges"


def unreal_splits(o, dg=None):
    """Edges of o's mesh where the export gives the two faces separate vertices: their corner normals differ (a
    sharp edge, a flat-shaded face) or their UVs do (a seam in the first UV layer, the one Unreal reads). Each side
    then displaces on its own: an edge between two displaced faces at an angle opens, and so does a seam where the
    height map reads differently on the two sides. review_on() splits Cycles along the same edges, so the review
    shows what the export opens (a hairline down every wall join is not a Cycles-only effect but a fin of the
    hidden end face, see open_joins()). Indices into o.data.edges; None when a generative
    modifier changes the topology."""
    if any(m.type in GENERATIVE and m.show_render for m in o.modifiers):
        return None
    dg = dg or bpy.context.evaluated_depsgraph_get()
    cn = _export_normals(o, dg)
    me = o.data
    uv = me.uv_layers[0].data if me.uv_layers else None
    corner, faces_of = {}, {}
    for p in me.polygons:
        for li in p.loop_indices:
            corner[(p.index, me.loops[li].vertex_index)] = li
        for k in p.edge_keys:
            faces_of.setdefault(k, []).append(p.index)
    out = []
    for e in me.edges:
        fs = faces_of.get(e.key, ())
        if len(fs) != 2:
            continue
        split = _split_at(cn, e.key, fs[0], fs[1])
        if not split and uv is not None:
            split = any((uv[corner[(fs[0], v)]].uv - uv[corner[(fs[1], v)]].uv).length > 1e-5 for v in e.key)
        if split:
            out.append(e.index)
    return out


def _split_group():
    ng = bpy.data.node_groups.get(SPLIT_GROUP)
    if ng is not None:
        return ng
    ng = bpy.data.node_groups.new(SPLIT_GROUP, "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gi, go = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
    na = ng.nodes.new("GeometryNodeInputNamedAttribute")
    na.data_type = "BOOLEAN"
    na.inputs["Name"].default_value = SPLIT_ATTR
    se = ng.nodes.new("GeometryNodeSplitEdges")
    ng.links.new(gi.outputs[0], se.inputs["Mesh"])
    ng.links.new(na.outputs["Attribute"], se.inputs["Selection"])
    ng.links.new(se.outputs["Mesh"], go.inputs[0])
    return ng


def review_on(materials=None, pixel=1.0, camera=None, scene=None, split=True):
    """Displacement as Unreal will show it, on every tileable that carries a height map (or the ones named).
    `pixel` is the dicing rate in pixels of the render; `camera` the object the dicing is measured from (the scene
    camera when None). `split`: each diced object first has its edges split where the export splits them
    (unreal_splits), so the render shows the cracks Unreal would and not the ones it wouldn't. Returns the materials
    switched on, the number of objects diced and how many were split."""
    scene = scene or bpy.context.scene
    # a material decided `not needed` keeps its unwired node (a copy of a displaced one, like the roof tile on the
    # modelled pieces) and stays flat, as in Unreal
    mats = [m for m in _materials(materials) if _disp_node(m) and m.get("disp_needed", True)]
    before = status([m.name for m in mats])
    names = {m.name for m in mats}
    scene[REVIEW_KEY] = {"dicing_rate": scene.cycles.dicing_rate,
                         "offscreen": scene.cycles.offscreen_dicing_scale,
                         "on": [k for k, v in before.items() if v["in_blender"]],
                         "all": sorted(names)}
    blender_on(mats)
    scene.cycles.dicing_rate = pixel
    scene.cycles.offscreen_dicing_scale = 8.0
    if camera is not None:
        scene.cycles.dicing_camera = camera
    targets = [o for o in scene.objects if o.type == "MESH" and REVIEW_MOD not in o.modifiers
               and any(s.material and s.material.name in names for s in o.material_slots)]
    edges = {}
    if split:
        dg = bpy.context.evaluated_depsgraph_get()
        for o in targets:
            if o.data.name not in edges:
                edges[o.data.name] = unreal_splits(o, dg)
        for name, idx in edges.items():
            if idx is None:
                continue
            me = bpy.data.meshes[name]
            attr = me.attributes.get(SPLIT_ATTR) or me.attributes.new(SPLIT_ATTR, "BOOLEAN", "EDGE")
            flags = [False] * len(me.edges)
            for i in idx:
                flags[i] = True
            attr.data.foreach_set("value", flags)
    diced, split_n, unsplit = 0, 0, []
    for o in targets:
        idx = edges.get(o.data.name)
        if split and idx is None:
            unsplit.append(o.name)
        elif split and idx:
            mod = o.modifiers.new(SPLIT_MOD, "NODES")
            mod.node_group = _split_group()
            split_n += 1
        mod = o.modifiers.new(REVIEW_MOD, "SUBSURF")
        mod.subdivision_type = "SIMPLE"
        mod.levels = 0
        mod.render_levels = 0
        mod.use_adaptive_subdivision = True
        diced += 1
    return {"materials": sorted(names), "objects": diced, "split": split_n, "not_split": unsplit, "pixel": pixel}


def review_off(scene=None):
    scene = scene or bpy.context.scene
    removed = 0
    for o in scene.objects:
        if o.type != "MESH":
            continue
        for name in (REVIEW_MOD, SPLIT_MOD):
            mod = o.modifiers.get(name)
            if mod is not None:
                o.modifiers.remove(mod)
                removed += name == REVIEW_MOD
    for me in bpy.data.meshes:
        attr = me.attributes.get(SPLIT_ATTR)
        if attr is not None:
            me.attributes.remove(attr)
    ng = bpy.data.node_groups.get(SPLIT_GROUP)
    if ng is not None and ng.users == 0:
        bpy.data.node_groups.remove(ng)
    b = scene.get(REVIEW_KEY)
    off = []
    if b is not None:
        b = b.to_dict()
        scene.cycles.dicing_rate = b["dicing_rate"]
        scene.cycles.offscreen_dicing_scale = b["offscreen"]
        off = blender_off([n for n in b["all"] if n not in b["on"] and n in bpy.data.materials])
        del scene[REVIEW_KEY]
    scene.cycles.dicing_camera = None
    return {"objects": removed, "blender_off": off}


# --- where displaced parts meet --------------------------------------------------------------------------------------
# Two parts that meet on one face (wall runs, stacked pier courses) each displace their own surface. Two things open a
# crack there, in Cycles and in Unreal's tessellation alike: (1) the face's edge is shared with the part's hidden end
# face, so the edge moves along a normal tilted towards that end face and the two parts pull apart; (2) the height map
# reads differently on the two sides (the UVs or the Tile_Mapping shift don't run through the join), so one side
# stands out and the other in; (3) the hidden end face keeps its edge on the undisplaced plane while the visible face
# sinks into a joint, so it stands out as a fin, a dark line down the join. joins() finds all three; split_buried()
# mends the first; the second is mended in the UVs or by a variant's shift; open_joins() takes the hidden faces out.
import bmesh
from mathutils import Vector
from mathutils.bvhtree import BVHTree

MASTERS = ("10_Kit_Masters", "15_Kit_Tests")   # kit masters and test assemblies stand apart from the scene
GENERATIVE = {"BEVEL", "SUBSURF", "ARRAY", "MIRROR", "SOLIDIFY", "REMESH", "DECIMATE", "BOOLEAN", "SCREW", "SKIN",
              "WIREFRAME", "TRIANGULATE", "WELD", "EDGE_SPLIT", "NODES", "MULTIRES", "BUILD", "MASK"}
CONTACT = 0.0015                      # faces this close and facing each other touch
STEP_TOL = 0.002                      # the two sides of a join may displace this far apart
OPEN_TOL = 0.001                      # an exposed hard edge may open this far at the material's deepest offset
SOFTEN_TAG = "td_soften"              # per material: soften_edges() closes its parts' exposed arrises
NARROW = 0.35                         # a face at most this wide across an arris takes the broader face's UVs over it
UV_EPS = 1e-5                         # two corners' UVs this close are one vertex to the export
SEAM_UV = 0.002                       # an unfold may move a UV run another face shared by this much (metres of UV)


def _left_out(scene):
    out = set()

    def add(c):
        stack = [c]
        while stack:
            x = stack.pop()
            out.add(x.name)
            stack.extend(x.children)

    def walk(lc):
        if lc.exclude:
            add(lc.collection)
        for ch in lc.children:
            walk(ch)
    walk(bpy.context.view_layer.layer_collection)
    for c in bpy.data.collections:
        if c.name.startswith(MASTERS):           # str.startswith takes the tuple
            add(c)
    return out


def _placed(scene):
    skip = _left_out(scene)
    return [o for o in scene.objects if o.type == "MESH" and not o.hide_render
            and not any(c.name in skip for c in o.users_collection)]


def _volume_only(o):
    """Objects that only scatter (a haze box): no surface, so they hide nothing."""
    mats = [sl.material for sl in o.material_slots if sl.material is not None and sl.material.use_nodes]
    if not mats:
        return False
    for m in mats:
        out = _output(m.node_tree)
        if out is None or out.inputs["Surface"].is_linked or not out.inputs["Volume"].is_linked:
            return False
    return True


def _disp_slots(o):
    return {i for i, sl in enumerate(o.material_slots)
            if sl.material is not None and sl.material.get("disp_needed") and _disp_node(sl.material)}


def _box(o):
    pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
    return (Vector([min(p[i] for p in pts) for i in range(3)]), Vector([max(p[i] for p in pts) for i in range(3)]))


def _overlap(a, b, pad=0.003):
    return all(a[0][i] - pad <= b[1][i] and b[0][i] - pad <= a[1][i] for i in range(3))


def _tree(o, dg, cache):
    """(BVH tree in world space, whether the mesh is closed, its world box). A mesh opened at its joins
    (open_joins()) hides with its closed source: with its neighbours it still encloses the same volume."""
    t = cache.get(o.name)
    if t is None:
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        bm = bmesh.new()
        src = bpy.data.meshes.get(o.data.get("open_of") or "") if o.data is not None else None
        bm.from_mesh(src if src is not None else me)
        bm.transform(o.matrix_world)
        bm.normal_update()                # transform() leaves the normals in the object's frame
        closed = bool(bm.edges) and all(len(e.link_faces) == 2 for e in bm.edges)
        t = (BVHTree.FromBMesh(bm), closed, _box(o))
        bm.free()
        ev.to_mesh_clear()
        cache[o.name] = t
    return t


RAY = Vector((0.267, 0.534, 0.802)).normalized()     # an oblique direction, so the parity ray rarely grazes an edge


def _inside(t, q):
    """Whether q lies inside the closed mesh of tree t (odd number of crossings along RAY)."""
    n, o = 0, q.copy()
    for _ in range(64):
        loc, _nrm, _i, _d = t.ray_cast(o, RAY)
        if loc is None:
            break
        n += 1
        o = loc + RAY * 1e-5
    return n % 2 == 1


def _hidden(trees, q, n):
    """A point of a face is hidden when it lies back to back against another object's face, or inside a closed one."""
    if any(_touch(t, q, n) for t, _c, _b in trees):
        return True
    return any(c and all(b[0][i] <= q[i] <= b[1][i] for i in range(3)) and _inside(t, q) for t, c, b in trees)


def _touch(t, q, n):
    loc, nrm, _i, dist = t.find_nearest(q, CONTACT * 2)
    return loc is not None and dist <= CONTACT and nrm.dot(n) < -0.9


def buried(scene=None):
    """Faces of displaced meshes that are hidden: back to back against another object, or inside a closed one. Returns (per_mesh, per_object,
    skipped): per_mesh {mesh: {"objects": [...], "buried": [faces buried in every placed object using the mesh]}},
    per_object {object: set of its buried faces}, and the objects skipped for topology-changing modifiers."""
    scene = scene or bpy.context.scene
    dg = bpy.context.evaluated_depsgraph_get()
    placed = _placed(scene)
    boxes = {o.name: _box(o) for o in placed}
    hiders = {o.name for o in placed if o.visible_camera and not _volume_only(o)}
    cache, per, objs, skipped = {}, {}, {}, []
    for o in placed:
        if not _disp_slots(o):
            continue
        if any(m.type in GENERATIVE and m.show_render for m in o.modifiers):
            skipped.append(o.name)
            continue
        trees = [_tree(x, dg, cache) for x in placed if x is not o and x.name in hiders
                 and _overlap(boxes[o.name], boxes[x.name])]
        me, mw = o.data, o.matrix_world
        nm = mw.to_3x3().inverted().transposed()
        mine = set()
        if trees:
            for p in me.polygons:
                n = (nm @ p.normal).normalized()
                vs = [mw @ me.vertices[i].co for i in p.vertices]
                c = sum(vs, Vector()) / len(vs)
                if all(_hidden(trees, q, n) for q in [c] + [v.lerp(c, 0.12) for v in vs]):
                    mine.add(p.index)
        objs[o.name] = mine
        e = per.setdefault(me.name, {"objects": [], "buried": None})
        e["objects"].append(o.name)
        e["buried"] = set(mine) if e["buried"] is None else (e["buried"] & mine)
    for e in per.values():
        e["buried"] = sorted(e["buried"] or ())
    return per, objs, skipped


def _export_normals(o, dg):
    """{(face, vertex): normal} as the exporter writes them (the evaluated mesh's corner normals, object space)."""
    ev = o.evaluated_get(dg)
    me = ev.to_mesh()
    cn = me.corner_normals
    out = {}
    for p in me.polygons:
        for li in p.loop_indices:
            out[(p.index, me.loops[li].vertex_index)] = cn[li].vector.copy()
    ev.to_mesh_clear()
    return out


def _split_at(cn, k, f1, f2):
    """Whether the export gives faces f1 and f2 separate vertices along edge k (their normals differ there)."""
    for v in k:
        a, b = cn.get((f1, v)), cn.get((f2, v))
        if a is not None and b is not None and a.angle(b, 0.0) > 0.01:
            return True
    return False


def _corner_uvs(me):
    """{(face, vertex): uv} of the layer the export writes first (UV_real by the project's convention)."""
    uvl = me.uv_layers.get("UV_real") or me.uv_layers.active
    out = {}
    if uvl is not None:
        for p in me.polygons:
            for li in p.loop_indices:
                out[(p.index, me.loops[li].vertex_index)] = tuple(uvl.data[li].uv)
    return out


def _opening(o, me, cn, cuvs, k, fa, fb, cache):
    """How far the export opens edge k between two displaced faces of one part (metres): split by normal, about the
    angle between them times the deepest offset; at a UV seam, the largest difference of the two sides' offsets along
    the edge (each side reads its own height and moves on its own); the larger of the two."""
    ma, mb = o.material_slots[fa.material_index].material, o.material_slots[fb.material_index].material
    op = 0.0
    if _split_at(cn, k, fa.index, fb.index):
        op = fa.normal.angle(fb.normal, 0.0) * max(_deepest(ma), _deepest(mb))
    cu = cuvs.get(me.name)
    if cu is None:
        cu = cuvs[me.name] = _corner_uvs(me)
    ua, ub = [cu.get((fa.index, v)) for v in k], [cu.get((fb.index, v)) for v in k]
    if None in ua or None in ub or all(abs(x[0] - y[0]) < UV_EPS and abs(x[1] - y[1]) < UV_EPS for x, y in zip(ua, ub)):
        return op
    for t in (0.0, 0.25, 0.5, 0.75, 1.0):
        pa = (ua[0][0] + (ua[1][0] - ua[0][0]) * t, ua[0][1] + (ua[1][1] - ua[0][1]) * t)
        pb = (ub[0][0] + (ub[1][0] - ub[0][0]) * t, ub[0][1] + (ub[1][1] - ub[0][1]) * t)
        op = max(op, abs(offset_at(ma, pa, cache) - offset_at(mb, pb, cache)))
    return op


def split_buried(scene=None, dry_run=False):
    """Split, on the meshes, every edge where a visible face meets a face buried in every placed object using the mesh,
    and mark it sharp: the visible face's edge then moves along that face's own normal. Only needed where the export
    would share the normal across that edge (smooth shading); a flat-shaded edge is split by the export already."""
    per, _objs, skipped = buried(scene)
    done = {}
    for name, e in per.items():
        B = set(e["buried"])
        me = bpy.data.meshes[name]
        if not B:
            continue
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.faces.ensure_lookup_table()
        edges = [ed for ed in bm.edges if len(ed.link_faces) == 2
                 and ((ed.link_faces[0].index in B) != (ed.link_faces[1].index in B))
                 and ed.link_faces[0].smooth and ed.link_faces[1].smooth and ed.smooth]
        if edges and not dry_run:
            for ed in edges:
                ed.smooth = False
            bmesh.ops.split_edges(bm, edges=edges)
            bm.to_mesh(me)
            me.update()
        bm.free()
        if edges:
            done[name] = {"edges": len(edges), "objects": len(e["objects"])}
    return {"split": done, "skipped": skipped, "dry_run": dry_run}


def _pixels(img, cache):
    s = cache.get(img.name)
    if s is None:
        import numpy as np
        w, h = img.size
        a = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(a)
        s = (a.reshape(h, w, 4)[:, :, 0].copy(), w, h)
        cache[img.name] = s
    return s


def offset_at(mat, uv, cache=None):
    """How far `mat` displaces a point whose UV is `uv` (metres, + outward), read from its height map through its
    Tile_Mapping (scale and location; no rotation, which Unreal drops)."""
    cache = {} if cache is None else cache
    d = _disp_node(mat)
    arr, w, h = _pixels(d.inputs["Height"].links[0].from_node.image, cache)
    mp = mat.node_tree.nodes.get("Tile_Mapping")
    sc = mp.inputs["Scale"].default_value if mp else (1.0, 1.0, 1.0)
    lo = mp.inputs["Location"].default_value if mp else (0.0, 0.0, 0.0)
    u = (uv[0] * sc[0] + lo[0]) % 1.0
    v = (uv[1] * sc[1] + lo[1]) % 1.0
    val = float(arr[min(int(v * h), h - 1), min(int(u * w), w - 1)])
    return (val - d.inputs["Midlevel"].default_value) * d.inputs["Scale"].default_value


def _deepest(mat):
    """The largest offset a displaced material gives, in or out (metres)."""
    d = _disp_node(mat) if mat is not None and mat.get("disp_needed") else None
    if d is None:
        return 0.0
    mid = d.inputs["Midlevel"].default_value
    return d.inputs["Scale"].default_value * max(mid, 1.0 - mid)


def joins(scene=None, tol=STEP_TOL, found=None, open_tol=OPEN_TOL):
    """Where displaced surfaces can open, as the export builds them:
      steps     joins between two parts' faces whose sides displace more than `tol` apart (worst first)
      unsplit   joins where one side's edge is shared with its part's buried face (a smooth edge): the export's
                normal there leans towards the buried face, the edge moves off its own face by more than `open_tol`
                and the two parts pull apart (split_buried() mends it). Counted only on joins: where no other part's
                face carries the surface on, the lean opens nothing (a pier's round against the face it stands in).
      exposed   edges between two visible displaced faces of one part that open more than `open_tol`: the export
                gives each face its own vertices across a hard edge (each moves along its own normal: about the angle
                between the faces times the material's deepest offset) and across a UV seam (each reads its own
                height); Cycles welds them and hides it. soften_edges() closes them
    Each part is judged in its own place (a face buried in one instance may be open in another)."""
    scene = scene or bpy.context.scene
    dg = bpy.context.evaluated_depsgraph_get()
    per, objs, skipped = found if found is not None else buried(scene)
    recs, unsplit, exposed = [], [], []
    cns, cuvs, pcache = {}, {}, {}
    for on, B in objs.items():
        o = bpy.data.objects[on]
        me = o.data
        cn = cns.get(me.name)
        if cn is None:
            cn = cns[me.name] = _export_normals(o, dg)
        ef = {}
        for p in me.polygons:
            for k in p.edge_keys:
                ef.setdefault(k, []).append(p)
        ds = _disp_slots(o)
        mw = o.matrix_world
        nm = mw.to_3x3().inverted().transposed()
        uvl = me.uv_layers.get("UV_real") or me.uv_layers.active
        n_exp, len_exp, worst_open = 0, 0.0, 0.0
        for k, fs in ef.items():
            vis = [p for p in fs if p.index not in B and p.material_index in ds]
            if len(fs) == 2 and len(vis) == 2:
                op = _opening(o, me, cn, cuvs, k, fs[0], fs[1], pcache)
                if op > open_tol:
                    n_exp += 1
                    len_exp += (me.vertices[k[0]].co - me.vertices[k[1]].co).length
                    worst_open = max(worst_open, op)
                continue
            if len(vis) != 1:
                continue
            p = vis[0]
            other = [q for q in fs if q is not p]
            lean, hidden = 0.0, None
            if other:
                if other[0].index not in B:
                    continue
                hidden = other[0].index
                deep = _deepest(o.material_slots[p.material_index].material)
                lean = max(cn[(p.index, v)].angle(p.normal, 0.0) for v in k if (p.index, v) in cn) * deep
            uv = {}
            for li in p.loop_indices:
                vi = me.loops[li].vertex_index
                if vi in k:
                    uv[vi] = tuple(uvl.data[li].uv) if uvl else (0.0, 0.0)
            if len(uv) != 2:
                continue
            recs.append(dict(o=on, a=mw @ me.vertices[k[0]].co, b=mw @ me.vertices[k[1]].co, uva=uv[k[0]],
                             uvb=uv[k[1]], n=(nm @ p.normal).normalized(),
                             mat=o.material_slots[p.material_index].material, lean=lean, hidden=hidden, key=k))
        if n_exp:
            exposed.append({"object": on, "edges": n_exp, "length_m": round(len_exp, 2),
                            "opens_mm": round(worst_open * 1000, 1)})
    cell = {}
    key = lambda r: tuple(round(c / 0.01) for c in (r["a"] + r["b"]) / 2)
    for i, r in enumerate(recs):
        cell.setdefault(key(r), []).append(i)
    cache, steps, lean_at, fin_at, fin_faces, matched = {}, [], {}, {}, {}, {}
    count = [0]
    TS = (0.1, 0.3, 0.5, 0.7, 0.9)

    def meet(r, q, ts):
        """Judge one join: ts are (t on r's edge, t on q's edge) pairs at the same points along the stretch both share."""
        count[0] += 1
        for side in (r, q):
            if side["lean"] > open_tol:
                lean_at.setdefault(side["o"], [0, 0.0])
                lean_at[side["o"]][0] += 1
                lean_at[side["o"]][1] = max(lean_at[side["o"]][1], side["lean"])
        worst, low_r, low_q = 0.0, 0.0, 0.0
        for tr, tq in ts:
            ua = [r["uva"][c] + (r["uvb"][c] - r["uva"][c]) * tr for c in (0, 1)]
            ub = [q["uva"][c] + (q["uvb"][c] - q["uva"][c]) * tq for c in (0, 1)]
            oa, ob = offset_at(r["mat"], ua, cache), offset_at(q["mat"], ub, cache)
            worst = max(worst, abs(oa - ob))
            low_r, low_q = min(low_r, oa), min(low_q, ob)
        for side, low in ((r, low_r), (q, low_q)):
            if side["hidden"] is not None and side["lean"] <= open_tol and -low > open_tol:
                fin_at.setdefault(side["o"], [0, 0.0])
                fin_at[side["o"]][0] += 1
                fin_at[side["o"]][1] = max(fin_at[side["o"]][1], -low)
            if side["hidden"] is not None and (side["lean"] > open_tol or -low > open_tol):
                fin_faces.setdefault(side["o"], set()).add(side["hidden"])
        if worst > tol:
            steps.append({"objects": [r["o"], q["o"]], "step_mm": round(worst * 1000, 1),
                          "materials": [r["mat"].name, q["mat"].name],
                          "at": [round(c, 2) for c in (r["a"] + r["b"]) / 2]})

    hit = set()
    for i, r in enumerate(recs):
        kx, ky, kz = key(r)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for j in cell.get((kx + dx, ky + dy, kz + dz), ()):
                        if j <= i:
                            continue
                        q = recs[j]
                        if q["o"] == r["o"] or r["n"].dot(q["n"]) < 0.99:
                            continue
                        if (r["a"] - q["a"]).length < CONTACT and (r["b"] - q["b"]).length < CONTACT:
                            same = True
                        elif (r["a"] - q["b"]).length < CONTACT and (r["b"] - q["a"]).length < CONTACT:
                            same = False
                        else:
                            continue
                        hit.update((i, j))
                        for side in (r, q):
                            matched.setdefault(side["o"], set()).add(side["key"])
                        meet(r, q, [(t, t if same else 1.0 - t) for t in TS])
    # Edges that meet along part of their length: a plain wall's end edge against the two shorter edges a door or
    # window panel's end is cut into. Each pair is judged where it overlaps; an edge counts as matched (for
    # open_joins()) when other parts' edges cover its whole length.
    G = 0.5
    loose = [i for i in range(len(recs)) if i not in hit]

    def cells(r):
        lo = [min(r["a"][c], r["b"][c]) - CONTACT for c in range(3)]
        hi = [max(r["a"][c], r["b"][c]) + CONTACT for c in range(3)]
        return [(x, y, z) for x in range(int(lo[0] // G), int(hi[0] // G) + 1)
                for y in range(int(lo[1] // G), int(hi[1] // G) + 1)
                for z in range(int(lo[2] // G), int(hi[2] // G) + 1)]
    grid = {}
    for i in loose:
        for c in cells(recs[i]):
            grid.setdefault(c, []).append(i)
    seen, cover = set(), {}
    for i in loose:
        r = recs[i]
        L = (r["b"] - r["a"]).length
        if L <= CONTACT:
            continue
        d = (r["b"] - r["a"]) / L
        for c in cells(r):
            for j in grid[c]:
                if j == i or (min(i, j), max(i, j)) in seen:
                    continue
                q = recs[j]
                if q["o"] == r["o"] or r["n"].dot(q["n"]) < 0.99:
                    continue
                Lq = (q["b"] - q["a"]).length
                if Lq <= CONTACT:
                    continue
                off = [(p - r["a"]) - d * (p - r["a"]).dot(d) for p in (q["a"], q["b"])]
                if any(v.length > CONTACT for v in off):
                    continue
                seen.add((min(i, j), max(i, j)))
                s1, s2 = (q["a"] - r["a"]).dot(d), (q["b"] - r["a"]).dot(d)
                lo, hi = max(0.0, min(s1, s2)), min(L, max(s1, s2))
                if hi - lo <= CONTACT:
                    continue
                dq = (q["b"] - q["a"]) / Lq
                pts = [lo + (hi - lo) * t for t in TS]
                meet(r, q, [(s / L, (r["a"] + d * s - q["a"]).dot(dq) / Lq) for s in pts])
                cover.setdefault(i, []).append((lo, hi))
                qa, qb = sorted(((r["a"] + d * s - q["a"]).dot(dq) for s in (lo, hi)))
                cover.setdefault(j, []).append((qa, qb))
    for i, spans in cover.items():
        r = recs[i]
        L = (r["b"] - r["a"]).length
        reach = 0.0
        for lo, hi in sorted(spans):
            if lo > reach + CONTACT:
                break
            reach = max(reach, hi)
        if reach >= L - CONTACT:
            matched.setdefault(r["o"], set()).add(r["key"])
    n = count[0]
    steps.sort(key=lambda s: -s["step_mm"])
    exposed.sort(key=lambda e: -e["length_m"])
    unsplit = sorted(({"object": k, "edges": v[0], "moves_mm": round(v[1] * 1000, 1)} for k, v in lean_at.items()),
                     key=lambda u: -u["edges"])
    fins = sorted(({"object": k, "edges": v[0], "stands_out_mm": round(v[1] * 1000, 1)} for k, v in fin_at.items()),
                  key=lambda u: -u["edges"])
    return {"joins": n, "steps": steps, "unsplit": unsplit, "fins": fins, "exposed": exposed, "skipped": skipped,
            "tol_mm": tol * 1000, "_fin_faces": fin_faces, "_matched": matched}


def _affine_uv(f, uvl):
    """Face f's UVs as an affine function of a point in its plane (least squares over its corners)."""
    import numpy as np
    n, p0 = f.normal, f.verts[0].co.copy()
    e1 = f.verts[1].co - p0
    e1 = (e1 - n * e1.dot(n)).normalized()
    e2 = n.cross(e1)
    A = np.array([((l.vert.co - p0).dot(e1), (l.vert.co - p0).dot(e2), 1.0) for l in f.loops])
    U = np.array([tuple(l[uvl].uv) for l in f.loops])
    s = np.linalg.lstsq(A, U, rcond=None)[0]

    def at(p):
        q = p - p0
        x, y = q.dot(e1), q.dot(e2)
        return (x * s[0][0] + y * s[1][0] + s[2][0], x * s[0][1] + y * s[1][1] + s[2][1])
    return at


def _unfold(nar, broad, e, uvl):
    """Give face `nar` face `broad`'s UVs carried over their edge e: nar turned about e into broad's plane, then read
    through broad's UV map. The two corners on the edge take broad's own UVs exactly."""
    import math
    from mathutils import Matrix
    a = e.verts[0].co.copy()
    d = (e.verts[1].co - a).normalized()
    nn, nb = nar.normal, broad.normal
    R = Matrix.Rotation(math.atan2(d.dot(nn.cross(nb)), nn.dot(nb)), 3, d)
    at = _affine_uv(broad, uvl)
    own = {l.vert: l[uvl].uv.copy() for l in broad.loops}
    ends = set(e.verts)
    for l in nar.loops:
        l[uvl].uv = own[l.vert] if l.vert in ends else at(a + R @ (l.vert.co - a))


def soften_edges(materials=None, scene=None, found=None, dry_run=False, narrow=NARROW, open_tol=OPEN_TOL, matched=None):
    """Close the arrises the export opens on displaced parts (a rounded arris with the UVs running over it, made
    general). For the materials tagged `td_soften` (naming them here tags them).
    On each closed mesh (a kit master's child serves all its instances), every edge that joins() would list as exposed
    between two faces visible in every placement is closed: the narrower face (at most `narrow` across the edge) takes
    the broader face's UVs unfolded over the edge, and the edge turns smooth, the faces' other edges keeping the split
    they had, under a Weighted Normal modifier (face area, keep sharp) on every object using the mesh, so the broad
    faces still shade flat and the narrow one takes the bend. The two faces then share one vertex at each end of the
    edge, one normal and one UV, and move together. Faces are taken broadest first; a face is moved once, and never
    after it lent its UVs to another. An unfold that tears a UV run the face shared with another visible face (more
    than SEAM_UV) is undone, and a face with an edge on a join with another part (joins()' `_matched`, or `matched`)
    is never moved: its UVs carry the tile on into the neighbour. Edges between two broad faces (a roof's ridge) stay
    `left`: a cover or a rounded build. Faces buried in any placement are left to open_joins(). Without `found`, starts
    from close_joins() and buried(). `left` counts by reason: wide, join, taken (the face was moved or lent already),
    torn (undone)."""
    scene = scene or bpy.context.scene
    if materials is not None:
        for m in _materials(materials):
            m[SOFTEN_TAG] = True
    mats = {m.name for m in bpy.data.materials if m.get(SOFTEN_TAG)}
    out = {"materials": sorted(mats), "meshes": {}, "treated": 0, "left": 0, "reverted": 0, "dry_run": dry_run}
    if not mats:
        return out
    if found is None:
        if close_joins(scene):
            bpy.context.view_layer.update()
        found = buried(scene)
    _per, objs, _skipped = found
    if matched is None:
        matched = joins(scene, found=found)["_matched"]
    out["why_left"] = {"wide": 0, "join": 0, "taken": 0, "torn": 0}
    dg = bpy.context.evaluated_depsgraph_get()
    by_mesh = {}
    for on in objs:
        o = bpy.data.objects[on]
        by_mesh.setdefault(o.data.name, []).append(o)
    pcache = {}
    for mname, users in by_mesh.items():
        me = bpy.data.meshes[mname]
        o0 = users[0]
        slots = {i for i in _disp_slots(o0) if o0.material_slots[i].material.name in mats}
        if not slots or me.get("open_of"):
            continue
        cn = _export_normals(o0, dg)
        cuvs = {}
        ever = set().union(*(objs[u.name] for u in users))
        at_join = set().union(*(set(matched.get(u.name, ())) for u in users))
        ef = {}
        for p in me.polygons:
            for k in p.edge_keys:
                ef.setdefault(k, []).append(p)
        live = lambda fs: len(fs) == 2 and all(f.material_index in slots and f.index not in ever for f in fs)
        cand = [k for k, fs in ef.items() if live(fs) and _opening(o0, me, cn, cuvs, k, fs[0], fs[1], pcache) > open_tol]
        if not cand:
            continue
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        uvl = bm.loops.layers.uv.get("UV_real") or bm.loops.layers.uv.active
        emap = {tuple(sorted((e.verts[0].index, e.verts[1].index))): e for e in bm.edges}
        was_split = {e: (not e.smooth) or not all(f.smooth for f in e.link_faces) for e in bm.edges}
        before = {l: l[uvl].uv.copy() for f in bm.faces for l in f.loops}

        def gap(e, now=True):
            fa, fb = e.link_faces
            g = 0.0
            for v in e.verts:
                la = next(l for l in fa.loops if l.vert is v)
                lb = next(l for l in fb.loops if l.vert is v)
                g = max(g, ((la[uvl].uv - lb[uvl].uv) if now else (before[la] - before[lb])).length)
            return g

        def width(f, e):
            a = e.verts[0].co
            d = (e.verts[1].co - a).normalized()
            return max(((v.co - a) - d * (v.co - a).dot(d)).length for v in f.verts)

        runs = [e for e in bm.edges if len(e.link_faces) == 2 and all(f.material_index in slots and f.index not in ever
                                                                      for f in e.link_faces) and gap(e, False) < UV_EPS]
        items = []
        for k in cand:
            e = emap[tuple(sorted(k))]
            fa, fb = e.link_faces
            wa, wb = width(fa, e), width(fb, e)
            if (wa, fa.calc_area()) < (wb, fb.calc_area()):
                fa, fb, wa, wb = fb, fa, wb, wa
            items.append((fa.calc_area(), e, fa, fb, wb))
        items.sort(key=lambda t: -t[0])
        moved, lent, treated, left = {}, set(), [], []
        why = out["why_left"]
        for _ar, e, broad, nar, wn in items:
            reason = ("wide" if wn > narrow else "taken" if nar in moved or nar in lent else
                      "join" if any(tuple(sorted((x.verts[0].index, x.verts[1].index))) in at_join for x in nar.edges) else None)
            if reason:
                why[reason] += 1
                left.append(e)
                continue
            _unfold(nar, broad, e, uvl)
            moved[nar] = e
            lent.add(broad)
            treated.append(e)
        reverted = 0
        for _ in range(16):
            bad = [e for e in runs if gap(e) > SEAM_UV] + [e for e in treated if gap(e) > UV_EPS]
            hit = {f for e in bad for f in e.link_faces if f in moved}
            if not hit:
                break
            for f in hit:
                for l in f.loops:
                    l[uvl].uv = before[l]
                te = moved.pop(f)
                treated.remove(te)
                left.append(te)
                reverted += 1
                why["torn"] += 1
        tset = set(treated)
        for f in {f for e in treated for f in e.link_faces}:
            if not f.smooth:
                for e in f.edges:
                    if e not in tset and was_split[e]:
                        e.smooth = False
                f.smooth = True
        for e in treated:
            e.smooth = True
        if treated and not dry_run:
            bm.to_mesh(me)
            me.update()
            me["td_softened"] = len(treated)
            for x in [x for x in bpy.data.objects if x.data is me]:
                if not any(m.type == "WEIGHTED_NORMAL" for m in x.modifiers):
                    w = x.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
                    w.keep_sharp = True
            for v in [v for v in bpy.data.meshes if v.get("open_of") == me.name and v.users == 0]:
                bpy.data.meshes.remove(v)
        bm.free()
        out["meshes"][mname] = {"objects": len(users), "treated": len(treated), "left": len(left), "reverted": reverted}
        out["treated"] += len(treated)
        out["left"] += len(left)
        out["reverted"] += reverted
    return out


def _master_child(o):
    """The kit master's object that an instance's child copies (None for an object that is not in a kit instance)."""
    root = o
    while root is not None and not root.get("instance_of"):
        root = root.parent
    if root is None:
        return None
    master = bpy.data.objects.get(root["instance_of"])
    return bpy.data.objects.get(master.name + o.name[len(root.name):]) if master is not None else None


def close_joins(scene=None):
    """Put every object that open_joins() opened back on its closed mesh (a kit instance on its master's mesh).
    Returns how many objects were restored."""
    scene = scene or bpy.context.scene
    n = 0
    for o in scene.objects:
        if o.type != "MESH" or not o.data.get("open_of"):
            continue
        mc = _master_child(o)
        src = mc.data if mc is not None else bpy.data.meshes.get(o.data["open_of"])
        if src is None:
            continue
        if str(o.get("mesh_variant", "")).startswith("open_"):
            del o["mesh_variant"]
        o.data = src
        n += 1
    return n


def open_joins(scene=None, dry_run=False, reset=True, soften=True):
    """Take the hidden faces out of the joins. At a join where another part's face carries the
    surface on, the face hidden between the two parts (a wall's end face) keeps its edge on the undisplaced plane:
    where the visible face sinks into a joint it stands out as a fin, or, shared and smooth, its edge leans. Either
    way a dark line runs down the join, in Cycles and in Unreal. joins() lists those faces; here each object that
    has them gets a mesh without them (a kit instance as a mesh variant `open_<faces>` registered on its master's
    child, so refresh_instances() keeps it; the master itself stays closed for a free end). A face is only taken out
    when every visible face next to it is carried on across the edge by another part's coplanar face (a matched
    join, or a face found 3 mm past the edge, buried or not); otherwise it is listed as refused. Objects already on
    another mesh variant (a pier course) are refused too. With `reset` (not on a dry run) every object opened before goes back to its closed
    mesh first (close_joins()), so a second run after a rebuild or a move starts clean. With `soften` (not on a dry run)
    soften_edges() closes the exposed arrises of the tagged materials first, on the closed meshes."""
    scene = scene or bpy.context.scene
    restored = close_joins(scene) if reset and not dry_run else 0
    if restored:
        bpy.context.view_layer.update()
    found = buried(scene)
    j = joins(scene, found=found)
    soft = soften_edges(scene=scene, found=found, matched=j["_matched"]) if soften and not dry_run else None
    if soft and soft["treated"]:
        bpy.context.view_layer.update()
        j = joins(scene, found=found)
    _per, objs, _skipped = found
    plan, refused = {}, []
    dg = bpy.context.evaluated_depsgraph_get()
    placed = _placed(scene)
    boxes = {x.name: _box(x) for x in placed}
    hiders = [x for x in placed if x.visible_camera and not _volume_only(x)]
    tcache = {}

    def carried(o, k, pi):
        """Whether another part's face carries face pi's surface on across edge k (checked 3 mm past the edge, at five
        points; that face may itself be buried, like the foot of a panel's inner face below the floor)."""
        me, mw = o.data, o.matrix_world
        poly = me.polygons[pi]
        n = (mw.to_3x3().inverted().transposed() @ poly.normal).normalized()
        a, b = mw @ me.vertices[k[0]].co, mw @ me.vertices[k[1]].co
        if (b - a).length <= CONTACT:
            return False
        w = n.cross((b - a).normalized())
        if w.dot(mw @ poly.center - a) > 0:
            w = -w
        trees = [_tree(x, dg, tcache)[0] for x in hiders if x is not o and _overlap(boxes[o.name], boxes[x.name])]
        for t in (0.1, 0.3, 0.5, 0.7, 0.9):
            q = a.lerp(b, t) + w * 0.003
            if not any(loc is not None and dist <= CONTACT and nrm.dot(n) > 0.99
                       for loc, nrm, _i, dist in (tr.find_nearest(q, CONTACT * 2) for tr in trees)):
                return False
        return True

    for on, faces in j["_fin_faces"].items():
        o = bpy.data.objects[on]
        key0 = o.get("mesh_variant")
        if key0:
            refused.append({"object": on, "why": f"already on mesh variant {key0}"})
            continue
        mc = _master_child(o)
        if mc is not None and mc.data is not o.data:
            refused.append({"object": on, "why": "its mesh is not its master's (refresh_instances() first)"})
            continue
        base = me = o.data
        B = objs[on]
        ef = {}
        for poly in me.polygons:
            for k in poly.edge_keys:
                ef.setdefault(k, []).append(poly.index)
        ok = set()
        for f in faces:
            loose = [k for k in me.polygons[f].edge_keys for g in ef[k] if g != f and g not in B
                     and k not in j["_matched"].get(on, ()) and not carried(o, k, g)]
            if loose:
                refused.append({"object": on, "face": f, "why": "a visible face meets it outside a join"})
            else:
                ok.add(f)
        if ok:
            plan.setdefault((base.name, frozenset(ok)), []).append((on, mc))
    out = {"variants": len(plan), "objects": sum(len(v) for v in plan.values()), "refused": refused,
           "fins_before": len(j["fins"]), "unsplit_before": len(j["unsplit"]), "dry_run": dry_run,
           "restored": restored,
           "softened": {k: soft[k] for k in ("treated", "left", "reverted", "why_left")} if soft else None}
    if dry_run:
        out["plan"] = [{"mesh": m, "faces": sorted(f), "objects": [u[0] for u in us]} for (m, f), us in plan.items()]
        return out
    made = {}
    for (mname, faces), users in plan.items():
        src = bpy.data.meshes[mname]
        key = "open_" + "_".join(str(i) for i in sorted(faces))
        variant = None
        for on, mc in users:
            if mc is not None:
                name = (mc.get("mesh_variants") or {}).get(key)
                variant = bpy.data.meshes.get(name) if name else None
                if variant is not None and variant.get("open_of") == src.name:
                    break
                variant = None
        if variant is None:
            old = bpy.data.meshes.get(f"{src.name}_{key}")
            if old is not None and old.get("open_of") == src.name and len(old.polygons) == len(src.polygons) - len(faces):
                variant = old
        if variant is None:
            variant = src.copy()
            variant.name = f"{src.name}_{key}"
            variant["open_of"] = src.name
        elif list(variant.materials) != list(src.materials):
            variant.materials.clear()
            for m in src.materials:
                variant.materials.append(m)
        # a reused variant is rebuilt from its source as well (otherwise, after bevel_shading.smooth_bevels() smooths
        # a source, the reused open copies keep the old flat shading and UVs)
        bm = bmesh.new()
        bm.from_mesh(src)
        bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.faces[i] for i in sorted(faces)], context="FACES_ONLY")
        bm.to_mesh(variant)
        bm.free()
        for on, mc in users:
            o = bpy.data.objects[on]
            if mc is not None:
                d = dict(mc.get("mesh_variants") or {})
                d[key] = variant.name
                mc["mesh_variants"] = d
                o["mesh_variant"] = key
            o.data = variant
        made[variant.name] = len(users)
    pruned = []
    for m in [m for m in bpy.data.meshes if m.get("open_of") and m.users == 0]:
        pruned.append(m.name)
        bpy.data.meshes.remove(m)
    for x in bpy.data.objects:
        mv = x.get("mesh_variants")
        if mv:
            d = {k: v for k, v in dict(mv).items() if not (k.startswith("open_") and v not in bpy.data.meshes)}
            if len(d) != len(mv):
                x["mesh_variants"] = d
    out["made"], out["pruned"] = made, pruned
    return out
