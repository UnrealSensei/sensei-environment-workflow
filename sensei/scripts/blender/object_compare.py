"""Per-object reference check. Runs inside Blender (Blender MCP `execute_blender_code`).

Whole-frame averages and single patches can agree with the reference while an object still looks wrong:
errors cancel out (dark curtains + warm walls), or the one patch sits in shadow. This module compares
**whole objects**: it renders an object-ID mask from `cam_reference`, lays the same mask over the
reference (the camera is matched to it, so the outlines line up within a few pixels), and compares the
colour and brightness range of every object group in both images.

  compare_objects(label, render_path=None, groups=None, erode_px=None)
      label        output prefix in renders/compare/
      render_path  an existing render from cam_reference (e.g. "renders/compare/final_render.png");
                   None renders a fresh EEVEE one through reference_compare.compare_to_reference
      groups       {group: [object-name prefixes]}; None loads scripts/object_groups.json from the
                   environment, else one group per object (name minus _v##/_i## suffixes)
      erode_px     mask erosion so slightly-off edges don't mix in the background (default ~0.4 % of width)
    Writes renders/compare/<label>_objects.json, <label>_objects.md (table with an empty "Read" column
    the agent fills in by looking at the crops) and <label>_objects_sheet.webp (reference | scene crops per
    group, worst first), plus <label>_idmask.png.

Flags per group (CIE Lab, D65, means over the eroded mask):
  differs  dE > 10, or |dL| of the 10th/50th/90th lightness percentile > 15, or |dChroma| > 10
  check    dE > 5, or a percentile |dL| > 8, or |dChroma| > 5
(Percentiles are noisy on objects that mix light and dark parts, so they carry wider limits.)
Many neutral objects (whites, greys) shifting the same way at once points at the light or the grade,
not at each material: fix it there (lighting.md), don't tint the materials one by one.
  ok       otherwise
A flag is a finding, not a verdict: the written "Read" line decides (the mask can be off where the
shapes differ). An `ok` never overrides what the side-by-side visibly shows.

Usage through the MCP:
    ns = {"__name__": "object_compare"}
    exec(open(r"<project>/sensei/scripts/blender/object_compare.py", encoding="utf-8").read(), ns)
    result = ns["compare_objects"]("objects_001", render_path="renders/compare/final_render.png")
"""
import json
import os
import re

import bpy
import numpy as np

CAMERA_NAME = "cam_reference"
MIN_COVER = 0.9  # share of visible pixels the ID mask must decode
TOL = 0.06   # ID colour match tolerance (raise when Workbench shading shifts flat colours, e.g. on large scenes)
_HERE = globals().get("__file__")


def _rc():
    """Load reference_compare.py from next to this file (or the project's scripts/blender)."""
    ns = globals().get("_RC")
    if ns:
        return ns
    cands = [os.path.join(os.path.dirname(_HERE), "reference_compare.py")] if _HERE else []
    if bpy.data.filepath:
        d = os.path.dirname(bpy.data.filepath)
        for _ in range(5):
            cands.append(os.path.join(d, "sensei", "scripts", "blender", "reference_compare.py"))
            cands.append(os.path.join(d, "scripts", "lib", "reference_compare.py"))
            d = os.path.dirname(d)
    for p in cands:
        if os.path.exists(p):
            ns = {"__name__": "reference_compare", "__file__": p}
            exec(compile(open(p, encoding="utf-8").read(), p, "exec"), ns)
            globals()["_RC"] = ns
            return ns
    raise FileNotFoundError("reference_compare.py not found")


# ---------------------------------------------------------------- groups

def _base_name(name):
    return re.sub(r"(_v\d+)?(_i\d+)?(\.\d+)?$", "", name)


def load_groups():
    path = _rc()["resolve"](os.path.join("scripts", "object_groups.json"))
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return None


def _visible_meshes():
    scene = bpy.context.scene
    deps = bpy.context.evaluated_depsgraph_get()
    obs = []
    for inst in deps.object_instances:
        o = inst.object.original
        if o.type in {"MESH", "CURVE", "SURFACE", "META", "FONT"} and o.visible_get() and not o.hide_render \
                and not _volume_only(o):
            obs.append(o)
    return list(dict.fromkeys(obs))


