"""Headless export (phase 9, step 3):

    blender -b blend/<env-id>_v###.blend --python-exit-code 1 --python scripts/export_job.py [-- manifest-only|force]

Runs the four geometry gates first (audit_normals, coplanar_check, material_class_check, wood_grain_check, through
their gate() functions, which raise on a fail and on 0 objects checked) and refuses to export while one fails:
checks a script can make are made by the script. `-- force` exports anyway (a test; the failures are printed).
Then export_ue.prepare(), every FBX (UV layers reordered so the tile layer is first: safe here, the file is never
saved) and export_ue.write_manifest(). `-- manifest-only` rewrites export/ue/manifest.json without the FBX files.
A crash or a failed gate exits 1.
"""
import contextlib
import io
import json
import os
import sys

import bpy

ENV = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(ENV))
ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def _load(name):
    path = os.path.join(ROOT, "sensei", "scripts", "blender", name + ".py")
    ns = {"__name__": name, "__file__": path}
    exec(compile(open(path, encoding="utf-8").read(), path, "exec"), ns)
    return ns


if "force" not in ARGS:
    res, failed = {}, []
    an = _load("audit_normals")
    for name, call in (("normals", lambda: an["gate"](an["modelled"]())),
                       ("coplanar", lambda: _load("coplanar_check")["gate"]()),
                       ("material_class", lambda: _load("material_class_check")["gate"]()),
                       ("wood_grain", lambda: _load("wood_grain_check")["gate"]())):
        try:
            rep = call()
            res[name] = "pass" + (f" ({rep.get('summary') or rep.get('counts')})" if isinstance(rep, dict) else "")
        except Exception as ex:      # a gate raises on a fail (and on 0 objects checked)
            res[name] = "FAIL: " + str(ex)[:600]
            failed.append(name)
    for k, v in res.items():
        print("GATE", k, str(v)[:800], flush=True)
    if failed:
        print("GATES FAILED:", failed, "(fix them, or pass -- force)")
        sys.exit(1)
else:
    print("GATES SKIPPED: -- force (export for a test; the geometry gates were not run)", flush=True)

path = os.path.join(ENV, "scripts", "export_ue.py")
ns = {"__name__": "export_ue", "__file__": path}
exec(compile(open(path, encoding="utf-8").read(), path, "exec"), ns)
os.makedirs(os.path.join(ENV, "export", "ue"), exist_ok=True)
print("PREP", ns["prepare"](), flush=True)
ns["PLAN"]["reorder_uv"] = True     # headless and never saved: safe to reorder UV layers on the export copies
if "manifest-only" not in ARGS:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        r = ns["export_meshes"](100000)
    print("EXPORT", r, flush=True)
print("MANIFEST", ns["write_manifest"](), flush=True)
print("SHEARED", [m["rep"] for m in ns["PLAN"]["meshes"] if m.get("world")])
re_uv = [m["name"] for m in ns["PLAN"]["meshes"] if m.get("uv_reordered")]
json.dump(re_uv, open(os.path.join(ENV, "export", "ue", "uv_reordered.json"), "w"), indent=0)
print("UV_REORDERED", len(re_uv))
print("EXPORT_JOB_DONE")
