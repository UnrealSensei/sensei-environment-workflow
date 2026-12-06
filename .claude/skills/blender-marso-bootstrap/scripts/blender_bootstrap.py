"""Runs inside Blender (``blender [file.blend] --python blender_bootstrap.py -- [options]``).

Makes a Blender session ready for agent work:
  * saves a new .blend at ``--create PATH`` when Blender started without a file,
  * enables the Blender MCP and Marso extensions (and remembers that in the user preferences),
  * starts the MCP bridge server (localhost:9876) if its auto-start has not already,
  * gives Marso permanent cache/downloads folders when none are configured,
  * optionally connects Marso to Marso Agents (``--relay``).

Options (after ``--``):
  --create PATH   save the current (startup) scene to PATH; ignored when a file is already open
  --setup PATH    with --create: exec this scene-setup script before the first save
  --relay         switch on "Connect to Marso Agents" and connect
  --status PATH   write a JSON status report to PATH

Safe to run more than once: every step checks before it changes anything.
"""

import importlib
import json
import os
import sys
import traceback

import addon_utils
import bpy

STATUS = {"steps": [], "errors": []}


def log(msg):
    STATUS["steps"].append(msg)
    print("[bootstrap]", msg)


def fail(msg):
    STATUS["errors"].append(msg)
    print("[bootstrap] ERROR:", msg)


def parse_args(argv):
    args = argv[argv.index("--") + 1:] if "--" in argv else []
    opts = {"create": None, "setup": None, "relay": False, "status": None}
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--create" and i + 1 < len(args):
            opts["create"] = args[i + 1]; i += 1
        elif a == "--setup" and i + 1 < len(args):
            opts["setup"] = args[i + 1]; i += 1
        elif a == "--status" and i + 1 < len(args):
            opts["status"] = args[i + 1]; i += 1
        elif a == "--relay":
            opts["relay"] = True
        i += 1
    return opts


def find_extension(suffix):
    """Module name of an installed add-on/extension ending in ``.suffix`` (e.g. bl_ext.user_default.mcp)."""
    for mod in addon_utils.modules():
        name = mod.__name__
        if name == suffix or name.endswith("." + suffix):
            return name
    return None


def enable_addon(suffix, optional=False):
    name = find_extension(suffix)
    if not name:
        if optional:  # Marso is the user's choice (use_marso: auto): its absence is not an error
            log(f"{suffix} add-on is not installed: the workflow runs without it")
        else:
            fail(f"{suffix} add-on is not installed")
        return None, False
    if name in bpy.context.preferences.addons:
        log(f"{name} already enabled")
        return name, False
    addon_utils.enable(name, default_set=True, persistent=True)
    if name in bpy.context.preferences.addons:
        log(f"enabled {name}")
        return name, True
    fail(f"could not enable {name}")
    return name, False


def run_setup_script(path):
    """Exec a scene-setup script (e.g. sensei/scripts/blender/setup_scene.py) in a fresh namespace."""
    try:
        ns = {"__name__": "setup_scene", "__file__": path}
        with open(path, encoding="utf-8") as fh:
            exec(compile(fh.read(), path, "exec"), ns)
        log(f"ran setup script {os.path.basename(path)}: {ns.get('result')}")
    except Exception as exc:
        fail(f"setup script {path} failed: {exc}")


def create_file(path, setup=None):
    if bpy.data.filepath:
        log(f"file already open: {bpy.data.filepath}")
        return
    if os.path.exists(path):
        fail(f"{path} exists; not overwriting (open it instead)")
        return
    if len(bpy.data.objects) <= 3:
        # factory startup scene: drop the default cube (and, when a setup script provides its own
        # camera, the default camera and light too)
        defaults = [("Cube", "MESH")] + ([("Camera", "CAMERA"), ("Light", "LIGHT")] if setup else [])
        for name, kind in defaults:
            obj = bpy.data.objects.get(name)
            if obj is not None and obj.type == kind:
                bpy.data.objects.remove(obj)
    if setup:
        run_setup_script(setup)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=path)
    log(f"created {path}")


def mcp_running(mcp_name):
    try:
        server = importlib.import_module(mcp_name + ".mcp_to_blender_server")
        return bool(server.is_running())
    except Exception:  # module layout differs between versions
        return False


def start_mcp(mcp_name):
    if bpy.app.background:
        log("background mode: MCP server not started")
        return
    if mcp_running(mcp_name):
        log("MCP server already running")
        return
    result = bpy.ops.blmcp.server_start()
    if "FINISHED" in result:
        log("started MCP server")
    else:
        fail(f"MCP server did not start ({result})")


