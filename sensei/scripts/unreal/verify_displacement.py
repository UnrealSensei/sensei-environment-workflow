"""Prove that every displacing material actually displaces in the Unreal level (project rules; displaced stone can
render flat for a whole sync cycle when its meshes have a Nanite flag and no Nanite data).

    python sensei/scripts/unreal/verify_displacement.py environments/<id> [--threshold 0.5]

For each material in export/ue/manifest.json that carries a height map (params.disp_tex):
  1. Nanite data: every mesh using it has built Nanite data (get_num_nanite_triangles() > 0), not just the flag.
  2. Range: the requested offsets fit the parent's range (M_RS_OpaqueDisp +/- DISP_MAG/2; Marso's Displaced only at
     its fixed 2 cm around 0.5, which build_assets.marso_route enforces).
  3. Relief: a temporary camera is placed 1.2 m off one instance's surface at a grazing angle, and two quick shots
     (scripts/unreal/quick_shot.py, 2-3 s each) are taken with the displacement off twice (the second measures the
     frame-to-frame noise: animated flames, Lumen) and then on (DispDepth 0, or a white Height map on Marso's parent,
     for off). The camera aims at a spot a line trace proves it can see on one of the material's instances, ~38 degrees
     off the surface. Pixels that change between the two off frames are ignored; fails when the on/off change among the
     remaining (stable) pixels is below `threshold` %.
The camera is removed and every parameter restored to the value it had before the test (not the manifest's:
a value the user set by hand in the level wins, project rule). Writes export/ue/displacement_check.json and exits 1 on a fail.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # the project
HERE = os.path.dirname(os.path.abspath(__file__))


def ue(code):
    r = subprocess.run([sys.executable, os.path.join(HERE, "ue_py.py"), "exec", code], capture_output=True, text=True)
    out = [l for l in r.stdout.splitlines() if l.startswith("RESULT ")]
    if r.returncode != 0 or not out:
        raise RuntimeError(f"Unreal call failed: {r.stdout[-800:]} {r.stderr[-400:]}")
    return json.loads(out[-1][7:])


def shot(path, cam):
    r = subprocess.run([sys.executable, os.path.join(HERE, "quick_shot.py"), path, cam],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stdout + r.stderr)


def stable_change(off1, off2, on, level=12):
    """(noise %, change %): noise = pixels that differ between two identical depth-off frames (animated flames,
    Lumen); change = pixels that differ between off and on, counted only where the two off frames agree."""
    import numpy as np
    from PIL import Image
    A, A2, B = (np.asarray(Image.open(x).convert("L"), dtype=np.int16) for x in (off1, off2, on))
    noisy = np.abs(A - A2) > level
    stable = ~noisy
    changed = (np.abs(A2 - B) > level) & stable
    return 100.0 * noisy.mean(), 100.0 * changed.sum() / max(1, stable.sum())


def diff_pct(a, b):
    from PIL import Image, ImageChops
    ia, ib = Image.open(a).convert("L"), Image.open(b).convert("L")
    d = ImageChops.difference(ia, ib).point(lambda v: 255 if v > 12 else 0)
    return 100.0 * sum(d.histogram()[255:]) / (ia.size[0] * ia.size[1])


def main():
    env = os.path.abspath(sys.argv[1])
    thr = float(sys.argv[sys.argv.index("--threshold") + 1]) if "--threshold" in sys.argv else 0.5
    man = json.load(open(os.path.join(env, "export", "ue", "manifest.json"), encoding="utf-8"))
    disp = {m["name"]: m for m in man["materials"] if m.get("params", {}).get("disp_tex")}
    report = {"materials": {}, "ok": True}
    if not disp:
        print("no displacing materials in the manifest")
        return
    import re
    root = re.search(r'^ROOT\s*=\s*"([^"]+)"', open(os.path.join(env, "scripts", "ue", "build_assets.py"), encoding="utf-8").read(), re.M).group(1)
    meshes = {n: [m["name"] for m in man["meshes"] if n in m.get("materials", [])] for n in disp}
    inst = {n: next((i["name"] for i in man["instances"] if i["mesh"] in meshes[n]), None) for n in disp}
    outdir = os.path.join(env, "renders", "ue", "disp_check")
    os.makedirs(outdir, exist_ok=True)
    for name, m in disp.items():
        p = m["params"]
        ue_name = m["ue_name"]
        info = ue(f"""
