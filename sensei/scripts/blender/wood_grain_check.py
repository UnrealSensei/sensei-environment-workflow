"""Wood grain check: boards and grain run along the long side of each piece (a check a script
can make belongs in the script). Runs inside Blender (MCP or background).

A tileable wood texture (a swatch of grain, or of boards laid side by side) has a grain direction in its image.
Where it lands on a mesh depends on the UVs and on the material's mapping rotation, so a plank texture can end
up running across a shelf or counter instead of along it, which reads wrong at once (a plank tile turned 90
degrees makes every prop's boards run crosswise).

What is checked: every render-visible mesh with a **tileable wood material** (name starts with `wood_` or contains
`oak`, `plank`, `timber`, `beam`, or the material has the custom property `wood_grain`; it must read its UVs through
a Mapping node, so atlas-textured Retexture materials are skipped). Each loose part of the mesh is one piece:
its long axis is the main axis of its vertices (world space). On the piece's side faces (end grain skipped), the
texture's grain direction is worked out from the UVs, the material's mapping rotation and the direction the grain
runs in the albedo image, which is measured from the image itself (`image_grain_axis()`: a structure tensor; a
swatch of boards laid side by side across the image reads "U", vertical grain "V"; the material property
`grain_image_axis` overrides it). It fails when the grain is more than MAX_ANGLE degrees off the long axis.
Pieces whose two longest sides are within SQUARE of each other (a square seat, a round top) are skipped.

Also checked: **no rotation on a tile's Mapping node** (`mapping_rotations()`). Unreal's tile parents take Tiling
and Offset only, so a turn set in Blender is dropped on export and the boards turn 90 degrees in Unreal.
`bake_mapping_rotation()` moves the turn into the UVs (Blender looks identical) and zeroes it.

Deliberate exceptions (the reference shows boards across a piece): object property `grain_axis`
("X" / "Y" / "Z" in object space, or "free") with a reason in `grain_reason`; listed under `exempt`.

  check(objects=None)  -> {"checked", "pieces", "fail": [{object, material, wrong, pieces, worst_deg}], "exempt",
                           "materials": {name: grain_in_image, coherence}, "mapping_rotation": [...]}
  gate(objects=None)   check() + raise if any piece runs across or any tile Mapping node is rotated
  bake_mapping_rotation(materials=None)  turn -> UVs, Mapping rotation zeroed (run before fix())
  fix(objects=None)    rewrite the UV layer the wood material reads, per loose part, grain along the part's
                       longest object-space axis (uv_timber-style projection, 1 UV unit = 1 m, end grain flat),
                       for the failing objects only (default) or the ones given; returns the fixed names.
                       Needs the material's mapping rotation to match its image (a 90-degree turn swaps U and V:
                       fix() accounts for it)

    ns = {"__name__": "wood_grain_check"}
    exec(open(r"<project>/sensei/scripts/blender/wood_grain_check.py", encoding="utf-8").read(), ns)
    print(ns["check"]())
"""
import math
import re

import bmesh
import bpy
from mathutils import Matrix, Vector

MAX_ANGLE = 30.0     # degrees between grain and the piece's long axis before it fails
SQUARE = 1.15        # longest / second-longest below this: either direction is fine
END_GRAIN = 0.7      # |normal . long axis| above this: an end-grain face, not checked
WOOD_NAME = re.compile(r"^wood_|oak|plank|timber|beam", re.I)


def _hidden_collections(scene):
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


def _render_meshes(scene=None):
    scene = scene or bpy.context.scene
    hidden = _hidden_collections(scene)
    return [o for o in scene.objects if o.type == "MESH" and not o.hide_render
            and not any(c.name in hidden for c in o.users_collection)]


_AXIS_CACHE = {}


