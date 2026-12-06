#!/usr/bin/env bash
# Bulk import into the open Unreal Editor (this environment's project, Python remote execution on), in the phase 9
# order (pipeline/PIPELINE.md, "Unreal pass"). Run the pilot first (scripts/ue/pilot.sh) and fix what it shows.
#   bash environments/<env-id>/scripts/ue/import_all.sh [--no-defer] [--skip-textures] [--skip-meshes]
#
#   0. distance fields deferred? (scripts/unreal/heavy_builds.py defer + editor restart); refuses otherwise
#   1. textures (all)      2. meshes, Nanite deferred      3. shared parents (built only if their version changed)
#   4. instances           5. slots                        6. finish_builds (Nanite on, one pass)
#   then: heavy_builds.py restore + editor restart (distance fields build once, in the background)
# Progress: export/ue/build_assets.log. Project and engine come from scripts/ue_config.json (scripts/env_config.py).
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE/../../../.."     # project root
E=environments/$(basename "$(dirname "$(dirname "$HERE")")")
CFG="python $E/scripts/env_config.py"
UE_ROOT="${UE_ROOT:-$($CFG engine_root)}"   # stops here, with the reason, while ue_config.json is unset
export UE_ROOT
PROJ=$($CFG project_dir)
S=$E/scripts/ue/build_assets.py
DEFER=1; SKIPT=; SKIPM=
for a in "$@"; do case $a in --no-defer) DEFER=;; --skip-textures) SKIPT=1;; --skip-meshes) SKIPM=1;; esac; done
run() { python sensei/scripts/unreal/ue_py.py file "$S" "$@" 2>&1 | grep -E "^(textures|meshes|parents|instances|assigned|finish_builds)|Error|Traceback" || true; }

if [ -n "$DEFER" ]; then
  LIVE=$(python sensei/scripts/unreal/ue_py.py eval "unreal.SystemLibrary.get_console_variable_bool_value('r.GenerateMeshDistanceFields')" 2>&1 | tail -1)
  if [ "$LIVE" != "False" ]; then
    echo "Distance fields are still on in the running editor ($LIVE)."
    echo "Run: python sensei/scripts/unreal/heavy_builds.py \"$PROJ\" defer   then: bash sensei/scripts/unreal/restart_editor.sh \"$PROJ\""
    echo "(or pass --no-defer to import with every build on)"
    exit 1
  fi
fi
NT=$(python sensei/scripts/unreal/ue_py.py file "$S" count 2>&1 | grep -oE "textures [0-9]+" | grep -oE "[0-9]+")
NM=$(python sensei/scripts/unreal/ue_py.py file "$S" count 2>&1 | grep -oE "meshes [0-9]+" | grep -oE "[0-9]+")
if [ -z "$NT" ] || [ -z "$NM" ]; then
  echo "build_assets.py count failed (editor not reachable, or scripts/ue_config.json still has a placeholder):"
  python sensei/scripts/unreal/ue_py.py file "$S" count 2>&1 | tail -5
  exit 1
fi
if [ -z "$SKIPT" ]; then for ((i=0; i<NT; i+=60)); do run textures $i 60; done; fi
if [ -z "$SKIPM" ]; then for ((i=0; i<NM; i+=25)); do run meshes $i 25 ${DEFER:+defer}; done; fi
run parents          # rebuilds (and then redoes instances + slots itself) only when rs_parents.VERSION changed
run instances
run assign
run finish_builds
echo "import_all done"
if [ -n "$DEFER" ]; then
  echo "Next: python sensei/scripts/unreal/heavy_builds.py \"$PROJ\" restore   then: bash sensei/scripts/unreal/restart_editor.sh \"$PROJ\""
fi
