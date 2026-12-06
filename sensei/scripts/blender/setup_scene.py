"""Idempotent environment scene setup.

Run inside Blender (e.g. via the Blender MCP `execute_blender_code`). Safe to re-run:
it only creates what is missing and never deletes or moves existing objects.

Sets metric units (1 BU = 1 m), creates the standard collection tree, a 1.8 m scale
figure and the reference camera `cam_reference` (configure it later with
sensei/scripts/blender/reference_compare.py → setup_reference_camera). Returns a dict describing what was created.
"""
import bpy
import bmesh

COLLECTIONS = [
    "00_Layout",
    "05_Proxies",
    "10_Kit_Masters",
    "20_Props_Modelled",
    "30_Generated",
    "40_Assembly",
    "45_Backdrop",
    "50_Dressing",
    "60_Lighting",
    "70_Cameras",
    "90_Archive",
]
SUB_COLLECTIONS = {"30_Generated": ["30_Generated_source"]}


def _collection(name, parent):
    coll = bpy.data.collections.get(name)
    created = False
    if coll is None:
        coll = bpy.data.collections.new(name)
        created = True
    if coll.name not in parent.children:
        parent.children.link(coll)
    return coll, created


def _scale_figure(layout_coll):
    name = "scale_figure_1.8m"
    if bpy.data.objects.get(name):
        return False
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    # 0.45 m wide x 0.25 m deep x 1.8 m tall block standing on the origin.
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x *= 0.45
        v.co.y *= 0.25
        v.co.z = (v.co.z + 0.5) * 1.8
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.display_type = "WIRE"
    obj.hide_render = True
    layout_coll.objects.link(obj)
    return True


def _camera(cam_coll):
    if any(o.type == "CAMERA" for o in cam_coll.objects):
        return False
    data = bpy.data.cameras.new("cam_reference")
    data.lens = 24
    cam = bpy.data.objects.new("cam_reference", data)
    cam.location = (6.0, -6.0, 1.6)
    cam.rotation_euler = (1.5184, 0.0, 0.7854)  # ~87 deg pitch, 45 deg yaw
    cam_coll.objects.link(cam)
    if bpy.context.scene.camera is None:
        bpy.context.scene.camera = cam
    return True


def setup():
    scene = bpy.context.scene
    us = scene.unit_settings
    us.system = "METRIC"
    us.scale_length = 1.0
    us.length_unit = "METERS"
    if hasattr(scene, "cycles"):
        scene.cycles.device = "GPU"  # the GPU backend itself is enabled in preferences by sensei/scripts/blender/gpu.py

    root = scene.collection
    created = []
    colls = {}
    for name in COLLECTIONS:
        coll, was_created = _collection(name, root)
        colls[name] = coll
        if was_created:
            created.append(name)
    for parent_name, children in SUB_COLLECTIONS.items():
        for child in children:
            coll, was_created = _collection(child, colls[parent_name])
            colls[child] = coll
            if was_created:
                created.append(child)

    fig = _scale_figure(colls["00_Layout"])
    cam = _camera(colls["70_Cameras"])

    return {
        "units": {"system": us.system, "scale_length": us.scale_length},
        "collections_created": created,
        "scale_figure_created": fig,
        "camera_created": cam,
        "scene_camera": scene.camera.name if scene.camera else None,
    }


result = setup()
result
