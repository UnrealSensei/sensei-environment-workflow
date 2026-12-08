# Sensei Environment Workflow

A workflow that lets an AI coding agent build a complete 3D environment in Blender from a single reference image: an interior, a building, a street, a landscape or a film set. It is photoreal by default and ready to export to Unreal Engine. You don't touch Blender. The agent drives it through the Blender MCP server. It models simple shapes by script, generates complex props with image-to-3D and textures them (through Marso, if you have it), lights the scene to match your image and checks every stage against it. The workflow optionally builds on the [Marso skills](https://github.com/mxr-software/marso-skills).

It installs into your own project folder, empty or not, and never removes or replaces anything already there: see [Installing it into your project](#installing-it-into-your-project). Your agent then follows the rules, phases, quality gates and scripts in `sensei/`.

![The workflow page, Simple view](sensei/pipeline/graph-assets/overview.jpg)

**See the whole flow:** [open the workflow page](https://unrealsensei.github.io/sensei-environment-workflow/sensei/pipeline/workflow-graph.html) in your browser, or open [`sensei/pipeline/workflow-graph.html`](sensei/pipeline/workflow-graph.html) from your project (it works offline). The **Simple** view shows the main path. **Advanced** shows every step, fallback, tool and setting. Click a card for its details.

## How it works

1. **You give it a reference image**, your own or one it generates and you approve. That image is the target.
2. **It lays out the base structure** in grey clay at real scale and sets up a camera matched to the image.
3. **It lists every object** in the image and picks a route for each. Simple shapes (boxes, spun profiles, jointed parts) are modelled by script. Moulded, organic or detail-dense ones are generated from an image and then repaired. Repeats are built once and instanced.
4. **It builds and textures the assets.** It uses Marso PBR textures, tileable materials at real scale for floors and walls, and procedural shaders only where they fit.
5. **It dresses the scene, then lights it** until a side-by-side with the reference matches.
6. **Optionally, it exports to Unreal Engine**, with Nanite meshes, material instances and lighting rebuilt from the Blender setup.

By default it stops three times for your review: after the grey layout, after the asset pass and after the lit scene, before the final renders and Unreal. If it generated the reference image itself, you pick that first; a picture you bring is used as is. Tell it not to stop (`review_mode: never-stop`) and it runs end to end, sending renders at each point. Whatever you tell it in chat overrides any rule in here.

The full guide is [`sensei/pipeline/PIPELINE.md`](sensei/pipeline/PIPELINE.md). The rules are in [`sensei/WORKFLOW.md`](sensei/WORKFLOW.md) (the short version the agent loads every session) and [`sensei/pipeline/rules.md`](sensei/pipeline/rules.md) (full text).

## What you need

| | |
| --- | --- |
| **An AI coding agent** that can use MCP servers and run scripts | Claude Code loads the rules through `CLAUDE.md` (`@sensei/WORKFLOW.md`). Codex and other agents are pointed to them from `AGENTS.md`. |
| **Blender 5.2 or newer** with the official Blender MCP server ([setup](sensei/pipeline/setup.md)) | How the agent controls Blender |
| *Optional:* **the [Marso](https://marso.app/plugins/blender) Blender add-on** and an account | Used when it's installed: image generation, image-to-3D, PBR textures, Retexture, the asset library (Marso credits). Without it the agent models every asset and makes the materials in Blender (untested so far). The agent never installs it for you. |
| *Optional:* **the [Marso skills](https://github.com/mxr-software/marso-skills)**, installed in your agent's skills folder | The modelling, UV, texturing, kit and scene methods the workflow optionally builds on |
| Python 3 with Pillow, Git and Git LFS | The helper scripts, and versioning large files |
| *Optional:* Unreal Engine 5 | Phase 9, the Unreal export. If you use Marso, add the [Marso Unreal plugin](https://github.com/mxr-software/virtuoso-add-on-unreal-engine) to your Unreal project too. |

Step-by-step setup: [`sensei/pipeline/setup.md`](sensei/pipeline/setup.md). Marso is used only when it's installed (`use_marso: auto`), and AI 3D generation can be switched off (`use_3d_generation: off`); both are explained in [`sensei/pipeline/settings.md`](sensei/pipeline/settings.md).

## Quick start

1. [Install the workflow into your project folder](#installing-it-into-your-project) and follow [`sensei/pipeline/setup.md`](sensei/pipeline/setup.md).
2. Open the project folder in your agent (a new session, so `CLAUDE.md` loads).
3. Give it a reference image, or describe the place you want, and ask it to build the environment, for example: *"Build this street corner as a photoreal environment."*
4. The agent creates `environments/<env-id>/` from [`sensei/templates/environment/`](sensei/templates/environment/). That folder holds everything for the environment: the brief, the reference image, an asset manifest, a log, the Blender files, textures, renders and, for the Unreal export, its Unreal project. It then works through the phases and comes back to you at each review point.

Settings such as `style`, `coverage`, `review_mode`, `final_target` and the polygon and texture budgets have defaults in [`sensei/pipeline/settings.md`](sensei/pipeline/settings.md). Change them for one environment in its `brief.md`, or just tell the agent.

## Installing it into your project

Start from your project folder. It can be empty or already hold your own files: **nothing in it is removed or replaced.** The easiest way is to open the folder in your agent, paste this repository's link and say *"install this"*. The agent then runs these steps (or run them yourself from the project folder):

```
git clone --depth 1 https://github.com/UnrealSensei/sensei-environment-workflow.git <temporary folder>
python <temporary folder>/sensei/scripts/install.py .
```

Then delete the temporary folder and start a new agent session in the project folder. The installer prints what it added and what it left alone.

What ends up in your project:

```
your-project/                   everything already here stays as it is
  CLAUDE.md                     yours, with one marked block added: @sensei/WORKFLOW.md (created if missing)
  AGENTS.md                     created with a pointer if missing; an existing one is left untouched
  .claude/skills/blender-marso-bootstrap/   the Blender start-up skill
  .gitignore, .gitattributes, .ignore       one marked block added to each (created if missing)
  sensei/                       the workflow: rules (WORKFLOW.md), pipeline/, scripts/, templates/, the workflow page
  environments/<env-id>/        one folder per environment, with its Blender files and Unreal project
  library/                      approved assets, shared by your environments
```

- **Your files win.** A file that's already there is never replaced, and the installer only appends its own marked block to `CLAUDE.md`, `AGENTS.md`, `.gitignore`, `.gitattributes` and `.ignore`. Where your rules in `CLAUDE.md` and the workflow's disagree, yours win. Its Git LFS rules cover only `sensei/`, `environments/` and `library/`, so your own files aren't affected. It never runs Git or deletes anything.
- **Already have an `AGENTS.md`?** It's left as it is: Claude Code reads `CLAUDE.md`. If you have no `CLAUDE.md`, the new one loads your `AGENTS.md` first, then the workflow. Using another agent too? Add `--agents-md` and a one-paragraph pointer is appended to your `AGENTS.md`.
- **Project holds other work too?** Add `--light`: `CLAUDE.md` then tells the agent to read `sensei/WORKFLOW.md` before environment, Blender or Unreal work, in place of loading it every session (about 10K tokens).
- **Updating:** download the workflow again and rerun the installer. It updates only the files it installed and nobody changed since; a file you edited is kept and listed. `--dry-run` shows what would happen first.
- **Using the repository on its own** works too: clone it and open the folder. It's laid out like an installed project.

## What's in here

| Path | What it is |
| --- | --- |
| [`sensei/WORKFLOW.md`](sensei/WORKFLOW.md) | The agent's instructions: the short version of every rule. `CLAUDE.md` loads it; `AGENTS.md` points to it |
| [`sensei/pipeline/`](sensei/pipeline/) | The full rules, the phase guide, settings, tools, setup, lessons from real runs and the workflow page |
| [`sensei/scripts/`](sensei/scripts/) | The installer and the checks and helpers the agent runs: the reference camera and comparisons, geometry gates (normals, coplanar faces, wood grain, material classes), placement, generated-asset intake and the Unreal helpers |
| [`sensei/templates/environment/`](sensei/templates/environment/) | What a new environment starts from, including the Blender to Unreal export scripts |
| [`environments/`](environments/) | Your environments go here |
| [`library/`](library/) | A shared library of approved assets, so each object is built once across projects |
| [`sensei/Design Language/`](sensei/Design%20Language/) | The visual style of the workflow page, read only when the page is rebuilt. It stays in this repository and isn't installed into your project |
| `index.html`, `.nojekyll` | Point the project's web address (GitHub Pages) at the workflow page |

Before you share your own fork, run `python sensei/scripts/check_public.py`. It lists local paths, email addresses, broken links and any term from your own private list (`.private-terms.txt`, one pattern per line, which Git never commits).

## Licence

[MIT](LICENSE). The Marso skills, add-on and plugin are separate products under their own terms.
