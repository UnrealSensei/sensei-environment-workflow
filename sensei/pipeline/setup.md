# Setup

How to install everything this workflow needs on your own machine, and how the agent checks the setup at the start of a session ([../WORKFLOW.md](../WORKFLOW.md)). The workflow runs on Windows, macOS and Linux wherever Blender and the Marso add-on run; the Blender launcher in the project skill is a Windows PowerShell script, so a few steps below are Windows-first and give the manual route for other systems.

## Using it with your agent

The workflow is installed **into the user's project folder**, which may be empty or already hold their own files: the installer adds `sensei/` (this workflow), `environments/`, `library/` and the Blender bootstrap skill in `.claude/skills/`, and never removes or replaces anything already there. The README's [Installing it into your project](../../README.md#installing-it-into-your-project) has the steps. **Claude Code** loads the rules through the block the installer adds to the project's `CLAUDE.md` (`@sensei/WORKFLOW.md`); it also picks up the project skill and the SessionStart hook in `.claude/`. **Other agents** are pointed to [WORKFLOW.md](../WORKFLOW.md) from `AGENTS.md`. Either way, the agent reads the rules from `sensei/WORKFLOW.md` and the files under `sensei/pipeline/`, and you talk to it in chat: you don't need to touch Blender.

**Updating:** download the workflow again and rerun the installer. It updates only the files it installed and nobody changed since, keeps any file you edited (and lists it), and refreshes only its own marked blocks in `CLAUDE.md`, `AGENTS.md`, `.gitignore`, `.gitattributes` and `.ignore`.

New environments are copied from `sensei/templates/environment/` into `environments/<env-id>/`.

## Prerequisites

| Needed | What it's for | How to get it |
| --- | --- | --- |
| **Blender 5.2 or newer** | Builds and renders every scene. | [blender.org/download](https://www.blender.org/download/). On Windows the bootstrap finds the newest install under `C:\Program Files\Blender Foundation\Blender X.Y\` (the default); for another location, set `blender_exe` in `.claude/blender-bootstrap.json`. |
| **Official Blender MCP server** | Lets the agent drive Blender (`execute_blender_code`, scene summaries, viewport renders, screenshots). | [blender.org/lab/mcp-server](https://www.blender.org/lab/mcp-server/): install its Blender extension (the bridge answers on `localhost:9876`) and register the MCP server with your agent as the page describes. In Claude Code it's registered at user level (`~/.claude.json`) with `BLENDER_PATH` pointing to the Blender executable, so it works in every project. The `marso-blender-setup` skill walks through it. |
| **Marso add-on and a Marso account** (optional) | Used when it's installed (⚙ `use_marso: auto`): image generation, Retexture, PBR, tileable materials, 3D generation (Hunyuan, Meshy and others), the Marso library. Without it the workflow runs on Blender alone: assets are modelled and materials made in Blender (untested so far). The agent never installs it for you. | [marso.app/plugins/blender](https://marso.app/plugins/blender): sign in, download the add-on zip and install it in Blender with *Install from Disk* (or `bpy.ops.extensions.package_install_files`). The public repository index `https://marso.app/plugins/blender/repo/index.json` names the current zip and its SHA-256. Enter your Marso API key in the add-on's preferences yourself, never in chat or in a file. From 1.20.0 the add-on updates itself through its bridge (`find_update`, `install_update`). |
| **Marso skills** | The tool basis: the methods, helpers and gates the agent follows at each phase ([marso-precedence.md](marso-precedence.md)). | [github.com/mxr-software/marso-skills](https://github.com/mxr-software/marso-skills): copy each **complete folder** under `skills/core/`, `skills/blender/` and `skills/workflows/` into your agent's skills folder, e.g. `~/.claude/skills/<name>/` for Claude Code (see the upstream README for other install routes). Install the copies; don't edit them, and don't copy skill text into this repository (some of the scene skills are under a proprietary licence). Skills installed mid-session may only appear in a new session. The list is below. |
| **Unreal Engine 5.x** (optional) | Phase 9, when an environment exports to Unreal. | [unrealengine.com](https://www.unrealengine.com/). Add the **Marso Unreal plugin** ([github.com/mxr-software/virtuoso-add-on-unreal-engine](https://github.com/mxr-software/virtuoso-add-on-unreal-engine)) to the Unreal project's `Plugins/Marso/` and build it as its README describes for your engine version; keep the built `Binaries/` out of Git. Then install the **unreal-mcp skills**: in Claude Code, the plugin `unreal-engine-skills-for-claude-code` from the `claude-plugins-official` marketplace, installed with `/plugin` in a terminal `claude` session. The environment's Unreal pipeline scripts start from `sensei/templates/environment/scripts/`. |
| **Git LFS** | Versions `.blend` files, meshes, textures and renders ([.gitattributes](../../.gitattributes)). | [git-lfs.com](https://git-lfs.com/), then `git lfs install` once. |
| **Python 3.10+ with Pillow** | The command-line scripts (`check_state.py`, `review_ledger.py`, `render_queue.py`) and image checks outside Blender (`tileable_seam.py` also needs numpy). | [python.org](https://www.python.org/downloads/), on `PATH` as `python`; then `python -m pip install pillow numpy`. |

The **hosted Marso MCP** (`mcp__marso__*` tools) is optional and unused: the Marso skills reach Marso only through the add-on inside Blender.

## Marso skills (the tool basis)

**Tool basis:** the **Marso skills**, 25 of them: core `marso`, `marso-generate`, `marso-image`, `marso-library`, `marso-scene`, `marso-scene-decompose`, `marso-scene-graph`, `marso-set-piece`; Blender `marso-blender-setup`, `-reference`, `-asset`, `-uv`, `-kit`, `-texture`, `-compose`, `-set-piece`, `-blockout`, `-place-scene`, `-scene-assets`, `-camera`, `-render`; named workflows `marso-make-asset`, `marso-make-kit`, `marso-make-set-piece`, `marso-make-realistic`. The upstream Unreal skills (`skills/unreal/marso-unreal-*`, `marso-dress-level`, `marso-stage-set-piece`) aren't used by this workflow yet. Upstream source and the commit the workflow was checked against: [marso-notes.md](marso-notes.md). **Don't put project-specific rules in the skills**; project additions live in `pipeline/`. **Where a Marso skill and this pipeline cover the same step, the Marso skill wins**: load the skill the phase names, follow its method, helpers, gates and handoffs, and add the project layer only where the skill is silent (reference image and camera, settings, locks, coverage, per-object check, Unreal target, Git, naming). If a project rule contradicts a loaded skill, follow the skill and fix the rule. The reconciled overlaps are in [marso-precedence.md](marso-precedence.md).

**Updating:** check upstream for new commits (`gh api repos/mxr-software/marso-skills/commits`) when the user asks, or at most once a week. Reinstall the changed skill folders from upstream, then re-read them against [marso-precedence.md](marso-precedence.md) as described in [marso-notes.md](marso-notes.md).

## Versions known to work

| Component | Version |
| --- | --- |
| Blender | 5.2.3 (5.2.0+ is what the Marso skills ask for) |
| Marso add-on | 1.22.8 (the skills' baseline is 1.21.2; native batch Retexture needs 1.22.0+). Changes and pitfalls per version: [marso-notes.md](marso-notes.md#add-on). |
| Marso skills | upstream commit `5ca045f` (Claude plugin `marso` 0.3.2) |

## Machine setup (check at the start of every session)

The project folder is portable: rules, scripts, the bootstrap skill, environments and Git history (with LFS objects) all travel with it, and the SessionStart hook finds the project through `${CLAUDE_PROJECT_DIR}`. Skills, the Blender MCP server, Blender and its add-ons are installed **per machine**, so on a new computer they may be missing. At session start, the agent checks the list below, installs anything missing before other work (standing permission), then tells the user what was installed and whether the session needs a restart to pick it up. Keep project files free of machine paths: refer to files relative to the project folder.

| Needed | How to tell it's missing | Install |
| --- | --- | --- |
| **Marso skills**: the 25 listed above | Not in the session's skill list, or the installed copies differ from upstream | Copy each complete folder from upstream into the skills folder (see *Prerequisites*). Skills copied mid-session may only appear in a new session. |
| **Project skill** `blender-marso-bootstrap` | Not listed | Nothing to install: it lives in `.claude/skills/` and travels with the folder. If it's missing, the copy is incomplete. |
| **Blender** 5.2+ | Bootstrap reports "No Blender install found" | The user installs it (default location on Windows), or sets `blender_exe` in `.claude/blender-bootstrap.json`. |
| **Blender MCP extension** (official) | Bootstrap can't enable it, or MCP doesn't answer on port 9876 | `marso-blender-setup` skill (its official Blender MCP route). |
| **Marso add-on** (optional, ⚙ `use_marso: auto`) | Not installed, or not signed in | **Not installed by the agent.** If it's missing, say once that the workflow runs without Marso and carry on. If the user has it, keep it current with the bridge's `install_update`; the user enters the Marso API key in the add-on UI, never in chat or files. |
| **Blender MCP server** in the agent (`mcp__blender__*` tools in Claude Code) | Those tools aren't in the session | `marso-blender-setup` skill (official Blender MCP route); registered per user, not in this project. |
| **Unreal skills** (`unreal-mcp` and others; phase 9 only) | Only needed when an environment exports to Unreal | See *Prerequisites*. |
| **Git LFS** | `git lfs version` fails | Install Git LFS, then `git lfs install`. |
| **`CLAUDE.md`** | Missing, or no longer the one line `@AGENTS.md` | Recreate it with that one line. Keep editing `WORKFLOW.md` only. |

**Starting Blender:** the agent opens Blender on demand with the project skill `blender-marso-bootstrap` (Windows: `.claude/skills/blender-marso-bootstrap/scripts/start_blender.ps1`). On macOS or Linux, start Blender yourself and run the in-Blender part: `blender [file.blend] --python .claude/skills/blender-marso-bootstrap/scripts/blender_bootstrap.py -- --relay`. It enables the MCP and Marso add-ons, starts the MCP server, puts Cycles on the GPU and configures Marso's storage. The Blender-status SessionStart hook in `.claude/settings.json` calls Windows PowerShell; on other systems remove that hook if it reports an error.

## Marso add-on: what it offers for 3D

The add-on's `create_3d_asset` (and the `batch_submit` route) offers **Tripo H3.1** (the default generator here), **Hunyuan 3D 3.1 Pro** (the fallback), **Tripo P2** (from 1.20.0: low-poly, 500–50k faces; untested here), Meshy 6, 7 and 7.1. It always returns a textured mesh, and the Create panel holds one image at a time.

**Marso Retopology** (add-on 1.22.8+, the `retopology_state` and `retopology` commands, Marso's `3d-remesh` node) gives the clean topology and clean UVs this workflow uses on every generated mesh (⚙ `poly_mode: marso-retopo`):
- `topology`: `triangles` (a GLB, 500–20,000 faces, the target approximate) or `quads` (an FBX that keeps quads, 500–10,000 faces, the target met). `face_limit` sets the target; `adaptive: true` lets Marso choose (adaptive triangles, or 10,000 quads).
- `bake: true` (the default) carries the source's colours onto the **new UVs** with a baked normal map. Other PBR maps are not kept, so run `pbr_generate` on the result.
- The result is imported **beside** the original at the same size; the original is never changed. A mesh unchanged since it came from Marso is wired from its Studio node (nothing uploaded); otherwise it's uploaded (up to 150 MB). The result records the remesh node as its Studio source, so a Retexture of it branches from there.
- It needs the plan feature `custom_polycount`; `retopology_state` gives the limits, whether it can run and whether a run is in progress. Only one retopology runs at a time.

Other add-on changes: 1.20.0 adds condition images for PBR/Retexture, Retexture `mode`/`workflow`/`result`, `image_material` displacement and tiling, library collections, and a self-updater; 1.22.x adds Retexture variants and condition images to batches and makes every paid submit safe to resend (no double charges); 1.22.8 adds Marso Retopology, `generate_swatch` for tileables, `repeat` on PBR materials and a read-only marketplace (`marketplace_get` is a purchase); changes and pitfalls are in [marso-notes.md](marso-notes.md#add-on). 1.13.2 adds a Studio project picker (`save_to_state`, `list_studio_projects`, `set_save_project`, `create_studio_project`), batches (`batch_submit` … `batch_wait`), scene images and scene assets from crops (`generate_scene_image`, `scene_reference`, `scene_mesh`, `import_scene_asset`), library search (`find_in_library`, `search_library`), `mint_status`, `sim_info` and `reset_look`.

