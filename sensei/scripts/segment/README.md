# Object segmentation (prototype)

`segment_objects.py` cuts objects out of a reference image from text labels. **Grounding DINO** finds boxes for each label (on the full frame plus overlapping zoomed tiles, so small objects get enough pixels), then **SAM 2.1** draws exact masks. It outputs transparent cut-outs, an overlay and a JSON report. It was tested on an RTX 4090; it isn't wired into the pipeline yet.

> **Not installed by default.** Segmentation isn't part of the default pipeline. The setup below creates its Python environment and downloads the models (about 7 GB) if the step is ever turned on.

## Setup (one time)

```bash
python -m venv .venv-seg
.venv-seg/Scripts/python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
.venv-seg/Scripts/python -m pip install transformers accelerate pillow numpy
```

If the system Python's PyTorch is a CPU-only build, a separate environment with the CUDA build is needed. Models (`IDEA-Research/grounding-dino-base`, `facebook/sam2.1-hiera-large`) download from Hugging Face on first run.

## Use

```bash
.venv-seg/Scripts/python sensei/scripts/segment/segment_objects.py refs/reference.png renders/segment "office chair, laptop, desk lamp, mug" 2
```

## How to use it well (from the test)

- **The agent chooses the labels and checks the result.** Precise labels from looking at the image ("orange toy dinosaur", "silver robot action figure", "corkboard") found objects that generic ones ("figurine") missed.
- **Every cut-out needs a label check.** The detector forces matches when an asked-for object isn't there (e.g. "blue duffel bag" also matched a chair and a monitor). Review the cut-out sheet and drop or relabel the wrong ones.
- **Tiling matters:** 2×2 overlapping tiles raised the count from 23 to 32 objects on the test frame (1600×900).
- **Cut-outs are partial and small:** occluded objects come out with pieces missing, and small props are only tens of pixels. Use a cut-out as the *visual reference* for an image-editing model that produces a clean, complete product shot; don't send it straight to 3D generation.
- Speed with cached models: about 5 s detection + 1 s masks per image.
