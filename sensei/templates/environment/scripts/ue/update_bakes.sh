#!/usr/bin/env bash
# After scripts/bake_ue.py (bake_job.py): bring the bakes into the open Unreal Editor (this environment's project):
# new textures only, the meshes that got a UE_bake UV layer, parents (new switches), instances + bake variants,
# assignment. Imports run in batches so each remote call stays short.
#   bash environments/<env-id>/scripts/ue/update_bakes.sh
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE/../../../.."     # project root
E=environments/$(basename "$(dirname "$(dirname "$HERE")")")
UE_ROOT="${UE_ROOT:-$(python $E/scripts/env_config.py engine_root)}"   # stops here, with the reason, while ue_config.json is unset
export UE_ROOT
S=$E/scripts/ue/build_assets.py
run() { python sensei/scripts/unreal/ue_py.py file "$S" "$@" 2>&1 | grep -E "^(textures|meshes|parents|instances|assigned)|Error|Traceback" || true; }
for i in $(seq 1 200); do              # 60 new textures per call until none is left
  OUT=$(run new_textures 0 60); echo "$OUT"
  echo "$OUT" | grep -qE "^textures 0 0 " && break
  echo "$OUT" | grep -qE "Error|Traceback" && exit 1
done
for ((i=0; ; i+=35)); do               # the meshes with a UE_bake layer, 35 per call
  OUT=$(run bake_meshes $i 35); echo "$OUT"
  echo "$OUT" | grep -qE "^meshes $i 0 " && break
  echo "$OUT" | grep -qE "Error|Traceback" && exit 1
done
run parents
run instances
run assign
echo "update_bakes done"
