"""Unreal preflight (pipeline phase 9, before the pilot): does this environment's copy of the Unreal scripts handle
everything its scene exports? Why: an environment that reuses another one's scripts otherwise finds their gaps
one at a time (no sun or sky support, the other scene's comparison regions, the newest engine as default, a .gitignore
pattern that misses the project folder, a parent build needing an object-normal bake). Runs from the shell after
the export (it reads export/ue/manifest.json), no Unreal needed:

    python sensei/scripts/unreal/preflight.py environments/<id> [<Project folder name>]

Prints one line per check (OK / WARN / BLOCK) and exits 1 on any BLOCK. Fix the scripts, then rerun.
"""
import json
import os
import re
import subprocess
import sys


def main():
    env = sys.argv[1].rstrip("/\\")
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))  # the project
    envp = os.path.join(root, env) if not os.path.isabs(env) else env
    name = os.path.basename(envp)
    man = json.load(open(os.path.join(envp, "export", "ue", "manifest.json"), encoding="utf-8"))
    level = open(os.path.join(envp, "scripts", "ue", "build_level.py"), encoding="utf-8").read()
    assets = open(os.path.join(envp, "scripts", "ue", "build_assets.py"), encoding="utf-8").read()
    res = []

    def out(kind, msg):
        res.append(kind)
        print(f"{kind:5} {msg}")

    # 1. lights
    types = sorted({l["type"] for l in man["lights"] if not l.get("helper")})
    for t in types:
        handled = re.search(r'\[\s*"type"\s*\]\s*==\s*"%s"' % t, level) is not None
        out("OK" if handled else "BLOCK", f"light type {t}: {'handled' if handled else 'build_level.py has no branch for it'}")
    helpers = [l["name"] for l in man["lights"] if l.get("helper")]
    if helpers:
        keep = "keep_helpers" in level
        out("OK" if keep else "BLOCK", f"Cycles-only helper lights {helpers}: " +
            ("skipped unless listed in keep_helpers" if keep else "build_level.py doesn't skip helpers"))
    # 2. world / sky
    w = man.get("world") or {}
    if w.get("strength", 0) > 0:
        ok = "def place_sky" in level or "SkyLight" in level
        out("OK" if ok else "BLOCK", f"world (strength {w.get('strength')}): {'sky handled' if ok else 'no sky light in build_level.py'}")
    # 3. linking
    if man.get("light_links"):
        out("OK" if "_link_set" in level else "BLOCK", "Cycles light linking: " + ("carried on lighting channels" if "_link_set" in level else "not handled"))
    if any(man.get("shadow_links", {}).values()):
        ok = "shadow_links" in level
        out("OK" if ok else "BLOCK", "Cycles shadow linking: " + ("carried on lighting channels" if ok else "not handled"))
    # 4. volumes (the template's build_level.py picks them by role and size; older copies name each material)
    by_role = re.search(r'role"\)\s*==\s*"height_fog"', level) is not None
    for v in man.get("volumes", []):
        ok = by_role or v.get("material", "") in level
        out("OK" if ok else "WARN", f"volume {v.get('object', v.get('material'))}: " + (
            "handled" + (" (picked by role and size)" if by_role else "") if ok else "build_level.py doesn't name its material (fog left off)"))
    # 5. materials
    parent_keys = set(re.findall(r'"(\w+)":\s*"M_RS_', assets))
    for k in sorted({m["kind"] for m in man["materials"]}):
        out("OK" if k in parent_keys else "BLOCK", f"material kind {k}: " + ("has a parent" if k in parent_keys else "no parent in build_assets.py PARENT"))
    custom = [m["name"] for m in man["materials"] if any("no principled" in f for f in m.get("flags", []))]
    if custom:
        out("WARN", f"materials the parents can't rebuild (need an environment step, e.g. a fire_ue.py): {custom}")
    if not any("normal" in (b.get("files") or {}) for b in (json.load(open(os.path.join(envp, "export", "ue", "bakes.json"), encoding="utf-8"))["pairs"]
                                                            if os.path.exists(os.path.join(envp, "export", "ue", "bakes.json")) else [])):
        ok = "default_objnormal" in assets
        out("OK" if ok else "BLOCK", "no object-normal bake: " + ("placeholder texture for the parents present" if ok else "the parent build will fail (needs a placeholder)"))
    # 6. engine. The project comes from the argument, else scripts/ue_config.json `ue_project`, else the
    # environment's <Name>/<Name>.uproject folder.
    cfg_path = os.path.join(envp, "scripts", "ue_config.json")
    cfg = json.load(open(cfg_path, encoding="utf-8")) if os.path.exists(cfg_path) else {}
    up_path = None
    if len(sys.argv) > 2:
        up_path = os.path.join(envp, sys.argv[2], sys.argv[2] + ".uproject")
    elif cfg.get("ue_project") and not cfg["ue_project"].startswith("<"):
        up_path = cfg["ue_project"] if os.path.isabs(cfg["ue_project"]) else os.path.join(envp, cfg["ue_project"])
    else:
        projs = [d for d in os.listdir(envp) if os.path.isfile(os.path.join(envp, d, d + ".uproject"))]
        up_path = os.path.join(envp, projs[0], projs[0] + ".uproject") if projs else None
    if up_path is None or not os.path.isfile(up_path):
        out("BLOCK", "no Unreal project: set `ue_project` in scripts/ue_config.json (or keep it in <Name>/<Name>.uproject)")
    else:
        proj_dir = os.path.dirname(os.path.abspath(up_path))
        proj = os.path.basename(proj_dir)
        up = json.load(open(up_path, encoding="utf-8"))
        eng = up.get("EngineAssociation")
        shs = [open(os.path.join(envp, "scripts", "ue", f), encoding="utf-8").read() for f in os.listdir(os.path.join(envp, "scripts", "ue")) if f.endswith(".sh")]
        # pinned: the script names the engine, or takes it from env_config.py (ue_config.json / the .uproject)
        pinned = all(f"UE_{eng}" in s or "engine_root" in s for s in shs if "ue_py.py" in s)
        out("OK" if pinned else "BLOCK", f"engine {eng}: " + ("pinned in every shell script" if pinned else "some scripts call ue_py.py without UE_ROOT=UE_" + str(eng) + " (it defaults to the newest engine)"))
        # 6b. displacement (settings.md tile_displacement): Nanite tessellation must be allowed in the project
        disp = [m["name"] for m in man["materials"] if m.get("params", {}).get("disp_tex")]
        if disp:
            ini = os.path.join(proj_dir, "Config", "DefaultEngine.ini")
            txt = open(ini, encoding="utf-8", errors="replace").read() if os.path.exists(ini) else ""
            # Unreal 5.8 has only the runtime switch r.Nanite.Tessellation (default 1); r.Nanite.AllowTessellation
            # (5.4) no longer exists. Block only when the project turns tessellation off.
            off = re.search(r"^\s*r\.Nanite\.Tessellation\s*=\s*0", txt, re.M) is not None
            out("BLOCK" if off else "OK", f"displacement on {len(disp)} material(s): " +
                ("r.Nanite.Tessellation=0 in DefaultEngine.ini turns it off" if off else
                 "tessellation on; after the import run build_assets.py finish_builds (it builds the Nanite data "
                 "displacement needs) and check the relief in a close-up render"))
            out("OK" if "opaque_disp" in assets else "BLOCK", "displacement parent: " +
                ("build_assets.py maps opaque_disp" if "opaque_disp" in assets else "build_assets.py has no opaque_disp parent (copy it from sensei/templates/environment/scripts/ue/build_assets.py)"))
        # 7. git
        for sub in ("Saved", "Intermediate", "DerivedDataCache", "Binaries"):
            p = os.path.relpath(os.path.join(proj_dir, sub, "x"), root).replace("\\", "/")
            ig = subprocess.run(["git", "check-ignore", "-q", p], cwd=root).returncode == 0
            out("OK" if ig else "BLOCK", f".gitignore {proj}/{sub}: " + ("ignored" if ig else "NOT ignored (would commit caches)"))
    # 8. comparison reference
    cmp_path = os.path.join(envp, "scripts", "ue_compare.py")
    if os.path.exists(cmp_path):
        c = open(cmp_path, encoding="utf-8").read()
        m = re.search(r'REF = os.path.join\(ENV, (.+)\)', c)
        ref = os.path.join(envp, *[x.strip().strip('"') for x in m.group(1).split(",")]) if m else None
        out("OK" if ref and os.path.exists(ref) else "BLOCK", f"ue_compare.py reference: {os.path.relpath(ref, envp) if ref else '?'}" + ("" if ref and os.path.exists(ref) else " (missing)"))
    # 9. leftovers from the environment the scripts came from
    others = [d for d in os.listdir(os.path.join(root, "environments")) if d != name and os.path.isdir(os.path.join(root, "environments", d))]
    hits = []
    for dirpath, _, files in os.walk(os.path.join(envp, "scripts")):
        if "lib" in dirpath.split(os.sep):
            continue
        for f in files:
            if f.endswith((".py", ".sh")):
                t = open(os.path.join(dirpath, f), encoding="utf-8").read()
                for o in others:
                    if o in t:
                        hits.append((f, o))
    out("OK" if not hits else "WARN", "names of other environments in the scripts: " + (str(sorted(set(hits)))[:300] if hits else "none"))
    print("preflight:", "BLOCKED" if "BLOCK" in res else "passed", f"({res.count('WARN')} warnings)")
    sys.exit(1 if "BLOCK" in res else 0)


main()
