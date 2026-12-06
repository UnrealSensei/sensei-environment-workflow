"""Background bake job (phase 9, step 2; headless Blender on a snapshot, not the live session, Unreal closed):

    blender -b renders/_jobs/bake_snapshot.blend --python-exit-code 1 --python scripts/bake_job.py -- [start] [count]

Runs export_ue.prepare() + bake_ue.plan_bakes() on the snapshot, skips pairs whose files already exist, and
bakes the rest one object at a time on the GPU. Writes export/ue/bakes.json after every pair, merging with what is
already there, so it can be stopped and resumed. Save the snapshot from the live session after
bake_ue.ensure_all_uvs(), so the live file and the snapshot carry the same bake UV layers.
"""
import json
import os
import sys
import time

import bpy

ENV = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(ENV))
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
START = int(argv[0]) if argv else 0
COUNT = int(argv[1]) if len(argv) > 1 else 100000


def _exec(path, name):
    ns = {"__name__": name, "__file__": path}
    exec(compile(open(path, encoding="utf-8").read(), path, "exec"), ns)
    return ns


gpu = _exec(os.path.join(ROOT, "sensei", "scripts", "blender", "gpu.py"), "gpu")
print("gpu", gpu["ensure_gpu"](bpy.context.scene))

ns = _exec(os.path.join(ENV, "scripts", "export_ue.py"), "export_ue")
b = _exec(os.path.join(ENV, "scripts", "bake_ue.py"), "bake_ue")

# the snapshot sits in renders/_jobs/: point both at the environment folder
ns["env"] = lambda: ENV
b["_env"] = lambda: ENV

print("prepare", ns["prepare"]())
print("plan", b["plan_bakes"](ns))
B = b["BAKES"]
B["isolate"] = True
B["samples"] = 8
path = os.path.join(ENV, "export", "ue", "bakes.json")
os.makedirs(os.path.dirname(path), exist_ok=True)
prev = {}
if os.path.exists(path):
    for p in json.load(open(path, encoding="utf-8"))["pairs"]:
        if p.get("files") and not p.get("error"):
            prev[p["mesh"] + "|" + p["material"]] = p

pairs = B["pairs"][START:START + COUNT]
for p in B["pairs"]:
    k = p["mesh"] + "|" + p["material"]
    if k in prev and all(os.path.exists(os.path.join(ENV, f)) for f in prev[k]["files"].values()):
        p.update(prev[k])
        B["done"].append(k)
    elif p not in pairs:
        B["done"].append(k)          # outside this job's range

t0 = time.time()
while True:
    r = b["bake_next"](1)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"pairs": [p for p in B["pairs"] if p.get("files") or p.get("error")]}, f, indent=1)
    print("BAKE", r, round(time.time() - t0), "s", flush=True)
    if r["left"] == 0:
        break
print("BAKE_DONE", round(time.time() - t0), "s")