def _volume_only(o):
    """Volume containers (haze, steam boxes) render as solid boxes in Workbench and would cover the ID mask."""
    mats = [s.material for s in o.material_slots if s.material]
    if not mats:
        return False
    for m in mats:
        if not m.use_nodes:
            return False
        out = next((n for n in m.node_tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
        if out is None or out.inputs["Surface"].is_linked or not out.inputs["Volume"].is_linked:
            return False
    return True


def _assign(objs, groups):
    """object -> group name (first matching prefix, longest prefix wins)."""
    out = {}
    if groups is None:
        for o in objs:
            out[o] = _base_name(o.name)
        return out
    prefixes = sorted(((p, g) for g, ps in groups.items() for p in ps), key=lambda t: -len(t[0]))
    for o in objs:
        for p, g in prefixes:
            if o.name.startswith(p):
                out[o] = g
                break
    return out


# ---------------------------------------------------------------- ID mask (Workbench, flat object colours)

def _palette(n):
    """n distinct colours on a coarse grid, far apart after sRGB encoding."""
    steps = [0.0, 0.25, 0.5, 0.75, 1.0]
    cols = [(r, g, b) for r in steps for g in steps for b in steps if (r, g, b) != (0.0, 0.0, 0.0)]
    rng = np.random.default_rng(7)
    rng.shuffle(cols)
    if n > len(cols):
        raise ValueError(f"too many groups ({n}); max {len(cols)}")
    return cols[:n]


def _srgb_encode(x):
    x = np.asarray(x, dtype=np.float64)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(np.clip(x, 0, None), 1 / 2.4) - 0.055)


def render_id_mask(path, groups=None):
    """Render a flat-colour ID mask from cam_reference. Returns (label array HxW of group index or -1,
    list of group names). Restores every scene setting it touches."""
    scene = bpy.context.scene
    cam = bpy.data.objects.get(CAMERA_NAME)
    if cam is None:
        raise ValueError("cam_reference not found")
    objs = _visible_meshes()
    amap = _assign(objs, groups)
    names = sorted(set(amap.values()))
    pal = dict(zip(names, _palette(len(names))))

    sh = scene.display.shading
    vs = scene.view_settings
    prev = {
        "engine": scene.render.engine, "camera": scene.camera, "filepath": scene.render.filepath,
        "fmt": scene.render.image_settings.file_format, "mode": scene.render.image_settings.color_mode,
        "film": scene.render.film_transparent, "aa": scene.display.render_aa,
        "light": sh.light, "color_type": sh.color_type, "shadows": sh.show_shadows, "cavity": sh.show_cavity,
        "outline": sh.show_object_outline, "xray": sh.show_xray, "spec": sh.show_specular_highlight,
        "dof": sh.use_dof, "vt": vs.view_transform, "look": vs.look, "exp": vs.exposure, "gamma": vs.gamma,
        "curve": vs.use_curve_mapping, "colors": {o.name: tuple(o.color) for o in objs},
        "wb": getattr(vs, "use_white_balance", None),
    }
    vols = [o for o in scene.objects if o.type == "MESH" and not o.hide_render and _volume_only(o)]
    try:
        for o in vols:
            o.hide_render = True
        for o in objs:
            g = amap.get(o)
            o.color = (*pal[g], 1.0) if g else (0.0, 0.0, 0.0, 1.0)
        scene.render.engine = "BLENDER_WORKBENCH"
        scene.camera = cam
        scene.render.film_transparent = True
        scene.display.render_aa = "OFF"
        sh.light, sh.color_type = "FLAT", "OBJECT"
        sh.show_shadows = sh.show_cavity = sh.show_object_outline = sh.show_xray = False
        sh.show_specular_highlight = False
        sh.use_dof = False
        vs.view_transform, vs.look, vs.exposure, vs.gamma, vs.use_curve_mapping = "Standard", "None", 0.0, 1.0, False
        if prev["wb"] is not None:
            vs.use_white_balance = False  # white balance would tint the ID colours
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGBA"
        scene.render.filepath = path
        bpy.ops.render.render(write_still=True)
    finally:
        for o in vols:
            o.hide_render = False
        for o in objs:
            if o.name in prev["colors"]:
                o.color = prev["colors"][o.name]
        scene.render.engine = prev["engine"]
        scene.camera = prev["camera"]
        scene.render.filepath = prev["filepath"]
        scene.render.image_settings.file_format = prev["fmt"]
        scene.render.image_settings.color_mode = prev["mode"]
        scene.render.film_transparent = prev["film"]
        scene.display.render_aa = prev["aa"]
        sh.light, sh.color_type = prev["light"], prev["color_type"]
        sh.show_shadows, sh.show_cavity = prev["shadows"], prev["cavity"]
        sh.show_object_outline, sh.show_xray = prev["outline"], prev["xray"]
        sh.show_specular_highlight, sh.use_dof = prev["spec"], prev["dof"]
        vs.view_transform, vs.look, vs.exposure = prev["vt"], prev["look"], prev["exp"]
        vs.gamma, vs.use_curve_mapping = prev["gamma"], prev["curve"]
        if prev["wb"] is not None:
            vs.use_white_balance = prev["wb"]

    img = bpy.data.images.load(path, check_existing=False)
    px = _rc()["_pixels"](img)
    bpy.data.images.remove(img)
    rgb, alpha = px[..., :3], px[..., 3]
    enc = np.array([_srgb_encode(pal[n]) for n in names])
    lin = np.array([pal[n] for n in names])
    # match against both encodings (the PNG may or may not have the display transform applied)
    best, bestd = np.full(alpha.shape, -1), np.full(alpha.shape, 1e9)
    for table in (enc, lin):
        d = np.linalg.norm(rgb[..., None, :] - table[None, None, :, :], axis=-1)
        idx, dist = d.argmin(-1), d.min(-1)
        better = dist < bestd
        best[better], bestd[better] = idx[better], dist[better]
    best[(bestd > TOL) | (alpha < 0.5)] = -1
    covered = float((best >= 0).sum()) / max(1, float((alpha >= 0.5).sum()))
    if covered < MIN_COVER:
        raise RuntimeError(f"ID mask decoded only {covered:.0%} of the visible pixels; check {path} "
                           "(a view setting may be tinting the flat colours)")
    return best, names


# ---------------------------------------------------------------- colour maths

def _to_lab(srgb):
    c = np.clip(srgb, 0, 1)
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = lin @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    L = 116 * f[..., 1] - 16
    a = 500 * (f[..., 0] - f[..., 1])
    b = 200 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], -1)