import unreal, json
mi = unreal.load_asset('{root}/Materials/Instances/{ue_name}')
par = mi.get_editor_property('parent') if mi else None
while par and isinstance(par, unreal.MaterialInstance):
    par = par.get_editor_property('parent')
nan = {{n: unreal.load_asset('{root}/Meshes/' + n).get_num_nanite_triangles() for n in {meshes[name]!r}}}
mag = par.get_editor_property('displacement_scaling').magnitude if par else 0
print('RESULT ' + json.dumps({{'mi': mi.get_path_name() if mi else None, 'parent': par.get_name() if par else None,
                              'magnitude_cm': mag, 'nanite_tris': nan}}))
""")
        r = {"parent": info["parent"], "nanite_tris": info["nanite_tris"], "fails": []}
        if not info["mi"]:
            r["fails"].append("instance not found")
        unbuilt = [n for n, t in info["nanite_tris"].items() if not t]
        if unbuilt:
            r["fails"].append(f"no Nanite data on {unbuilt} (run build_assets.py finish_builds)")
        depth, mid = float(p.get("disp_depth_cm", 0)), float(p.get("disp_mid", 0.5))
        reach = max(depth * (1 - mid), depth * mid)
        if info["parent"] == "M_RS_OpaqueDisp" and reach > info["magnitude_cm"] / 2 + 1e-6:
            r["fails"].append(f"offset {reach:.2f} cm exceeds the parent's +/-{info['magnitude_cm'] / 2:.1f} cm")
        if info["mi"] and inst[name] and not unbuilt:
            marso = info["parent"] == "M_Marso_Base_Displaced"
            labels = [i["name"] for i in man["instances"] if i["mesh"] in meshes[name]][:12]
            setup = ue(f"""
import unreal, json
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
w = unreal.EditorLevelLibrary.get_editor_world()
acts = {{a.get_actor_label(): a for a in EAS.get_all_level_actors()}}
ref = acts.get('cam_reference')
pick = None
for lab in {labels!r}:
    a = acts.get(lab)
    if a is None:
        continue
    o, e = a.get_actor_bounds(False)
    ax = min(range(3), key=lambda i: [e.x, e.y, e.z][i])              # thinnest axis = the surface normal
    n = unreal.Vector(*[1.0 if i == ax else 0.0 for i in range(3)])
    if ref and (ref.get_actor_location() - o).dot(n) < 0:
        n = n * -1.0
    u, v = [i for i in range(3) if i != ax]
    ext = [e.x, e.y, e.z]
    for fu in (0.0, -0.5, 0.5, -0.25, 0.25):
        for fv in (0.0, -0.5, 0.5, -0.25, 0.25):
            pt = [o.x, o.y, o.z]
            pt[u] += fu * ext[u]; pt[v] += fv * ext[v]; pt[ax] += [e.x, e.y, e.z][ax] * (1 if [n.x, n.y, n.z][ax] > 0 else -1)
            pt = unreal.Vector(*pt)
            tang = unreal.Vector(*[1.0 if i == v else 0.0 for i in range(3)])
            cam_loc = pt + n * 70.0 + tang * 90.0                        # ~38 degrees off the surface: grazing
            h = unreal.SystemLibrary.line_trace_single(w, cam_loc, pt - n * 5.0, unreal.TraceTypeQuery.TRACE_TYPE_QUERY1,
                                                       True, [], unreal.DrawDebugTrace.NONE, True)
            hit = [x for x in (h.to_tuple() if h else []) if isinstance(x, unreal.Actor)]
            if hit and hit[0] == a:
                pick = (cam_loc, pt, lab); break
        if pick: break
    if pick: break
