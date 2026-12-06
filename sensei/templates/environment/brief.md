# <env-id> — <Title>

## Target
- **Reference image (the target):** `refs/reference.png`. Source: user image | generated concept (`refs/concept_<n>.png`) | render of an existing Blender scene (⚙ `reference_source: blender-scene`)
- **Adopted scene (blender-scene only):** source file <path, author, date> → original kept in `source/`, working copy `blend/<env-id>_v001.blend` · reference camera <source camera name> · collection mapping <source → standard>
- **Adopted lighting (blender-scene only):** <the source scene's lights, colours, intensities, exposure, world: recorded for phase 9>
- **What it shows:** <one paragraph: place, era, condition, mood>
- **Beyond the reference (only if wanted):** extra cameras <none> · lighting variants <none> · export <Unreal>
- **Setting & story:** <what this place is, who uses it, what happened here>
- **Style keywords:** <e.g. realistic, worn industrial, 1970s, soft overcast light>
- **Renderer:** Cycles | EEVEE | export to <engine>

## Kit (only with ⚙ `goal: kit-first`; then delete the reference, camera and lighting-read sections)
- **Guide images:** `refs/guide_##.png`, roles in `refs/README.md` · **primary direction:** <which image, and what was left out>
- **What the kit builds:** <e.g. timber-frame walls for one- and two-storey houses>
- **Module / storey height:** <e.g. 1 m grid, 3 m storey> (assumption: <…>)
- **Poly path:** <low / medium / high> · **Texel density:** <px/m, exceptions>
- **Look:** <one sentence, the same for every part>
- **Example assembly:** <what it will be, resembling the primary guide image>
- **Contract:** `kit.md` (mirror of the `Marso Kit` text) · revision <n>

| Lock (kit-first) | Set (date) | `.blend` | Evidence | Changes since |
| --- | --- | --- | --- | --- |
| Guide set | | | `refs/README.md` | |
| Kit contract | | | `kit.md` revision | |
| Components | per part: `locked <date>` in `manifest.md` | | part sheets | |
| Look | | | `appearance-brief.md`, first textured round | |

## Scale & layout
- **Footprint:** <W × D m>   **Ceiling / wall height:** <m>
- **Modular grid / pitch:** <e.g. 1 m, wall height 3 m, floor tile 0.5 m>
- **Rooms / zones:** <list>
- **Main structure:** <interior shell / building masses / terrain / roads… with openings and sizes>
- **Closure out of frame** (⚙ `coverage`, default `reference-only`): <e.g. side walls, front wall behind the camera at Y −x m, ceiling at x m; plain, matching basic materials; any implied off-frame light sources on it>

## Reference camera
| Camera | Lens (mm) | Height (m) | Notes / assumptions |
| --- | --- | --- | --- |
| cam_reference | | | matched to refs/reference.png; locked after phase 1 |

Extra cameras (only if wanted): <none>

## Lighting read (phase 8, from the reference)
- Key source & direction: <…> (observed/assumed)
- Shadow quality: <…>
- Colour (key / fill / shadows): <…>
- Contrast & exposure: <…>
- Fill & bounce: <…>
- Practicals: <…>
- Atmosphere (only if visible): <none>
- Lens & grade: <…>

## Locks
Set as each gate passes; see `sensei/pipeline/PIPELINE.md` ("Approval locks"). A locked part changes only when the user asks for that change; log every change in `log.md` and update the row.

| Lock | Set (date) | `.blend` | Evidence render | Changes since (log.md dates) |
| --- | --- | --- | --- | --- |
| Reference | | | `refs/reference.png` | |
| Camera | | | `renders/compare/layout_###_side.webp` | |
| Composition | | | `renders/compare/blockout_###_side.webp` | |
| Assets | per type: `locked <date>` in `manifest.md` | | asset review sheets | |
| Materials | | | `renders/compare/dress_###_side.webp` | |
| Dressing | | | `renders/compare/dress_###_side.webp` | |
| Lighting | | | `renders/compare/final_side.webp` | |

## Viewing distance & budgets
- **Hero (< 2 m):** <detail level>
- **Mid (2–8 m):**
- **Background (> 8 m):**
- Which assets are **hero** (4K), **mid** (2K), **small/background** (1K): <list or "by view distance">

## Settings overrides
Defaults are in `sensei/pipeline/settings.md`. List only what differs for this environment; leave it empty to use the defaults.
- <e.g. `goal: kit-first` (the images are guides; the product is a modular kit)>
- <e.g. `review_mode: never-stop` (test run)>
- <e.g. `poly_mode: dense` (Nanite target)>

## Marso
- **Studio project:** <name> — ID `<id>` (filled in when created)
- **Preferred generator:** <none / Hunyuan / Meshy — leave empty to use the default>

## Assumptions
- <stated assumptions about scale or hidden construction>
