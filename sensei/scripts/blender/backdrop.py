"""Backdrops: what's seen beyond windows and openings. Runs inside Blender (Blender MCP `execute_blender_code`).

Three layers by distance (pipeline/lighting.md, "Backdrop"):
  near  0-5 m    real geometry (exterior frame, ledge, neighbouring wall): model it normally, not here
  mid   5-50 m   add_card(): flat image cards (building fronts, trees) with alpha, facing the camera, for parallax
  far   50 m+    add_backplate(): one large emissive image plane (sky, skyline), or the world HDRI

Both are emissive and, by default, **don't light the room**: they're visible to the camera, through glass
(transmission) and in reflections (glossy), but invisible to diffuse light and cast no shadows. The sun/sky and
the room's lights do the real lighting. Pass light_the_scene=True only when the reference clearly shows bounce
light coming from the view itself.

    ns = {"__name__": "backdrop"}
    exec(open(r"<project>/sensei/scripts/blender/backdrop.py", encoding="utf-8").read(), ns)
    ns["add_backplate"]("refs/backdrop/far.png", target="arch_window_glazing", distance=80)
    ns["add_card"]("refs/backdrop/building_a.png", distance=25, height=18, offset=(-6, 0))

Paths resolve against the environment folder (like reference_compare.py).
"""
import math
import os

import bpy
from mathutils import Vector

COLLECTION = "45_Backdrop"


def _env_root():
    if not bpy.data.filepath:
        return os.getcwd()
    d = os.path.dirname(os.path.abspath(bpy.data.filepath))
    for _ in range(5):
        if os.path.exists(os.path.join(d, "brief.md")) or os.path.isdir(os.path.join(d, "refs")):
            return d
        if os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)
    return os.path.dirname(os.path.abspath(bpy.data.filepath))


def _resolve(path):
    return os.path.normpath(path if os.path.isabs(path) else os.path.join(_env_root(), path))


def _collection():
    coll = bpy.data.collections.get(COLLECTION)
    if coll is None:
        coll = bpy.data.collections.new(COLLECTION)
        bpy.context.scene.collection.children.link(coll)
    return coll


def _material(name, image, strength, use_alpha):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.extension = "EXTEND"
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.inputs["Strength"].default_value = strength
    nt.links.new(tex.outputs["Color"], emit.inputs["Color"])
    if use_alpha:
        transp = nt.nodes.new("ShaderNodeBsdfTransparent")
        mix = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(tex.outputs["Alpha"], mix.inputs["Fac"])
        nt.links.new(transp.outputs["BSDF"], mix.inputs[1])
        nt.links.new(emit.outputs["Emission"], mix.inputs[2])
        nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
        if hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "BLENDED"  # EEVEE alpha
    else:
        nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    return mat


def _plane(name, width, height, mat):
    mesh = bpy.data.meshes.new(name)
    w, h = width / 2, height / 2
    mesh.from_pydata([(-w, 0, -h), (w, 0, -h), (w, 0, h), (-w, 0, h)], [], [(0, 1, 2, 3)])
    mesh.uv_layers.new(name="UVMap")
    uv = mesh.uv_layers["UVMap"].data
    for i, co in enumerate([(0, 0), (1, 0), (1, 1), (0, 1)]):
        uv[i].uv = co
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    _collection().objects.link(obj)
    return obj


def _visibility(obj, light_the_scene):
    obj.visible_camera = True
    obj.visible_glossy = True        # seen in reflections
    obj.visible_transmission = True  # seen through glass
    obj.visible_diffuse = bool(light_the_scene)
    obj.visible_shadow = False
    obj.visible_volume_scatter = False


def _face_camera(obj, cam_loc):
    # plane normal is -Y in local space; aim -Y at the camera, keep +Z up
    d = (cam_loc - obj.location).normalized()
    obj.rotation_euler = (-d).to_track_quat("Y", "Z").to_euler()


def _view_dir(cam, target):
    if target:
        t = bpy.data.objects[target] if isinstance(target, str) else target
        dg = bpy.context.evaluated_depsgraph_get()
        ev = t.evaluated_get(dg)
        centre = sum((ev.matrix_world @ Vector(c) for c in ev.bound_box), Vector()) / 8
        return (centre - cam.matrix_world.translation).normalized()
    return (cam.matrix_world.to_quaternion() @ Vector((0, 0, -1))).normalized()


def add_backplate(image_path, target=None, distance=80.0, camera="cam_reference", margin=1.3, strength=1.0,
                  light_the_scene=False, name="backdrop_far"):
    """Far layer: an emissive image plane facing the camera, `distance` metres away along the view through
    `target` (e.g. the window glazing object), big enough to fill the camera's whole field of view x margin."""
    cam = bpy.data.objects[camera]
    img = bpy.data.images.load(_resolve(image_path), check_existing=True)
    if bpy.data.filepath:
        img.filepath = bpy.path.relpath(_resolve(image_path))  # keep the environment folder portable
    img.colorspace_settings.name = "sRGB"
    cam_loc = cam.matrix_world.translation.copy()
    direction = _view_dir(cam, target)
    sc = bpy.context.scene
    aspect_r = sc.render.resolution_x / max(1, sc.render.resolution_y)
    fov = cam.data.angle  # along the sensor's fitted axis
    span = 2 * distance * math.tan(fov / 2) * margin
    cover_w, cover_h = (span, span / aspect_r) if aspect_r >= 1 else (span * aspect_r, span)
    iw, ih = img.size
    img_aspect = iw / max(1, ih)
    # keep the image's aspect, and cover the whole view in both directions
    width = max(cover_w, cover_h * img_aspect)
    height = width / img_aspect
    obj = _plane(name, width, height, _material(f"{name}__emit", img, strength, use_alpha=False))
    obj.location = cam_loc + direction * distance
    _face_camera(obj, cam_loc)
    _visibility(obj, light_the_scene)
    obj["backdrop_layer"] = "far"
    obj["source_image"] = image_path
    return {"object": obj.name, "size_m": [round(width, 2), round(height, 2)], "distance_m": distance,
            "location": [round(v, 2) for v in obj.location], "lights_scene": bool(light_the_scene)}


def add_card(image_path, distance=25.0, height=10.0, offset=(0.0, 0.0), target=None, camera="cam_reference",
             strength=1.0, light_the_scene=False, name=None):
    """Mid layer: an image card with alpha (building front, tree line) facing the camera. `offset` shifts it
    (right, up) in metres relative to the view line; its width follows the image's aspect ratio."""
    cam = bpy.data.objects[camera]
    img = bpy.data.images.load(_resolve(image_path), check_existing=True)
    if bpy.data.filepath:
        img.filepath = bpy.path.relpath(_resolve(image_path))  # keep the environment folder portable
    img.colorspace_settings.name = "sRGB"
    iw, ih = img.size
    width = height * iw / max(1, ih)
    name = name or f"backdrop_card_{os.path.splitext(os.path.basename(image_path))[0]}"
    obj = _plane(name, width, height, _material(f"{name}__emit", img, strength, use_alpha=True))
    cam_loc = cam.matrix_world.translation.copy()
    direction = _view_dir(cam, target)
    right = direction.cross(Vector((0, 0, 1))).normalized()
    up = right.cross(direction).normalized()
    obj.location = cam_loc + direction * distance + right * offset[0] + up * offset[1]
    _face_camera(obj, cam_loc)
    _visibility(obj, light_the_scene)
    obj["backdrop_layer"] = "mid"
    obj["source_image"] = image_path
    return {"object": obj.name, "size_m": [round(width, 2), round(height, 2)], "distance_m": distance}
