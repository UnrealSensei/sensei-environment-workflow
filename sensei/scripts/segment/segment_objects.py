"""PROTOTYPE (tested, not yet wired into the pipeline): text-prompted object segmentation.
Grounding DINO (text -> boxes, optionally on overlapping zoomed tiles) + SAM 2.1 (box -> exact mask), on the GPU.
Usage: python segment_objects.py <image> <out_dir> "label, label, ..." [tiles]   (tiles=2 adds 2x2 zoomed tiles)
Writes overlay.png, cutouts/<label>_<n>.png (RGBA, transparent background), report.json. See README.md.
"""
import json
import os
import sys
import time

import numpy as np
import torch
from PIL import Image, ImageDraw, ImageFont
from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor

img_path, out_dir, labels_arg = sys.argv[1], sys.argv[2], sys.argv[3]
labels = [l.strip() for l in labels_arg.split(",") if l.strip()]
os.makedirs(os.path.join(out_dir, "cutouts"), exist_ok=True)
dev = "cuda" if torch.cuda.is_available() else "cpu"
image = Image.open(img_path).convert("RGB")
W, H = image.size
timing = {}

# ---- 1. Grounding DINO: text prompts -> boxes ----
t0 = time.time()
gd_id = "IDEA-Research/grounding-dino-base"
gproc = AutoProcessor.from_pretrained(gd_id)
gmodel = AutoModelForZeroShotObjectDetection.from_pretrained(gd_id).to(dev)
tiles = int(sys.argv[4]) if len(sys.argv) > 4 else 1
wins = [(0, 0, W, H)]
if tiles > 1:  # overlapping zoomed tiles so small objects get enough pixels
    tw, th = int(W / tiles * 1.25), int(H / tiles * 1.25)
    for r in range(tiles):
        for c in range(tiles):
            x0, y0 = min(int(c * W / tiles), W - tw), min(int(r * H / tiles), H - th)
            wins.append((x0, y0, x0 + tw, y0 + th))
dets = []
for (x0, y0, x1, y1) in wins:
    crop = image.crop((x0, y0, x1, y1))
    for i in range(0, len(labels), 6):  # small label groups keep Grounding DINO's text attention sharp
        group = labels[i:i + 6]
        text = ". ".join(group) + "."
        inputs = gproc(images=crop, text=text, return_tensors="pt").to(dev)
        with torch.no_grad():
            out = gmodel(**inputs)
        res = gproc.post_process_grounded_object_detection(out, inputs.input_ids, threshold=0.30, text_threshold=0.25,
                                                           target_sizes=[(y1 - y0, x1 - x0)])[0]
        names = res.get("text_labels", res.get("labels"))
        for box, score, name in zip(res["boxes"].tolist(), res["scores"].tolist(), names):
            name = str(name).strip()
            if not name:
                continue
            gb = [box[0] + x0, box[1] + y0, box[2] + x0, box[3] + y0]
            # skip boxes cut by a tile edge (the object continues outside the tile); the full frame covers those
            if (x0, y0, x1, y1) != (0, 0, W, H) and ((box[0] < 3 and x0 > 0) or (box[1] < 3 and y0 > 0) or
                                                     (box[2] > x1 - x0 - 3 and x1 < W) or (box[3] > y1 - y0 - 3 and y1 < H)):
                continue
            dets.append({"label": name, "score": round(score, 3), "box": [round(v, 1) for v in gb]})
timing["detect_s"] = round(time.time() - t0, 1)


def iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua else 0


# drop near-duplicate boxes and boxes covering most of the frame
dets.sort(key=lambda d: -d["score"])
kept = []
for d in dets:
    b = d["box"]
    if (b[2] - b[0]) * (b[3] - b[1]) > 0.6 * W * H:
        continue
    if any(iou(b, k["box"]) > 0.7 for k in kept):
        continue
    kept.append(d)

# ---- 2. SAM 2.1: boxes -> exact masks ----
t0 = time.time()
from transformers import Sam2Model, Sam2Processor  # noqa: E402

sam_id = "facebook/sam2.1-hiera-large"
sproc = Sam2Processor.from_pretrained(sam_id)
smodel = Sam2Model.from_pretrained(sam_id).to(dev)
masks = []
if kept:
    boxes = [[d["box"] for d in kept]]
    sin = sproc(images=image, input_boxes=boxes, return_tensors="pt").to(dev)
    with torch.no_grad():
        sout = smodel(**sin, multimask_output=False)
    m = sproc.post_process_masks(sout.pred_masks.cpu(), sin["original_sizes"])[0]  # (N, 1, H, W)
    masks = [mm[0].numpy().astype(bool) for mm in m]
    iou_scores = sout.iou_scores.cpu().numpy().reshape(len(kept), -1)[:, 0].tolist()
    for d, s in zip(kept, iou_scores):
        d["mask_quality"] = round(float(s), 3)
timing["segment_s"] = round(time.time() - t0, 1)

# ---- 3. outputs: overlay, RGBA cut-outs, report ----
rng = np.random.default_rng(7)
base = np.asarray(image).astype(np.float32)
over = base.copy()
counts = {}
for d, mk in zip(kept, masks):
    col = rng.integers(60, 255, 3).astype(np.float32)
    over[mk] = over[mk] * 0.45 + col * 0.55
    counts[d["label"]] = counts.get(d["label"], 0) + 1
    d["id"] = f"{d['label'].replace(' ', '_')}_{counts[d['label']]:02d}"
    d["mask_px"] = int(mk.sum())
    ys, xs = np.where(mk)
    if len(xs):
        pad = 12
        x0, x1 = max(0, xs.min() - pad), min(W, xs.max() + pad + 1)
        y0, y1 = max(0, ys.min() - pad), min(H, ys.max() + pad + 1)
        rgba = np.dstack([np.asarray(image), (mk * 255).astype(np.uint8)])[y0:y1, x0:x1]
        Image.fromarray(rgba, "RGBA").save(os.path.join(out_dir, "cutouts", d["id"] + ".png"))
ov = Image.fromarray(over.clip(0, 255).astype(np.uint8))
dr = ImageDraw.Draw(ov)
try:
    font = ImageFont.truetype("arial.ttf", 15)
except OSError:
    font = ImageFont.load_default()
for d in kept:
    b = d["box"]
    dr.rectangle(b, outline=(255, 255, 0), width=2)
    dr.text((b[0] + 3, b[1] + 2), f"{d['label']} {d['score']:.2f}", fill=(255, 255, 0), font=font)
ov.save(os.path.join(out_dir, "overlay.png"))
report = {"image": img_path, "size": [W, H], "device": dev, "labels_asked": labels, "found": len(kept),
          "per_label": counts, "missing_labels": [l for l in labels if not any(l in d["label"] or d["label"] in l for d in kept)],
          "timing": timing, "detections": kept,
          "gpu": torch.cuda.get_device_name(0) if dev == "cuda" else None}
json.dump(report, open(os.path.join(out_dir, "report.json"), "w"), indent=2)
print(json.dumps({k: report[k] for k in ("found", "per_label", "missing_labels", "timing", "device", "gpu")}, indent=1))
