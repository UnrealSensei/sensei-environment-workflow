"""Defer Unreal's mesh distance-field builds during a bulk import (pipeline phase 9). Runs from the shell, not in
Unreal: it edits the project's Config/DefaultEngine.ini.

    python sensei/scripts/unreal/heavy_builds.py <path/to/Project.uproject or its folder> defer     # before the bulk import
    python sensei/scripts/unreal/heavy_builds.py <...> restore                                    # after finish_builds
    python sensei/scripts/unreal/heavy_builds.py <...> status

Why: with r.GenerateMeshDistanceFields on, every imported mesh also builds a distance field (used by Lumen's
software tracing), which on dense generated meshes (~250k faces) is a large part of the import, and is built again
for every reimport. Deferring builds each one once, after the meshes have settled.

The setting is read only when the editor starts: save, close and reopen the editor after each change (the script
says so). While deferred, Lumen in the editor viewport looks flatter; that's expected and goes away after restore.
Nanite is deferred per mesh instead (build_assets.py `meshes ... defer`, then `finish_builds`).
Ray-tracing data isn't part of the import (Unreal builds it at runtime), so it needs no deferring.
"""
import os
import re
import sys

KEY = "r.GenerateMeshDistanceFields"
SECTION = "[/Script/Engine.RendererSettings]"


def ini_path(arg):
    d = arg if os.path.isdir(arg) else os.path.dirname(arg)
    p = os.path.join(d, "Config", "DefaultEngine.ini")
    if not os.path.exists(p):
        sys.exit(f"no Config/DefaultEngine.ini under {d}")
    return p


def read(p):
    return open(p, encoding="utf-8").read()


def current(text):
    m = re.search(rf"^{re.escape(KEY)}\s*=\s*(\w+)", text, re.M)
    return m.group(1) if m else None


def set_value(text, value):
    if current(text) is not None:
        return re.sub(rf"^{re.escape(KEY)}\s*=\s*\w+", f"{KEY}={value}", text, flags=re.M)
    if SECTION in text:
        return text.replace(SECTION, f"{SECTION}\n{KEY}={value}", 1)
    return text.rstrip() + f"\n\n{SECTION}\n{KEY}={value}\n"


def main(argv):
    if len(argv) < 3 or argv[2] not in ("defer", "restore", "status"):
        print(__doc__)
        return 1
    p = ini_path(argv[1])
    text = read(p)
    if argv[2] == "status":
        print(f"{KEY} = {current(text)}  ({p})")
        return 0
    value = "False" if argv[2] == "defer" else "True"
    if current(text) == value:
        print(f"{KEY} already {value}; nothing to do")
        return 0
    open(p, "w", encoding="utf-8").write(set_value(text, value))
    print(f"{KEY} -> {value} in {p}")
    print("Restart the Unreal editor (save, close, reopen) for this to take effect.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
