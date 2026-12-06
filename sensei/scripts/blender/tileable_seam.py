"""Seams of tileable textures: a check for the band a tiling step can leave, and a local way to make a swatch repeat.

Why: Marso `image_material` with `make_tileable` can return albedo maps with a blurred grey-blue strip, 70 to
170 px wide, along the tile's edges (seen on oak, plaster, flagstones). On a wall it shows as a pale band every
repeat. A render shows it before the numbers do, so the check runs on every tileable.

Works in plain Python (numpy + Pillow) and inside Blender (numpy; images through bpy):

    report = seam_report(path_or_array)          # {"pass": bool, "rows": {...}, "cols": {...}, "why": [...]}
    make_seamless(src_png, dst_png, overlap=0.1) # a tile that repeats, cut from the swatch; returns the size factor
    match_edges(src_png, dst_png)                # a swatch whose layout already repeats: only the tone step is removed
    level_edges(src_png, dst_png)                # a plain tile with a darker or paler band along its edges: levelled

`make_seamless` keeps the swatch's own pixels: the tile is the swatch less an overlap strip on two sides, and inside
that strip a minimum-error cut (as in image quilting) decides, pixel by pixel, which side's pixels are kept, with a
few pixels of feather across the cut. Nothing is blurred or invented. The tile shows (1 - overlap) of the swatch's
width, so **its physical size is the swatch's times that factor**: change the repeat with it. The result goes to
`image_material` with `tiling_mode: "already_tiled"`.

`match_edges` is for a swatch generated on a drawn layout that repeats (a layout image whose stones wrap): the stones
already meet across the edges, but each side of a wrapped stone was painted on its own, so the tone steps there. The
step is measured along each edge and taken out with a ramp that fades into the tile. The tile keeps the swatch's
full size.
"""
import numpy as np

EDGE_PX = 16          # the band at each edge that is compared with the tile's middle (at 2048 px; scaled with size)
# Calibrated on eleven tileables of one environment: the ones with a visible band read z 7.8 to 39.6 (ashlar, flagstone,
# soil, plaster, oak), the clean ones at most 4.2. A soft edge alone (55 to 60 % of the middle's detail: cobble,
# fieldstone, castle stone) does not show on a wall, so detail fails only when the band is almost empty.
Z_LIMIT = 6.0         # the edge band's mean may differ from the middle's by this many standard deviations of
                      # equally wide bands in the middle
DETAIL_MIN = 0.40     # the edge band must keep this share of the middle's fine detail


# ----------------------------------------------------------------------------------------------- loading
def load_rgb(src):
    """An image file or a (h, w, 3+) array as float RGB in 0..1, row 0 at the top."""
    if isinstance(src, np.ndarray):
        a = src.astype(np.float32)
        return a[:, :, :3] / (255.0 if a.max() > 1.5 else 1.0)
    try:
        from PIL import Image
        return np.asarray(Image.open(src).convert("RGB"), dtype=np.float32) / 255.0
    except ImportError:
        import bpy
        img = bpy.data.images.load(src, check_existing=False)
        try:
            w, h = img.size
            px = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(px)
            return px.reshape(h, w, 4)[::-1, :, :3].copy()
        finally:
            bpy.data.images.remove(img)


def save_rgb(arr, dst):
    a = np.clip(arr, 0.0, 1.0)
    try:
        from PIL import Image
        Image.fromarray((a * 255.0 + 0.5).astype(np.uint8)).save(dst)
    except ImportError:
        import bpy
        h, w = a.shape[:2]
        img = bpy.data.images.new("tmp_seamless", w, h, alpha=False)
        try:
            px = np.ones((h, w, 4), dtype=np.float32)
            px[:, :, :3] = a[::-1]
            img.pixels.foreach_set(px.ravel())
            img.filepath_raw, img.file_format = dst, "PNG"
            img.save()
        finally:
            bpy.data.images.remove(img)


