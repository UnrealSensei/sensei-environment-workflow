# Environment scripts: Blender → Unreal

The per-environment half of phase 9 ([sensei/pipeline/PIPELINE.md](../../../pipeline/PIPELINE.md#9-export-to-unreal)). They
travel with the environment when you copy `sensei/templates/environment/` to `environments/<env-id>/`. The shared half lives
in the workflow's `sensei/scripts/unreal/` (`ue_py.py`, `rs_parents.py`, `user_edits.py`, `preflight.py`, `heavy_builds.py`,
`quick_shot.py`, `save_all.py`); [sensei/pipeline/tools.md](../../../pipeline/tools.md) describes both.

## Configure first

Nothing in these scripts names an environment. They take the **environment id** from their own folder
(`environments/<env-id>/scripts/`) and derive the rest from it: the name prefix (`<env>` in `<env>_<kind>_<name>_v##`,
the id with `-` turned into `_`) and the Unreal content root (`/Game/<EnvId>`, the id in PascalCase).

**`ue_config.json`** holds the Unreal side. Fill it in before the first Unreal step; every script stops with a clear
message while a `<placeholder>` is left.

| Key | Meaning |
| --- | --- |
| `ue_project` | The `.uproject`, absolute or relative to the environment folder, e.g. `UEMyEnv/UEMyEnv.uproject` |
| `level` | The main level the scripts build, guard and render: a package path (`/Game/MyEnv/Maps/L_MyEnv`) or a bare name (then in `<content_root>/Maps/`). The pilot level is the same name plus `_Pilot`. |
| `content_root` | Optional. Where assets go; default `/Game/<EnvId>` |
| `engine_root` | Optional. Default: the `UE_ROOT` variable, else the engine the `.uproject` names under `C:/Program Files/Epic Games/UE_<version>` |
| `name_prefix` | Optional. The `<env>` part of object names, if it isn't the id with `-` turned into `_` |

Settings come from **`brief.md`'s Settings overrides** (defaults in [sensei/pipeline/settings.md](../../../pipeline/settings.md)):
⚙ `level_layout` (`user`: scripts that place actors from Blender's layout need the flag `user_asked`), ⚙ `asset_zoo`
(`on`: `ue/zoo.py` keeps the zoo), ⚙ `ue_nanite` (`all` / `dense`), ⚙ `final_target` (what `ue_compare.py` compares
with). `env_config.py` reads both files for every script; from the shell, `python scripts/env_config.py level` (or
`project_dir`, `engine_root`, `setting asset_zoo off`, ...) prints a value.

Lighting tunables are in `export/ue/ue_lighting.json`, written with starting values by the first `build_level.py`
run. Blender-side hooks: an object's custom property `ue_export` (True/False) overrides what counts as scene content,
`ue_full_fallback` keeps every triangle in an openwork mesh's Nanite fallback, `zoo_only` exports an asset for the zoo
without placing it, `helper` / `cycles_only` / `helper_linking` mark Cycles-only lights, and `role = "height_fog"` or
`"local_fog"` on a volume picks how `build_level.py` rebuilds it.

## What each script does

| Script | Runs in | Does |
| --- | --- | --- |
| `env_config.py` | anywhere | Environment id, prefix, project, level, engine, settings (above) |
| `export_ue.py` | Blender | Traces scene content into `export/ue/`: `prepare()`, `material_entry()`, `export_meshes(n)`, `write_manifest()`, partial syncs `update_assets([...])` and `add_assets([...], retire=...)`, `zoo_list()`, `instance_materials()`, `update_light_links()` |
| `export_job.py` | Blender, headless | Runs the geometry gates (refuses on a failure; `-- force` skips them), then a full export |
| `bake_ue.py`, `bake_job.py` | Blender (job: headless, resumable) | Bakes what Unreal can't rebuild from parameters into `export/ue/bakes.json` (never reorder that file) |
| `nearclip_job.py` | Blender, headless | Objects cut by `cam_reference`'s clip start → `export/ue/nearclip.json` |
| `render.py` | shell | Headless Blender render or reference comparison of the newest `.blend` |
| `ue/build_assets.py <step>` | Unreal | Textures, meshes (Nanite deferred), `finish_builds`, versioned parents, material instances (Marso parents where they fit, decals under one master switch), slots, `object_materials`, `sync <meshes>`, pilot, `zoo` |
| `ue/build_level.py [all\|lights\|pilot]` | Unreal | The level from the manifest: actors, lights, sky, fog, cameras, post process; keeps the user's hand edits |
| `ue/level_guard.py` | Unreal | Stops the level scripts unless exactly the main level is open; `level_layout: user` gate |
| `ue/replace_actors.py <old> <new>` | Unreal | Swaps a few builder actors for new asset types without a rebuild |
| `ue/zoo.py` | Unreal | The asset zoo behind the camera: adds what it doesn't show yet, never moves or removes |
| `ue/check_cameras.py` | Unreal | Low-angle and close-up check cameras (`export/ue/check_cameras.json`) |
| `ue/render_ue.py <label>` | Unreal | Movie Render Queue frame into `renders/ue/<label>.png` |
| `ue_compare.py <render>` | shell | Unreal render beside its target, with region means |
| `ue/pilot.sh`, `ue/import_all.sh`, `ue/update_bakes.sh`, `ue/iterate.sh` | shell | The phase 9 steps below, chained |

Unreal scripts run through remote execution from the project root:
`python sensei/scripts/unreal/ue_py.py file environments/<env-id>/scripts/ue/<script>.py <args>` (the `.sh` scripts set
`UE_ROOT` from `env_config.py`).

## Order (phase 9)

1. **Trace and bake** (Unreal closed): in Blender `export_ue.prepare()`; bake with `bake_job.py`.
2. **Export**: `blender -b <blend> --python-exit-code 1 --python scripts/export_job.py`.
3. **Defer heavy builds**: `python sensei/scripts/unreal/heavy_builds.py <project dir> defer`, restart the editor.
4. **Preflight**: `python sensei/scripts/unreal/preflight.py environments/<env-id>`.
5. **Pilot**: `bash environments/<env-id>/scripts/ue/pilot.sh`, look at the sheet, fix what it shows.
6. **Bulk import**: `bash environments/<env-id>/scripts/ue/import_all.sh` (textures, meshes, parents once,
   instances, slots, `finish_builds`); after new bakes, `ue/update_bakes.sh`.
7. **Level**: `build_level.py all` (with `level_layout: user` only when the user asked, flag `user_asked`).
8. **Finish heavy builds**: `heavy_builds.py <project dir> restore`, restart the editor.
9. **Light and match**: `bash .../ue/iterate.sh ue_001 lights`, one value at a time in `ue_lighting.json`; quick
   frames with `sensei/scripts/unreal/quick_shot.py`; `ue/check_cameras.py` for close-up and low-angle looks.

**Later changes go over as a partial sync**, not a full export: in Blender `export_ue.update_assets([...])` (or
`add_assets([...], retire=[...])` for a new asset type), then `build_assets.py sync <mesh,mesh>`; a swapped actor
with `replace_actors.py`. With `asset_zoo: on` every sync also adds new assets to the zoo. Save at the end of a task
with `sensei/scripts/unreal/save_all.py`.