def _erode(mask, r):
    m = mask.copy()
    for _ in range(r):
        n = m.copy()
        n[1:, :] &= m[:-1, :]
        n[:-1, :] &= m[1:, :]
        n[:, 1:] &= m[:, :-1]
        n[:, :-1] &= m[:, 1:]
        m = n
    return m


def _stats(lab, srgb):
    L = lab[:, 0]
    chroma = np.hypot(lab[:, 1], lab[:, 2])
    mean = lab.mean(0)
    hue = float(np.degrees(np.arctan2(mean[2], mean[1])) % 360)
    return {"L": round(float(mean[0]), 1), "a": round(float(mean[1]), 1), "b": round(float(mean[2]), 1),
            "chroma": round(float(np.hypot(mean[1], mean[2])), 1), "hue": round(hue, 0),
            "L_p10": round(float(np.percentile(L, 10)), 1), "L_p50": round(float(np.percentile(L, 50)), 1),
            "L_p90": round(float(np.percentile(L, 90)), 1),
            "chroma_mean": round(float(chroma.mean()), 1),
            "rgb": [int(v) for v in np.round(srgb.mean(0) * 255)]}


def _flag(r, s):
    dE = float(np.linalg.norm(np.array([s["L"] - r["L"], s["a"] - r["a"], s["b"] - r["b"]])))
    deltas = {"dE": round(dE, 1), "dL": round(s["L"] - r["L"], 1),
              "dL_p10": round(s["L_p10"] - r["L_p10"], 1), "dL_p50": round(s["L_p50"] - r["L_p50"], 1),
              "dL_p90": round(s["L_p90"] - r["L_p90"], 1), "dChroma": round(s["chroma"] - r["chroma"], 1),
              "dHue": round(((s["hue"] - r["hue"] + 180) % 360) - 180, 0)}
    spread = max(abs(deltas[k]) for k in ("dL_p10", "dL_p50", "dL_p90"))
    chroma = abs(deltas["dChroma"])
    if dE > 10 or spread > 15 or chroma > 10:
        flag = "differs"
    elif dE > 5 or spread > 8 or chroma > 5:
        flag = "check"
    else:
        flag = "ok"
    return deltas, flag


# ---------------------------------------------------------------- sheet

def _resize_nn(arr, h):
    H, W = arr.shape[:2]
    w = max(1, round(W * h / H))
    yi = (np.arange(h) * H / h).astype(int)
    xi = (np.arange(w) * W / w).astype(int)
    return arr[yi][:, xi]