# ----------------------------------------------------------------------------------------------- the check
def _axis_report(rgb):
    """The band along the top and bottom edges (rows) against equally wide bands in the middle of the tile."""
    h = rgb.shape[0]
    e = max(4, int(round(EDGE_PX * h / 2048.0)))
    lum = rgb.mean(axis=2)
    feats = {
        "luminance": lum.mean(axis=1),
        "red_minus_blue": (rgb[:, :, 0] - rgb[:, :, 2]).mean(axis=1),
        "saturation": (rgb.max(axis=2) - rgb.min(axis=2)).mean(axis=1),
    }
    detail = np.abs(np.diff(lum, axis=1)).mean(axis=1)            # fine detail along the band
    out, why = {}, []
    lo, hi = h // 5, h - h // 5
    for name, v in feats.items():
        edge = float(np.concatenate([v[:e], v[-e:]]).mean())
        wins = np.array([v[i:i + 2 * e].mean() for i in range(lo, hi - 2 * e, e)])
        z = abs(edge - float(wins.mean())) / max(float(wins.std()), 1e-4)
        out[name] = {"edge": round(edge, 4), "middle": round(float(wins.mean()), 4), "z": round(z, 1)}
        if z > Z_LIMIT:
            why.append(f"{name} at the edge {edge:.3f} against {wins.mean():.3f} in the middle (z {z:.1f})")
    d_edge = float(np.concatenate([detail[:e], detail[-e:]]).mean())
    d_mid = float(detail[lo:hi].mean())
    ratio = d_edge / max(d_mid, 1e-6)
    out["detail_ratio"] = round(ratio, 2)
    if ratio < DETAIL_MIN:
        why.append(f"the edge keeps {ratio:.0%} of the middle's fine detail")
    return out, why


def seam_report(src):
    """Does the tile's edge band look like the rest of the tile? `pass` is False when a strip along the edges is
    off in tone, colour or sharpness: the mark a failed tiling step leaves."""
    rgb = load_rgb(src)
    rows, why_r = _axis_report(rgb)
    cols, why_c = _axis_report(rgb.transpose(1, 0, 2))
    why = [f"top and bottom edges: {w}" for w in why_r] + [f"left and right edges: {w}" for w in why_c]
    return {"pass": not why, "rows": rows, "cols": cols, "why": why}


# ----------------------------------------------------------------------------------------------- the repair
def _box_blur(a, r):
    if r <= 0:
        return a
    k = 2 * r + 1
    for ax in (0, 1):
        pad = [(0, 0), (0, 0)]
        pad[ax] = (r, r)
        c = np.cumsum(np.pad(a, pad, mode="edge"), axis=ax, dtype=np.float64)
        z = np.zeros_like(np.take(c, [0], axis=ax))
        c = np.concatenate([z, c], axis=ax)
        a = (np.take(c, range(k, c.shape[ax]), axis=ax) - np.take(c, range(0, c.shape[ax] - k), axis=ax)) / k
    return a.astype(np.float32)


def _dp(err, start=None):
    """Cheapest path through err (o rows, n columns), one row per column, moving at most one row per column.
    With `start`, the path begins and ends at that row (a closed path round the tile)."""
    o, n = err.shape
    cost = np.empty((o, n), dtype=np.float64)
    back = np.zeros((o, n), dtype=np.int8)
    cost[:, 0] = err[:, 0]
    if start is not None:
        cost[:, 0] = np.inf
        cost[start, 0] = err[start, 0]
    idx = np.arange(o)
    for x in range(1, n):
        prev = cost[:, x - 1]
        stack = np.stack([np.concatenate([[np.inf], prev[:-1]]), prev, np.concatenate([prev[1:], [np.inf]])])
        k = stack.argmin(axis=0)
        cost[:, x] = err[:, x] + stack[k, idx]
        back[:, x] = k - 1
    path = np.empty(n, dtype=np.int64)
    if start is None:
        path[-1] = int(cost[:, -1].argmin())
    else:
        cand = [r for r in (start - 1, start, start + 1) if 0 <= r < o]
        path[-1] = min(cand, key=lambda r: cost[r, -1])
    for x in range(n - 1, 0, -1):
        path[x - 1] = path[x] + back[path[x], x]
    return path


