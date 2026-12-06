"""Make Cycles render on the GPU. Runs inside Blender.

Without this, Cycles silently renders on the CPU (the default device), which can cost hours, especially in
background renders. ensure_gpu() picks the best available backend (OptiX > CUDA > HIP > oneAPI > Metal), enables
its GPU devices, optionally saves that to the user preferences, and sets the scene to render on the GPU.

    ns = {"__name__": "gpu"}
    exec(open(r"<project>/sensei/scripts/blender/gpu.py", encoding="utf-8").read(), ns)
    report = ns["ensure_gpu"](save_prefs=True)

Safe to call repeatedly. Never raises: when no GPU backend is available it reports that and leaves CPU rendering.

ensure_gpu() also applies the project's fast Cycles preset (apply_render_preset):
128 samples, adaptive noise threshold 0.05, denoising on the GPU, caustics off. A caller that wants more samples
(a final) sets them after ensure_gpu(), as compare_to_reference(samples=…) and render_job.py --samples do.
The denoiser is DLSS when this Blender build offers one (none does as of 5.2), else OpenImageDenoise.
"""
import re

import bpy

BACKENDS = ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL")

PRESET = {"samples": 128, "adaptive_threshold": 0.05}


def _enum_options(owner, prop):
    """Valid identifiers of a dynamic enum (enum_items is empty for these, so read them from the TypeError)."""
    try:
        setattr(owner, prop, "__probe__")
    except TypeError as exc:
        m = re.search(r"not found in \((.*)\)", str(exc))
        if m:
            return re.findall(r"'([^']+)'", m.group(1))
    except Exception:
        pass
    return []


def pick_denoiser(owner, prop="denoiser"):
    """DLSS when the build offers it (future Blender versions), else OpenImageDenoise, else leave as is."""
    opts = _enum_options(owner, prop)
    for want in [o for o in opts if "DLSS" in o.upper()] + ["OPENIMAGEDENOISE"]:
        if want in opts:
            setattr(owner, prop, want)
            return want
    return getattr(owner, prop, None)


def apply_render_preset(scene, samples=PRESET["samples"], adaptive_threshold=PRESET["adaptive_threshold"]):
    """Fast Cycles defaults: low samples + adaptive sampling + GPU denoising, caustics off."""
    c = getattr(scene, "cycles", None)
    if c is None:
        return None
    c.samples = samples
    c.use_adaptive_sampling = True
    c.adaptive_threshold = adaptive_threshold
    c.use_denoising = True
    render_denoiser = pick_denoiser(c, "denoiser")
    if hasattr(c, "denoising_use_gpu"):
        c.denoising_use_gpu = True
    c.use_preview_denoising = True
    viewport_denoiser = pick_denoiser(c, "preview_denoiser")
    if hasattr(c, "preview_denoising_use_gpu"):
        c.preview_denoising_use_gpu = True
    c.caustics_reflective = False
    c.caustics_refractive = False
    return {"samples": c.samples, "adaptive_threshold": round(c.adaptive_threshold, 4),
            "denoiser": render_denoiser, "viewport_denoiser": viewport_denoiser,
            "denoise_gpu": getattr(c, "denoising_use_gpu", None), "caustics": False}


def _cycles_prefs():
    addon = bpy.context.preferences.addons.get("cycles")
    return addon.preferences if addon else None


def _devices(prefs):
    if hasattr(prefs, "refresh_devices"):
        prefs.refresh_devices()
    elif hasattr(prefs, "get_devices"):
        prefs.get_devices()
    return list(prefs.devices)


def ensure_gpu(scene=None, save_prefs=False, include_cpu=False, preset=True):
    report = {"backend": None, "devices": [], "scene_device": None, "saved_prefs": False, "errors": [],
              "preset": None}
    prefs = _cycles_prefs()
    if prefs is None:
        report["errors"].append("Cycles add-on not available")
        return report

    chosen = None
    for backend in BACKENDS:
        try:
            prefs.compute_device_type = backend
        except TypeError:
            continue  # backend not compiled into this build / OS
        gpus = [d for d in _devices(prefs) if d.type == backend]
        if gpus:
            chosen = backend
            break
    if chosen is None:
        try:
            prefs.compute_device_type = "NONE"
        except TypeError:
            pass
        report["errors"].append("no supported GPU backend found; Cycles will render on the CPU")
    else:
        for d in _devices(prefs):
            d.use = (d.type == chosen) or (include_cpu and d.type == "CPU")
        report["backend"] = chosen
        report["devices"] = [f"{d.name} ({d.type})" for d in prefs.devices if d.use]

    scenes = [scene] if scene is not None else list(bpy.data.scenes)
    for sc in scenes:
        if hasattr(sc, "cycles"):
            sc.cycles.device = "GPU" if chosen else "CPU"
            if preset:
                try:
                    report["preset"] = apply_render_preset(sc)
                except Exception as exc:
                    report["errors"].append(f"render preset not applied: {exc}")
    report["scene_device"] = "GPU" if chosen else "CPU"

    if save_prefs and chosen:
        try:
            bpy.ops.wm.save_userpref()
            report["saved_prefs"] = True
        except Exception as exc:  # e.g. preferences auto-save disabled
            report["errors"].append(f"could not save preferences: {exc}")
    return report
