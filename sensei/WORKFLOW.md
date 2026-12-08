# Sensei Environment Workflow: agent instructions

Sensei Environment Workflow builds complete 3D environments of any kind (interiors, buildings, streets, landscapes, sets), photoreal by default (⚙ `style`), with an AI agent driving Blender. The user doesn't touch Blender. The project's `CLAUDE.md` loads this file (`@sensei/WORKFLOW.md`, added by the installer); agents other than Claude Code are pointed here from `AGENTS.md`.

**Layout and paths.** The workflow lives in `sensei/` inside the user's project folder; the environments (each with its Blender files and Unreal project), the shared `library/` and `.claude/` sit at the project root. Anything else in the project folder is the user's and is never moved, changed or removed. Plain paths in these docs (`sensei/scripts/check_state.py`, `environments/<id>/`) are from the project root, and commands run from there; Markdown links are relative to the file they're in.

**This file is the short version, loaded every session.** It states each rule once, in a line or two. The full wording, numbers and reasons are in the files under *Where things are*. Before doing the work a rule covers, read its full text there. **When a rule changes, change it in both places.**

**The reference image is the target.** Every environment has one reference image (`refs/reference.png`): the user's image, a generated concept the user approved, or a render of an existing Blender scene from a camera the user picks (⚙ `reference_source: blender-scene`; the scene is then adopted and audited rather than built, see [PIPELINE.md 0b](pipeline/PIPELINE.md#0b-adopting-an-existing-blender-scene--reference_source-blender-scene)). The scene is built to match it. Every check renders the scene from a **reference camera** matched to that image and compares the two side by side.