def marso_commands(marso_name):
    return importlib.import_module(marso_name + ".bridge.commands")


def configure_marso_storage(marso_name):
    cmds = marso_commands(marso_name)
    cfg = cmds.execute("get_configuration", {})
    if cfg.get("storage_configured") and not cfg.get("overridden"):
        log("Marso storage already configured")
        return False
    cache = cfg.get("cache_dir"); downloads = cfg.get("downloads_dir")
    if not cache or not downloads:
        fail("Marso reported no default cache/downloads folders")
        return False
    os.makedirs(cache, exist_ok=True); os.makedirs(downloads, exist_ok=True)
    cfg = cmds.execute("configure", {"cache_dir": cache, "downloads_dir": downloads, "persist": True})
    if cfg.get("storage_configured"):
        log(f"Marso storage saved: {cache} | {downloads}")
        return True
    fail("Marso storage could not be configured")
    return False


def connect_marso_relay(marso_name):
    prefs = bpy.context.preferences.addons[marso_name].preferences
    changed = False
    if not getattr(prefs, "relay_enabled", False):
        prefs.relay_enabled = True
        changed = True
    if bpy.app.background:
        log("background mode: Marso Agents not connected")
        return changed
    result = bpy.ops.marso.relay_connect()
    if "FINISHED" in result:
        log("Marso Agents connection started")
    else:
        fail(f"Marso Agents connect failed ({result}); check the Marso panel")
    return changed


def project_dir(opts):
    if opts.get("project"):
        return opts["project"]
    here = globals().get("__file__")
    if here:  # <project>/.claude/skills/blender-marso-bootstrap/scripts/blender_bootstrap.py
        return os.path.abspath(os.path.join(os.path.dirname(here), "..", "..", "..", ".."))
    return None


def configure_cycles_gpu(opts):
    """Make Cycles use the GPU (Blender defaults to CPU, which silently costs hours). Returns True if prefs changed."""
    root = project_dir(opts)
    path = os.path.join(root, "sensei", "scripts", "blender", "gpu.py") if root else None
    if not path or not os.path.exists(path):
        fail("sensei/scripts/blender/gpu.py not found; Cycles GPU not configured")
        return False
    prefs = bpy.context.preferences.addons.get("cycles")
    before = (prefs.preferences.compute_device_type, tuple(d.use for d in prefs.preferences.devices)) if prefs else None
    ns = {"__name__": "gpu"}
    with open(path, encoding="utf-8") as fh:
        exec(compile(fh.read(), path, "exec"), ns)
    report = ns["ensure_gpu"](save_prefs=False)
    for err in report["errors"]:
        fail(err)
    if report["backend"]:
        log(f"Cycles GPU: {report['backend']} {report['devices']}")
    after = (prefs.preferences.compute_device_type, tuple(d.use for d in prefs.preferences.devices)) if prefs else None
    return before != after


def run(opts):
    if opts.get("create"):
        create_file(opts["create"], opts.get("setup"))
    mcp_name, mcp_changed = enable_addon("mcp")
    marso_name, marso_changed = enable_addon("marso", optional=True)
    prefs_changed = mcp_changed or marso_changed
    try:
        prefs_changed |= configure_cycles_gpu(opts)
    except Exception as exc:
        fail(f"Cycles GPU setup: {exc}")
    if mcp_name:
        start_mcp(mcp_name)
    if marso_name:
        try:
            prefs_changed |= configure_marso_storage(marso_name)
            if opts.get("relay"):
                prefs_changed |= connect_marso_relay(marso_name)
        except Exception as exc:
            fail(f"Marso setup: {exc}")
    if prefs_changed:
        bpy.ops.wm.save_userpref()
        log("saved user preferences")
    STATUS["file"] = bpy.data.filepath
    STATUS["mcp_running"] = bool(mcp_name) and mcp_running(mcp_name)
    STATUS["marso"] = bool(marso_name)
    return STATUS


def write_status(path):
    if not path:
        return
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(STATUS, fh, indent=2)
    except OSError as exc:
        print("[bootstrap] could not write status:", exc)


def main():
    opts = parse_args(sys.argv)

    def deferred():
        # wait until the window and add-ons are fully up before calling operators
        try:
            run(opts)
        except Exception:
            fail(traceback.format_exc())
        write_status(opts["status"])
        return None

    if bpy.app.background:
        deferred()
    else:
        bpy.app.timers.register(deferred, first_interval=1.0)


if __name__ == "__main__":
    main()