def _sheet(rows, ref, ren, labels, path, row_h=220, gap=6):
    tiles = []
    for gi in rows:
        m = labels == gi
        ys, xs = np.nonzero(m)
        if len(ys) == 0:
            continue
        pad = 12
        y0, y1 = max(0, ys.min() - pad), min(m.shape[0], ys.max() + pad + 1)
        x0, x1 = max(0, xs.min() - pad), min(m.shape[1], xs.max() + pad + 1)
        a = ref[y0:y1, x0:x1].copy()
        b = ren[y0:y1, x0:x1].copy()
        # dim pixels outside the group so it's clear what was measured
        out = ~m[y0:y1, x0:x1]
        a[out, :3] *= 0.35
        b[out, :3] *= 0.35
        a, b = _resize_nn(a, row_h), _resize_nn(b, row_h)
        t = np.zeros((row_h, a.shape[1] + b.shape[1] + gap, 4), np.float32)
        t[..., 3] = 1
        t[:, :a.shape[1]] = a
        t[:, a.shape[1] + gap:] = b
        tiles.append(t)
    if not tiles:
        return None
    width = min(max(t.shape[1] for t in tiles), 2400)
    tiles = [t if t.shape[1] <= width else _resize_nn(t, round(row_h * width / t.shape[1]))[:, :width] for t in tiles]
    H = sum(t.shape[0] for t in tiles) + gap * (len(tiles) - 1)
    sheet = np.zeros((H, width, 4), np.float32)
    sheet[..., 3] = 1
    y = H
    for t in tiles:  # Blender images are bottom-up: write first tile at the top
        y -= t.shape[0]
        sheet[y:y + t.shape[0], :t.shape[1]] = t
        y -= gap
    return _rc()["_save"](sheet, path)


# ---------------------------------------------------------------- main

def compare_objects(label, render_path=None, groups=None, ref_path="refs/reference.png", out_dir="renders/compare",
                    erode_px=None, min_pixels=400):
    rc = _rc()
    out = rc["resolve"](out_dir)
    os.makedirs(out, exist_ok=True)
    if groups is None:
        groups = load_groups()
    if render_path is None:
        render_path = rc["compare_to_reference"](label, ref_path=ref_path, engine="BLENDER_EEVEE")["render"]
    render_path = rc["resolve"](render_path)

    labels, names = render_id_mask(os.path.join(out, f"{label}_idmask.png"), groups)
    H, W = labels.shape
    rimg = bpy.data.images.load(render_path, check_existing=False)
    if tuple(rimg.size) != (W, H):
        rimg.scale(W, H)
    ref = bpy.data.images.load(rc["resolve"](ref_path), check_existing=False)
    ref.scale(W, H)
    a, b = rc["_pixels"](ref), rc["_pixels"](rimg)
    bpy.data.images.remove(ref)
    bpy.data.images.remove(rimg)
    a[..., 3] = b[..., 3] = 1
    r = erode_px if erode_px is not None else max(2, round(W * 0.004))

    results = []
    for gi, name in enumerate(names):
        m = _erode(labels == gi, r)
        n = int(m.sum())
        if n < min_pixels:
            continue
        ra, rb = a[m][:, :3], b[m][:, :3]
        sr, ss = _stats(_to_lab(ra), ra), _stats(_to_lab(rb), rb)
        deltas, flag = _flag(sr, ss)
        results.append({"group": name, "pixels": n, "share": round(n / (W * H) * 100, 2), "flag": flag,
                        "reference": sr, "scene": ss, **deltas, "_gi": gi})
    order = {"differs": 0, "check": 1, "ok": 2}
    results.sort(key=lambda d: (order[d["flag"]], -d["dE"]))

    sheet = _sheet([d["_gi"] for d in results], a, b, labels, os.path.join(out, f"{label}_objects_sheet{rc.get('REVIEW_EXT', '.png')}"))
    for d in results:
        d.pop("_gi")
    report = {"label": label, "render": render_path, "erode_px": r, "groups": results,
              "sheet": sheet, "order": "sheet rows follow the group order below (worst first)"}
    with open(os.path.join(out, f"{label}_objects.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)

    lines = [f"# Per-object check `{label}`", "",
             f"Render: `{os.path.relpath(render_path, rc['env_root']())}`. Sheet: `{os.path.basename(sheet)}` "
             "(rows in table order; reference left, scene right; dimmed = outside the measured mask).", "",
             "| Group | Flag | ΔE | ΔL p10/p50/p90 | ΔChroma | ΔHue | Ref RGB | Scene RGB | Read (reference → ours) |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for d in results:
        lines.append(f"| {d['group']} | {d['flag']} | {d['dE']} | {d['dL_p10']} / {d['dL_p50']} / {d['dL_p90']} | "
                     f"{d['dChroma']} | {d['dHue']} | {tuple(d['reference']['rgb'])} | {tuple(d['scene']['rgb'])} | |")
    with open(os.path.join(out, f"{label}_objects.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    summary = [{k: d[k] for k in ("group", "flag", "dE", "dL_p10", "dL_p50", "dL_p90", "dChroma", "dHue")}
               | {"ref_rgb": d["reference"]["rgb"], "scene_rgb": d["scene"]["rgb"]} for d in results]
    return {"label": label, "groups": summary, "sheet": sheet,
            "report_md": os.path.join(out, f"{label}_objects.md"),
            "unassigned_note": "objects matching no group prefix are left out; check the idmask"}
