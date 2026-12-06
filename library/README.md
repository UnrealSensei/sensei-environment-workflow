# Shared asset library

Approved assets that any environment can reuse, so each object is built or generated **once** across the whole project. ⚙ `library_reuse` (default `auto`) controls how it's used; see [../pipeline/settings.md](../sensei/pipeline/settings.md).

## Layout

```text
library/
  index.json                      one entry per asset (the searchable catalogue)
  <category>/<asset-id>/
    <asset-id>.blend              the asset alone: root + parts, materials, marked as a Blender asset
    textures/                     its maps (external, relative paths; LFS-tracked)
    thumb.png                     neutral-light preview (front three-quarter)
    source/                       prop reference image, raw generated import (if generated)
```

Categories are broad: `structure`, `furniture`, `electronics`, `fixtures`, `containers`, `clutter`, `nature`, `vehicles`, `decor`, `materials`, `misc`, and `kits` for whole modular kits (see [Kits](#kits)).

## index.json entry

```json
{
  "id": "crate_wood_slatted_v01",
  "category": "containers",
  "name": "Slatted wooden crate",
  "tags": ["crate", "wood", "pine", "worn", "storage"],
  "style": "photoreal",
  "dims_m": [0.6, 0.4, 0.4],
  "tris": 3800,
  "texture_tier": "2k",
  "route": "model",
  "materials": ["Crate__WornPine__Atlas__v01"],
  "variants": [],
  "source_env": "<env-id>",
  "generation": { "model": null, "job_id": null, "asset_ids": [] },
  "approved": "user",
  "path": "containers/crate_wood_slatted_v01/crate_wood_slatted_v01.blend",
  "notes": ""
}
```

## Using it (phase 2 → 4)

1. **Decompose first:** list every object in the reference and dedupe repeats into asset types (one type, many instances).
2. **Search the library** for each type (by category, tags, dimensions, style). Matches:
   - **Fits as is:** link or append it into the environment (keep the library file untouched) and mark it `library` in the manifest.
   - **Right shape, wrong look:** append a copy and make a style variant (Marso Retexture from the library source, following `marso-blender-texture`'s variants rules); publish the variant back as `<id>_<style>`.
   - **Wrong scale only:** rescale on the environment instance only if the real-world size genuinely differs; otherwise it's a different asset.
3. Only the types with no match go on to model or generate.
4. **Instances:** every repeat of an asset in a scene is a linked duplicate of one object (shared mesh data); intentional variations get their own data.

## Publishing (after the asset-pass review)

When an asset is approved in an environment's asset review (`approved: "user"`, or `"agent"` under `never-stop`):

1. Save it alone into `library/<category>/<asset-id>/<asset-id>.blend`: real scale, bottom-centre origin, clean names, materials with external textures copied into its `textures/`, marked as a Blender asset.
2. Render `thumb.png` in neutral light.
3. Add or update its `index.json` entry, including the route, generation IDs and the source environment.
4. Don't publish one-off hero pieces that only make sense in one scene, unless the user wants them.

## Kits

A modular kit is published **as one entry**, not part by part: its parts are only useful together with the contract that says how they join. Kits come from kit-first environments (⚙ `goal: kit-first`, [../pipeline/PIPELINE.md](../sensei/pipeline/PIPELINE.md#kit-first-modular-assets-as-the-goal--goal-kit-first)) or from a kit built inside a normal environment.

```text
library/kits/<kit-id>/
  <kit-id>.blend      the 10_Kit_Masters collection: every component root with its connector empties,
                      materials, and the `Marso Kit` contract text; each root marked as a Blender asset
  kit.md              the contract, mirrored from the `Marso Kit` text (from a scene that holds several kits:
                      the text's head and this kit's section only, and only this kit's components in the .blend)
  textures/           its maps (external, relative paths; LFS-tracked)
  thumb.png           a render of the example assembly
```

Its `index.json` entry has `"type": "kit"` (entries without a type are single assets):

```json
{
  "id": "<kit-id>",
  "type": "kit",
  "category": "kits",
  "name": "Timber-frame wall kit",
  "tags": ["wall", "timber", "modular"],
  "style": "photoreal",
  "grid_m": 1.0,
  "revision": 2,
  "finishes": ["oak_raw"],
  "components": [
    {"id": "<kit>_kit_wall_2m_v01", "dims_m": [2.0, 0.2, 3.0], "tris": 1840, "meshes": 3,
     "connectors": ["wall_2m.end_a", "wall_2m.end_b"]}
  ],
  "tris": 1840,
  "materials": ["..."],
  "contract": "kits/<kit-id>/kit.md",
  "path": "kits/<kit-id>/<kit-id>.blend",
  "source_env": "<env-id>",
  "approved": "user",
  "notes": ""
}
```

- **Publish** with `library_publish.publish_kit(kit_id, entry, project_root)`. It fills `components`, `tris`, `materials`, `contract` and `path` from the scene and refuses to run while `kit_check.gate()` fails (no contract, no components, a root or connector off unit scale, a component without connectors or a reason, names missing from the contract, names Unreal would change). Republish after every approved round, with the contract's revision.
- **Origins follow the contract**, not the bottom-centre rule above: a module's origin is where the contract puts it, so parts snap on the grid.
- **Reuse:** link or append the masters collection and read `kit.md` first; assemble with `marso-blender-compose` through the connectors. A missing part is added to the kit (a new round in its source environment, then republished), never built as a one-off in the scene that needs it.
- **Searching:** a kit matches a need when its `grid_m`, style and a component's purpose fit. Check kits before modelling structure that repeats.

The library is part of the Git repository; its binaries go through Git LFS.
