#!/usr/bin/env bash
# One Unreal iteration (editor open on this environment's project with Python remote execution on): rebuild the level
# (all) or only the lighting (lights) from export/ue/manifest.json + export/ue/ue_lighting.json, render cam_reference
# with Movie Render Queue, compare with the target (scripts/ue_compare.py: the final Blender render, or the
# reference image with final_target: unreal).
#   bash environments/<env-id>/scripts/ue/iterate.sh ue_002 [lights|all|none] [temporal_samples] [user_asked]
# With level_layout: user (brief.md) build_level.py stops unless the run carries user_asked; use `none` to only
# render and compare.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE/../../../.."     # project root
E=environments/$(basename "$(dirname "$(dirname "$HERE")")")
UE_ROOT="${UE_ROOT:-$(python $E/scripts/env_config.py engine_root)}"   # stops here, with the reason, while ue_config.json is unset
export UE_ROOT
LABEL=${1:?label}
MODE=${2:-lights}
TS=${3:-16}
ASKED=${4:-}
if [ "$MODE" != "none" ]; then
  python sensei/scripts/unreal/ue_py.py file $E/scripts/ue/build_level.py $MODE $ASKED 2>&1 | grep -E '^\{|Error|Traceback' | cut -c1-600
fi
rm -f $E/renders/ue/$LABEL.png
python sensei/scripts/unreal/ue_py.py file $E/scripts/ue/render_ue.py $LABEL $TS 2>&1 | grep -E "queued|Error|Traceback"
python - "$E/renders/ue/$LABEL.png" <<'PY'
import os, sys, time
p = sys.argv[1]
t = time.time()
while time.time() - t < 900:
    if os.path.exists(p):
        time.sleep(3); print("rendered in", round(time.time() - t), "s"); break
    time.sleep(3)
else:
    raise SystemExit("render timeout")
PY
python $E/scripts/ue_compare.py renders/ue/$LABEL.png
