"""Check that each environment's log.md starts with a Current state block a new session can actually read.

    python sensei/scripts/check_state.py                 # every environment
    python sensei/scripts/check_state.py <env-id>        # one or more by name
    python sensei/scripts/check_state.py --cap 4000 ...  # a different size cap in bytes

Why (see sensei/pipeline/lessons.md): a short state note, kept current, is what a session reads first, and what survives
when a long conversation is compacted. A block that is only ever added to grows past what a session can read (one
reached 354 KB).

Checks, per environment:
  * the log has a "## Current state" block;
  * the block is under the cap (default 3,000 bytes): replace it at each checkpoint, never add to it;
  * its "Latest Blender file" line names the newest blend/<env>_v###.blend on disk.
Prints one JSON line per environment and exits 1 if any check fails.
"""
import argparse
import json
import re
import sys
from pathlib import Path

SENSEI = Path(__file__).resolve().parent.parent  # <project>/sensei: the workflow
ROOT = SENSEI.parent  # the project: environments/, library/, .claude/
ENVS = ROOT / "environments"
CAP = 3000


def state_block(text):
    m = re.search(r"^## Current state.*?(?=^## |\Z)", text, re.M | re.S)
    return m.group(0) if m else None


def newest_blend(env_dir):
    files = sorted((env_dir / "blend").glob(f"{env_dir.name}_v[0-9][0-9][0-9].blend"))
    return files[-1].name if files else None


def named_blend(block, env):
    line = next((l for l in block.splitlines() if "latest blender file" in l.lower()), block)
    found = re.findall(re.escape(env) + r"_v\d{3}\.blend", line)
    return max(found) if found else None


def check(env_dir, cap):
    log = env_dir / "log.md"
    out = {"environment": env_dir.name, "ok": True, "problems": []}
    if not log.exists():
        out.update(ok=False, problems=["no log.md"])
        return out
    block = state_block(log.read_text(encoding="utf-8"))
    if block is None:
        out.update(ok=False, problems=["log.md has no '## Current state' block"])
        return out
    size = len(block.encode("utf-8"))
    out["state_bytes"] = size
    if size > cap:
        out["problems"].append(f"Current state is {size:,} bytes, over the {cap:,}-byte cap: rewrite it from the "
                               f"files (phase, latest .blend, Unreal, locks, open, next step) and move the rest into "
                               f"the dated entries")
    newest, named = newest_blend(env_dir), named_blend(block, env_dir.name)
    out.update(newest_blend=newest, named_blend=named)
    if newest and named != newest:
        out["problems"].append(f"Current state names {named or 'no .blend'}, but the newest on disk is {newest}")
    out["ok"] = not out["problems"]
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("envs", nargs="*", help="environment folder names (default: all)")
    ap.add_argument("--cap", type=int, default=CAP, help=f"size cap in bytes (default {CAP})")
    a = ap.parse_args()
    dirs = [ENVS / e for e in a.envs] if a.envs else sorted(d for d in ENVS.iterdir() if d.is_dir())
    missing = [d.name for d in dirs if not d.is_dir()]
    if missing:
        sys.exit(f"no environment folder: {', '.join(missing)}")
    results = [check(d, a.cap) for d in dirs]
    for r in results:
        print(json.dumps(r, ensure_ascii=False))
    sys.exit(0 if all(r["ok"] for r in results) else 1)


if __name__ == "__main__":
    main()
