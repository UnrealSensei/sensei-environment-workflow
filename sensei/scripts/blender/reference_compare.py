"""Reference camera + reference comparisons. Runs inside Blender (Blender MCP `execute_blender_code`).

Every environment is built and lit to match its reference image (refs/reference.png). This module:

  setup_reference_camera(ref_path="refs/reference.png")
      Creates/configures `cam_reference` in 70_Cameras, sets the render resolution to the reference's
      aspect ratio, and shows the reference as the camera's background image (for lining up lens,
      height and angle in the viewport). Lens/placement are still chosen by the agent.

  compare_to_reference(label, ref_path="refs/reference.png", engine=None, samples=None)
      Renders from `cam_reference` and writes, in renders/compare/:
        <label>_render.png    the scene
        <label>_side.webp     reference | scene, side by side
        <label>_overlay.webp  50 % blend of both (alignment check)
      The render stays PNG (lossless: the per-object check measures on it and locks cite it). The two
      review images are only looked at, so they are WebP at quality 90: same to the eye, about 85 % smaller
      (setting `review_image_format`). REVIEW_EXT = ".png" switches it back.
      Restores the scene's previous camera, engine and output path afterwards.

  save_render_snapshot(label)
      Saves a copy of the open file to renders/_jobs/<label>.blend for a background render job
      (scripts/render_queue.py). Use it for Cycles finals and anything slow, so the live Blender
      session isn't blocked while it renders.

Cycles renders are switched to the GPU automatically (scripts/blender/gpu.py).

Relative paths resolve against the environment folder (the nearest folder above the .blend that holds
brief.md or refs/), falling back to the current working directory for unsaved files.

Usage through the MCP:
    ns = {"__name__": "reference_compare"}
    exec(open(r"<project>/sensei/scripts/blender/reference_compare.py", encoding="utf-8").read(), ns)
    result = ns["compare_to_reference"]("layout_001", engine="BLENDER_EEVEE", samples=16)
"""
import os

import bpy
import numpy as np

CAMERA_NAME = "cam_reference"
CAMERA_COLLECTION = "70_Cameras"


