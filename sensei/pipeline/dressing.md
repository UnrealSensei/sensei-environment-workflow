# Scene dressing (project addition)

The Marso skills cover kit composition (`marso-blender-compose`) and placing assets from a plan (`marso-blender-place-scene`: scale, support, unresolved placeholders; its rules win where it applies). This phase adds what they don't: it turns the base layout into a believable place that **matches the reference image's layout and density**.

## Order

Large assets first, then smaller ones, building up to the finished layout.

1. **Large assets:** the biggest pieces in the reference (whatever they are: furniture, vehicles, machinery, trees, large containers). Place them where the reference has them, and where they'd plausibly be used (walkways, clearances, doors that can open).
2. **Medium assets:** the objects that define the scene's character in the reference.
3. **Small objects and clutter piles:** cluster them where activity or accumulation would happen, matching the reference's density, not as an even scatter.
4. **Organic or soft fill:** plants, fabric, debris. Vary rotation (Z only for upright things) and uniform scale within ±10–15 %.
5. **Connections and surface breakup:** cables, pipes, wires between things; decals, stickers, grime, stains, edge wear. Use these to break up visible repetition.

## Rules

- **Dressing props are assets too**: a master modelled during dressing (tableware, shelf stock, mantel pieces) goes through `marso-blender-asset` on a poly path for its closest view and gets a Marso Retexture, like a phase-4 asset. No script-built spun shapes with flat colours; `material_class_check` fails `flat_prop` on them.

- Use linked duplicates (shared mesh data) for repeated assets; isolate data only for a deliberate variation.
- Everything placed goes in `50_Dressing`, organised in sub-collections by area (`50_Dressing/area_a`, …).
- **Compare against the reference** from `cam_reference` (`compare_to_reference(label="dress_###")`): the same big shapes in the same places, similar density and clutter distribution, and nothing in frame that the reference doesn't support. Also check any extra cameras the brief asks for.
- **Run `validate_placement()` after every dressing pass** ([../scripts/blender/validate_placement.py](../scripts/blender/validate_placement.py)). The gate is 0 unexplained issues: fix each floating or intersecting unit, or tag its root with `mount` (wall/ceiling/hanging/free) or `allow_overlap` and say why in `log.md`.
- Place small things onto surfaces (drop them down onto the support), not by eye in the air.
- Look from close up and from a low angle (about 30 cm off the ground) before calling a pass done; the reference camera hides a lot.
- Avoid repetition tells: the same asset at the same rotation side by side, identical modules in view without variation.
- Dress densest where the camera looks; the background can be lighter.
- Log new assets needed in `manifest.md` (they go back through phase 4) rather than improvising untracked geometry.

## Repetition-breaking toolbox

- Asset variants (clean, worn, damaged) branched from the same source.
- Per-copy colour and value variation of about 8–10 %. In one AI-built scene 3 % didn't show in the frame and 8–10 % did ([lessons.md](lessons.md)).
- Trim pieces and covers at seams.
- Decals and grime planes slightly offset from the surface (≥ 1 mm, to avoid z-fighting; alpha-card class, see [material classes](PIPELINE.md#material-classes)).
- Lighting variation, once lighting matches the reference: shadows and practicals hide uniformity better than texture changes.
