"""Run Python inside a running Unreal Editor through the PythonScriptPlugin's remote execution (local only).

Needs, in the project's Config/DefaultEngine.ini:
    [/Script/PythonScriptPlugin.PythonScriptPluginSettings]
    bRemoteExecution=True

    python sensei/scripts/unreal/ue_py.py file  path/to/script.py [args...]   runs the file (sys.argv = [path, args...])
    python sensei/scripts/unreal/ue_py.py exec  "print(unreal.SystemLibrary.get_engine_version())"
    python sensei/scripts/unreal/ue_py.py eval  "unreal.EditorLevelLibrary.get_editor_world().get_name()"

Uses the engine's own remote_execution.py (found under UE_ROOT, default the newest
C:/Program Files/Epic Games/UE_5.*). Prints the editor's output; exit code 1 if the command raised.
"""
import glob
import json
import os
import sys
import time


def _engine_root():
    root = os.environ.get("UE_ROOT")
    if root:
        return root
    cands = sorted(glob.glob("C:/Program Files/Epic Games/UE_5.*"), key=lambda p: [int(x) for x in p.rsplit("_", 1)[-1].split(".")])
    return cands[-1]


sys.path.insert(0, os.path.join(_engine_root(), "Engine", "Plugins", "Experimental", "PythonScriptPlugin", "Content", "Python"))
import remote_execution as rex  # noqa: E402


def _pid_of(r, node_id):
    r.open_command_connection(node_id)
    try:
        res = r.run_command("import os; print('PID%d' % os.getpid())", unattended=True, exec_mode="ExecuteFile",
                            raise_on_failure=False)
    finally:
        r.close_command_connection()
    txt = " ".join(o.get("output", "") for o in res.get("output", []))
    i = txt.find("PID")
    return int(txt[i + 3:].split()[0]) if i >= 0 else None


def connect(timeout=20.0, project_hint=None, settle=2.0):
    """Connect to THE editor. Two editors open on one project (e.g. the user opens a second one, which loads the level
    from disk, while the agent keeps writing into the first, unsaved: the new parts are then 'missing' in the editor
    the user is looking at) make "the first node that answers" a coin toss.
    So: wait `settle` seconds for every node to answer, and if more than one is on the same project, refuse unless
    UE_PID names the editor's process id (Get-Process UnrealEditor shows each one's start time)."""
    r = rex.RemoteExecution()
    r.start()
    t0 = time.time()
    seen, first = {}, None
    while time.time() - t0 < timeout:
        for n in r.remote_nodes:
            seen[n["node_id"]] = n
        nodes = list(seen.values())
        if project_hint:
            nodes = [n for n in nodes if project_hint.lower() in (n.get("project_name", "") or "").lower()]
        if nodes and first is None:
            first = time.time()
        if first is not None and time.time() - first >= settle:
            break
        time.sleep(0.25)
    nodes = list(seen.values())
    if project_hint:
        nodes = [n for n in nodes if project_hint.lower() in (n.get("project_name", "") or "").lower()]
    if not nodes:
        r.stop()
        raise RuntimeError("no Unreal Editor with remote execution found")
    want = os.environ.get("UE_PID")
    if want:
        pick = [n for n in nodes if _pid_of(r, n["node_id"]) == int(want)]
        if not pick:
            r.stop()
            raise RuntimeError(f"no Unreal Editor with remote execution has process id {want}")
        node = pick[0]
    else:
        by_proj = {}
        for n in nodes:
            by_proj.setdefault((n.get("project_root") or n.get("project_name") or "").lower(), []).append(n)
        dup = [v for v in by_proj.values() if len(v) > 1]
        if dup:
            pids = [_pid_of(r, n["node_id"]) for n in dup[0]]
            r.stop()
            raise RuntimeError(f"{len(dup[0])} Unreal Editors are open on {dup[0][0].get('project_name')} (process ids "
                               f"{pids}): a script could write into the one the user isn't using, and saving either "
                               "overwrites the other. Set UE_PID to the editor the user works in, and tell the user.")
        node = nodes[0]
    r.open_command_connection(node["node_id"])
    return r


def run(command, mode, project_hint=None):
    r = connect(project_hint=project_hint)
    try:
        return r.run_command(command, unattended=True, exec_mode=mode, raise_on_failure=False)
    finally:
        r.stop()


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 1
    kind, payload = argv[1], argv[2]
    hint = os.environ.get("UE_PROJECT")
    if kind == "file":
        path = os.path.abspath(payload).replace("\\", "/")
        args = json.dumps([path] + argv[3:])
        cmd = (f"import sys, runpy\nsys.argv = {args}\n"
               f"runpy.run_path({path!r}, run_name='__main__')")
        res = run(cmd, rex.MODE_EXEC_FILE, hint)
    elif kind == "exec":
        res = run(payload, rex.MODE_EXEC_FILE, hint)
    else:
        res = run(payload, rex.MODE_EVAL_STATEMENT, hint)
    for o in res.get("output", []):
        print(o.get("output", "").rstrip())
    if res.get("result") not in (None, "None", ""):
        print(res["result"])
    return 0 if res.get("success") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
