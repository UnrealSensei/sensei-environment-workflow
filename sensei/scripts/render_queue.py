"""Run a Blender render job in the background, one GPU job at a time.

Renders through the live MCP session block Blender's interface (and the agent) until they finish. For Cycles
finals and anything slow, the agent instead:

  1. saves a snapshot from the live session:   reference_compare.save_render_snapshot("final")
  2. runs this launcher in the background:     python sensei/scripts/render_queue.py <snapshot.blend> --label final \
                                                   --mode compare --engine CYCLES --samples 256
  3. reads the printed JSON result (or <env>/renders/_jobs/<label>.result.json) when it finishes.

Jobs queue on a lock file (<project>/.render.lock): only one Blender renders on the GPU at a time; a waiting job
starts when the previous one ends. A stale lock (its process no longer running) is taken over.
The Blender executable comes from .claude/blender-bootstrap.json ("blender_exe") or the newest install under
C:/Program Files/Blender Foundation.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

SENSEI = Path(__file__).resolve().parent.parent  # <project>/sensei: the workflow
ROOT = SENSEI.parent  # the project: environments/, library/, .claude/
LOCK = ROOT / ".render.lock"
JOB_SCRIPT = SENSEI / "scripts" / "blender" / "render_job.py"


def blender_exe():
    cfg = ROOT / ".claude" / "blender-bootstrap.json"
    if cfg.exists():
        exe = json.loads(cfg.read_text(encoding="utf-8")).get("blender_exe")
        if exe and Path(exe).exists():
            return exe
    base = Path("C:/Program Files/Blender Foundation")
    found = []
    for d in base.glob("Blender *"):
        m = re.match(r"Blender (\d+)\.(\d+)", d.name)
        if m and (d / "blender.exe").exists():
            found.append(((int(m[1]), int(m[2])), d / "blender.exe"))
    if not found:
        sys.exit("No Blender found; set blender_exe in .claude/blender-bootstrap.json")
    return str(max(found)[1])


def pid_alive(pid):
    if pid <= 0:
        return False
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def acquire(label, poll=5):
    announced = False
    while True:
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, json.dumps({"pid": os.getpid(), "label": label, "since": time.time()}).encode())
            os.close(fd)
            return
        except FileExistsError:
            try:
                holder = json.loads(LOCK.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                holder = {"pid": -1}
            if not pid_alive(int(holder.get("pid", -1))):
                LOCK.unlink(missing_ok=True)  # stale lock
                continue
            if not announced:
                print(f"[render_queue] waiting for GPU: job {holder.get('label')!r} is rendering", flush=True)
                announced = True
            time.sleep(poll)


def release():
    LOCK.unlink(missing_ok=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("blend", help="snapshot .blend to render (from save_render_snapshot)")
    ap.add_argument("--label", required=True)
    ap.add_argument("--mode", choices=["compare", "still", "exr"], default="compare")
    ap.add_argument("--engine", default="CYCLES")
    ap.add_argument("--samples", type=int)
    ap.add_argument("--camera", default="cam_reference")
    ap.add_argument("--ref", default="refs/reference.png")
    a = ap.parse_args()

    blend = Path(a.blend).resolve()
    if not blend.exists():
        sys.exit(f"{blend} not found")
    result_path = blend.with_name(f"{a.label}.result.json")
    log_path = blend.with_name(f"{a.label}.log")
    # --python-exit-code 1: without it `blender -b` exits 0 when the script crashes.
    cmd = [blender_exe(), "-b", str(blend), "--python-exit-code", "1", "--python", str(JOB_SCRIPT), "--",
           "--label", a.label, "--mode", a.mode, "--engine", a.engine, "--camera", a.camera, "--ref", a.ref,
           "--result", str(result_path)]
    if a.samples:
        cmd += ["--samples", str(a.samples)]

    acquire(a.label)
    try:
        # A result left by an earlier run with this label must never be read as this run's.
        result_path.unlink(missing_ok=True)
        t0 = time.time()
        with open(log_path, "w", encoding="utf-8", errors="replace") as log:
            code = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT).returncode
    finally:
        release()
    result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {"ok": False}
    result.update({"exit_code": code, "wall_seconds": round(time.time() - t0, 1), "log": str(log_path),
                   "result_file": str(result_path)})
    if not result_path.exists():
        result["errors"] = ["render job wrote no result; see the log"]
    elif code != 0 and result.get("ok"):
        result["ok"] = False
        result.setdefault("errors", []).append(f"Blender exited with code {code} after writing its result; see the log")
    print(json.dumps(result, indent=2))
    sys.exit(0 if result.get("ok") else 1)


if __name__ == "__main__":
    main()