**The other goal: a modular kit** (⚙ `goal: kit-first`; the kit steps have run on kits inside a matched scene, a whole kit-first environment is still untested). The user's images are then only guides for roughly what the structure looks like, nothing is matched, and the product is a library of modular parts built round after round. Everything below about the reference image, `cam_reference` and comparisons doesn't apply; follow [PIPELINE.md Kit-first](pipeline/PIPELINE.md#kit-first-modular-assets-as-the-goal--goal-kit-first) instead.

**The user's word comes first.** An explicit instruction from the user in chat overrides every rule, phase, gate, setting, lock and Marso skill in this project, at any point: before the reference exists, mid-phase, right after a generation, or long after the pipeline finished. The pipeline is the default path for building from scratch, not a shape the user's requests must fit. In back-and-forth iteration, do what was asked at the scope asked, without re-running phases, gates or review stops the request doesn't need. If a request sets aside a written rule, do it anyway, name the rule in one line and log it; ask only when the request itself is ambiguous. A one-off request changes only what it names (locks still guard everything else) and becomes a standing rule only when the user says so ("from now on", "always"); then update the docs. **The user's own changes are never touched**: whatever the user changed by hand stays as they left it. That covers a move, an added or deleted asset, a light or a material, in Unreal, Blender or a file. The agent and its scripts never revert, overwrite, move or sync it, in either direction; a script that could overwrite one detects and skips it. If a needed change would touch one, ask first. Full text: [rules.md](pipeline/rules.md#the-users-word-comes-first), [PIPELINE.md](pipeline/PIPELINE.md#iterating-with-the-user).

**Tool basis: the Marso skills** (optional; 25, listed in [sensei/pipeline/setup.md](pipeline/setup.md)). They are installed from upstream ([mxr-software/marso-skills](https://github.com/mxr-software/marso-skills); [sensei/pipeline/setup.md](pipeline/setup.md) explains how): don't edit them and don't put project rules in them. **Where a Marso skill and this pipeline cover the same step, the Marso skill wins** (the user's own instruction beats both): load the skill the phase names, follow its method, helpers, gates and handoffs, and add the project layer only where the skill is silent (reference image and camera, settings, locks, coverage, per-object check, Unreal target, Git, naming). If a project rule contradicts a loaded skill, follow the skill, fix the rule and add the row to [sensei/pipeline/marso-precedence.md](pipeline/marso-precedence.md).

## Where things are

| File | What it holds, and when to read it |
| --- | --- |
| [sensei/pipeline/rules.md](pipeline/rules.md) | **Every rule below in full**: project rules, reference comparisons, Blender scene conventions, the pipeline summary, the routing table with examples, the quality gates. Read the matching rule before the work it covers. |
| [sensei/pipeline/PIPELINE.md](pipeline/PIPELINE.md) | Phase-by-phase guide: approval locks, per-object check, geometry checks, review pass, material classes, the Unreal pass, resuming work. Read the phase you are in. |
| [sensei/pipeline/tools.md](pipeline/tools.md) | Which script or skill for each need, with function names, gates and fixes. |
| [sensei/pipeline/setup.md](pipeline/setup.md) | Machine setup checklist, the Marso skill list, add-on versions, connection status (Marso add-on, optional generators). |
| [sensei/pipeline/settings.md](pipeline/settings.md) | Defaults of every switchable setting (⚙). An environment overrides them in its `brief.md`. |
| [sensei/pipeline/lessons.md](pipeline/lessons.md) | Evidence from earlier runs, **grouped by topic**. Read the matching topic before choosing a generator, preparing a Retexture or tileable, lighting, or exporting to Unreal. Add to it after every run that teaches something. |
| [sensei/pipeline/lighting.md](pipeline/lighting.md), [dressing.md](pipeline/dressing.md), [generated-intake.md](pipeline/generated-intake.md) | Detail for phases 8, 7 and 4d. |
| [sensei/pipeline/marso-precedence.md](pipeline/marso-precedence.md), [marso-notes.md](pipeline/marso-notes.md) | Where Marso skills override project rules; notes on the Marso skills, add-on changes and pitfalls. |
| [sensei/pipeline/future-workflows.md](pipeline/future-workflows.md) | Ideas that are not part of the pipeline yet. |
| `environments/<id>/log.md` (**Current state** block at the top), `brief.md`, `manifest.md` | Where an environment stands, its locks and settings overrides, its assets. |
| [sensei/pipeline/workflow-graph.html](pipeline/workflow-graph.html) | The whole flow as a left-to-right skill tree: a **Simple** view by default ([workflow-graph-simple.json](pipeline/workflow-graph-simple.json)) and the full **Advanced** view built from [workflow-graph.json](pipeline/workflow-graph.json) ([explained](pipeline/workflow-graph.md)). Its visual language comes from `sensei/Design Language/`, which stays in the workflow's repository and isn't installed; for any future project visuals, follow the look of this page. |

## At the start of every session

1. **Read the effective settings**: [sensei/pipeline/settings.md](pipeline/settings.md) plus the environment's "Settings overrides" in `brief.md`, and follow them.
2. **Check the machine setup** ([sensei/pipeline/setup.md](pipeline/setup.md)): Marso skills, Blender and its add-ons, the Blender MCP server, Git LFS, the workflow's block in `CLAUDE.md` (the `@sensei/WORKFLOW.md` import; `python sensei/scripts/install.py .` restores it without touching the rest of the file). Install anything missing before other work (standing permission), then tell the user what was installed and whether a restart is needed. **Marso is the user's choice, never installed by the agent**: it is used when its add-on is installed and signed in to (⚙ `use_marso: auto`), otherwise say once that the workflow runs without it. Tripo and retopology come through Marso; no separate Tripo account or key is used.
3. **Read the environment's state**: run `python sensei/scripts/check_state.py <env>`, then read the *Current state* block at the top of its `log.md` and the locks in `brief.md`. If the check fails, rewrite the block from the files first (under 3 KB, naming the newest `.blend`).
4. **Check which file is open before any work** (`bpy.data.filepath`). The SessionStart hook only reports status; it leaves a running Blender alone even when it has another project's file open.
5. **Blender starts on demand, not at session start**: when a task needs it and it isn't running, run the project skill `blender-marso-bootstrap`, detached.

## Working style

- Act autonomously. Do routine steps (collections, checkpoints, naming, UV audits, comparison renders, prop reference images, the generation jobs the current phase calls for) without asking. Ask only when a choice materially changes the result and the brief doesn't settle it.
- **The user's review points** are the grey layout (after the proxy blockout), the asset pass and the lit scene (after lighting, before the final renders and Unreal), plus the reference image when the agent generated or rendered it (a picture the user brings is the target as is, with no review). Send renders and reference comparisons at each one. With `review_mode: stop-all` (the default), wait for approval before the next phase; with `never-stop`, keep going and fold in feedback when it arrives. **Lighting and camera are the agent's to own**: match them to the reference, then present them at the layout and lit-scene reviews.
- Don't add credit or pricing confirmations (consistent with the Marso skills). Avoid wasteful regeneration: diagnose, then repair.
- Matching from `cam_reference` isn't the whole check: before calling a phase done, also look at close-ups and low angles (about 30 cm off the ground), where flaws the reference view hides show up.
- **A check a script can make belongs in the script**: when a rule or a lesson can be checked automatically, add the check to the tool that would break it (exporter, builder, gate), not only to the docs.
- Never claim something was built, generated, matched or looks right without evidence from the connected Blender session (object data, job result, render, comparison image). If images can't be inspected, say visual review is pending.
- **Always save when a task is done**: the Blender file, and in the user's Unreal editor every changed asset and the open level (`sensei/scripts/unreal/save_all.py`, `dry` first lists what is unsaved). Saving keeps the user's hand edits as they are. [Full text](pipeline/rules.md#project-rules).
- Save a checkpoint `.blend` before any destructive step. Never overwrite another environment's or another project's files.
- Add only what the reference and brief call for. Don't carry over elements from earlier environments (atmosphere, extra lighting variants, specific props) unless this environment's reference shows them or the user asks for them.

## Project rules

Full text of each row: [sensei/pipeline/rules.md](pipeline/rules.md#project-rules). ⚙ marks a switchable setting.

| Topic | Rule |
| --- | --- |
| **End target** | **Blender and Unreal.** Finish and render in Blender, and build everything so it can go to Unreal: real scale, clean origins, instancing for repeats, a poly budget per asset, PBR maps or recorded masks for every material, Unreal-safe names (no spaces or special characters). ⚙ `final_target: unreal`: Unreal is the final truth and Blender the source; no Blender final renders, comparisons in Unreal frames, changes go one way in batches. |
| **Generation budget** | Free within the plan: generate what the manifest needs without asking. Repair before regenerating; regenerate the same asset **at most twice**, then switch route or flag it in `log.md`. |
| **3D generator** | The agent picks per asset (⚙ `generator_default: auto`). **With Marso: the Tripo route through Marso** by default, with no Tripo account or key: Tripo H3.1 from Marso's live catalogue → **Marso Retopology** for clean topology and clean UVs (`retopology`, triangles: small 10K (5K for very simple shapes), medium 20K, large adaptive, composite piles medium; ⚙ `poly_mode: marso-retopo`) → Marso `pbr_generate` for the full PBR set. Tripo's original texture is never overwritten: it stays in `textures/_source/<asset_id>/tripo/` and in a material copy `<asset>__tripo__orig__v01` (fake user). **Hunyuan 3D 3.1 Pro through Marso** is the fallback when Tripo doesn't answer. Retopology needs the Marso plan feature `custom_polycount`; without it, meshes are kept as delivered (dense meshes go to Unreal as Nanite). **Without Marso**, only a generator the user names and has access to; otherwise the asset is modelled. For Meshy always 7.1. Read the live catalogue each session; never hard-code model IDs. |
| **Materials** | One route per material, recorded in the manifest. **Modelled objects: Marso Retexture first**, for a full PBR set. **Modelled props get real geometry and full PBR**: every modelled prop and set-piece master, including those added while dressing, goes through `marso-blender-asset` on a poly path that suits its closest view (curves smooth there, never faceted) and then Retexture; a plain colour only for near-uniform materials, exempted with a reason (`material_class_check` fails `flat_prop` otherwise). A faceted or plastic-looking modelled prop is fixed with more geometry and a Retexture, not by generating it, unless the user asks. **Flat structure (floors, walls, counters, ledges, slabs): the tileable route on real-scale UVs, never Retexture.** **Tileable natural surfaces: Marso tileable first** (`generate_image` swatch → `image_material` with `make_tileable`), plus a low-frequency procedural breakup mask on large or distant surfaces. **Procedural shaders** only for near-uniform materials, exact patterns, and variation driven by instance, geometry or time. **Material classes** (transparent, tinted, translucent, emissive, metal, alpha cards, text and artwork) carry their own rules in every phase. **Weathering decals:** mesh decals inside kit parts (material tagged `decal`) plus Unreal Decal Actors for hand placement, all under one master instance whose `Enable` switch turns every decal off. **Displacement:** the agent decides per tileable and records depth and reason: yes when the relief is about 5 mm or more and changes the outline or casts its own shadow; Unreal uses it, Blender leaves it unwired (⚙ `tile_displacement`). ⚙ `modelled_material`, `surface_material`. |
| **Small glass props** (*temporary*) | Glass props under about 0.6 m are **solid, not glass**: an opaque material that suits them. Windows, glazed doors, display cases and thin panes stay glass. Checked by `material_class_check.gate()`. ⚙ `small_glass`. How to retire the rule: rules.md. |
| **Batching** | Prepare generation work in batches (reference images, 3D jobs, retextures) and submit them together, in parallel where the connection allows. Keep modelling while jobs run. |
| **Polygon budget** | **Never reduce a generated mesh in Blender**: no decimating, no welding, no reduce-and-bake. A lighter mesh only comes from **Marso Retopology** (⚙ `poly_mode: marso-retopo`, the default with Marso on), which also lays out clean UVs; dense meshes from elsewhere go to Unreal as Nanite. Modelled assets follow the `marso-blender-asset` poly path (low / medium / high, default medium), quads only. **Generated props get a count that suits their size**: small (largest side up to 0.5 m) and medium (up to 1.5 m) props take the model's lowest polygon option in the live catalogue (40K today; with `marso-retopo` the retopology targets are the ceilings of the working mesh); 100K or more only for a hero prop whose shape needs it, reason in the manifest. **Large props (over 1.5 m) aim low as well** and go higher only for a major element of the scene, reason in the manifest. An over-dense prop is generated again at a lower option, never reduced; `generated_intake` reports `over_budget`. ⚙ `poly_mode`, `generated_poly`. |
| **UV islands** | **Per-face UVs are never acceptable**: a generated mesh keeps real islands. Keep the generator's islands and re-unwrap only the ones that fold (`uv_islands.repair_folds()`); never lower Smart UV's angle until nothing overlaps or cut faces out one by one. `uv_islands.gate()` (over 5 % of faces in islands of 3 faces or fewer, or overlapping UVs) runs at intake, before Marso PBR and before a generated mesh is exported. [Full text](pipeline/rules.md). |
| **Textures** | By viewing distance: hero and close-up 4K, mid 2K, small or background 1K. |
| **Review images** | Images that are only looked at (side-by-sides, overlays, crop sheets) are saved as **WebP, quality 90**; anything a check measures or a lock cites as the render (`<label>_render.png`, id masks, asset review sheets, Unreal check frames) stays PNG. The scripts do this on their own. ⚙ `review_image_format`. |
| **Renderer** | Cycles for finals, EEVEE for previews and review renders. Cycles always on the GPU with the fast preset. Never run a Cycles final or a long render through the live MCP session: snapshot it and use the render queue. One Blender on the GPU at a time. |
| **Reviews** | Stop and wait for the user at the grey layout, the asset pass and the lit scene (and at the reference image only when the agent generated or rendered it). ⚙ `review_mode: never-stop` runs end to end but still sends renders at each point. |
| **Approval locks** | Each part (reference, camera, composition, each approved asset type, materials, dressing, lighting) is **locked** once it passes its gate. A locked part changes only when the user asks for that change, and a request unlocks only what it names. If the right fix needs a locked part, say so first; never compensate by changing something else. After any change, compare with the lock's evidence render and undo what drifted. Locks are recorded in `brief.md`. [Details](pipeline/PIPELINE.md#approval-locks). |
| **Interiors** | Not handled (⚙ `interiors: skip`): insides of openable objects aren't textured or checked; keep them closed. |
| **Coverage** | **Build what the reference shows, and only that** (⚙ `coverage: reference-only`), but **close the set**: plain structure continues out of frame and behind the camera so light, bounce, shadows and reflections stay right; no props outside the view. Unseen parts get real content only when the user asks (`reverse` / `full`), and then **geometry first, concept on top**: clay structure, a concept generated on the clay render, nothing new in `cam_reference`'s frame. [Details](pipeline/PIPELINE.md#7b-beyond-the-reference--coverage-reverse--full). |
| **Backdrop** | Beyond windows and openings, three layers by distance: real geometry (0–5 m), image cards (5–50 m), emissive backplate (50 m+). Only when the reference shows a view (⚙ `backdrop: auto`). Backdrops are seen by the camera, through glass and in reflections, but **don't light the room**. |
| **Lighting** | **Match the reference image.** No default recipe: derive the lights from the reference and verify with comparisons. In Unreal, rebuild the lighting from the final Blender setup and match it to the final Blender render. |
| **Asset reuse** | **Build each asset once**, then instance it (linked duplicates). Check the shared library (`library/`) before building; publish approved assets to it. ⚙ `library_reuse`. **With Marso on, search the Marso library before generating any asset**, whatever the routing says. |
| **Kit-first** | With ⚙ `goal: kit-first` the images are **guide images** with roles and the product is the **kit**: modelled parts that join through connectors, with a contract, built in rounds of one family (10 to 20 parts) from a backlog and published to `library/kits/` as one entry. The Marso kit skills run it and win; **kit parts are never generated**. The example assembly resembles the primary guide image and uses kit parts only: a missing part goes on the backlog, never in as a one-off mesh. The kit contract is locked after round 1. It stops when the backlog is empty or the user says so. **A kit is never the agent's own choice: modular building happens only when the user explicitly asks for it.** **Two rules for every kit that is asked for:** **settle the light on the clay assembly before tuning any part's shape or surface**, and **give each part family its variation from the start** (three or four seeded variants, on free faces only; one building's finishes and one-off features in a list outside the kit). |
| **Unreal** | **The user's own edits in a generated Unreal level win**: no rebuild, sync or lighting pass may undo them; if a needed change conflicts with one, ask first. With ⚙ `level_layout: user` (default `blender`), the level's arrangement is the user's and Blender's layout is a rough draft. Only assets go to Unreal (new ones into the asset zoo). Nothing is placed from Blender's layout unless the user asks, and nothing the user moves, adds or deletes is synced either way. Cycles-only helper lights aren't rebuilt as Unreal lights without the user's agreement. The export refuses to run while the geometry gates fail. The pilot covers the material routes and light types the scene has. A few changed assets go over as a partial sync, not a full export. **Nanite on every mesh it can draw** (⚙ `ue_nanite: all`): only glass, translucent and decal meshes and the near-clip list stay classic. Plain PBR goes on Marso's parent materials where they fit. Check frames with `quick_shot.py`; Movie Render Queue only for renders judged against Blender. Full text: [tools.md](pipeline/tools.md), [PIPELINE.md](pipeline/PIPELINE.md#unreal-pass-order-and-speed). |
| **Asset zoo** | With ⚙ `asset_zoo: on` (default `off`), the Unreal level holds an **asset zoo** out of the camera's view, a floor with one copy of every asset, for the user to copy assets from and place by hand. **Every new asset is added to it**, automatically: `export_ue.zoo_list()` lists it, `scripts/ue/zoo.py` places it after each sync. The zoo is only ever added to: nothing in it is moved, changed or removed. [Details](pipeline/rules.md#project-rules). |
| **Versioning** | Commit locally at each phase checkpoint and after rule changes (standing permission). **Push or upload only when the user asks.** Only the newest two `.blend` versions per environment stay on disk; older ones are in Git history. Commit `.blend` files only at phase checkpoints. Never commit secrets. |
| **Style** | Photoreal by default. ⚙ `style`, set per environment in the brief. |
| **Tools** | **Marso is used when it's installed** (⚙ `use_marso: auto`: on when the add-on is installed and signed in to, off otherwise; the agent never installs it or asks the user to get it). AI 3D generation is on by default (⚙ `use_3d_generation`); the Tripo route and retopology run through Marso. Running without Marso is untested. Without Marso: images from any image AI; 3D generation only through a generator the user names, otherwise assets are modelled; tileable materials made seamless in Blender in place of Retexture. ⚙ `use_3d_generation: off`: scripted modelling only; what would be generated comes from the Marso library if it fits, otherwise it's modelled. [Steps](pipeline/PIPELINE.md#tool-toggles--use_marso-use_3d_generation). |
| **Image AI** | Marso `generate_image` by default for concept and prop reference images (without Marso, any image AI the user has). ⚙ `image_generator`. Images the user supplies always win. |

## The pipeline (summary)

Every environment lives in `environments/<env-id>/` (copy `sensei/templates/environment/`) and must stay **portable**: relative paths to textures and images inside its own folder, helper snapshots in its `scripts/lib/`, a `README.md` and `scripts/render.py` (the template's `scripts/` holds the pattern). Each phase in detail: [sensei/pipeline/PIPELINE.md](pipeline/PIPELINE.md); the full summary table with outputs: [rules.md](pipeline/rules.md#the-pipeline-summary).

| # | Phase | What it produces | Skill(s) / tools |
| --- | --- | --- | --- |
| 0 | **Reference & brief** | `refs/reference.png`, `brief.md`. **User review** only when the agent generated or rendered the image. | Marso `generate_image` |
| 1 | **Base layout & reference camera** | Base structure at real scale in grey clay, `cam_reference`, first comparison, a provisional key light | `marso-blender-blockout` / `-asset`, `reference_compare.py` |
| 2 | **Decompose** | `manifest.md`: every visible object, deduplicated into asset types, library checked first, a route per type | project + `marso` |
| 2b | **Proxy blockout** | A correctly sized grey box per instance, matched to the reference before anything is built. **User review** (the grey layout). | `proxies.py`, `validate_placement.py` |
| 3 | **Pilot** | One modelled and one generated asset taken all the way to lit, in place | all |
| 4 | **Build assets** | Modelled assets (shape gate, UV atlas, review pack); generated assets (reference images and 3D jobs as batches, intake, repair). **User review** (= model approval before Retexture). | `marso-blender-reference`, `-asset`, `-uv`, `marso`, [generated-intake](pipeline/generated-intake.md) |
| 5 | **Materials** | Retexture, Marso tileables, procedural shaders, masked fixes on generated textures | `marso-blender-texture` (its rules win) |
| 6 | **Compose** (kits only, and kits only on the user's explicit request) | Kit assembled through connectors | `marso-blender-compose` |
| 7 | **Dress** | Large assets, then smaller, then clutter, wear and decals. | [dressing](pipeline/dressing.md) |
| 8 | **Light to the reference** | Lighting iterated until the comparison matches. **User review** (the lit scene), then final renders | [lighting](pipeline/lighting.md) |
| K | **Kit-first** (⚙ `goal: kit-first`, instead of 0–8) | Guide images and kit brief (**user review**) → schedule, contract, backlog → per round: masters (**user review**) → clay example, lit → UVs and look (**user review** of the example) → publish the kit → next round | `marso-make-kit` order; `marso-blender-kit`, `-compose`; `kit_check.py`, `publish_kit()` |
| 9 | **Export to Unreal** | After the final Blender renders. Fixed order: trace → bake (Unreal closed) → export → defer heavy builds → **pilot** → bulk import → versioned parents once → instances/slots/level → finish heavy builds → light and match ([PIPELINE.md](pipeline/PIPELINE.md#unreal-pass-order-and-speed)) | project + `unreal-mcp` |

## Routing rule: how each asset gets built

The decision is **simplicity, precision and repetition vs visual complexity**, not "human-made vs organic". Judge **how hard the shape is to model**, not the object's category: a cup is one spun profile and a handle. **Model first whenever the shape is simple**; generating a simple shape only buys its texture, which Retexture or a procedural shader gives a modelled shape too. Record each asset type's route in `manifest.md`. The full table with examples: [rules.md](pipeline/rules.md#routing-rule-how-each-asset-gets-built); read it at phase 2.

| Route | For |
| --- | --- |
| **Model** | Base structure; mechanisms and things that move or must fit; simple, boxy, flat or repeated items; spun profiles (cups, bottles, vases, columns); objects of simple jointed parts (lamps, stands, racks); fine, airy organic forms (ferns, grasses: generators return them as lumps); readable text and flat artwork (never generated into a mesh) |
| **Generate** (image → 3D) | Moulded, detail-dense manufactured objects (electronics, appliances, machinery, ornate fittings); soft, deformable or organic forms (upholstery, fabric, broad-leaved plants, trees, rocks, figures); composite clutter, generated as one object |
| **Generate + repair** | A generated asset with a broken functional or precise part: rebuild that part with modelled geometry, keep the body's UVs and normals |
| **Split** | An object with a simple part and a complex part: model the simple part, generate only the complex one |
| **Set piece** | One object made of many repeated parts (stall, stocked shelf, shop display): `marso-set-piece` → `marso-blender-set-piece` |
| **Kit** | **Not a default: only when the user explicitly asks for a kit or modular building**. Without that, repeating structure is script-modelled base structure with linked duplicates. Then: structure that repeats across rooms or buildings, `marso-blender-kit` → `marso-blender-compose` |
| **Tileable material** | Surfaces: a Marso tileable at a fixed physical scale set by the UVs |
| **Hybrid-bake** (*untested*) | A hero asset that must open or fit but should look like a photo |

**Fall back both ways.** If modelling can't reach the reference's look after a fair attempt, generate it; if a generated asset can't be repaired within the regeneration limit, model it. Log the switch and the reason in `log.md` and the manifest. An explicit user instruction ("generate this", "model that") always overrides the default route.

## Generated-asset intake

Generated meshes are not drop-in: they come back unscaled, with moving parts fused, and sometimes with mushy detail. Keep the raw import untouched in `30_Generated_source`. On a working copy, fix scale, orientation and origin, clean it up, review it as PBR and as wireframe, then **repair rather than regenerate** (rebuild bad parts with modelled geometry; fix materials with masks on only the affected regions). Record the model ID, settings, source image and job/asset IDs. Details: [sensei/pipeline/generated-intake.md](pipeline/generated-intake.md).

## Reference comparisons

Full text: [sensei/pipeline/rules.md](pipeline/rules.md#reference-comparisons).

- `cam_reference` (in `70_Cameras`) reproduces the reference image's framing. Set it up in phase 1 with `setup_reference_camera()` and don't move it afterwards; extra hero cameras are separate.
- Every check renders from `cam_reference` with `compare_to_reference()`: the render (PNG), a side-by-side and a 50 % overlay (WebP) in `renders/compare/<label>_*`.
- Checks happen at the base layout, after dressing, during and after lighting, and at the final. Log the differences found and the fixes in `log.md`.
- Each modelled asset type also passes the `marso-blender-reference` shape gate on its own before it is textured.
- **Judge whole objects, not numbers alone.** From the dressed scene on, every comparison gate also runs the per-object check (`object_compare.compare_objects()`), and you write one **read** line per main object: what the reference shows → what ours shows. **A mismatch in the read blocks the gate even when the numbers pass.** When many neutral objects shift the same way, fix the light or the grade, not the materials one by one.
- **Repeated reviews (critic loops)**: a critic's finding is advice, measured before acting. Record every round with `sensei/scripts/review_ledger.py`. A change that would undo an earlier one, or two critics asking for opposites, goes to the user as an A/B instead. The loop stops at the plateau (⚙ `review_plateau`). Full text: [PIPELINE.md](pipeline/PIPELINE.md#when-reviews-repeat-critic-loops).

## Blender scene conventions

Full text, with the reasons behind each rule: [sensei/pipeline/rules.md](pipeline/rules.md#blender-scene-conventions).

- Metric, scene unit scale 1.0, 1 BU = 1 m, Z-up. A 1.8 m scale figure lives in `00_Layout`.
- **Normals face outward**, and materials keep back-face culling on (alpha cards and single planes are two-sided and tagged `two_sided`). Unreal culls back faces, so a flipped face is a hole there. A new mesh helper gets audited on its first use.
- **Wood grain runs along the piece**, never across it. **Tile Mapping nodes carry no rotation** (Unreal drops it): turn a swatch by baking the turn into the UVs.
- **A block (dressed stone, voussoir, jamb, quoin) is unwrapped as one net from its show face**, never box-projected face by face, so its sides continue the front's texture (`bevel_shading.unfold_blocks()`, checked by `block_seams()`).
- **No coplanar overlaps (no Z-fighting)**: two objects never share an exposed face. Checking only from `cam_reference` isn't enough.
- **No concave or bow-tie quads**: Unreal triangulates quads itself and can cut a concave one along the outside diagonal, so a sliver folds out past the face that Blender never shows. `audit_normals.gate()` fails them; `split_concave()` repairs them.
- Standard collections (from `setup_scene.py`): `00_Layout`, `10_Kit_Masters`, `20_Props_Modelled`, `30_Generated` (with `30_Generated_source`), `40_Assembly`, `50_Dressing`, `60_Lighting`, `70_Cameras`, `90_Archive`. Base structure goes in `40_Assembly` (kits: `10_Kit_Masters` → `40_Assembly`). Repeated props are linked duplicates.
- Object names: `<env>_<kind>_<name>_v##`, e.g. `alley_arch_wall_v01`, `alley_prop_crate_v01`, `alley_gen_dumpster_v01`. Materials: `<asset>__<style>__<role>__v01`, renamed only after a Marso job has finished applying.
- Files: `environments/<env-id>/blend/<env-id>_v###.blend`; increment the version at each phase checkpoint.
- Textures: external files in `environments/<env-id>/textures/` with relative paths; pack only a delivery copy.
- One Marso Studio project per environment, named `<env-id> — <title>`. Select it before the first generation, save the `.blend` so the choice persists, and record it in `brief.md`.

## Tools (short)

One line each. Function names, gate thresholds, fixes and the Unreal scripts: [sensei/pipeline/tools.md](pipeline/tools.md).

| Need | Use |
| --- | --- |
| Blender control, modelling, shaders, lighting, renders | Official Blender MCP |
| Reference camera and whole-scene comparisons | `sensei/scripts/blender/reference_compare.py` |
| Per-object check against the reference | `sensei/scripts/blender/object_compare.py` |
| Shape check of one modelled asset; UVs of modelled assets | `marso-blender-reference`; `marso-blender-uv` |
| Proxy blockout | `sensei/scripts/blender/proxies.py` |
| Placement (floating, intersecting) | `sensei/scripts/blender/validate_placement.py` |
| Normals and topology (concave and bow-tie quads: `split_concave()`); smooth bevels; one net per block | `sensei/scripts/blender/audit_normals.py`; `sensei/scripts/blender/bevel_shading.py` (`smooth_bevels()`, `unfold_blocks()`) |
| Coplanar faces | `sensei/scripts/blender/coplanar_check.py` |
| Material classes, small glass, missing or mis-tagged maps | `sensei/scripts/blender/material_class_check.py` |
| Wood grain and rotated tile mapping | `sensei/scripts/blender/wood_grain_check.py` |
| Tileable displacement decisions; where displaced parts meet and the fix for hidden faces standing out of a join; a Cycles look at the relief that splits edges like the export | `sensei/scripts/blender/tile_displacement.py` (`decide()`, `joins()`, `open_joins()`, `soften_edges()`, `review_on()`); Unreal proof `sensei/scripts/unreal/verify_displacement.py` |
| Tileable seams (a band along the tile's edges) | `sensei/scripts/blender/tileable_seam.py`: `seam_report()` on every tileable's albedo; on a fail `make_seamless()` and `already_tiled` |
| Backdrops | `sensei/scripts/blender/backdrop.py` |
| GPU and the fast Cycles preset | `sensei/scripts/blender/gpu.py` (`ensure_gpu()`; Cycles defaults to the CPU otherwise) |
| Slow renders | `save_render_snapshot()` → `sensei/scripts/render_queue.py`, as a background command |
| Marso generation, Retexture, PBR, image materials, batches | Marso add-on command interface (`bridge.commands`, `batch_submit`); `sensei/scripts/blender/marso_queue.py` only for jobs the batch commands don't cover |
| UV islands of generated meshes (fragmented or overlapping); fold repair that keeps the generator's islands | `sensei/scripts/blender/uv_islands.py` (`gate()`, `repair_folds()`) |
| Generated-asset intake and review; library publishing | `sensei/scripts/blender/generated_intake.py`, `asset_review.py`; `library_publish.py` (`publish()` one asset, `publish_kit()` a whole kit) |
| Modular kits: contract present, unit scale, connectors, names | `sensei/scripts/blender/kit_check.py` (the kit itself belongs to `marso-blender-kit`) |
| Unreal builds, check frames, parents, user edits | `sensei/scripts/unreal/` (`ue_py.py`, `ue_mcp.py`, `quick_shot.py`, `rs_parents.py`, `user_edits.py`, `preflight.py`, `mi_tools.py`, `heavy_builds.py`) + `unreal-mcp` skills |

## Per-environment files

| File | Purpose |
| --- | --- |
| `brief.md` | The reference image, what it shows, scale, layout, cameras, viewing distances, budgets, Studio project, settings overrides, approval locks. |
| `refs/reference.png` + `refs/README.md` | The reference image (the target) and any supporting references with their roles; `refs/props/` holds the generated prop reference images. Kit-first: `refs/guide_##.png` with roles, and no `reference.png`. |
| `manifest.md` | Every asset type: route, count, dimensions, status, generation IDs. The single source of truth for progress. Kit-first: the backlog of rounds. |
| `appearance-brief.md` | Shared style identity (Marso appearance-brief format). |
| `kit.md` | Mirror of the `Marso Kit` Text datablock, when kits are used. |
| `log.md` | A **Current state** block at the top (phase, latest `.blend`, Unreal state, locks, open issues), **rewritten at every phase checkpoint**, then the short dated log of decisions, user feedback, comparison findings, failures and fixes. **The block stays under 3 KB and names the newest `.blend`**: replace it, never add to it; history goes in the entries. `python sensei/scripts/check_state.py <env>` checks both. |
| `renders/compare/` | Reference comparisons from `cam_reference` at each check, plus the Unreal-vs-Blender comparisons. |

## Quality gates

Full text: [rules.md](pipeline/rules.md#quality-gates).

- **Reference (user, only when the agent generated or rendered the image):** the reference image and brief are agreed. A picture the user brings is the target as is.
- **Base layout:** the clay comparison from `cam_reference` matches the reference's composition, proportions and scale.
- **Proxy blockout (user, the grey layout):** the box comparison matches, the proxies pass `validate_placement`, every asset type has target dimensions.
- **Pilot:** one modelled and one generated asset look right lit in place before batch work.
- **Asset pass (user):** modelled assets have the review pack (`finish_check` at `pass` or `partial`), the shape comparison and the UV report passing; generated assets a PBR + wireframe review and `uv_islands.gate()` passing. This is the model approval the Marso texture skill needs before Retexture.
- **Dressed scene:** the comparison matches layout and density, `validate_placement` reports **0 unexplained issues**, the per-object check shows no unexplained mismatch, the manifest's counts agree with the scene, and the [review pass](pipeline/PIPELINE.md#review-pass) lists what was and wasn't checked.
- **Lighting (user, the lit scene, before the final renders and Unreal):** the comparison matches the reference's light direction, colour, contrast and exposure, and the per-object check passes ([lighting.md](pipeline/lighting.md)).
- **Geometry (at every gate from the base layout on, and before any engine export):** `audit_normals.gate(modelled())`, `coplanar_check.gate()` (**0 exposed overlaps**), `material_class_check.gate()` (it also fails displaced tileables that open where two parts meet, and fins of faces hidden in a join: `tile_displacement.open_joins()` after any build or move; it also closes exposed arrises, `soften_edges()`) and `wood_grain_check.gate()` all pass, and a back-face-culled review shows no holes or flicker. A gate isn't passed while any of these checks hasn't run. **A check that checked nothing fails** (the gates raise on 0 objects). **Headless Blender jobs run with `--python-exit-code 1`, and launchers delete the old result file before starting**, so a crash never reads as a pass.
- **Tileables:** every tileable's albedo passes `tileable_seam.seam_report()` (or was re-cut with `make_seamless()`).
- **Kit-first** (instead of the reference, layout, proxy, dressed and lighting gates): guide set agreed (user); contract written and one connection measured; each round's masters pass the kit skill's checks, `kit_check.gate()` and the geometry gates and get model approval (user); the example uses kit parts only, with connection residuals in tolerance and `validate_placement` clean (user); `publish_kit()` ran.
- **Final:** the final comparison plus any extra cameras the brief asks for; close-up and low-angle looks; `validate_placement` clean; manifest fully `done` or explicitly deferred; `.blend` saved with every texture resolving.

## Repository hygiene

- **The Marso skills and Marso's Unreal plugin are installed from upstream**, not kept in this repository ([sensei/pipeline/setup.md](pipeline/setup.md) explains how): the skills from [mxr-software/marso-skills](https://github.com/mxr-software/marso-skills), the plugin source from [mxr-software/virtuoso-add-on-unreal-engine](https://github.com/mxr-software/virtuoso-add-on-unreal-engine). Don't put project rules into them. Each Unreal project's `Plugins/Marso/` is built from the upstream plugin and may need local fixes for newer engine versions; the built `Binaries/` stay out of Git.
- If a Marso skill is wrong or has gaps, note it in `sensei/pipeline/marso-notes.md`. If a project rule contradicts a skill, the skill wins: fix the rule and add the row to `sensei/pipeline/marso-precedence.md`.
- Keep API keys and account details out of every file. Enter credentials in the add-on UI only.
- Large binaries (`.blend`, generated meshes, textures, renders, video) stay in `environments/*/` or `library/`; don't duplicate them elsewhere. Git LFS tracks them (`.gitattributes`); `.gitignore` excludes Blender backups, caches and local settings.
- **Search skips noise** (`.ignore`): content search leaves out each environment's `scripts/lib/` helper snapshots (use `sensei/scripts/blender/` and `sensei/scripts/unreal/`, the current versions), renders, Unreal project folders and the generated workflow page. File-name search still lists them; name the path to search inside one.
- Keep this file short. New rules go here as one or two lines and in full into `sensei/pipeline/rules.md`; stories about what went wrong go into `sensei/pipeline/lessons.md`.
