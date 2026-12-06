"""Sequential job queue for the Marso Blender add-on (which runs one job at a time and holds one image).
Runs inside Blender (Blender MCP). A persistent bpy timer starts each queued step when the previous job ends, so
a whole batch (all prop images, then all 3D jobs, then all retextures) runs unattended while the agent models.

  enqueue(item_id, steps, save_image_to=None)   steps = [(command, params), ...] run in order
  start(log_path)                               start the timer; state is mirrored to log_path (JSON)
  status()                                      {"running": ..., "done": [...], "pending": [...], "failed": [...]}

Each step is a Marso bridge command (bridge.commands.execute). A step that returns a job_id is followed until the
job ends; the next step starts only after it succeeds. A failed step fails the item (its later steps are skipped)
and the queue moves on. Never resubmits. save_image_to copies the generated image (result.image_path) into the
environment, e.g. refs/props/<id>.png. Results (job ids, result payloads, timings) are kept per item.

    ns = {"__name__": "marso_queue"}
    exec(open(r"<project>/sensei/scripts/blender/marso_queue.py", encoding="utf-8").read(), ns)
    ns["enqueue"]("lamp_img", [("generate_image", {"prompt": "...", "replace": True})], save_image_to=r"...\\lamp.png")
    ns["start"](r"<env>\\log\\marso_queue.json")
"""
import importlib
import json
import os
import shutil
import time

import bpy

KEY = "marso_queue_state"


def _bridge():
    for name in bpy.context.preferences.addons.keys():
        if name.endswith("marso"):
            return importlib.import_module(name + ".bridge.commands")
    raise RuntimeError("Marso add-on not enabled")


def _state():
    ns = bpy.app.driver_namespace
    if KEY not in ns:
        ns[KEY] = {"items": [], "current": None, "log_path": None, "timer": False}
    return ns[KEY]


def _save(st):
    if st.get("log_path"):
        os.makedirs(os.path.dirname(st["log_path"]), exist_ok=True)
        with open(st["log_path"], "w", encoding="utf-8") as f:
            json.dump({"items": st["items"]}, f, indent=1, default=str)


def enqueue(item_id, steps, save_image_to=None):
    st = _state()
    st["items"].append({"id": item_id, "steps": [list(s) for s in steps], "step": 0, "status": "pending",
                        "save_image_to": save_image_to, "jobs": [], "results": [], "error": None,
                        "queued_at": time.time(), "started_at": None, "finished_at": None})
    _save(st)
    return len(st["items"])


def status():
    st = _state()
    by = lambda s: [i["id"] for i in st["items"] if i["status"] == s]
    return {"running": by("running"), "pending": by("pending"), "done": by("done"), "failed": by("failed"),
            "timer": bpy.app.timers.is_registered(_tick)}


def _start_step(item):
    b = _bridge()
    cmd, params = item["steps"][item["step"]]
    r = b.execute(cmd, params or {})
    if isinstance(r, dict) and r.get("job_id"):
        item["jobs"].append(r["job_id"])
        item["current_job"] = r["job_id"]
    else:
        item["current_job"] = None
        item["results"].append(r)
        item["step"] += 1


def _finish_item(item, ok, err=None):
    item["status"] = "done" if ok else "failed"
    item["error"] = err
    item["finished_at"] = time.time()
    if ok and item.get("save_image_to"):
        for r in reversed(item["results"]):
            p = (r or {}).get("image_path") if isinstance(r, dict) else None
            if p and os.path.exists(p):
                os.makedirs(os.path.dirname(item["save_image_to"]), exist_ok=True)
                shutil.copyfile(p, item["save_image_to"])
                break


def _tick():
    st = _state()
    try:
        b = _bridge()
        item = next((i for i in st["items"] if i["status"] == "running"), None)
        if item is None:
            item = next((i for i in st["items"] if i["status"] == "pending"), None)
            if item is None:
                return 15.0
            item["status"] = "running"
            item["started_at"] = time.time()
            _start_step(item)
        elif item.get("current_job"):
            j = b.execute("get_job", {"job_id": item["current_job"]})
            s = j.get("status")
            if s in ("succeeded", "failed", "cancelled", "error"):
                item["results"].append(j.get("result"))
                item["current_job"] = None
                if s != "succeeded":
                    _finish_item(item, False, j.get("error") or s)
                    _save(st)
                    return 5.0
                item["step"] += 1
            else:
                item["progress"] = [j.get("progress"), j.get("message")]
                _save(st)
                return 10.0
        if item["status"] == "running" and not item.get("current_job"):
            if item["step"] >= len(item["steps"]):
                _finish_item(item, True)
            else:
                _start_step(item)
    except Exception as e:  # keep the timer alive; record the error on the running item
        item = next((i for i in st["items"] if i["status"] == "running"), None)
        if item is not None:
            _finish_item(item, False, repr(e))
    _save(st)
    return 5.0


def start(log_path=None):
    st = _state()
    if log_path:
        st["log_path"] = log_path
    if not bpy.app.timers.is_registered(_tick):
        bpy.app.timers.register(_tick, first_interval=1.0, persistent=True)
    return status()


def stop():
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    return status()
