---
name: blender-marso-bootstrap
description: Open this project's Blender file (or create one if the folder has none) with the Blender MCP server running and Marso enabled, storage configured and connected to Marso Agents. Use before any Blender MCP or Marso work in this project when the Blender tools cannot connect (localhost:9876), or when the user asks to open, start, set up or reconnect Blender/Marso. Not run at session start: the SessionStart hook only reports Blender's status.
---

# Blender + Marso bootstrap

Gets Blender ready for agent work without desktop control. Everything is scripted:

- `scripts/start_blender.ps1` (outside Blender): decides what to open and launches Blender.
- `scripts/blender_bootstrap.py` (inside Blender, via `--python`): enables the MCP and Marso extensions,
  starts the MCP bridge server, switches Cycles to the GPU (OptiX/CUDA/HIP via `sensei/scripts/blender/gpu.py`, saved to
  preferences), saves Marso's cache/downloads folders, connects Marso Agents, and creates the .blend when the
  folder had none.

The project's `.claude/settings.json` runs the launcher with `-StatusOnly` on every SessionStart: it never
opens Blender, it only reports as hook context ("Blender bootstrap: ...") whether the MCP is answering and
which file is open. Open Blender with this skill when a task actually needs it.

**Which environment it opens:** the one the user names in their request (pass `-Environment <env-id>`, the
folder name under `environments/`), else `active_environment` in `.claude/blender-bootstrap.json`. When the
work moves to a new environment for good, set `active_environment` so later sessions open straight into it.

Launch it **detached** so Blender survives the end of the agent's shell command (a plain run from the
agent's PowerShell/Bash gets closed with that shell):

```powershell
$p = (Get-Location).Path
$envName = ""   # the environment the user named, or "" to use active_environment
$extra = if ($envName) { " -Environment `"$envName`"" } else { "" }
Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CurrentDirectory = $p;
  CommandLine = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$p\.claude\skills\blender-marso-bootstrap\scripts\start_blender.ps1`"$extra" }
```

Then wait for port 9876 to answer and check `bpy.data.filepath`.

## When to run it yourself

Run it when a Blender MCP call fails with "Cannot connect to Blender at localhost:9876", or when the user
asks to (re)open Blender:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File ".claude/skills/blender-marso-bootstrap/scripts/start_blender.ps1" [-Environment <env-id>]
```

It prints one JSON line; read `systemMessage`. Add `-DryRun` to see what it would launch without launching.

| Situation | What it does |
| --- | --- |
| MCP already answering on 9876 | Nothing (even if a different project's file is open — check with `get_objects_summary`). |
| Environment set (`-Environment`, else `active_environment`), `.blend` files in `environments/<id>/blend/` | Opens `blend_file` from the config if set, else the only one, else the newest that is not a checkpoint copy (`untextured`, `prepatch`, `checkpoint`, `backup`, `_bak`, `_old`). |
| Environment set, no `.blend` yet | Starts Blender, runs `new_file_setup` (standard collections, units, scale figure, camera), saves `environments/<id>/blend/<id>_v001.blend`. |
| No environment set | Opens `blend_file` or a `.blend` in the project root if there is one; otherwise starts Blender with an unsaved scene. Creates nothing. |
| The file is open in a Blender whose MCP is stopped | Does not open a second copy; reports it. Then start the server in that Blender (Preferences > Add-ons > MCP > Start) or ask the user to. |

Never start a second Blender while one already holds port 9876: only one can serve the MCP.

## Settings

`.claude/blender-bootstrap.json` (all keys optional):

```json
{ "active_environment": "<env-id>", "new_file_setup": "sensei/scripts/blender/setup_scene.py",
  "blend_file": "", "marso_relay": true, "wait_seconds": 45,
  "blender_exe": "C:\\Program Files\\Blender Foundation\\Blender 5.2\\blender.exe" }
```

- `active_environment`: the `environments/<env-id>` folder being worked on (empty in a fresh clone). Set it when starting a new environment so the next session opens straight into it. `-Environment` overrides it for one run.
- `new_file_setup`: script run inside Blender before the first save of a newly created file.
- `blend_file`: explicit override, relative to the project folder.
- `marso_relay`: connect to Marso Agents (lets agents signed in to the user's Marso account use this
  Blender). Default true. Local Marso commands (retexture, generation via `bridge.commands`) work without it.
- `blender_exe`: default is the newest `C:\Program Files\Blender Foundation\Blender X.Y\blender.exe`.

## Re-running inside an open Blender

Every step checks before changing anything, so it is safe to apply to the running session through the MCP:

```python
ns = {"__name__": "bootstrap"}
exec(open(r"<project>/.claude/skills/blender-marso-bootstrap/scripts/blender_bootstrap.py").read(), ns)
result = ns["run"]({"create": None, "relay": True, "status": None, "project": r"<project>"})
```

`result["errors"]` lists anything that failed (missing MCP add-on, Marso storage, relay refused). Marso is optional (⚙ `use_marso: auto`): when its add-on isn't installed, the bootstrap logs that, sets `result["marso"]` to false and carries on; it never installs Marso.
