"""Proxy blockout: every asset type as a correctly sized box, placed where the reference shows it, before anything
is modelled or generated. Runs inside Blender (Blender MCP `execute_blender_code`).

Why: proportions and composition are cheap to fix while everything is a box. The reference comparison
(cam_reference) can be run on the proxies, so layout and scale problems are caught before credits are spent, and
each asset type gets its target real-world size before it's built.

  add_proxy(asset_id, dims, location, rot_z_deg=0, note="")
      A box of dims (x, y, z in metres) whose bottom-centre sits at `location`, in collection 05_Proxies, named
      proxy_<asset_id>_<nn>, tagged with asset_id/dims. Call once per instance (repeats share the asset_id).
  proxy_summary()
      Asset types, instance counts and dimensions, ready for manifest.md.
  replace_proxies(asset_id, master)
      Places a linked duplicate of `master` (an object, with its children) at every proxy of that asset type,
      bottom-centre to bottom-centre, using the proxy's rotation (build masters unrotated, front facing -Y, as in
      generated-intake), then hides the proxies. Reports size mismatches between the
      built asset and the proxy dims (it does not rescale: a wrong size is a finding, not something to hide).

    ns = {"__name__": "proxies"}
    exec(open(r"<project>/sensei/scripts/blender/proxies.py", encoding="utf-8").read(), ns)
    ns["add_proxy"]("crate_wood", (0.6, 0.4, 0.4), (1.2, 0.5, 0.0), rot_z_deg=15)
"""
import math

import bmesh
import bpy
from mathutils import Matrix, Vector

COLLECTION = "05_Proxies"
OUT_COLLECTION = "50_Dressing"


def _collection(name):
    coll = bpy.data.collections.get(name)
    if coll is None:
        coll = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(coll)
    return coll


def _proxy_material():
    mat = bpy.data.materials.get("Proxy_Grey")
    if mat is None:
        mat = bpy.data.materials.new("Proxy_Grey")
        mat.diffuse_color = (0.55, 0.55, 0.58, 1.0)
        mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf:
            bsdf.inputs["Base Color"].default_value = (0.55, 0.55, 0.58, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.8
    return mat


def _proxies(asset_id=None):
    coll = bpy.data.collections.get(COLLECTION)
    objs = list(coll.all_objects) if coll else []
    return [o for o in objs if o.get("asset_id") and (asset_id is None or o["asset_id"] == asset_id)]


def add_proxy(asset_id, dims, location, rot_z_deg=0.0, note=""):
    dx, dy, dz = (float(v) for v in dims)
    n = len(_proxies(asset_id)) + 1
    name = f"proxy_{asset_id}_{n:02d}"
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:  # unit cube -> dims, origin at bottom-centre
        v.co = Vector((v.co.x * dx, v.co.y * dy, (v.co.z + 0.5) * dz))
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(_proxy_material())
    obj = bpy.data.objects.new(name, mesh)
    obj.location = Vector(location)
    obj.rotation_euler = (0.0, 0.0, math.radians(rot_z_deg))
    obj["asset_id"] = asset_id
    obj["dims"] = [dx, dy, dz]
    if note:
        obj["note"] = note
    _collection(COLLECTION).objects.link(obj)
    return {"proxy": obj.name, "asset_id": asset_id, "dims": [dx, dy, dz], "location": list(obj.location)}


def proxy_summary():
    types = {}
    for o in _proxies():
        t = types.setdefault(o["asset_id"], {"count": 0, "dims": list(o["dims"]), "proxies": []})
        t["count"] += 1
        t["proxies"].append(o.name)
    return types


def _hierarchy(root):
    return [root] + list(root.children_recursive)


def _bounds(objs):
    """World-space AABB of the evaluated meshes in objs."""
    dg = bpy.context.evaluated_depsgraph_get()
    lo, hi = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
    found = False
    for o in objs:
        if o.type != "MESH":
            continue
        ev = o.evaluated_get(dg)
        for c in ev.bound_box:
            w = ev.matrix_world @ Vector(c)
            lo = Vector(map(min, lo, w))
            hi = Vector(map(max, hi, w))
            found = True
    return (lo, hi) if found else None


def _dup_hierarchy(root, collection):
    """Linked duplicate of root and its descendants (object copies sharing mesh/material data)."""
    mapping = {}
    for o in _hierarchy(root):
        c = o.copy()  # shares o.data: a linked duplicate
        collection.objects.link(c)
        mapping[o] = c
    for o, c in mapping.items():
        if o.parent in mapping:
            c.parent = mapping[o.parent]
            c.matrix_parent_inverse = o.matrix_parent_inverse.copy()
    return mapping[root]


def replace_proxies(asset_id, master, collection=OUT_COLLECTION, size_tolerance=0.10):
    if isinstance(master, str):
        master = bpy.data.objects[master]
    proxies = _proxies(asset_id)
    if not proxies:
        return {"asset_id": asset_id, "placed": [], "errors": ["no proxies for this asset_id"]}
    bpy.context.view_layer.update()
    b = _bounds(_hierarchy(master))
    if b is None:
        return {"asset_id": asset_id, "placed": [], "errors": ["master has no mesh"]}
    lo, hi = b
    size = hi - lo
    # offset from the master root's origin to its bottom-centre, in the root's unrotated frame
    bottom_centre = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z))
    root_inv = master.matrix_world.inverted()
    local_bc = root_inv @ bottom_centre

    out = _collection(collection)
    placed, warnings = [], []
    dims = Vector(proxies[0]["dims"])
    ratio = [round(size[i] / dims[i], 3) if dims[i] else None for i in range(3)]
    if any(r is not None and abs(r - 1) > size_tolerance for r in ratio):
        warnings.append(f"built size {tuple(round(v, 3) for v in size)} m vs proxy {tuple(round(v, 3) for v in dims)} m "
                        f"(ratio {ratio}); check the asset's scale or the proxy")
    for p in proxies:
        inst = _dup_hierarchy(master, out)
        # Hidden proxies aren't re-evaluated by the depsgraph, so their matrix_world goes stale after a move:
        # read the proxy's own transform (proxies are unparented).
        pm = p.matrix_basis if p.parent is None else p.matrix_world
        rot = pm.to_quaternion().to_matrix().to_4x4()
        # proxy position and rotation, master's scale; master's bottom-centre lands on the proxy's bottom-centre
        inst.matrix_world = Matrix.Translation(pm.translation) @ rot @ \
            Matrix.Diagonal(master.matrix_world.to_scale().to_4d()) @ Matrix.Translation(-local_bc)
        inst["asset_id"] = asset_id
        inst["from_proxy"] = p.name
        p.hide_viewport = True
        p.hide_render = True
        placed.append(inst.name)
    return {"asset_id": asset_id, "placed": placed, "size_ratio": ratio, "warnings": warnings, "errors": []}
