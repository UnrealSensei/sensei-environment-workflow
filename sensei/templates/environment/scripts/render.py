"""Standalone render launcher for this environment (no project folder needed when scripts/lib/ holds the snapshot).

    python scripts/render.py                       # final still from cam_reference, Cycles 512, newest blend
    python scripts/render.py --mode compare        # reference | render side-by-side + overlay in renders/compare/
    python scripts/render.py --samples 128 --label test --blend blend/<env-id>_v004.blend

Runs Blender headless on the GPU through render_job.py and prints its JSON result. render_job.py (with gpu.py and
reference_compare.py beside it) is taken from this environment's scripts/lib/ snapshot when there is one, else from
the workflow's sensei/scripts/blender/. Blender is found from the BLENDER_EXE environment variable, then the newest
"C:/Program Files/Blender Foundation/Blender X.Y/blender.exe", then `blender` on PATH.
The label's old result file is deleted first and Blender runs with --python-exit-code 1, so a crash or a leftover
file never reads as a pass.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ENV = Path(__file__).resolve().parent.parent


def blender_exe():
    exe = os.environ.get("BLENDER_EXE")
    if exe and Path(exe).exists():
        return exe
    found = []
    for d in Path("C:/Program Files/Blender Foundation").glob("Blender *"):
        m = re.match(r"Blender (\d+)\.(\d+)", d.name)
        if m and (d / "blender.exe").exists():
            found.append(((int(m[1]), int(m[2])), d / "blender.exe"))
    if found:
        return str(max(found)[1])
    exe = shutil.which("blender")
    if exe:
        return exe
    sys.exit("Blender not found: set BLENDER_EXE")


def render_job():
    for p in (ENV / "scripts" / "lib" / "render_job.py", ENV.parent.parent / "sensei" / "scripts" / "blender" / "render_job.py"):
        if p.exists():
            return p
    sys.exit("render_job.py not found: copy sensei/scripts/blender/{render_job,gpu,reference_compare}.py into scripts/lib/")


def newest_blend():
    files = sorted(ENV.glob("blend/*_v[0-9][0-9][0-9].blend"))
    if not files:
        sys.exit("no blend/<env-id>_v###.blend found")
    return files[-1]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--blend", help="defaults to the newest blend/<env-id>_v###.blend")
    ap.add_argument("--mode", choices=["still", "compare"], default="still")
    ap.add_argument("--label")
    ap.add_argument("--engine", default="CYCLES")
    ap.add_argument("--samples", type=int, default=512)
    ap.add_argument("--camera", default="cam_reference")
    a = ap.parse_args()
    blend = Path(a.blend).resolve() if a.blend else newest_blend()
    label = a.label or (f"{ENV.name}_{a.camera}_{blend.stem.rsplit('_', 1)[-1]}" if a.mode == "still" else "final")
    jobs = ENV / "renders" / "_jobs"
    jobs.mkdir(parents=True, exist_ok=True)
    result = jobs / f"{label}.result.json"
    result.unlink(missing_ok=True)  # an earlier run's result must never be read as this run's
    # --python-exit-code 1: without it `blender -b` exits 0 when the script crashes.
    cmd = [blender_exe(), "-b", str(blend), "--python-exit-code", "1",
           "--python", str(render_job()), "--",
           "--label", label, "--mode", a.mode, "--engine", a.engine, "--camera", a.camera,
           "--ref", "refs/reference.png", "--samples", str(a.samples), "--result", str(result)]
    with open(jobs / f"{label}.log", "w", encoding="utf-8", errors="replace") as log:
        code = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT).returncode
    if not result.exists():
        print(f"no result (exit {code}); see {jobs / (label + '.log')}")
        sys.exit(code or 1)
    text = result.read_text(encoding="utf-8")
    print(text)
    sys.exit(code or (0 if json.loads(text).get("ok") is True else 1))


if __name__ == "__main__":
    main()