def image_grain_axis(mat):
    """'U' or 'V': the direction the grain (and the boards) run in the material's albedo image, measured with a
    structure tensor (the grain runs across the image's dominant gradient). Material property `grain_image_axis`
    overrides it; an image with no clear direction falls back to 'V'. Returns (axis, coherence, source)."""
    if mat.get("grain_image_axis"):
        return str(mat["grain_image_axis"]).upper(), 1.0, "property"
    img = None
    for n in mat.node_tree.nodes:
        if n.bl_idname == "ShaderNodeTexImage" and n.image is not None:
            if img is None or "albedo" in n.name.lower() or "base" in n.name.lower() or "color" in n.name.lower():
                img = n.image
                if "albedo" in n.name.lower():
                    break
    if img is None:
        return "V", 0.0, "no image"
    if img.name in _AXIS_CACHE:
        return _AXIS_CACHE[img.name]
    try:
        import numpy as np
        w, h = img.size
        px = np.empty(w * h * img.channels, dtype=np.float32)
        img.pixels.foreach_get(px)
        a = px.reshape(h, w, img.channels)[:, :, :3].mean(axis=2)
        step = max(1, min(w, h) // 512)
        a = a[::step, ::step]
        gx = np.diff(a, axis=1)[:-1, :]
        gy = np.diff(a, axis=0)[:, :-1]
        jxx, jyy, jxy = float((gx * gx).sum()), float((gy * gy).sum()), float((gx * gy).sum())
        coh = math.sqrt((jxx - jyy) ** 2 + 4 * jxy * jxy) / max(jxx + jyy, 1e-9)
        # gradients mostly along x (jxx > jyy) -> lines run along y (V); the other way -> grain along U
        res = ("V" if jxx > jyy else "U", round(coh, 3), "image")
        if coh < 0.08:
            res = ("V", round(coh, 3), "image unclear")
    except Exception as e:                       # unreadable image: fall back, reported in check()
        res = ("V", 0.0, f"image error: {e}")
    _AXIS_CACHE[img.name] = res
    return res


def _image_mapping(nt):
    """The Mapping node that feeds the material's image textures (tileables read their UVs through it)."""
    mp = nt.nodes.get("Tile_Mapping")
    if mp is not None:
        return mp
    for n in nt.nodes:
        if n.bl_idname == "ShaderNodeTexImage" and n.inputs["Vector"].is_linked:
            src = n.inputs["Vector"].links[0].from_node
            if src.bl_idname == "ShaderNodeMapping":
                return src
    return None


def wood_info(mat):
    """(uv layer name or None, mapping Z rotation in degrees, image grain axis 'U'/'V') for a tileable wood
    material, else None."""
    if mat is None or not (mat.use_nodes and mat.node_tree):
        return None
    if not (mat.get("wood_grain") or WOOD_NAME.search(mat.name)):
        return None
    nt = mat.node_tree
    mp = _image_mapping(nt)
    if mp is None:
        return None
    uvn = next((n for n in nt.nodes if n.bl_idname == "ShaderNodeUVMap"), None)
    layer = uvn.uv_map if uvn is not None and uvn.uv_map else None
    rot = math.degrees(mp.inputs["Rotation"].default_value[2]) if "Rotation" in mp.inputs else 0.0
    if getattr(mp, "vector_type", "POINT") == "TEXTURE":
        rot = -rot
    return layer, rot, image_grain_axis(mat)[0]


def mapping_rotations(scene=None):
    """Render-visible materials whose image Mapping node is rotated. Unreal's tile parents take Tiling and Offset
    only, so a rotation set in Blender is silently lost on export (every plank surface turns 90 degrees in
    Unreal). Bake it into the UVs with bake_mapping_rotation()."""
    seen, out = set(), []
    for o in _render_meshes(scene):
        for s in o.material_slots:
            m = s.material
            if m is None or m.name in seen or not (m.use_nodes and m.node_tree):
                continue
            seen.add(m.name)
            mp = _image_mapping(m.node_tree)
            if mp is None or "Rotation" not in mp.inputs:
                continue
            r = mp.inputs["Rotation"].default_value
            if any(abs(x) > 1e-5 for x in r):
                out.append({"material": m.name, "rotation_deg": [round(math.degrees(x), 2) for x in r]})
    return out


def bake_mapping_rotation(materials=None, scene=None):
    """Move a Mapping node's Z rotation into the UVs of every face that uses the material, then zero it: the render
    in Blender stays identical, and Unreal (Tiling and Offset only) now gets the same orientation. Needs equal X/Y
    scale on the Mapping node and no X/Y rotation (refused otherwise). Each mesh is changed once; faces of other
    materials are untouched. Returns {material: meshes changed}."""
    if materials is None:
        materials = [x["material"] for x in mapping_rotations(scene)]
    done = {}
    for m in materials:
        m = bpy.data.materials[m] if isinstance(m, str) else m
        mp = _image_mapping(m.node_tree)
        if mp is None:
            continue
        rx, ry, rz = mp.inputs["Rotation"].default_value
        sx, sy = mp.inputs["Scale"].default_value[0], mp.inputs["Scale"].default_value[1]
        if abs(rx) > 1e-5 or abs(ry) > 1e-5 or abs(sx - sy) > 1e-6 * max(abs(sx), 1e-6):
            raise RuntimeError(f"{m.name}: bake_mapping_rotation needs Z-only rotation and equal X/Y scale")
        if abs(rz) < 1e-6:
            continue
        ang = rz if getattr(mp, "vector_type", "POINT") != "TEXTURE" else -rz
        c, s_ = math.cos(ang), math.sin(ang)
        uvn = next((n for n in m.node_tree.nodes if n.bl_idname == "ShaderNodeUVMap"), None)
        layer_name = uvn.uv_map if uvn is not None and uvn.uv_map else None
        meshes = {o.data for o in bpy.data.objects if o.type == "MESH"
                  and any(sl.material == m for sl in o.material_slots)}
        n_mesh = 0
        for me in meshes:
            idx = {i for i, mm in enumerate(me.materials) if mm == m}
            # object-linked slots: find the indices through any object using this mesh
            for o in bpy.data.objects:
                if o.data == me:
                    idx |= {i for i, sl in enumerate(o.material_slots) if sl.material == m}
            bm = bmesh.new()
            bm.from_mesh(me)
            uv = bm.loops.layers.uv.get(layer_name) if layer_name else bm.loops.layers.uv.active
            if uv is None:
                bm.free()
                continue
            for f in bm.faces:
                if f.material_index in idx:
                    for lp in f.loops:
                        u, v = lp[uv].uv
                        lp[uv].uv = (c * u - s_ * v, s_ * u + c * v)
            bm.to_mesh(me)
            bm.free()
            n_mesh += 1
        mp.inputs["Rotation"].default_value[2] = 0.0
        done[m.name] = n_mesh
    return done


def _uses_u(rot, axis):
    """True when the grain lies along U in UV space (a 90/270 degree mapping turn swaps the axes)."""
    turned = round(rot / 90.0) % 2 == 1
    return (axis == "U") != turned


def _islands(bm):
    seen, out = set(), []
    for f in bm.faces:
        if f.index in seen:
            continue
        stack, isl = [f], []
        seen.add(f.index)
        while stack:
            g = stack.pop()
            isl.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h.index not in seen:
                        seen.add(h.index)
                        stack.append(h)
        out.append(isl)
    return out


def _principal(points):
    """Main axis of a point set and the extents along its three principal axes (largest first)."""
    n = len(points)
    c = sum(points, Vector()) / n
    cov = Matrix(((0.0,) * 3,) * 3)
    for p in points:
        d = p - c
        for i in range(3):
            for j in range(3):
                cov[i][j] += d[i] * d[j]
    # power iteration for the first axis, then deflate for the second
    axes = []
    m = cov.copy()
    for _ in range(2):
        v = Vector((1.0, 0.7, 0.4))
        for _ in range(40):
            w = m @ v
            if w.length < 1e-12:
                break
            v = w.normalized()
        axes.append(v)
        lam = v.dot(cov @ v)
        m = m - lam * Matrix(((v[0] * v[0], v[0] * v[1], v[0] * v[2]),
                             (v[1] * v[0], v[1] * v[1], v[1] * v[2]),
                             (v[2] * v[0], v[2] * v[1], v[2] * v[2])))
    a3 = axes[0].cross(axes[1]).normalized()
    axes.append(a3)
    ext = [max(p.dot(a) for p in points) - min(p.dot(a) for p in points) for a in axes]
    return axes, ext


def _grain_dir(face, uv, mw, along_u):
    """World-space direction of the texture's grain on one face (from the UV gradient), or None."""
    loops = face.loops
    best = None
    p0, t0 = mw @ loops[0].vert.co, loops[0][uv].uv
    for i in range(1, len(loops) - 1):
        p1, t1 = mw @ loops[i].vert.co, loops[i][uv].uv
        p2, t2 = mw @ loops[i + 1].vert.co, loops[i + 1][uv].uv
        d1, d2 = p1 - p0, p2 - p0
        du1, dv1, du2, dv2 = t1.x - t0.x, t1.y - t0.y, t2.x - t0.x, t2.y - t0.y
        det = du1 * dv2 - du2 * dv1
        if abs(det) < 1e-12:
            continue
        r = 1.0 / det
        dpdu = (d1 * dv2 - d2 * dv1) * r
        dpdv = (d2 * du1 - d1 * du2) * r
        g = dpdu if along_u else dpdv
        if g.length > 1e-9:
            best = g.normalized()
            break
    return best


def _object_pieces(o):
    """Per loose part with a wood material: dict(material, angle in degrees or None when skipped)."""
    out = []
    mats = [s.material for s in o.material_slots]
    infos = [wood_info(m) for m in mats]
    if not any(infos):
        return out
    mw = o.matrix_world
    nm = mw.to_3x3().inverted().transposed()
    bm = bmesh.new()
    bm.from_mesh(o.data)
    for isl in _islands(bm):
        wood = [f for f in isl if f.material_index < len(infos) and infos[f.material_index]]
        if not wood:
            continue
        info = infos[wood[0].material_index]
        layer = bm.loops.layers.uv.get(info[0]) if info[0] else bm.loops.layers.uv.active
        mat = mats[wood[0].material_index]
        if layer is None:
            out.append({"material": mat.name, "angle": None, "skip": "no uv layer"})
            continue
        pts = list({v.index: mw @ v.co for f in isl for v in f.verts}.values())
        if len(pts) < 4:
            continue
        axes, ext = _principal(pts)
        if ext[1] <= 1e-6 or ext[0] / ext[1] < SQUARE:
            out.append({"material": mat.name, "angle": None, "skip": "square"})
            continue
        long_ax = axes[0]
        along_u = _uses_u(info[1], info[2])
        acc, wsum = 0.0, 0.0
        for f in wood:
            n = (nm @ f.normal).normalized()
            if abs(n.dot(long_ax)) > END_GRAIN:
                continue
            g = _grain_dir(f, layer, mw, along_u)
            if g is None:
                continue
            a = f.calc_area()
            acc += abs(g.dot(long_ax)) * a
            wsum += a
        if wsum == 0:
            continue
        ang = math.degrees(math.acos(max(-1.0, min(1.0, acc / wsum))))
        out.append({"material": mat.name, "angle": ang})
    bm.free()
    return out


def check(objects=None, scene=None):
    objs = _render_meshes(scene) if objects is None else [bpy.data.objects[o] if isinstance(o, str) else o
                                                          for o in objects]
    fail, exempt, checked, pieces, cache = [], [], 0, 0, {}
    for o in objs:
        if not any(wood_info(s.material) for s in o.material_slots):
            continue
        checked += 1
        if o.get("grain_axis"):
            exempt.append({"object": o.name, "grain_axis": str(o["grain_axis"]),
                           "reason": str(o.get("grain_reason", ""))})
            continue
        key = (o.data.name, tuple(round(x, 4) for x in o.scale))   # instances of one mesh read the same
        if key not in cache:
            cache[key] = _object_pieces(o)
        res = cache[key]
        pieces += len(res)
        wrong = [r for r in res if r["angle"] is not None and r["angle"] > MAX_ANGLE]
        if wrong:
            fail.append({"object": o.name, "material": wrong[0]["material"], "wrong": len(wrong),
                         "pieces": len(res), "worst_deg": round(max(r["angle"] for r in wrong), 1)})
    images = {}
    for o in objs:
        for s in o.material_slots:
            if s.material is not None and s.material.name not in images and wood_info(s.material):
                ax, coh, src = image_grain_axis(s.material)
                images[s.material.name] = {"grain_in_image": ax, "coherence": coh, "source": src}
    rot = mapping_rotations(scene)
    return {"checked": checked, "pieces": pieces, "fail": fail, "exempt": exempt, "materials": images,
            "mapping_rotation": rot,
            "counts": {"fail": len(fail), "wrong_pieces": sum(f["wrong"] for f in fail), "exempt": len(exempt),
                       "mapping_rotation": len(rot)}}


def gate(objects=None, scene=None):
    rep = check(objects, scene)
    msgs = []
    if rep["fail"]:
        names = ", ".join(f["object"] for f in rep["fail"][:6])
        msgs.append(f"{rep['counts']['wrong_pieces']} wood pieces in {len(rep['fail'])} objects run across their "
                    f"long side ({names}{', …' if len(rep['fail']) > 6 else ''}): fix(), or set grain_axis + "
                    f"grain_reason where the reference shows boards across a piece")
    if rep["mapping_rotation"]:
        msgs.append(f"{len(rep['mapping_rotation'])} tile materials rotate their Mapping node "
                    f"({', '.join(x['material'] for x in rep['mapping_rotation'][:4])}), which Unreal drops: "
                    f"bake_mapping_rotation()")
    if msgs:
        raise RuntimeError("wood grain gate failed: " + "; ".join(msgs) + ".")
    return rep


def _offset(name, k):
    """Where piece k of a mesh starts in the tile. A real hash: the earlier sum of character codes grew by a fixed
    step from one piece to the next, so a mark in the swatch climbed a door's planks in a straight diagonal."""
    import re
    import zlib
    # Without Blender's ".001" suffix: a mesh rebuilt while its earlier datablock still exists gets one, and the
    # suffix moved every piece to another stretch of the tile at each rebuild (a door read 10 levels lighter after
    # a rebuild that had not touched it).
    name = re.sub(r"\.\d{3,}$", "", name)
    h = zlib.crc32(f"{name}#{k}".encode())
    return Vector((((h & 0xFFFF) / 65536.0) * 3.0, (((h >> 16) & 0xFFFF) / 65536.0) * 3.0))


def fix(objects=None, scene=None):
    """Re-project the wood UV layer per loose part, grain along the part's longest object-space axis.
    Meshes shared by several objects are fixed once (all instances follow)."""
    if objects is None:
        objects = [f["object"] for f in check(scene=scene)["fail"]]
    done, meshes = [], set()
    for o in objects:
        o = bpy.data.objects[o] if isinstance(o, str) else o
        if o.data.name in meshes:
            done.append(o.name)
            continue
        infos = [wood_info(s.material) for s in o.material_slots]
        info = next((i for i in infos if i), None)
        if info is None:
            continue
        along_u = _uses_u(info[1], info[2])
        sc = o.scale
        bm = bmesh.new()
        bm.from_mesh(o.data)
        uv = (bm.loops.layers.uv.get(info[0]) if info[0] else bm.loops.layers.uv.active) \
            or bm.loops.layers.uv.new(info[0] or "UVMap")
        S = Matrix.Diagonal(Vector((abs(sc[0]), abs(sc[1]), abs(sc[2]))))
        for k, isl in enumerate(_islands(bm)):
            pts = list({v.index: S @ v.co for f in isl for v in f.verts}.values())
            if len(pts) < 3:
                continue
            # the piece's own frame: grain along its main axis, so diagonal braces and spokes follow their length
            frame, ext = _principal(pts)
            if ext[1] > 1e-6 and ext[0] / ext[1] < SQUARE:
                # square-ish piece: keep the nearest object axis (either direction is fine)
                frame = [Vector([1.0 if i == j else 0.0 for i in range(3)]) for j in
                         sorted(range(3), key=lambda j: -(max(p[j] for p in pts) - min(p[j] for p in pts)))]
            off = _offset(o.data.name, k)
            for f in isl:
                n = (S.inverted().transposed() @ f.normal).normalized()
                a = max(range(3), key=lambda i: abs(n.dot(frame[i])))
                if a == 0:                                    # end grain: flat across the two other axes
                    u_ax, v_ax = frame[1], frame[2]
                else:
                    v_ax, u_ax = frame[0], frame[3 - a]
                for loop in f.loops:
                    c = S @ loop.vert.co
                    gu, gv = c.dot(u_ax), c.dot(v_ax)
                    loop[uv].uv = (gv + off.x, gu + off.y) if along_u else (gu + off.x, gv + off.y)
        bm.to_mesh(o.data)
        bm.free()
        meshes.add(o.data.name)
        done.append(o.name)
    return done
