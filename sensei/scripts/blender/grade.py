"""Re-grade a scene-linear render without re-rendering. Runs inside Blender (Blender MCP).

White balance, exposure, view transform and look are applied after rendering, so one Cycles render saved as a
linear EXR (`render_queue.py <snapshot> --mode exr`) can be tried under many grades in seconds:

  regrade(exr_path, out_png, view_transform=None, look=None, exposure=None, gamma=None,
          white_balance=None, white_balance_tint=None)
      Writes out_png with the scene's current view settings, overridden by the given values, then restores
      the scene. Returns out_png. Use it with object_compare.compare_objects(label, render_path=out_png).

  current_grade()  the scene's view settings as a dict (to record in brief.md)
  apply_grade(**g) set them on the scene (only once a grade is chosen)

A grade found this way is a lighting change: it falls under the lighting lock (PIPELINE.md, approval locks).
"""
import bpy

KEYS = {"view_transform": "view_transform", "look": "look", "exposure": "exposure", "gamma": "gamma",
        "white_balance": "white_balance_temperature", "white_balance_tint": "white_balance_tint"}


def current_grade(scene=None):
    vs = (scene or bpy.context.scene).view_settings
    g = {k: getattr(vs, a) for k, a in KEYS.items() if hasattr(vs, a)}
    g["use_white_balance"] = getattr(vs, "use_white_balance", None)
    return g


def apply_grade(scene=None, **g):
    scene = scene or bpy.context.scene
    vs = scene.view_settings
    if g.get("white_balance") is not None or g.get("white_balance_tint") is not None:
        if hasattr(vs, "use_white_balance"):
            vs.use_white_balance = True
    for k, v in g.items():
        if v is not None and k in KEYS:
            setattr(vs, KEYS[k], v)
    return current_grade(scene)


def regrade(exr_path, out_png, **overrides):
    scene = bpy.context.scene
    prev = current_grade(scene)
    st = scene.render.image_settings
    prev_fmt = (st.file_format, st.color_mode, st.color_depth)
    img = bpy.data.images.load(bpy.path.abspath(exr_path), check_existing=False)
    try:
        apply_grade(scene, **overrides)
        st.file_format, st.color_mode, st.color_depth = "PNG", "RGB", "8"
        img.save_render(out_png, scene=scene)
    finally:
        bpy.data.images.remove(img)
        st.file_format, st.color_mode, st.color_depth = prev_fmt
        vs = scene.view_settings
        if prev.get("use_white_balance") is not None:
            vs.use_white_balance = prev["use_white_balance"]
        apply_grade(scene, **{k: v for k, v in prev.items() if k in KEYS})
    return out_png