def _wrap_rows(img, o, feather):
    """Make the image repeat from bottom to top: returns it o rows shorter. Rows o.. are kept as they are; in the
    first o rows a cut decides between the image's own rows there (below the cut, running on into row o) and the
    rows that follow the tile's last row (above the cut)."""
    h, w = img.shape[:2]
    hh = h - o
    a, b = img[:o], img[hh:]
    err = _box_blur(((a - b) ** 2).sum(axis=2), 3)
    r0 = int(_dp(np.concatenate([err, err], axis=1))[w])          # a row the path settles on, far from both ends
    path = _dp(err, start=r0)
    y = np.arange(o, dtype=np.float32)[:, None]
    wgt = np.clip((y - path[None, :].astype(np.float32)) / max(feather, 1) + 0.5, 0.0, 1.0)[:, :, None]
    out = img[:hh].copy()
    out[:o] = b * (1.0 - wgt) + a * wgt
    return out


def flatten_tone(img, radius=0.17):
    """Even out the swatch's large-scale brightness (a generated swatch is often a few per cent darker towards its
    edges, which repeats as a soft grid): each pixel is divided by the brightness of its neighbourhood, a box of
    `radius` times the image's size each way, relative to the image's mean. Colour and detail are untouched."""
    lum = img.mean(axis=2)
    low = _box_blur(_box_blur(lum, int(img.shape[0] * radius / 2)), int(img.shape[0] * radius / 2))
    return img * (float(lum.mean()) / np.maximum(low, 1e-4))[:, :, None]


def make_seamless(src, dst, overlap=0.10, feather=10, size=None, flatten=False):
    """Cut a repeating tile out of a flat swatch and save it. Returns {"factor": share of the swatch's width the
    tile shows, "size": [w, h], "report": seam_report of the result}. The tile's physical size is the swatch's
    times the factor. `flatten` evens out the swatch's large-scale brightness first (see flatten_tone): use it when
    the report of the plain result fails on luminance."""
    img = load_rgb(src)
    if flatten:
        img = flatten_tone(img)
    h, w = img.shape[:2]
    o_r, o_c = int(round(h * overlap)), int(round(w * overlap))
    t = _wrap_rows(img, o_r, feather)
    t = _wrap_rows(t.transpose(1, 0, 2), o_c, feather).transpose(1, 0, 2)
    t = np.ascontiguousarray(t)
    if size:
        try:
            from PIL import Image
            im = Image.fromarray((np.clip(t, 0, 1) * 255.0 + 0.5).astype(np.uint8)).resize((size, size), Image.LANCZOS)
            t = np.asarray(im, dtype=np.float32) / 255.0
        except ImportError:
            pass                                                   # inside Blender without Pillow: keep the cut size
    save_rgb(t, dst)
    return {"factor": round(1.0 - overlap, 4), "size": [int(t.shape[1]), int(t.shape[0])], "report": seam_report(t)}


def _smooth_line(line, r):
    """Box average of an (n, channels) line over 2 r + 1 samples, edges repeated."""
    k = np.ones(2 * r + 1, dtype=np.float64) / (2 * r + 1)
    padded = np.pad(line.astype(np.float64), ((r, r), (0, 0)), mode="edge")
    return np.stack([np.convolve(padded[:, c], k, mode="valid") for c in range(line.shape[1])], axis=1).astype(np.float32)


def _match_rows(img, strip, band, smooth):
    """Remove the step between the bottom rows and the top rows (they are neighbours when the tile repeats)."""
    h = img.shape[0]
    top = img[:strip].mean(axis=0)                             # per column, per channel
    bot = img[h - strip:].mean(axis=0)
    diff = _smooth_line(bot - top, smooth)                     # smoothed along the edge
    ramp = np.clip(1.0 - np.arange(band, dtype=np.float32) / band, 0.0, 1.0) ** 2
    out = img.copy()
    out[:band] += 0.5 * ramp[:, None, None] * diff[None, :, :]
    out[h - band:] -= 0.5 * ramp[::-1][:, None, None] * diff[None, :, :]
    return np.clip(out, 0.0, 1.0)


