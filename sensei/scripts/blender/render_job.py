"""Background render job. Runs inside headless Blender, launched by sensei/scripts/render_queue.py:

    blender -b <snapshot.blend> --python sensei/scripts/blender/render_job.py -- --label final --mode compare \
            --engine CYCLES --samples 256 --result <result.json>

Modes:
  compare   compare_to_reference(): render from cam_reference + side-by-side + overlay in renders/compare/
  still     plain still from --camera to renders/<label>.png
  exr       scene-linear EXR from --camera to renders/_jobs/<label>.exr (re-grade it with grade.py, no re-render)

Always switches Cycles to the GPU first (scripts/blender/gpu.py). Writes a JSON result (paths, device, timing,
errors) to --result so the caller can read it without parsing Blender's log.
"""
import json
import os
import sys
import time
import traceback

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    path = os.path.join(HERE, f"{name}.py")
    ns = {"__name__": name, "__file__": path}
    exec(compile(open(path, encoding="utf-8").read(), path, "exec"), ns)
    return ns


def parse(argv):
    args = argv[argv.index("--") + 1:] if "--" in argv else []
    opts = {"label": "job", "mode": "compare", "engine": "CYCLES", "samples": None, "camera": "cam_reference",
            "ref": "refs/reference.png", "result": None}
    i = 0
    while i < len(args):
        key = args[i].lstrip("-")
        if key in opts and i + 1 < len(args):
            opts[key] = args[i + 1]
            i += 2
        else:
            i += 1
    if opts["samples"]:
        opts["samples"] = int(opts["samples"])
    return opts


def main():
    opts = parse(sys.argv)
    result = {"label": opts["label"], "mode": opts["mode"], "blend": bpy.data.filepath, "errors": []}
    t0 = time.time()
    try:
        scene = bpy.context.scene
        scene.render.engine = opts["engine"]
        if opts["engine"] == "CYCLES":
            result["gpu"] = load("gpu")["ensure_gpu"](scene)
            result["errors"] += result["gpu"]["errors"]
        rc = load("reference_compare")
        if opts["mode"] == "exr":
            # scene-linear render for grade tuning without re-rendering (grade.py regrade())
            cam = bpy.data.objects.get(opts["camera"])
            if cam is None:
                raise ValueError(f"camera {opts['camera']!r} not found")
            scene.camera = cam
            if opts["samples"] and opts["engine"] == "CYCLES":
                scene.cycles.samples = opts["samples"]
            out = rc["resolve"](os.path.join("renders", "_jobs", f"{opts['label']}.exr"))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            st = scene.render.image_settings
            st.file_format, st.color_mode, st.color_depth, st.exr_codec = "OPEN_EXR", "RGB", "16", "ZIP"
            scene.render.filepath = out
            bpy.ops.render.render(write_still=True)
            result["render"] = out
        elif opts["mode"] == "compare":
            result.update(rc["compare_to_reference"](opts["label"], ref_path=opts["ref"], camera=opts["camera"],
                                                      engine=opts["engine"], samples=opts["samples"]))
        else:
            cam = bpy.data.objects.get(opts["camera"])
            if cam is None:
                raise ValueError(f"camera {opts['camera']!r} not found")
            scene.camera = cam
            if opts["samples"] and opts["engine"] == "CYCLES":
                scene.cycles.samples = opts["samples"]
            out = rc["resolve"](os.path.join("renders", f"{opts['label']}.png"))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            scene.render.filepath = out
            scene.render.image_settings.file_format = "PNG"
            bpy.ops.render.render(write_still=True)
            result["render"] = out
        result["ok"] = True
    except Exception as exc:
        result["ok"] = False
        result["errors"].append(f"{exc}\n{traceback.format_exc()}")
    result["seconds"] = round(time.time() - t0, 1)
    if opts["result"]:
        with open(opts["result"], "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
    print("[render_job]", json.dumps({k: result.get(k) for k in ("label", "ok", "seconds", "render", "side_by_side")}))


main()