def env_root():
    """The environment folder: the nearest folder above the .blend holding brief.md or refs/.
    Works for the working file (blend/) and for render snapshots (renders/_jobs/)."""
    if not bpy.data.filepath:
        return os.getcwd()
    d = os.path.dirname(os.path.abspath(bpy.data.filepath))
    for _ in range(5):
        if os.path.exists(os.path.join(d, "brief.md")) or os.path.isdir(os.path.join(d, "refs")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    blend_dir = os.path.dirname(bpy.data.filepath)
    return os.path.dirname(blend_dir) if os.path.basename(blend_dir).lower() == "blend" else blend_dir


def _ensure_gpu(scene):
    """Cycles defaults to the CPU; switch to the GPU via sensei/scripts/blender/gpu.py (next to this file)."""
    here = globals().get("__file__")
    candidates = [os.path.join(os.path.dirname(here), "gpu.py")] if here else []
    candidates.append(os.path.join(env_root(), "..", "..", "sensei", "scripts", "blender", "gpu.py"))
    for path in candidates:
        if os.path.exists(path):
            ns = {"__name__": "gpu"}
            exec(compile(open(path, encoding="utf-8").read(), path, "exec"), ns)
            return ns["ensure_gpu"](scene)
    return {"errors": ["gpu.py not found; Cycles may render on the CPU"]}


def save_render_snapshot(label):
    """Save a copy of the current file to renders/_jobs/<label>.blend for a background render job.
    The working file stays open and unchanged; relative paths are remapped for the new location."""
    out = resolve(os.path.join("renders", "_jobs"))
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, f"{label}.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=True)
    return path


def resolve(path):
    if path.startswith("//"):
        return bpy.path.abspath(path)
    return os.path.normpath(path if os.path.isabs(path) else os.path.join(env_root(), path))


def _camera(name=CAMERA_NAME):
    cam = bpy.data.objects.get(name)
    if cam is None:
        cam = bpy.data.objects.new(name, bpy.data.cameras.new(name))
        coll = bpy.data.collections.get(CAMERA_COLLECTION)
        if coll is None:
            coll = bpy.data.collections.new(CAMERA_COLLECTION)
            bpy.context.scene.collection.children.link(coll)
        coll.objects.link(cam)
    if cam.type != "CAMERA":
        raise ValueError(f"{name} exists but is not a camera")
    return cam


def setup_reference_camera(ref_path="refs/reference.png", name=CAMERA_NAME, long_side=1920, opacity=0.5):
    path = resolve(ref_path)
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    img = bpy.data.images.load(path, check_existing=True)
    if bpy.data.filepath:
        img.filepath = bpy.path.relpath(path)  # keep the environment folder portable
    w, h = img.size
    scene = bpy.context.scene
    if w >= h:
        rx, ry = long_side, round(long_side * h / w)
    else:
        rx, ry = round(long_side * w / h), long_side
    scene.render.resolution_x, scene.render.resolution_y = rx, ry
    scene.render.resolution_percentage = 100

    cam = _camera(name)
    cam.data.show_background_images = True
    bg = next((b for b in cam.data.background_images if b.image == img), None)
    if bg is None:
        bg = cam.data.background_images.new()
        bg.image = img
    bg.alpha = opacity
    bg.display_depth = "FRONT"
    bg.frame_method = "FIT"
    scene.camera = cam
    return {"camera": cam.name, "reference": path, "reference_size": [w, h], "render_resolution": [rx, ry],
            "lens_mm": round(cam.data.lens, 2), "location": [round(v, 3) for v in cam.location]}


def _pixels(img):
    w, h = img.size
    arr = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(arr)
    return arr.reshape(h, w, 4)


# Review images (side-by-sides, overlays, crop sheets): looked at, never measured. See the module docstring.
REVIEW_EXT = ".webp"
REVIEW_QUALITY = 90


def _save(arr, path):
    """Save a float RGBA array. The extension picks the format: .webp (lossy, REVIEW_QUALITY) or .png."""
    h, w = arr.shape[:2]
    img = bpy.data.images.new(os.path.basename(path), width=w, height=h, alpha=False)
    img.pixels.foreach_set(np.ascontiguousarray(arr, dtype=np.float32).ravel())
    img.filepath_raw = path
    if path.lower().endswith(".webp"):
        img.file_format = "WEBP"
        img.save(quality=REVIEW_QUALITY)
    else:
        img.file_format = "PNG"
        img.save()
    bpy.data.images.remove(img)
    return path


def compare_to_reference(label, ref_path="refs/reference.png", camera=CAMERA_NAME, out_dir="renders/compare",
                         engine=None, samples=None, gap=8):
    scene = bpy.context.scene
    cam = bpy.data.objects.get(camera)
    if cam is None or cam.type != "CAMERA":
        raise ValueError(f"camera {camera!r} not found; run setup_reference_camera() first")
    ref_file = resolve(ref_path)
    if not os.path.exists(ref_file):
        raise FileNotFoundError(ref_file)
    out = resolve(out_dir)
    os.makedirs(out, exist_ok=True)
    render_path = os.path.join(out, f"{label}_render.png")

    prev = {"camera": scene.camera, "engine": scene.render.engine, "filepath": scene.render.filepath,
            "format": scene.render.image_settings.file_format, "mode": scene.render.image_settings.color_mode}
    prev_samples = None
    gpu_report = None
    try:
        scene.camera = cam
        if engine:
            scene.render.engine = engine
        gpu_report = _ensure_gpu(scene) if scene.render.engine == "CYCLES" else None
        if samples:
            if scene.render.engine == "CYCLES":
                prev_samples = ("cycles", scene.cycles.samples)
                scene.cycles.samples = samples
            elif hasattr(scene, "eevee"):
                prev_samples = ("eevee", scene.eevee.taa_render_samples)
                scene.eevee.taa_render_samples = samples
        scene.render.filepath = render_path
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGB"
        bpy.ops.render.render(write_still=True)
    finally:
        scene.camera = prev["camera"]
        scene.render.engine = prev["engine"]
        scene.render.filepath = prev["filepath"]
        scene.render.image_settings.file_format = prev["format"]
        scene.render.image_settings.color_mode = prev["mode"]
        if prev_samples and prev_samples[0] == "cycles":
            scene.cycles.samples = prev_samples[1]
        elif prev_samples:
            scene.eevee.taa_render_samples = prev_samples[1]

    rimg = bpy.data.images.load(render_path, check_existing=False)
    W, H = rimg.size
    ref = bpy.data.images.load(ref_file, check_existing=False)
    ref.scale(W, H)
    a, b = _pixels(ref), _pixels(rimg)
    a[..., 3] = 1.0
    b[..., 3] = 1.0
    bpy.data.images.remove(ref)
    bpy.data.images.remove(rimg)

    side = np.zeros((H, 2 * W + gap, 4), dtype=np.float32)
    side[..., 3] = 1.0
    side[:, :W] = a
    side[:, W + gap:] = b
    side_path = _save(side, os.path.join(out, f"{label}_side{REVIEW_EXT}"))
    overlay_path = _save(a * 0.5 + b * 0.5, os.path.join(out, f"{label}_overlay{REVIEW_EXT}"))

    ref_aspect = round(a.shape[1] / a.shape[0], 4) if a.shape[0] else None  # (resized to the render; same aspect)
    tmp = bpy.data.images.load(ref_file, check_existing=False)
    if tmp.size[1]:
        ref_aspect = round(tmp.size[0] / tmp.size[1], 4)
    bpy.data.images.remove(tmp)
    return {"label": label, "render": render_path, "side_by_side": side_path, "overlay": overlay_path,
            "render_size": [W, H], "render_aspect": round(W / H, 4), "reference_aspect": ref_aspect,
            "render_device": (gpu_report or {}).get("scene_device", "n/a (not Cycles)"),
            "note": "Inspect side_by_side and overlay before judging the match; aspect ratios should be equal."}
