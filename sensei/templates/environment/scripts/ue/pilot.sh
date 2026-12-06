#!/usr/bin/env bash
# Unreal pilot (pipeline phase 9): before the bulk import, take one object per risk category through the whole
# Unreal path and look at it. Editor open on this environment's project with Python remote execution on.
#   bash environments/<env-id>/scripts/ue/pilot.sh [label]
# Picks the objects (export/ue/pilot.json), imports only those (textures, meshes, parents if needed, instances,
# slots), builds the pilot level (<level>_Pilot) with the lights and a close-up camera per object, renders the
# reference view and every close-up, and writes renders/ue/<label>_sheet.webp (reference view first, one labelled
# tile per object). Project, level and engine come from scripts/ue_config.json (scripts/env_config.py).
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE/../../../.."     # project root
E=environments/$(basename "$(dirname "$(dirname "$HERE")")")
CFG="python $E/scripts/env_config.py"
UE_ROOT="${UE_ROOT:-$($CFG engine_root)}"   # stops here, with the reason, while ue_config.json is unset
export UE_ROOT
PILOT_MAP=$($CFG pilot_level_name)
LABEL=${1:-pilot}
UEPY="python sensei/scripts/unreal/ue_py.py file"
$UEPY $E/scripts/ue/build_assets.py pilot_select 2>&1 | grep -E "^pilot|Error|Traceback"
$UEPY $E/scripts/ue/build_assets.py pilot_import 2>&1 | grep -E "^(textures|meshes|parents|instances|assigned)|Error|Traceback" | cut -c1-200
CAMS=$($UEPY $E/scripts/ue/build_level.py pilot 2>&1 | grep -E '^\{' | python -c "import sys,json; d=json.loads(sys.stdin.read()); print(' '.join(d.get('pilot_cameras', [])))")
echo "pilot cameras: $CAMS"
render() {   # label camera
  rm -f "$E/renders/ue/$1.png"
  $UEPY $E/scripts/ue/render_ue.py "$1" 8 "$2" "$PILOT_MAP" 2>&1 | grep -E "queued|Error|Traceback"
  for i in $(seq 1 200); do [ -f "$E/renders/ue/$1.png" ] && break; sleep 3; done
  sleep 2
}
render "${LABEL}_reference" cam_reference
for c in $CAMS; do render "${LABEL}_${c#cam_pilot_}" "$c"; done
python - "$E" "$LABEL" $CAMS <<'PY'
import os, sys, json
from PIL import Image, ImageDraw
env, label, cams = sys.argv[1], sys.argv[2], sys.argv[3:]
pil = {p["category"]: p for p in json.load(open(os.path.join(env, "export", "ue", "pilot.json"), encoding="utf-8"))["pilot"]}
tiles = [(f"{label}_reference", "reference view (pilot objects only)")]
tiles += [(f"{label}_{c[len('cam_pilot_'):]}", f"{c[len('cam_pilot_'):]}: {pil.get(c[len('cam_pilot_'):], {}).get('why', '')}") for c in cams]
W, H, cols = 640, 360, 3
rows = (len(tiles) + cols - 1) // cols
sheet = Image.new("RGB", (cols * W, rows * (H + 28)), (14, 15, 17))
d = ImageDraw.Draw(sheet)
for k, (name, cap) in enumerate(tiles):
    p = os.path.join(env, "renders", "ue", name + ".png")
    x, y = (k % cols) * W, (k // cols) * (H + 28)
    if os.path.exists(p):
        sheet.paste(Image.open(p).convert("RGB").resize((W, H)), (x, y))
    d.text((x + 8, y + H + 6), cap[:90], fill=(236, 237, 240))
out = os.path.join(env, "renders", "ue", f"{label}_sheet.webp")
sheet.save(out, quality=90)
print("sheet:", out)
PY