def match_edges(src, dst, band=0.10, strip=6, smooth=10):
    """A swatch whose layout repeats but whose two sides of each edge differ in tone: take the step out. `band` is
    the share of the tile over which the correction fades, `strip` the px at each edge that are compared, `smooth`
    the px the measured step is averaged over along the edge. Returns the largest step before and after (0 to 1)
    and the seam_report of the result. Size factor 1: the tile's physical size is the swatch's."""
    img = load_rgb(src)

    def step(a):
        return float(max(np.abs(_smooth_line(a[-strip:].mean(axis=0) - a[:strip].mean(axis=0), smooth)).max(),
                         np.abs(_smooth_line(a[:, -strip:].mean(axis=1) - a[:, :strip].mean(axis=1), smooth)).max()))

    before = step(img)
    b = int(round(img.shape[0] * band))
    t = _match_rows(img, strip, b, smooth)
    t = np.ascontiguousarray(_match_rows(t.transpose(1, 0, 2), strip, b, smooth).transpose(1, 0, 2))
    save_rgb(t, dst)
    return {"factor": 1.0, "size": [int(t.shape[1]), int(t.shape[0])], "step_before": round(before, 4),
            "step_after": round(step(t), 4), "report": seam_report(t)}


def _level_cols(img, band, smooth):
    """Divide out the tone of the columns near the left and right edges, relative to the middle half of the tile."""
    w = img.shape[1]
    prof = _smooth_line(img.mean(axis=0), smooth)                    # (w, channels)
    ref = np.median(prof[w // 4: 3 * w // 4], axis=0)
    x = np.arange(w, dtype=np.float64)
    d = np.minimum(x, w - 1 - x) / float(band)                       # 0 at an edge, 1 where the band ends
    wgt = 1.0 - np.clip(d, 0.0, 1.0)
    wgt = wgt * wgt * (3.0 - 2.0 * wgt)
    gain = 1.0 + wgt[:, None] * (ref[None, :] / np.maximum(prof, 1e-4) - 1.0)
    return np.clip(img * gain[None, :, :], 0.0, 1.0)


def level_edges(src, dst, band=0.08, smooth=6):
    """A tile that repeats but carries a darker or paler band along its edges (what `make_tileable` left on a plain
    stone face, e.g. a dressed stone at 0.55 at the edge against 0.62 in the middle): the mean tone of
    each column and row inside `band` (a share of the tile) is brought to the middle's, fading out where the band
    ends. A repair of the albedo only, for a plain surface without a pattern; a tile whose band is blurred as well
    (seam_report: detail) is better cut again with make_seamless. Returns the seam_report before and after."""
    img = load_rgb(src).astype(np.float64)
    before = seam_report(img.astype(np.float32))
    b = max(4, int(round(img.shape[1] * band)))
    t = _level_cols(img, b, smooth)
    t = np.ascontiguousarray(_level_cols(t.transpose(1, 0, 2), b, smooth).transpose(1, 0, 2))
    save_rgb(t.astype(np.float32), dst)
    after = seam_report(t.astype(np.float32))
    return {"pass_before": before["pass"], "why_before": before["why"], "pass": after["pass"], "why": after["why"]}


if __name__ == "__main__":
    import json
    import sys
    if len(sys.argv) >= 2 and sys.argv[1] == "report":
        for p in sys.argv[2:]:
            r = seam_report(p)
            print(("pass " if r["pass"] else "FAIL ") + p + ("" if r["pass"] else "\n     " + "\n     ".join(r["why"])))
    elif len(sys.argv) >= 4 and sys.argv[1] == "make":
        ov = float(sys.argv[4]) if len(sys.argv) > 4 else 0.10
        print(json.dumps(make_seamless(sys.argv[2], sys.argv[3], ov, size=2048, flatten="flatten" in sys.argv[5:]), indent=1))
    elif len(sys.argv) >= 4 and sys.argv[1] == "match":
        print(json.dumps(match_edges(sys.argv[2], sys.argv[3]), indent=1))
    elif len(sys.argv) >= 4 and sys.argv[1] == "level":
        print(json.dumps(level_edges(sys.argv[2], sys.argv[3]), indent=1))
    else:
        print("usage: tileable_seam.py report <albedo.png>... | make <swatch.png> <tile.png> [overlap] [flatten]"
              " | match <swatch.png> <tile.png> | level <albedo.png> <albedo.png>")
