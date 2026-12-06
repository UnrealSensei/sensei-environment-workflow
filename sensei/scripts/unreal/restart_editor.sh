#!/usr/bin/env bash
# Save everything, close the running Unreal Editor, reopen it on a project and wait until Python remote execution
# answers (needed after sensei/scripts/unreal/heavy_builds.py, whose setting is read only at editor start).
#   bash sensei/scripts/unreal/restart_editor.sh <path/to/Project.uproject or its folder> [timeout_s]
set -e
cd "$(dirname "$0")/../.."           # project root
export UE_ROOT="${UE_ROOT:-C:/Program Files/Epic Games/UE_5.8}"
P=${1:?project}
[ -d "$P" ] && P=$(ls "$P"/*.uproject | head -1)
WIN_P=$(cygpath -w "$(realpath "$P")" 2>/dev/null || echo "$P")
TIMEOUT=${2:-600}
timeout 60 python sensei/scripts/unreal/ue_py.py exec "import unreal; unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True, True); unreal.SystemLibrary.quit_editor()" >/dev/null 2>&1 || true
for i in $(seq 1 60); do tasklist 2>/dev/null | grep -qi UnrealEditor.exe || break; sleep 2; done
powershell -NoProfile -Command "Start-Process -FilePath '$UE_ROOT/Engine/Binaries/Win64/UnrealEditor.exe' -ArgumentList '\"$WIN_P\"'"
t=0
until timeout 25 python sensei/scripts/unreal/ue_py.py eval "1" >/dev/null 2>&1; do
  sleep 5; t=$((t + 30))
  [ $t -gt "$TIMEOUT" ] && { echo "editor did not answer within ${TIMEOUT}s"; exit 1; }
done
echo "editor ready: $P"
