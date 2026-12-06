"""Quick check frames from a level camera's position (a real-time engine renders a frame in
milliseconds; Movie Render Queue with its Lumen warm-up and temporal samples is for the final Blender-match renders).

    python sensei/scripts/unreal/quick_shot.py <out.png> <camera label>        (from the shell)

Captures the LEVEL viewport from the camera actor's location and rotation through the editor's MCP tool
EditorAppToolset.CaptureViewport: the level's own renderer and grade, no editor UI, and the user's viewport is not
moved. The MCP server is started (ModelContextProtocol.StartServer) when it doesn't answer.

Why not the alternatives:
  - AutomationLibrary.take_high_res_screenshot shoots whichever viewport is ACTIVE: with a material editor open it
    returned the material's preview sphere, and the displacement check compared two spheres. It also waited 30+ s
    while the editor was in the background ("Use less CPU when in background").
  - A SceneCapture2D ignored the level's manual exposure and came out white.
The field of view is the level viewport's, not the camera's, and it is ONE unsettled frame (Lumen, shadows): use it for
A/B and "does it show" checks, compare quick shots only with quick shots, and use render_ue.py / iterate.sh for anything
judged against the Blender render.
"""
import base64
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
NO_ANNOTATIONS = {"gridSpacing": 0, "gridExtent": 0, "gridHeight": 0, "maxLabelDistance": 0,
                  "classFilter": {"refPath": "/Script/Engine.StaticMeshActor"}, "maxLabels": 0}


def _run(args):
    return subprocess.run([sys.executable] + args, capture_output=True, text=True)


def camera_pose(label):
    code = ("import unreal, json\n"
            "EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)\n"
            f"c = next((a for a in EAS.get_all_level_actors() if a.get_actor_label() == {label!r}), None)\n"
            "l, r = (c.get_actor_location(), c.get_actor_rotation()) if c else (None, None)\n"
            "print('POSE ' + json.dumps(None if c is None else {'location': {'x': l.x, 'y': l.y, 'z': l.z},"
            " 'rotation': {'pitch': r.pitch, 'yaw': r.yaw, 'roll': r.roll}, 'scale': {'x': 1, 'y': 1, 'z': 1}}))\n")
    r = _run([os.path.join(HERE, "ue_py.py"), "exec", code])
    line = next((l for l in r.stdout.splitlines() if l.startswith("POSE ")), None)
    pose = json.loads(line[5:]) if line else None
    if pose is None:
        raise RuntimeError(f"camera {label!r} not in the level ({r.stdout[-300:]})")
    return pose


def _mcp_owner():
    """Process id listening on the MCP port (Windows), or None."""
    from urllib.parse import urlparse
    port = urlparse(os.environ.get("UE_MCP_URL", "http://127.0.0.1:8000/mcp")).port or 8000
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"(Get-NetTCPConnection -State Listen -LocalPort {port} -ErrorAction SilentlyContinue | "
                        "Select-Object -First 1).OwningProcess"], capture_output=True, text=True)
    t = r.stdout.strip()
    return int(t) if t.isdigit() else None


def capture(pose, out):
    # run inside the editor (ue_py.py file), sys.executable is UnrealEditor.exe, so every _run below would start
    # another editor process and the capture would fail
    if os.path.basename(sys.executable).lower().startswith("unrealeditor"):
        raise RuntimeError("quick_shot runs from the shell's Python, not inside the editor (ue_py.py file): there "
                           "sys.executable is UnrealEditor.exe and each call would start another editor")
    # with two editors open on one project only the first holds the MCP port, so the frame
    # would come from that editor whatever UE_PID says (ue_py.py refuses two editors without UE_PID).
    want = os.environ.get("UE_PID")
    if want:
        owner = _mcp_owner()
        if owner is not None and owner != int(want):
            raise RuntimeError(f"the MCP port belongs to editor {owner}, not UE_PID {want}: this frame would show "
                               "the other editor. Close one editor, or capture with a SceneCapture2D in UE_PID's.")
    args = json.dumps({"captureTransform": pose, "bShowUI": False, "annotations": NO_ANNOTATIONS})
    for attempt in (1, 2):
        r = _run([os.path.join(HERE, "ue_mcp.py"), "call", "EditorToolset.EditorAppToolset", "CaptureViewport", args])
        if "UNREACHABLE" in r.stdout and attempt == 1:
            _run([os.path.join(HERE, "ue_py.py"), "exec",
                  "import unreal; unreal.SystemLibrary.execute_console_command(None, 'ModelContextProtocol.StartServer')"])
            time.sleep(2)
            continue
        try:
            img = json.loads(r.stdout)["returnValue"]["image"]["data"]
        except Exception:
            raise RuntimeError(f"CaptureViewport failed: {r.stdout[-400:]} {r.stderr[-300:]}")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        open(out, "wb").write(base64.b64decode(img))
        return out
    raise RuntimeError("the editor's MCP server doesn't answer")


def main():
    out = os.path.abspath(sys.argv[1])
    t0 = time.time()
    capture(camera_pose(sys.argv[2]), out)
    print(f"quick_shot {out} camera {sys.argv[2]} in {time.time() - t0:.2f} s")


if __name__ == "__main__":
    main()
