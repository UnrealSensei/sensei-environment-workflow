"""Compare an Unreal render with its target, side by side (phase 9, step 10; PIL only).

    python environments/<env-id>/scripts/ue_compare.py renders/ue/ue_003.png [--label ue_003] [--ref <image>]

The target: the final Blender render of cam_reference (renders/compare/final_render.png) when it exists, since
Unreal is matched to Blender; with ⚙ `final_target: unreal` (no Blender final) the reference image. --ref picks
another image. Writes renders/compare/<label>_side.webp (target | Unreal) and prints the mean RGB of nine regions
(a 3 x 3 grid of the frame) and the global mean, contrast (std) and colour of both, so a shift in exposure, contrast
or colour shows as numbers next to the image.
"""
import argparse
import os

from PIL import Image, ImageStat

import env_config  # noqa: E402  (beside this file: brief.md settings)

ENV = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(ENV, "refs", "reference.png")
FINAL = os.path.join(ENV, "renders", "compare", "final_render.png")


def target():
    if env_config.setting("final_target", "blender") != "unreal" and os.path.exists(FINAL):
        return FINAL
    return REF


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("render")
    ap.add_argument("--label")
    ap.add_argument("--ref", help="compare with this image instead (e.g. a newer Blender render)")
    a = ap.parse_args()
    path = a.render if os.path.isabs(a.render) else os.path.join(ENV, a.render)
    label = a.label or os.path.splitext(os.path.basename(path))[0]
    ref_path = (a.ref if os.path.isabs(a.ref) else os.path.join(ENV, a.ref)) if a.ref else target()
    ref = Image.open(ref_path).convert("RGB")
    w, h = ref.size
    ren = Image.open(path).convert("RGB").resize((w, h))
    side = Image.new("RGB", (w * 2 + 8, h))
    side.paste(ref, (0, 0))
    side.paste(ren, (w + 8, 0))
    out = os.path.join(ENV, "renders", "compare", f"{label}_side.webp")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    side.save(out, quality=90)
    print("target:", os.path.relpath(ref_path, ENV))
    rows, cols = ("top", "middle", "bottom"), ("left", "centre", "right")
    for r, rn in enumerate(rows):
        for c, cn in enumerate(cols):
            box = (c * w // 3, r * h // 3, (c + 1) * w // 3, (r + 1) * h // 3)
            x = [round(v) for v in ImageStat.Stat(ref.crop(box)).mean]
            y = [round(v) for v in ImageStat.Stat(ren.crop(box)).mean]
            print(f"{rn + '_' + cn:14s} target {x}  unreal {y}  diff {[q - p for p, q in zip(x, y)]}")
    sb, su = ImageStat.Stat(ref.convert("L")), ImageStat.Stat(ren.convert("L"))
    print(f"global  target mean {sb.mean[0]:.1f} std {sb.stddev[0]:.1f} rgb {[round(v) for v in ImageStat.Stat(ref).mean]}")
    print(f"global  unreal mean {su.mean[0]:.1f} std {su.stddev[0]:.1f} rgb {[round(v) for v in ImageStat.Stat(ren).mean]}")
    print("side:", os.path.relpath(out, ENV))


if __name__ == "__main__":
    main()
