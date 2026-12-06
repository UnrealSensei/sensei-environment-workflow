# Future workflows (not active)

Ideas for growing the pipeline beyond **one reference image with one camera**. **None of this is part of the pipeline yet:** don't follow it until the user picks one up, a pilot passes, and the rules go into WORKFLOW.md and PIPELINE.md.

All three share one idea: a **reference set** instead of a single image. Each view has its own matched camera (`cam_reference` stays the hero; extra views get `cam_view_##`). Each view is marked *observed* (a real photo or an approved image) or *derived* (generated to fill a gap; needs the user's approval). Comparisons run from every camera, and locks apply per view.

## A. Several images of the same place

- Solve every image's camera into one space. Real photos: shared features or photogrammetry-style camera solving. AI concepts rarely show the same room, so the hero wins and conflicts go to the user.
- One manifest across all views: the same object in two images is one asset type; each row records which views show it.
- One proxy blockout that matches every camera. Extra angles also serve as multi-view input for 3D generation.
- One lighting setup that matches all views; the hero wins where they differ.

## B. One image, with the unseen side filled in (behind where it was shot)

**Now a rule, not a future workflow:** [PIPELINE.md 7b](PIPELINE.md#7b-beyond-the-reference--coverage-reverse--full).

## C. A Gaussian splat as the input

The user supplies a splat (3DGS) of the place, and it gets turned into a clean, polygon environment.

1. **The splat is the reference.** Unlike an image, it has real 3D positions, so any camera can be rendered from it. `cam_reference` and any extra views are picked in the splat. Comparisons become render-vs-splat from those cameras (and from new angles, which a single image can't give).
2. **Scale and orient it:** level the floor, set real-world scale from known sizes (doors, ceiling height), Z-up.
3. **Segment it into regions:** walls, floor, ceiling, openings, and each object. Possible routes: segmentation on rendered views lifted back into 3D (the `sensei/scripts/segment/` prototype or SAM 3), or splat-grouping methods. Each region gets an `asset_id`, which feeds the manifest (phase 2 decompose).
4. **Polygonize by route, as the routing rule already says.** Don't mesh the whole splat as one surface.
   - Structure (walls, floor, ceiling, openings): fit planes and boxes to the splat regions, then script-model them clean at the fitted sizes.
   - Simple, repeated or precise objects: model them to the fitted bounding boxes. The splat replaces the proxy blockout's size guessing.
   - Complex or organic objects: render clean views of the segmented object from the splat and use them as **multi-view** prop references for 3D generation. Raw splat-to-mesh output is only a fallback (expect noisy surfaces, baked lighting).
5. **Materials:** splat colours have the capture's lighting baked in, so use them as colour references for Retexture or shaders, not as albedo.
6. **Leftover splat:** distant parts (the view outside, background clutter) could stay as a splat backdrop in Blender only if it renders in the final engine. Otherwise rebuild them as the usual near/mid/far backdrop layers.
7. **Checks:** `validate_placement` as usual; comparisons from several splat cameras; lighting matched to the splat's look, keeping in mind that its lighting is baked.

Open questions for C: how splats are imported and rendered in Blender (Cycles has no built-in splat rendering) and in Unreal; which segmentation route works on splats; how well splat-fitted dimensions hold up. Explore later, on the user's request.