if pick:
    cam = EAS.spawn_actor_from_class(unreal.CineCameraActor, pick[0], unreal.MathLibrary.find_look_at_rotation(pick[0], pick[1]))
    cam.set_actor_label('zz_disp_check_cam')
print('RESULT ' + json.dumps({{'ok': bool(pick), 'target': pick[2] if pick else None}}))
""")
            if not setup["ok"]:
                r["fails"].append("no unobstructed view of any instance found for the relief check")
            off_code = (f"mi=unreal.load_asset({info['mi'].split('.')[0]!r}); "
                        + ("MEL.set_material_instance_texture_parameter_value(mi,'Height',unreal.load_asset('/Engine/EngineResources/WhiteSquareTexture'))"
                           if marso else "MEL.set_material_instance_scalar_parameter_value(mi,'DispDepth',0.0)")
                        + "; MEL.update_material_instance(mi)")
            keep = ue(f"""
import unreal, json
MEL = unreal.MaterialEditingLibrary
mi = unreal.load_asset({info['mi'].split('.')[0]!r})
h = MEL.get_material_instance_texture_parameter_value(mi, 'Height') if {marso!r} else None
d = None if {marso!r} else MEL.get_material_instance_scalar_parameter_value(mi, 'DispDepth')
print('RESULT ' + json.dumps({{'height': h.get_path_name() if h else None, 'depth': d}}))
""")
            on_code = (f"mi=unreal.load_asset({info['mi'].split('.')[0]!r}); "
                       + (f"MEL.set_material_instance_texture_parameter_value(mi,'Height',HEIGHT)" if marso else
                          f"MEL.set_material_instance_scalar_parameter_value(mi,'DispDepth',{keep['depth']})")
                       + "; MEL.update_material_instance(mi)")
            pre = "import unreal, json\nMEL = unreal.MaterialEditingLibrary\n"
            if marso:
                pre += f"HEIGHT = unreal.load_asset({keep['height'].split('.')[0]!r})\n"
            a_path, a2_path, b_path = (os.path.join(outdir, f"{ue_name}_{k}.png") for k in ("off", "off2", "on"))
            if setup["ok"]:
                try:
                    ue(pre + off_code + "\nprint('RESULT {}')")
                    shot(a_path, "zz_disp_check_cam")
                    shot(a2_path, "zz_disp_check_cam")       # same state again: frame-to-frame noise (flames, Lumen)
                finally:
                    ue(pre + on_code + "\nprint('RESULT {}')")
                shot(b_path, "zz_disp_check_cam")
            ue("import unreal\nEAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)\n"
               "[EAS.destroy_actor(a) for a in EAS.get_all_level_actors() if a.get_actor_label() == 'zz_disp_check_cam']\n"
               "print('RESULT {}')")
            if setup["ok"]:
                noise, pct = stable_change(a_path, a2_path, b_path)
                r.update(target=setup["target"], noise_pct=round(noise, 2), relief_changed_pct=round(pct, 2),
                         shots=[os.path.relpath(x, env) for x in (a_path, a2_path, b_path)])
                if noise > 50:
                    r["fails"].append(f"{noise:.0f} % of the frame changes by itself: pick another camera")
                elif pct < thr:
                    r["fails"].append(f"relief changed {pct:.2f} % of the stable pixels (< {thr} %; {noise:.2f} % of "
                                      f"the frame was noise and ignored): displacement not rendering")
        r["ok"] = not r["fails"]
        report["ok"] &= r["ok"]
        report["materials"][name] = r
        print(("OK   " if r["ok"] else "FAIL ") + name, json.dumps({k: v for k, v in r.items() if k not in ("ok",)}))
    json.dump(report, open(os.path.join(env, "export", "ue", "displacement_check.json"), "w", encoding="utf-8"), indent=1)
    sys.exit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
