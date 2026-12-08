"""Build the workflow skill tree: sensei/pipeline/workflow-graph.json + workflow-graph-simple.json -> sensei/pipeline/workflow-graph.html

Usage:  python sensei/scripts/build_workflow_graph.py

* The page has two views. **Simple** (the default) is sensei/pipeline/workflow-graph-simple.json: fewer cards, plain
  titles, no settings, fallbacks, tools or choices. **Advanced** (?view=advanced) is sensei/pipeline/workflow-graph.json,
  the full graph, which stays the single source of truth for the pipeline (nodes, edges, alternatives, AI roster).
  A switch at the top left moves between them.
* Visual language: "Design Language/02-skill-tree-design-language.html" (near-black canvas, fixed dot grid,
  16:9 image cards, coral edge-attached arrows, OR pills, hover lift + neighbour glow, pan/zoom/drag).
  Its embedded Open Sans @font-face rules are reused when that file is present.
* Card pictures: a card's `img` names a bundled picture in sensei/pipeline/graph-assets/ ("reference.jpg"), or is
  {"src": "<image in this repository>", "crop": [x, y, w, h]} (crop optional, centre 16:9 otherwise): that image
  is cut to 480x270 with Pillow and cached as sensei/pipeline/graph-assets/<card id>.jpg. Pictures are embedded, so the
  HTML is self-contained. Never edit the generated HTML by hand.
"""
import base64
import html
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # <project>/sensei
PROJECT = ROOT.parent
SRC = ROOT / "pipeline" / "workflow-graph.json"
OUT = ROOT / "pipeline" / "workflow-graph.html"
ASSETS = ROOT / "pipeline" / "graph-assets"
DESIGN_DIR = next((d for d in ROOT.iterdir() if d.is_dir() and d.name.lower() == "design language"), ROOT / "Design Language")
DESIGN = DESIGN_DIR / "02-skill-tree-design-language.html"
SIMPLE = ROOT / "pipeline" / "workflow-graph-simple.json"
SETTINGS = ROOT / "pipeline" / "settings.md"
DOC = ROOT / "pipeline" / "workflow-graph.md"
THUMB = (480, 270)


def embed(path):
    return "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode()


def thumbnail(node):
    spec = node["img"]
    if isinstance(spec, str):  # a bundled picture
        path = ASSETS / spec
        if not path.exists():
            raise SystemExit(f"workflow-graph.json: {node['id']}: no picture {path}")
        return embed(path)
    from PIL import Image  # only needed to cut a new picture
    path = Path(spec["src"])
    if not path.is_absolute():
        path = PROJECT / path if (PROJECT / path).exists() else ROOT / path
    im = Image.open(path).convert("RGB")
    W, H = im.size
    crop = spec.get("crop")
    if isinstance(crop, list):
        x, y, w, h = crop
        box = (x, y, x + w, y + h)
    else:  # centre crop to 16:9
        w, h = W, round(W * 9 / 16)
        if h > H:
            h, w = H, round(H * 16 / 9)
        box = ((W - w) // 2, (H - h) // 2, (W - w) // 2 + w, (H - h) // 2 + h)
    im = im.crop(box).resize(THUMB, Image.LANCZOS)
    ASSETS.mkdir(parents=True, exist_ok=True)
    out = ASSETS / f"{node['id']}.jpg"
    im.save(out, "JPEG", quality=84, optimize=True)
    return embed(out)


def settings_info(plain):
    """settings.md is the ground truth for each setting's default and option names; workflow-graph.json's
    settings_plain gives the plain one-liners the viewer shows. The build stops if they disagree."""
    info, problems = {}, []
    for line in SETTINGS.read_text(encoding="utf-8").splitlines():
        if not line.startswith("| `"):
            continue
        cells = line.strip().strip("|").split(" | ")
        if len(cells) < 4:
            continue
        name = cells[0].strip().strip("`")
        default = (re.findall(r"`([^`]+)`", cells[1]) or [cells[1].strip()])[0]
        codes = re.findall(r"`([^`]+)`", cells[1] + " " + cells[2])
        if name not in plain:
            info[name] = {"default": default, "summary": "", "options": []}
            continue
        summary, opts = plain[name]
        stray = [o for o in opts if o not in codes]
        if stray:
            problems.append(f"{name}: {stray} not in settings.md")
        unplain = [c for c in dict.fromkeys(re.findall(r"`([^`]+)`", cells[2])) if c not in opts]
        if unplain:
            print(f"note: {name} options without plain text (not shown): {unplain}")
        info[name] = {"default": default, "summary": summary,
                      "options": [{"code": o, "text": t, "default": o == default} for o, t in opts.items()]}
    if problems:
        raise SystemExit("settings_plain disagrees with settings.md: " + "; ".join(problems))
    return info


def simple_view():
    """The Simple view's data: its cards borrow the Advanced cards' cached pictures (graph-assets/<thumb_from>.jpg)."""
    data = json.loads(SIMPLE.read_text(encoding="utf-8"))
    ids = {n["id"] for n in data["nodes"]}
    bad = [e for e in data["edges"] if e[0] not in ids or e[1] not in ids]
    bad += [a for a in data.get("alternatives", []) if a[0] not in ids or a[1] not in ids]
    bad += [(l["from"], l["to"]) for l in data.get("loops", []) if l["from"] not in ids or l["to"] not in ids]
    if bad:
        raise SystemExit(f"workflow-graph-simple.json: arrows, choices or loops name cards that don't exist: {bad}")
    for n in data["nodes"]:
        src = n.pop("thumb_from", None)
        if src:
            path = ASSETS / f"{src}.jpg"
            if not path.exists():
                raise SystemExit(f"workflow-graph-simple.json: {n['id']}: no picture {path}")
            n["thumb"] = embed(path)
    return data


def font_faces():
    if not DESIGN.exists():
        return ""
    text = DESIGN.read_text(encoding="utf-8", errors="replace")
    return "\n".join(re.findall(r"@font-face\s*\{[^}]*\}", text))


def main():
    data = json.loads(SRC.read_text(encoding="utf-8"))
    for n in data["nodes"]:
        if "img" in n:
            n["thumb"] = thumbnail(n)
    data["settings_info"] = settings_info(data.pop("settings_plain", {}))
    on_cards = {s for n in data["nodes"] for s in n.get("settings", [])}
    missing = sorted(on_cards - set(data["settings_info"]))
    if missing:
        raise SystemExit(f"settings on cards but not in settings.md: {missing}")
    # The other direction: every setting in settings.md is on a card, or listed in settings_off_graph with a reason
    # (a setting deliberately left off the graph).
    off_graph = data.pop("settings_off_graph", {})
    unshown = sorted(set(data["settings_info"]) - on_cards - set(off_graph))
    if unshown:
        raise SystemExit(f"settings in settings.md on no card (add them to a card, or to settings_off_graph with a reason): {unshown}")
    stale = sorted(set(off_graph) & on_cards) + sorted(set(off_graph) - set(data["settings_info"]))
    if stale:
        raise SystemExit(f"settings_off_graph lists settings that are on a card or not in settings.md: {stale}")
    unplain = sorted(on_cards - {k for k, v in data["settings_info"].items() if v["summary"]})
    if unplain:
        raise SystemExit(f"settings on cards without plain text in settings_plain: {unplain}")
    # workflow-graph.md explains the page: its "Switchable cards" table must name every setting on a card.
    doc = DOC.read_text(encoding="utf-8")
    table = doc.split("## Switchable cards", 1)[1].split("\n## ", 1)[0] if "## Switchable cards" in doc else ""
    undocumented = sorted(s for s in on_cards if f"`{s}`" not in table)
    if undocumented:
        raise SystemExit(f"settings on cards missing from workflow-graph.md's Switchable cards table: {undocumented}")
    page = TEMPLATE.replace("/*FONTS*/", font_faces())
    page = page.replace("__TITLE__", html.escape(data["title"]))
    page = page.replace("__REPO_URL__", html.escape(REPO_URL))
    simple = simple_view()
    page = page.replace("/*VIEWS*/null", json.dumps({"simple": simple, "advanced": data}, ensure_ascii=False))
    OUT.write_text(page, encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB; simple {len(simple['nodes'])} nodes, "
          f"advanced {len(data['nodes'])} nodes, {len(data['edges'])} edges)")


# The small GitHub mark in the page's bottom-right corner links here (the workflow's files and folders).
REPO_URL = "https://github.com/UnrealSensei/sensei-environment-workflow"

TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Workflow Skill Tree</title>
<style>
/*FONTS*/
:root {
  --coral: #ff6144; --bg: #0e0f11; --panel: #13151a; --panel-2: #1e2028; --line: #2a2d35;
  --muted: #777; --loop: #ffc444; --gradient: linear-gradient(to right, #fa5853, #f46692 50%, #ffc444);
}
* { box-sizing: border-box; }
html, body { margin: 0; height: 100%; background: var(--bg); }
#wf {
  position: relative; height: 100vh; min-height: 560px; width: 100%; overflow: clip;
  background: radial-gradient(circle at 50% 20%, rgba(255,97,68,0.08), transparent 32%), var(--bg);
  color: #fff; font-family: "Open Sans", Arial, sans-serif; line-height: 1.55; user-select: none;
}
.wf-header { position: absolute; top: 18px; left: 28px; right: 28px; display: flex; justify-content: space-between;
  align-items: flex-start; gap: 16px; z-index: 10; pointer-events: none; }
.wf-subtitle { font-size: 13px; color: rgba(255,255,255,0.52); font-weight: 700; letter-spacing: .08em;
  text-transform: uppercase; text-shadow: 0 2px 10px rgba(0,0,0,.45); white-space: nowrap; }
.wf-hints { display: flex; gap: 12px; flex-wrap: wrap; justify-content: flex-end; }
.wf-hint { font-size: 12px; color: var(--muted); display: flex; align-items: center; gap: 6px; white-space: nowrap; }
.wf-hint span { background: var(--panel-2); border: 1px solid var(--line); border-radius: 4px; padding: 2px 7px; font-size: 11px; color: #aaa; }
.wf-canvas-wrap { position: absolute; inset: 0; overflow: hidden; touch-action: none; }
.wf-grid { position: absolute; inset: 0; pointer-events: none;
  background-image: radial-gradient(circle, rgba(42,45,53,0.52) 1px, transparent 1px); background-size: 32px 32px; }
.wf-canvas { position: absolute; inset: 0; cursor: grab; }
.wf-canvas.panning { cursor: grabbing; }
.wf-svg { position: absolute; top: 0; left: 0; width: 100%; height: 100%; pointer-events: none; overflow: visible; transform-origin: 0 0; }
/* line and head are both opaque and the whole arrow fades as one (opacity), so the line never shows through the head */
.wf-arrow { stroke: var(--coral); stroke-width: 2px; fill: none; opacity: .55; marker-end: url(#wf-arrowhead);
  transition: stroke-opacity .2s ease, stroke-width .2s ease; }
.wf-arrow.fallback { stroke: #555; stroke-dasharray: 5 4; stroke-linecap: round; stroke-width: 1.5px; opacity: .9; marker-end: url(#wf-arrowhead-grey); }
.wf-arrow.hl { opacity: 1; stroke-width: 3px; filter: drop-shadow(0 0 4px rgba(255,97,68,.55)); }
.wf-arrow.fallback.hl { stroke: #999; stroke-width: 2px; filter: none; }
.wf-alt { stroke: #555; stroke-width: 1.5px; stroke-dasharray: 5 4; stroke-linecap: round; fill: none; }
.wf-or rect { fill: url(#wf-grad); }
.wf-or text { fill: #fff; font: 700 9px "Open Sans", Arial, sans-serif; letter-spacing: .08em; }
.wf-node { position: absolute; top: 0; left: 0; cursor: pointer; transform-origin: 0 0; will-change: transform;
  transition: filter .2s ease; outline: none; color: inherit; text-decoration: none; }
.wf-node.dragging { z-index: 6; filter: drop-shadow(0 12px 32px rgba(255,97,68,.35)); transition: filter .2s ease; }
.wf-card { position: relative; width: 100%; border-radius: 8px; overflow: hidden; border: 1.5px solid var(--line);
  background: var(--panel); box-shadow: 0 4px 20px rgba(0,0,0,.45);
  transition: border-color .2s ease, box-shadow .35s ease, transform .5s ease; }
.wf-node.fallback .wf-card { opacity: .82; }
.wf-node:hover .wf-card, .wf-node.primary .wf-card {
  border-color: rgba(255,97,68,.78); transform: translateY(-4px);
  box-shadow: 0 0 0 1.5px rgba(255,97,68,.42), 0 0 18px 3px rgba(255,97,68,.28), 0 8px 28px rgba(255,97,68,.18); }
.wf-node.related .wf-card { border-color: rgba(255,97,68,.4); box-shadow: 0 0 0 1px rgba(255,97,68,.2), 0 4px 14px rgba(255,97,68,.12); }
.wf-thumb { width: 100%; height: 100%; display: block; object-fit: cover; pointer-events: none;
  background: linear-gradient(135deg, #20232c, #101217); transition: filter .2s ease; }
.wf-node.primary .wf-thumb { filter: brightness(1.14) saturate(1.1); }
.wf-caption { position: absolute; left: 0; right: 0; bottom: 0; padding: 14px 10px 8px; display: flex; align-items: center; gap: 7px;
  background: linear-gradient(to top, rgba(0,0,0,.9) 0%, rgba(0,0,0,0) 100%); font-size: 11px; font-weight: 700;
  letter-spacing: .04em; text-transform: uppercase; line-height: 1.3; opacity: 0; transition: opacity .2s ease;
  text-shadow: 0 1px 8px rgba(0,0,0,.85); }
.wf-caption { opacity: 1; }
.wf-node.selected .wf-caption { color: var(--coral); }
.wf-node:focus-visible .wf-card { outline: 3px solid rgba(255,97,68,.5); outline-offset: 3px; }
.wf-badge { position: absolute; top: -8px; left: -8px; background: var(--gradient); border-radius: 20px; padding: 3px 9px;
  font-size: 9px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; white-space: nowrap; z-index: 2;
  box-shadow: 0 2px 8px rgba(250,88,83,.4); }
.wf-badge.quiet { background: var(--panel-2); border: 1px solid var(--line); color: #aaa; box-shadow: none; }
.wf-meta { margin-top: 6px; padding-left: 2px; }
.wf-meta:empty { display: none; }
.wf-title { font-size: 11px; font-weight: 700; letter-spacing: .04em; text-transform: uppercase; line-height: 1.3; color: #fff; }
.wf-ai { display: flex; align-items: center; gap: 6px; margin-top: 3px; font-size: 10px; font-weight: 700;
  letter-spacing: .06em; text-transform: uppercase; color: var(--muted); }
.wf-dot { width: 6px; height: 6px; border-radius: 50%; flex: none; }
.wf-settings { margin-top: 3px; font-size: 10px; color: #8a8a8a; letter-spacing: .02em; line-height: 1.35; }
.wf-legend { position: absolute; left: 28px; bottom: 16px; display: flex; flex-wrap: wrap; align-items: center;
  gap: 8px 16px; z-index: 10; pointer-events: none; max-width: calc(100% - 580px); }
.wf-legend-item { display: flex; align-items: center; gap: 8px; font-size: 11px; color: var(--muted); font-weight: 700;
  letter-spacing: .04em; text-transform: uppercase; white-space: nowrap; }
.wf-legend-line { width: 24px; height: 2px; background: var(--coral); opacity: .55; border-radius: 2px; }
.wf-legend-dash { width: 24px; height: 0; border-top: 1.5px dashed #555; }
.wf-or-pill { display: inline-block; width: 26px; height: 16px; border-radius: 10px; background: var(--gradient);
  font-size: 8px; line-height: 16px; text-align: center; color: #fff; }
.wf-node.selected .wf-card { border-color: rgba(255,97,68,.95); transform: translateY(-4px);
  box-shadow: 0 0 0 2px rgba(255,97,68,.6), 0 0 24px 5px rgba(255,97,68,.32), 0 8px 28px rgba(255,97,68,.2); }
.wf-node.selected .wf-caption { opacity: 1; }
.wf-node.selected .wf-title { color: var(--coral); }
.wf-detail { position: absolute; right: 20px; top: 50%; width: min(500px, calc(100% - 40px)); max-height: calc(100% - 170px);
  overflow-y: auto; z-index: 10; pointer-events: none; overscroll-behavior: contain;
  background: rgba(19,21,26,.96); border: 1px solid var(--line); border-radius: 10px; padding: 20px 22px 18px;
  box-shadow: 0 12px 36px rgba(0,0,0,.55); opacity: 0; transform: translateY(calc(-50% + 6px));
  transition: opacity .2s ease, transform .2s ease, border-color .2s ease; }
.wf-detail.show { opacity: 1; transform: translateY(-50%); }
/* loops (back-edges) */
.wf-loop { stroke: var(--loop); stroke-width: 1.8px; fill: none; opacity: .8; marker-end: url(#wf-arrowhead-loop);
  transition: stroke-opacity .2s ease, stroke-width .2s ease; }
.wf-loop.hl { opacity: 1; stroke-width: 3px; filter: drop-shadow(0 0 4px rgba(255,196,68,.55)); }
.wf-loop-label rect { fill: #15171c; stroke: var(--loop); stroke-opacity: .55; stroke-width: 1px; }
.wf-loop-label text { fill: var(--loop); font: 700 10px "Open Sans", Arial, sans-serif; letter-spacing: .06em; text-transform: uppercase; }
.wf-loop-label.hl rect { stroke-opacity: 1; }
/* show flags */
.wf-left { display: flex; flex-direction: column; gap: 10px; }
.wf-flags { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; pointer-events: auto; }
.wf-flags-label { font-size: 10px; font-weight: 700; letter-spacing: .1em; text-transform: uppercase; color: var(--muted); margin-right: 2px; }
.wf-flag { display: inline-flex; align-items: center; gap: 6px; background: var(--panel-2); border: 1px solid var(--line); border-radius: 4px;
  padding: 3px 9px; font: 700 10.5px "Open Sans", Arial, sans-serif; letter-spacing: .06em; text-transform: uppercase; color: #6f6f74; cursor: pointer;
  transition: color .2s ease, border-color .2s ease; }
.wf-flag i { width: 14px; height: 0; border-top: 2px solid currentColor; opacity: .5; }
.wf-flag.on { color: #e6e6e8; border-color: rgba(255,97,68,.55); }
.wf-flag.on i { opacity: 1; }
.wf-flag[data-flag="loops"].on i { border-color: var(--loop); }
.wf-flag[data-flag="fallback"] i { border-top-style: dashed; }
.wf-flag:hover { color: #fff; }
.wf-flag:focus-visible { outline: 2px solid rgba(255,97,68,.6); outline-offset: 2px; }
#wf.hide-loops .wf-loops, #wf.hide-loops .wf-legend-loop { display: none; }
#wf.hide-fallback .wf-arrow.fallback, #wf.hide-fallback .wf-node.fallback, #wf.hide-fallback .wf-alt-fb, #wf.hide-fallback .wf-legend-fb { display: none; }
#wf.hide-choices .wf-alts, #wf.hide-choices .wf-ors, #wf.hide-choices .wf-legend-or { display: none; }
#wf.hide-settings .wf-settings, #wf.hide-settings .wf-legend-set { display: none; }
.wf-legend-loopline { width: 24px; height: 9px; border: 2px solid var(--loop); border-bottom: none; border-radius: 10px 10px 0 0; opacity: .85; }
.wf-detail .wf-loops-list { list-style: none; margin: 0 0 8px; padding: 0; }
.wf-detail .wf-loops-list li { position: relative; padding-left: 24px; margin-bottom: 8px; font-size: 13.5px; line-height: 1.5; color: #d2d2d6; }
.wf-detail .wf-loops-list li::before { content: "↺"; position: absolute; left: 2px; top: -1px; color: var(--loop); font-size: 15px; font-weight: 700; }
.wf-detail .wf-loops-list b { color: var(--loop); font-weight: 700; }
.wf-detail.pinned { pointer-events: auto; border-color: rgba(255,97,68,.45); }
.wf-dh { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.wf-detail h3 { margin: 0 0 4px; font-size: 17px; line-height: 1.3; letter-spacing: .05em; text-transform: uppercase; }
.wf-detail .wf-ai { margin: 0 0 12px; font-size: 11.5px; }
.wf-pin { display: inline-block; margin-left: 8px; padding: 1px 8px; border-radius: 10px; background: var(--gradient);
  color: #fff; font-size: 9.5px; letter-spacing: .08em; vertical-align: 2px; }
.wf-close { flex: none; width: 28px; height: 28px; border-radius: 6px; border: 1px solid var(--line); background: var(--panel-2);
  color: #aaa; font: 700 15px/1 "Open Sans", Arial, sans-serif; cursor: pointer; }
.wf-close:hover { color: #fff; border-color: rgba(255,97,68,.6); }
.wf-detail .wf-sum { margin: 0 0 14px; font-size: 15px; color: #dedee1; line-height: 1.6; }
.wf-detail .wf-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 14px; }
.wf-detail .wf-chips span { background: var(--panel-2); border: 1px solid var(--line); border-radius: 4px; padding: 2px 8px; font-size: 12px; color: #b5b5b9; }
.wf-steps-h { font-size: 11px; font-weight: 700; letter-spacing: .1em; text-transform: uppercase; color: var(--muted);
  margin: 4px 0 10px; padding-top: 12px; border-top: 1px solid var(--line); }
ol.wf-steps { list-style: none; counter-reset: st; margin: 0 0 6px; padding: 0; }
ol.wf-steps > li { counter-increment: st; position: relative; padding-left: 34px; margin-bottom: 11px; font-size: 14px; line-height: 1.55; color: #d2d2d6; }
ol.wf-steps > li::before { content: counter(st); position: absolute; left: 0; top: 1px; width: 22px; height: 22px; border-radius: 50%;
  border: 1.5px solid rgba(255,97,68,.7); color: var(--coral); font-size: 11.5px; font-weight: 700; line-height: 19px; text-align: center; }
ol.wf-sub { list-style: none; margin: 7px 0 2px; padding: 2px 0 2px 14px; border-left: 1.5px solid var(--line); }
ol.wf-sub > li { position: relative; padding-left: 14px; margin-bottom: 5px; font-size: 13.5px; line-height: 1.5; color: #b7b7bc; }
ol.wf-sub > li::before { content: ""; position: absolute; left: 0; top: .62em; width: 5px; height: 5px; border-radius: 50%; background: rgba(255,97,68,.65); }
ol.wf-sub ol.wf-sub > li { font-size: 13px; }
.wf-sets { margin: 0 0 10px; }
.wf-set { border: 1px solid var(--line); border-radius: 6px; background: var(--panel-2); margin-bottom: 6px; }
.wf-set-s { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; padding: 6px 10px; cursor: pointer;
  list-style: none; font-size: 13px; color: #d2d2d6; }
.wf-set-s::-webkit-details-marker { display: none; }
.wf-set-s::after { content: "▾"; color: var(--muted); font-size: 11px; margin-left: 4px; transition: transform .15s ease; }
details[open] > .wf-set-s::after { transform: rotate(180deg); }
.wf-set-s:hover { color: #fff; }
.wf-set-n { font-weight: 700; white-space: nowrap; }
.wf-set-d { margin-left: auto; font-size: 12px; color: #9a9aa0; text-align: right; }
.wf-set-b { padding: 2px 12px 10px; font-size: 13px; line-height: 1.55; color: #b7b7bc; border-top: 1px solid var(--line); }
.wf-set-o { list-style: none; margin: 8px 0 2px; padding: 0; }
.wf-set-o li { margin-bottom: 4px; color: #c9c9ce; }
.wf-set-o em { font-style: normal; font-size: 10px; letter-spacing: .08em; text-transform: uppercase; color: var(--coral); margin-left: 4px; }
.wf-set-b b { color: #e6e6e8; }
.wf-sets code { font-family: Consolas, "SFMono-Regular", monospace; font-size: .92em; color: #ffb3a3; background: rgba(255,97,68,.08); padding: 0 4px; border-radius: 3px; }
.wf-set-foot { font-size: 11.5px; color: var(--muted); margin-top: 4px; }
.wf-detail .wf-foot { margin-top: 10px; font-size: 12px; color: var(--muted); }
.wf-detail .wf-foot b { color: #aaa; font-weight: 700; }
/* tools: Marso and 3D generation toggles, styled as the show flags */
.wf-tools { display: flex; align-items: center; gap: 8px; pointer-events: auto; }
.wf-mode { display: inline-flex; gap: 6px; }
.wf-flag[data-tool] i { border-top-style: solid; }
/* variations (top left): pick one to highlight its path and read what changes */
.wf-vars { pointer-events: auto; width: 272px; background: rgba(19,21,26,.93); border: 1px solid var(--line); border-radius: 8px;
  padding: 9px 8px 7px; box-shadow: 0 8px 24px rgba(0,0,0,.4); }
.wf-vars-h { display: flex; justify-content: space-between; align-items: center; width: 100%; background: none; border: 0; padding: 0 4px 6px;
  font: 700 10px "Open Sans", Arial, sans-serif; letter-spacing: .1em; text-transform: uppercase; color: var(--muted); cursor: pointer; }
.wf-vars-h em { font-style: normal; color: var(--coral); letter-spacing: .06em; max-width: 170px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.wf-vars-h:hover { color: #ddd; }
.wf-vars.collapsed .wf-vars-list { display: none; }
.wf-vars.collapsed .wf-vars-h { padding-bottom: 0; }
.wf-var { display: block; width: 100%; text-align: left; background: transparent; border: 1px solid transparent; border-radius: 6px;
  padding: 4px 8px 5px 12px; margin: 1px 0; cursor: pointer; color: #d8d8dc; position: relative; font-family: inherit;
  transition: background .15s ease, border-color .15s ease; }
.wf-var::before { content: ""; position: absolute; left: 4px; top: 8px; bottom: 8px; width: 2px; border-radius: 2px; background: rgba(255,97,68,.35); }
.wf-var b { display: block; font-size: 10.5px; font-weight: 700; letter-spacing: .05em; text-transform: uppercase; line-height: 1.35; }
.wf-var small { display: block; font-size: 10.5px; color: #7d7d83; line-height: 1.3; margin-top: 1px; }
.wf-var:hover { background: var(--panel-2); }
.wf-var.on { border-color: rgba(255,97,68,.6); background: rgba(255,97,68,.08); }
.wf-var.on::before { background: var(--coral); }
.wf-var.on b { color: var(--coral); }
.wf-var:focus-visible { outline: 2px solid rgba(255,97,68,.6); outline-offset: 1px; }
.wf-node, .wf-arrow, .wf-loop, .wf-loop-label, .wf-alts, .wf-ors { transition: opacity .25s ease, filter .2s ease; }
/* cards outside the selected variation are hidden, with their arrows, loops and OR pills */
.wf-node.var-hidden, .wf-arrow.var-hidden, .wf-loop.var-hidden, .wf-loop-label.var-hidden, .wf-alt.var-hidden, .wf-or.var-hidden { display: none; }
/* the cards a variation adds or changes */
.wf-node.var-focus .wf-card { border-color: rgba(255,97,68,.7); box-shadow: 0 0 0 1px rgba(255,97,68,.35), 0 0 16px 2px rgba(255,97,68,.22), 0 4px 20px rgba(0,0,0,.45); }
.wf-detail .wf-foot a { color: var(--coral); text-decoration: none; font-weight: 700; }
.wf-detail .wf-foot a:hover { text-decoration: underline; }
/* GitHub mark (bottom right): small and grey, brighter on hover */
.wf-gh { position: absolute; right: 18px; bottom: 14px; z-index: 12; display: flex; padding: 4px; border-radius: 6px;
  color: #6b6b70; opacity: .8; transition: color .15s, opacity .15s; }
.wf-gh:hover, .wf-gh:focus-visible { color: #d2d2d6; opacity: 1; outline: none; }
.wf-gh svg { width: 16px; height: 16px; display: block; fill: currentColor; }
@media (max-width: 767px) { .wf-vars { width: 230px; } }
@media (max-width: 767px) {
  .wf-header { top: 16px; left: 16px; right: 16px; } .wf-subtitle { font-size: 12px; } .wf-hint { display: none; }
  .wf-legend { left: 16px; max-width: calc(100% - 64px); bottom: 12px; }
  .wf-detail { left: 12px; right: 12px; width: auto; top: auto; bottom: 56px; max-height: 60%; padding: 16px; transform: translateY(6px); }
  .wf-detail.show { transform: none; }
}
/* view switch (top left): Simple is the default, Advanced is the full graph */
.wf-view { display: inline-flex; pointer-events: auto; background: var(--panel-2); border: 1px solid var(--line); border-radius: 7px; padding: 2px; align-self: flex-start; }
.wf-view a { font-size: 11px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; color: #999; text-decoration: none;
  padding: 4px 13px; border-radius: 5px; border: 1px solid transparent; transition: border-color .2s ease, color .2s ease; }
.wf-view a:hover { color: #fff; }
.wf-view a.on { border-color: var(--coral); color: #fff; }
/* the Simple view has no settings, fallbacks, tools or choices */
#wf.view-simple .wf-tools, #wf.view-simple .wf-flag[data-flag="fallback"], #wf.view-simple .wf-flag[data-flag="settings"],
#wf.view-simple .wf-flag[data-flag="choices"] { display: none !important; }
@media (prefers-reduced-motion: reduce) { * { transition-duration: .01ms !important; } }
</style>
</head>
<body>
<div id="wf">
  <div class="wf-header">
    <div class="wf-left">
      <div class="wf-subtitle">__TITLE__</div>
      <div class="wf-view" role="group" aria-label="View"><a href="?view=simple" data-view="simple">Simple</a><a href="?view=advanced" data-view="advanced">Advanced</a></div>
      <div class="wf-flags" role="group" aria-label="Show flags"><span class="wf-flags-label">Show</span></div>
      <div class="wf-tools"><span class="wf-flags-label">Tools</span><div class="wf-mode" role="group" aria-label="Tools (settings: use_marso, use_3d_generation)" title="⚙ use_marso · use_3d_generation: both on by default; an environment can switch either off in its brief"></div></div>
      <div class="wf-vars" role="group" aria-label="Workflow variations">
        <button class="wf-vars-h" type="button" aria-expanded="true">Variations <em>▾</em></button>
        <div class="wf-vars-list"></div>
      </div>
    </div>
    <div class="wf-hints">
      <div class="wf-hint"><span>Drag</span> pan</div>
      <div class="wf-hint"><span>Scroll</span> zoom</div>
      <div class="wf-hint"><span>F</span> fit all</div>
    </div>
  </div>
  <div class="wf-canvas-wrap">
    <div class="wf-grid"></div>
    <div class="wf-canvas">
      <svg class="wf-svg" aria-hidden="true">
        <defs>
          <marker id="wf-arrowhead" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">
            <polygon points="0 0, 8 3, 0 6" fill="#ff6144"/></marker>
          <marker id="wf-arrowhead-grey" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">
            <polygon points="0 0, 8 3, 0 6" fill="#555"/></marker>
          <marker id="wf-arrowhead-loop" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">
            <polygon points="0 0, 8 3, 0 6" fill="#ffc444"/></marker>
          <linearGradient id="wf-grad" x1="0" x2="1"><stop offset="0" stop-color="#fa5853"/><stop offset=".5" stop-color="#f46692"/><stop offset="1" stop-color="#ffc444"/></linearGradient>
        </defs>
        <g class="wf-alts"></g><g class="wf-edges"></g><g class="wf-loops"></g><g class="wf-ors"></g>
      </svg>
    </div>
  </div>
  <div class="wf-legend"></div>
  <a class="wf-gh" href="__REPO_URL__" target="_blank" rel="noopener" title="Files and folders on GitHub" aria-label="Open the workflow's files on GitHub"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"/></svg></a>
  <div class="wf-detail" aria-live="polite"></div>
</div>
<script>
(() => {
  // Two views: Simple by default, Advanced (?view=advanced) is the full graph.
  const VIEWS = /*VIEWS*/null;
  const VIEW = new URLSearchParams(location.search).get('view') === 'advanced' ? 'advanced' : 'simple';
  const DATA = VIEWS[VIEW];
  const FLAGS_KEY = VIEW === 'advanced' ? 'wf-flags-v2' : 'wf-simple-flags';
  const root = document.getElementById('wf');
  root.classList.add('view-' + VIEW);
  root.querySelectorAll('.wf-view a').forEach(a => a.classList.toggle('on', a.dataset.view === VIEW));
  const wrap = root.querySelector('.wf-canvas-wrap');
  const canvas = root.querySelector('.wf-canvas');
  const svg = root.querySelector('.wf-svg');
  const gEdges = svg.querySelector('.wf-edges'), gAlts = svg.querySelector('.wf-alts'), gOrs = svg.querySelector('.wf-ors');
  const detail = root.querySelector('.wf-detail');
  const NS = 'http://www.w3.org/2000/svg';
  const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const AIS = DATA.ais;

  // ---- legend ----
  const legend = root.querySelector('.wf-legend');
  const drawLegend = (used) => legend.innerHTML =
    '<div class="wf-legend-item"><div class="wf-legend-line"></div>Path</div>' +
    '<div class="wf-legend-item wf-legend-loop"><div class="wf-legend-loopline"></div>Loop</div>' +
    '<div class="wf-legend-item wf-legend-fb"><div class="wf-legend-dash"></div>Fallback · optional</div>' +
    '<div class="wf-legend-item wf-legend-or"><span class="wf-or-pill">OR</span>Choice</div>' +
    '<div class="wf-legend-item wf-legend-set">⚙ Switchable setting</div>' +
    Object.entries(AIS).filter(([k]) => !used || used.has(k))
      .map(([, a]) => `<div class="wf-legend-item"><span class="wf-dot" style="background:${a.color}"></span>${esc(a.label)}</div>`).join('');
  drawLegend();

  // ---- nodes ----
  const nodes = {};
  const glyph = (g) => {
    const checker = g.checker ? Array.from({length: 6}, (_, r) => Array.from({length: 10}, (_, c) =>
      (r + c) % 2 ? `<rect x="${c*48}" y="${r*45}" width="48" height="45" fill="#ff6144" opacity=".06"/>` : '').join('')).join('') : '';
    return `<svg class="wf-thumb" viewBox="0 0 480 270" preserveAspectRatio="xMidYMid slice" xmlns="${NS}">
      <defs><linearGradient id="gg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#1d2029"/><stop offset="1" stop-color="#0f1115"/></linearGradient>
      <pattern id="gd" width="24" height="24" patternUnits="userSpaceOnUse"><circle cx="12" cy="12" r="1.2" fill="#2a2d35"/></pattern>
      <radialGradient id="gr" cx=".5" cy=".35" r=".6"><stop offset="0" stop-color="#ff6144" stop-opacity=".16"/><stop offset="1" stop-color="#ff6144" stop-opacity="0"/></radialGradient></defs>
      <rect width="480" height="270" fill="url(#gg)"/><rect width="480" height="270" fill="url(#gd)"/>${checker}<rect width="480" height="270" fill="url(#gr)"/>
      <text x="240" y="128" text-anchor="middle" font-family="Open Sans, Arial, sans-serif" font-weight="700" font-size="58" fill="#fff" letter-spacing="1">${esc(g.big)}</text>
      <rect x="216" y="148" width="48" height="3" rx="1.5" fill="#ff6144" opacity=".8"/></svg>`;
  };
  function renderCard(n) {
    const a = AIS[n.ai] || {label: n.ai, color: '#777'};
    const badge = n.badge ? `<div class="wf-badge">${esc(n.badge)}</div>` : (n.fallback ? '<div class="wf-badge quiet">Fallback</div>' : '');
    const thumb = n.thumb ? `<img class="wf-thumb" src="${n.thumb}" alt="" draggable="false">` : glyph(n.glyph || {big: n.title, small: ''});
    const settings = (n.settings || []).length ? `<div class="wf-settings">⚙ ${n.settings.map(esc).join(' · ')}</div>` : '';
    n.el.setAttribute('aria-label', n.title);
    n.el.innerHTML = `${badge}<div class="wf-card" style="height:${n.h}px">${thumb}
      <div class="wf-caption"><span class="wf-dot" style="background:${a.color}"></span>${esc(n.title)}</div></div>
      <div class="wf-meta">${settings}</div>`;
  }
  DATA.nodes.forEach(n => {
    n.w = n.entry ? 240 : 190; n.h = n.entry ? 135 : 107;
    const el = document.createElement('div');
    el.className = 'wf-node' + (n.fallback ? ' fallback' : '');
    el.tabIndex = 0; el.setAttribute('role', 'button');
    el.style.width = n.w + 'px';
    n.el = el; renderCard(n);
    canvas.appendChild(el);
    n.pos = {x: n.x, y: n.y}; nodes[n.id] = n;
  });

  // ---- edges ----
  const edges = DATA.edges.map(([from, to, kind, when]) => {
    const p = document.createElementNS(NS, 'path');
    p.setAttribute('class', 'wf-arrow' + (kind === 'fallback' ? ' fallback' : ''));
    gEdges.appendChild(p);
    return {from, to, kind, when, el: p};
  });
  const alts = (DATA.alternatives || []).map(([a, b, when]) => {
    const fb = nodes[a].fallback || nodes[b].fallback ? ' wf-alt-fb' : '';
    const line = document.createElementNS(NS, 'path'); line.setAttribute('class', 'wf-alt' + fb); gAlts.appendChild(line);
    const g = document.createElementNS(NS, 'g'); g.setAttribute('class', 'wf-or' + fb);
    g.innerHTML = '<rect x="-16" y="-10" width="32" height="20" rx="10"/><text x="0" y="3.2" text-anchor="middle">OR</text>';
    gOrs.appendChild(g);
    return {a, b, when, line, pill: g};
  });

  // Loops (back-edges): curved gold arcs that rise above every card between their ends; self-loops sit over the card.
  const gLoops = svg.querySelector('.wf-loops');
  const loops = (DATA.loops || []).map(l => {
    const path = document.createElementNS(NS, 'path'); path.setAttribute('class', 'wf-loop'); gLoops.appendChild(path);
    const g = document.createElementNS(NS, 'g'); g.setAttribute('class', 'wf-loop-label');
    const tw = Math.round(String(l.label).length * 6.6 + 18);
    g.innerHTML = `<rect x="${-tw / 2}" y="-10" width="${tw}" height="20" rx="10"/><text x="0" y="3.5" text-anchor="middle">${esc(l.label)}</text>`;
    gLoops.appendChild(g);
    return {...l, el: path, label_el: g};
  });
  function drawLoops() {
    loops.forEach(l => {
      const A = nodes[l.from], B = nodes[l.to];
      let d, mid;
      if (l.from === l.to) {
        const x0 = A.pos.x + A.w * 0.74, x1 = A.pos.x + A.w * 0.26, y = A.pos.y - 2, lift = 74;
        d = `M ${x0} ${y} C ${x0 + 26} ${y - lift}, ${x1 - 26} ${y - lift}, ${x1} ${y}`;
        mid = {x: (x0 + x1) / 2, y: y - lift * 0.75};
      } else {
        const sx = A.pos.x + A.w * 0.42, ex = B.pos.x + B.w * 0.58, sy = A.pos.y - 2, ey = B.pos.y - 2;
        const lo = Math.min(sx, ex), hi = Math.max(sx, ex);
        const between = DATA.nodes.filter(n => n !== A && n !== B && n.pos.x + n.w > lo && n.pos.x < hi && n.el.offsetParent !== null);
        const clear = Math.min(...between.map(n => n.pos.y - 46), Math.min(sy, ey) - 62);
        const top = clear - Math.min(40, Math.abs(ex - sx) * 0.02);
        d = `M ${sx} ${sy} C ${sx} ${top}, ${ex} ${top}, ${ex} ${ey}`;
        mid = {x: (sx + 3 * sx + 3 * ex + ex) / 8, y: (sy + 3 * top + 3 * top + ey) / 8};
      }
      l.el.setAttribute('d', d);
      l.label_el.setAttribute('transform', `translate(${mid.x} ${mid.y})`);
    });
  }

  const center = n => ({x: n.pos.x + n.w / 2, y: n.pos.y + n.h / 2});
  const edgePoint = (n, dx, dy) => {
    const c = center(n), hw = n.w / 2, hh = n.h / 2;
    if (!dx && !dy) return c;
    const t = Math.min(dx ? hw / Math.abs(dx) : Infinity, dy ? hh / Math.abs(dy) : Infinity);
    return {x: c.x + dx * t, y: c.y + dy * t};
  };
  const curve = (s, e) => {
    const dx = e.x - s.x, dy = e.y - s.y, len = Math.hypot(dx, dy) || 1, off = Math.min(len * 0.38, 90);
    return `M ${s.x} ${s.y} C ${s.x + dx / len * off} ${s.y + dy / len * off}, ${e.x - dx / len * off} ${e.y - dy / len * off}, ${e.x} ${e.y}`;
  };
  function drawEdges() {
    edges.forEach(e => {
      const A = nodes[e.from], B = nodes[e.to], ca = center(A), cb = center(B);
      const dx = cb.x - ca.x, dy = cb.y - ca.y;
      e.el.setAttribute('d', curve(edgePoint(A, dx, dy), edgePoint(B, -dx, -dy)));
    });
    alts.forEach(t => {
      // OR lines join the full node blocks (card + title/meta), so the pill sits in the gap, not on a label.
      const full = n => ({...n, h: n.h + n.el.querySelector('.wf-meta').offsetHeight + 8});
      const A = full(nodes[t.a]), B = full(nodes[t.b]), ca = center(A), cb = center(B);
      const dx = cb.x - ca.x, dy = cb.y - ca.y, s = edgePoint(A, dx, dy), e = edgePoint(B, -dx, -dy);
      t.line.setAttribute('d', `M ${s.x} ${s.y} L ${e.x} ${e.y}`);
      t.pill.setAttribute('transform', `translate(${(s.x + e.x) / 2} ${(s.y + e.y) / 2})`);
    });
    drawLoops();
  }

  // ---- show flags: all off by default (Choices too); remembered per viewer (localStorage, optional) ----
  const FLAGS = [["loops", "Loops"], ["fallback", "Fallbacks"], ["choices", "Choices"], ["settings", "Settings"]];
  const flags = {loops: false, fallback: false, choices: false, settings: false};
  try { Object.assign(flags, JSON.parse(localStorage.getItem(FLAGS_KEY) || '{}')); } catch (e) {}
  const flagBar = root.querySelector('.wf-flags');
  FLAGS.forEach(([key, label]) => {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'wf-flag'; b.dataset.flag = key; b.innerHTML = `<i></i>${label}`;
    b.addEventListener('click', () => setFlag(key, !flags[key]));
    flagBar.appendChild(b);
  });
  function applyFlags() {
    FLAGS.forEach(([key]) => {
      root.classList.toggle('hide-' + key, !flags[key]);
      const b = flagBar.querySelector(`[data-flag="${key}"]`);
      b.classList.toggle('on', !!flags[key]); b.setAttribute('aria-pressed', String(!!flags[key]));
    });
  }
  function setFlag(key, value) {
    flags[key] = value; applyFlags();
    try { localStorage.setItem(FLAGS_KEY, JSON.stringify(flags)); } catch (e) {}
    drawEdges(); if (typeof refresh === 'function') refresh();
  }
  applyFlags();

  // ---- camera ----
  let scale = 1, panX = 0, panY = 0, minScale = 0.2;
  function apply() {
    svg.style.transform = `translate(${panX}px, ${panY}px) scale(${scale})`;
    DATA.nodes.forEach(n => { n.el.style.transform = `translate(${panX + n.pos.x * scale}px, ${panY + n.pos.y * scale}px) scale(${scale})`; });
  }
  // Default view: readable, fitted to the height and starting at the left (the tree is wide; pan right).
  // "F" toggles a fit-all overview. Resize resets node positions and the camera, as in the source component.
  let overview = false;
  function fit(resetPositions = true) {
    if (resetPositions) DATA.nodes.forEach(n => { n.pos = {x: n.x, y: n.y}; });
    // Fit the cards the selected variation shows (hidden cards don't count).
    const vis = DATA.nodes.filter(n => !n.el.classList.contains('var-hidden'));
    const xs = vis.map(n => n.pos.x), ys = vis.map(n => n.pos.y);
    const minX = Math.min(...xs), maxX = Math.max(...vis.map(n => n.pos.x + n.w));
    const minY = Math.min(...ys) - (flags.loops ? 96 : 0), maxY = Math.max(...vis.map(n => n.pos.y + n.h + 56));
    const W = wrap.clientWidth, H = wrap.clientHeight, top = W < 767 ? 92 : 80, bottom = 70;
    const gw = maxX - minX, gh = maxY - minY;
    const fitH = (H - top - bottom) / gh, fitAll = Math.min((W - 70) / gw, fitH);
    scale = Math.min(1, Math.max(overview ? minScale : 0.35, overview ? fitAll : fitH));
    // The readable view starts right of the variations box while it is open, so it never covers the first cards.
    const vb = root.querySelector('.wf-vars'), open = vb && vb.offsetParent !== null && !vb.classList.contains('collapsed');
    const startX = open ? vb.getBoundingClientRect().right - wrap.getBoundingClientRect().left + 28 : 36;
    if (overview) scale = Math.max(minScale, Math.min(scale, (W - startX - 30) / gw));
    panX = (overview ? Math.max(startX, startX + (W - startX - gw * scale) / 2) : startX) - minX * scale;
    panY = top + Math.max(0, (H - top - bottom - gh * scale) / 2) - minY * scale;
    drawEdges(); apply();
  }
  window.addEventListener('keydown', ev => {
    if (ev.key === 'f' || ev.key === 'F') { overview = !overview; fit(false); }
    if (ev.key === 'Escape') { if (selected) { hovered = null; select(null); } else if (varOpen) closeVarPanel(); }
    if ((ev.key === 'l' || ev.key === 'L') && !ev.ctrlKey && !ev.metaKey) setFlag('loops', !flags.loops);
    if ((ev.key === 'v' || ev.key === 'V') && !ev.ctrlKey && !ev.metaKey) toggleVars();
  });

  // ---- hover (summary) / selection (pinned summary + steps) ----
  // Hover previews a card's summary. Left-click pins a card: its panel stays open with the full step list.
  // Cards don't open documents: the graph is the high-level view. Esc, the × button or an empty-canvas click unpins.
  let hovered = null, selected = null;
  const stepList = (items, cls) => `<ol class="${cls}">` + items.map(it => typeof it === 'string'
    ? `<li>${esc(it)}</li>`
    : `<li>${esc(it.t)}${(it.s || []).length ? stepList(it.s, 'wf-sub') : ''}</li>`).join('') + '</ol>';
  // A pinned card lists its settings from settings.md: name and default, click to open the options and notes.
  // The cells are already escaped HTML (md_inline in the builder).
  const SET = DATA.settings_info || {};
  const settingsList = names => '<div class="wf-steps-h">Settings</div><div class="wf-sets">' + names.map(s => {
    const i = SET[s] || {default: '', summary: '', options: []};
    const opts = i.options.map(o => `<li><code>${esc(o.code)}</code> ${esc(o.text)}${o.default ? ' <em>default</em>' : ''}</li>`).join('');
    return `<details class="wf-set"><summary class="wf-set-s"><span class="wf-set-n">⚙ ${esc(s)}</span><span class="wf-set-d"><code>${esc(i.default)}</code></span></summary>
      <div class="wf-set-b"><div>${esc(i.summary)}</div>${opts ? `<ul class="wf-set-o">${opts}</ul>` : ''}</div></details>`;
  }).join('') + '<div class="wf-set-foot">Project defaults. An environment can change them in its brief.</div></div>';
  function panel(n, full) {
    const a = AIS[n.ai] || {label: n.ai, color: '#777'};
    const steps = full && (n.steps || []).length
      ? `<div class="wf-steps-h">Steps</div>${stepList(n.steps, 'wf-steps')}` : '';
    const foot = full ? '<b>Esc</b> to close' : '<b>Click</b> for the steps and settings';
    const mine = loops.filter(l => l.from === n.id || l.to === n.id);
    const loopItems = mine.map(l => l.from === l.to
      ? `<li><b>${esc(l.label)}</b>: repeats this step. ${esc(l.why || '')}</li>`
      : l.from === n.id
        ? `<li><b>${esc(l.label)}</b>: back to ${esc(nodes[l.to].title)}. ${esc(l.why || '')}</li>`
        : `<li><b>${esc(l.label)}</b>: comes back here from ${esc(nodes[l.from].title)}. ${esc(l.why || '')}</li>`).join('');
    const loopsHtml = full && mine.length ? `<div class="wf-steps-h">Loops</div><ul class="wf-loops-list">${loopItems}</ul>` : '';
    return `<div class="wf-dh"><div><h3>${esc(n.title)}</h3>
        <div class="wf-ai"><span class="wf-dot" style="background:${a.color}"></span>${esc(a.label)}${n.fallback ? ' · fallback' : ''}</div></div>
        ${full ? '<button class="wf-close" type="button" aria-label="Unpin">×</button>' : ''}</div>
      <p class="wf-sum">${esc(n.detail || '')}</p>
      ${(n.settings || []).length ? (full ? settingsList(n.settings) : '<div class="wf-chips">' + n.settings.map(s => `<span>⚙ ${esc(s)}</span>`).join('') + '</div>') : ''}
      ${steps}${loopsHtml}<div class="wf-foot">${foot}</div>`;
  }
  function refresh() {
    const n = hovered || selected;
    DATA.nodes.forEach(m => { m.el.classList.remove('primary', 'related'); m.el.classList.toggle('selected', m === selected); });
    edges.forEach(e => e.el.classList.remove('hl'));
    loops.forEach(l => { l.el.classList.remove('hl'); l.label_el.classList.remove('hl'); });
    if (!n) {
      if (variation && varOpen) {
        const key = 'var:' + variation.id;
        if (detail.dataset.key !== key) { detail.innerHTML = varPanel(variation); detail.dataset.key = key; detail.scrollTop = 0; }
        detail.classList.add('show', 'pinned');
      } else { detail.classList.remove('show', 'pinned'); detail.dataset.key = ''; }
      return;
    }
    if (flags.loops) loops.forEach(l => {
      if (l.from === n.id || l.to === n.id) {
        l.el.classList.add('hl'); l.label_el.classList.add('hl');
        const other = nodes[l.from === n.id ? l.to : l.from];
        if (other !== n) other.el.classList.add('related');
      }
    });
    n.el.classList.add('primary');
    edges.forEach(e => {
      if (e.from === n.id || e.to === n.id) {
        e.el.classList.add('hl');
        nodes[e.from === n.id ? e.to : e.from].el.classList.add('related');
      }
    });
    const full = n === selected;
    const key = n.id + (full ? ':full' : ':sum');
    if (detail.dataset.key !== key) { detail.innerHTML = panel(n, full); detail.dataset.key = key; detail.scrollTop = 0; }
    detail.classList.add('show');
    detail.classList.toggle('pinned', full);
  }
  const setHover = n => { hovered = n; refresh(); };
  const select = n => {
    selected = n; refresh();
    if (!n) return;
    // Keep the selected card visible beside the pinned panel: slide the view if the panel would cover it.
    const W = wrap.clientWidth, panelLeft = W >= 767 ? detail.getBoundingClientRect().left - wrap.getBoundingClientRect().left : W;
    const right = panX + (n.pos.x + n.w) * scale, left = panX + n.pos.x * scale;
    if (right > panelLeft - 32) { panX -= right - (panelLeft - 32); apply(); }
    else if (left < 24) { panX += 24 - left; apply(); }
  };
  detail.addEventListener('click', ev => {
    if (!ev.target.closest('.wf-close')) return;
    if (selected) { hovered = null; select(null); } else if (varOpen) closeVarPanel();
  });

  // ---- variations (top left) ----
  // One variation is always selected (the first, "Default", on load). Its cards are shown and every other card is
  // hidden with its arrows; the cards it adds or changes (focus) glow. Clicking a variation opens its "what changes"
  // panel; Esc, × or an empty-canvas click closes the panel and keeps the variation.
  let variation = null, varOpen = false;
  const VARS = DATA.variations || [];
  const varsBox = root.querySelector('.wf-vars'), varsList = root.querySelector('.wf-vars-list'), varsHead = root.querySelector('.wf-vars-h');
  VARS.forEach(v => {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'wf-var'; b.dataset.var = v.id;
    b.innerHTML = `<b>${esc(v.title)}</b><small>${esc(v.setting || '')}</small>`;
    b.addEventListener('click', () => { if (variation === v) { varOpen = !varOpen; hovered = null; selected = null; refresh(); } else setVariation(v, true); });
    varsList.appendChild(b);
  });
  if (!VARS.length) varsBox.style.display = 'none';
  function toggleVars(force) {
    const collapsed = force !== undefined ? force : !varsBox.classList.contains('collapsed');
    varsBox.classList.toggle('collapsed', collapsed); varsHead.setAttribute('aria-expanded', String(!collapsed));
    if (force === undefined && !overview) fit(false);
  }
  varsHead.addEventListener('click', () => toggleVars());
  toggleVars(true);   // closed on load
  function varPanel(v) {
    const n = (v.nodes || []).length, f = (v.focus || []).length;
    const reach = `<b>${n}</b> card${n === 1 ? '' : 's'} shown${f ? `, <b>${f}</b> marked` : ''} · `;
    return `<div class="wf-dh"><div><h3>${esc(v.title)}<span class="wf-pin">Variation</span></h3>
        <div class="wf-ai">⚙ ${esc(v.setting || '')}</div></div>
        <button class="wf-close" type="button" aria-label="Close">×</button></div>
      <p class="wf-sum">${esc(v.summary || '')}</p>
      ${(v.steps || []).length ? `<div class="wf-steps-h">${v.id === 'default' ? 'The path' : 'What changes'}</div>${stepList(v.steps, 'wf-steps')}` : ''}
      <div class="wf-foot">${reach}<b>Click</b> a card for its steps · <b>Esc</b> to close</div>`;
  }
  function closeVarPanel() { varOpen = false; refresh(); }
  // ---- tools (top) = ⚙ use_marso and ⚙ use_3d_generation, two independent toggles, remembered per browser ----
  // A card's `modes` swap its title, tool, summary, steps or settings, or hide it: "no-marso" applies with Marso off,
  // "no-gen" with 3D generation off, "no-marso-no-gen" with both off (applied last). An arrow or OR pill with a
  // `when` ({marso: false}, {gen: false}) shows only under those toggles.
  const TOOLS = [['marso', 'Marso'], ['gen', '3D generation']];
  const tools = {marso: true, gen: true};
  try { Object.assign(tools, JSON.parse(localStorage.getItem('wf-tools') || '{}')); } catch (e) {}
  const override = n => {
    const m = n.modes || {}, o = {};
    if (!tools.marso) Object.assign(o, m['no-marso']);
    if (!tools.gen) Object.assign(o, m['no-gen']);
    if (!tools.marso && !tools.gen) Object.assign(o, m['no-marso-no-gen']);
    return o;
  };
  const toolsMatch = when => !when || Object.entries(when).every(([k, v]) => tools[k] === v);
  // A card shows when the selected variation has it and the tools don't hide it; arrows, loops and OR pills follow.
  let varSet = null;
  function applyVisibility() {
    const hid = id => (varSet && !varSet.has(id)) || !!override(nodes[id]).hidden;
    DATA.nodes.forEach(n => n.el.classList.toggle('var-hidden', hid(n.id)));
    edges.forEach(e => e.el.classList.toggle('var-hidden', hid(e.from) || hid(e.to) || !toolsMatch(e.when)));
    alts.forEach(t => { const h = hid(t.a) || hid(t.b) || !toolsMatch(t.when); t.line.classList.toggle('var-hidden', h); t.pill.classList.toggle('var-hidden', h); });
    loops.forEach(l => { const h = hid(l.from) || hid(l.to); l.el.classList.toggle('var-hidden', h); l.label_el.classList.toggle('var-hidden', h); });
    // The legend lists only the tools of the cards on screen (e.g. "Other 3D generator" only without Marso).
    drawLegend(new Set(DATA.nodes.filter(n => !hid(n.id)).map(n => n.ai)));
  }
  DATA.nodes.forEach(n => { n._base = {title: n.title, ai: n.ai, detail: n.detail, steps: n.steps, settings: n.settings, glyph: n.glyph, thumb: n.thumb}; });
  const modeBar = root.querySelector('.wf-mode');
  TOOLS.forEach(([key, label]) => {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'wf-flag'; b.dataset.tool = key; b.innerHTML = `<i></i>${label}`;
    b.addEventListener('click', () => { tools[key] = !tools[key]; applyTools(); });
    modeBar.appendChild(b);
  });
  function applyTools(init) {
    try { localStorage.setItem('wf-tools', JSON.stringify(tools)); } catch (e) {}
    DATA.nodes.forEach(n => {
      const o = override(n);
      Object.assign(n, n._base);
      ['title', 'ai', 'detail', 'steps', 'settings', 'glyph'].forEach(k => { if (k in o) n[k] = o[k]; });
      if (o.glyph) n.thumb = null;
      renderCard(n);
    });
    modeBar.querySelectorAll('.wf-flag').forEach(b => { const on = !!tools[b.dataset.tool]; b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on)); });
    drawLegend(new Set(DATA.nodes.filter(n => !override(n).hidden).map(n => n.ai)));
    if (init) return;
    applyVisibility(); detail.dataset.key = ''; refresh(); drawEdges(); fit(false);
  }
  function setVariation(v, open) {
    // A variation with `tools` sets the Tools toggles; leaving it for one without turns both back on.
    const hadTools = variation && variation.tools;
    if (v.tools) { Object.assign(tools, v.tools); applyTools(true); }
    else if (hadTools) { tools.marso = true; tools.gen = true; applyTools(true); }
    variation = v; varOpen = !!open; hovered = null; selected = null;
    varSet = new Set(v.nodes && v.nodes.length ? v.nodes : DATA.nodes.map(n => n.id));
    const focus = new Set(v.focus || []);
    DATA.nodes.forEach(n => n.el.classList.toggle('var-focus', focus.has(n.id)));
    applyVisibility();
    varsHead.querySelector('em').textContent = (v.short || v.title) + ' ▾';
    varsList.querySelectorAll('.wf-var').forEach(b => { const on = b.dataset.var === v.id; b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on)); });
    refresh();
    fit(false);
  }

  // ---- interaction: pan, node drag, wheel zoom, pinch ----
  let drag = null, suppressClick = false;
  const pointers = new Map(); let pinch = null;
  const local = ev => { const r = wrap.getBoundingClientRect(); return {x: ev.clientX - r.left, y: ev.clientY - r.top}; };

  DATA.nodes.forEach(n => {
    n.el.addEventListener('mouseenter', () => { if (!drag) setHover(n); });
    n.el.addEventListener('mouseleave', () => { if (!drag) setHover(null); });
    n.el.addEventListener('focus', () => setHover(n));
    n.el.addEventListener('blur', () => setHover(null));
    n.el.addEventListener('click', ev => {
      ev.preventDefault();                       // left-click selects; it never navigates
      if (suppressClick) { suppressClick = false; return; }
      select(selected === n ? null : n);
    });
    n.el.addEventListener('pointerdown', ev => {
      if (ev.button !== 0 || ev.pointerType === 'touch' && pointers.size) return;
      ev.stopPropagation(); suppressClick = false;
      drag = {type: 'node', n, start: local(ev), orig: {...n.pos}, moved: false, id: ev.pointerId};
    });
  });
  canvas.addEventListener('pointerdown', ev => {
    pointers.set(ev.pointerId, local(ev));
    if (pointers.size === 2) {
      const [p1, p2] = [...pointers.values()];
      const mid = {x: (p1.x + p2.x) / 2, y: (p1.y + p2.y) / 2};
      pinch = {dist: Math.hypot(p1.x - p2.x, p1.y - p2.y), scale, world: {x: (mid.x - panX) / scale, y: (mid.y - panY) / scale}};
      drag = null; return;
    }
    if (ev.button !== 0) return;
    drag = {type: 'pan', start: local(ev), orig: {x: panX, y: panY}, moved: false};
    canvas.classList.add('panning');
  });
  window.addEventListener('pointermove', ev => {
    if (pointers.has(ev.pointerId)) pointers.set(ev.pointerId, local(ev));
    if (pinch && pointers.size === 2) {
      const [p1, p2] = [...pointers.values()];
      const mid = {x: (p1.x + p2.x) / 2, y: (p1.y + p2.y) / 2};
      scale = Math.min(2.5, Math.max(minScale, pinch.scale * Math.hypot(p1.x - p2.x, p1.y - p2.y) / pinch.dist));
      panX = mid.x - pinch.world.x * scale; panY = mid.y - pinch.world.y * scale;
      suppressClick = true; apply(); return;
    }
    if (!drag) return;
    const p = local(ev), dx = p.x - drag.start.x, dy = p.y - drag.start.y;
    if (drag.type === 'pan') { panX = drag.orig.x + dx; panY = drag.orig.y + dy; if (Math.hypot(dx, dy) > 3) drag.moved = true; apply(); }
    else {
      if (!drag.moved && Math.hypot(dx, dy) / scale < 4) return;
      drag.moved = true; drag.n.el.classList.add('dragging');
      drag.n.pos = {x: drag.orig.x + dx / scale, y: drag.orig.y + dy / scale};
      drawEdges(); apply();
    }
  });
  const end = ev => {
    pointers.delete(ev.pointerId);
    if (pointers.size < 2) pinch = null;
    if (drag) { if (drag.moved) suppressClick = true; if (drag.n) drag.n.el.classList.remove('dragging'); }
    if (drag && drag.type === 'pan' && !drag.moved) {
      suppressClick = false;
      if (selected) { hovered = null; select(null); } else if (varOpen) closeVarPanel();
    }
    drag = null; canvas.classList.remove('panning');
  };
  window.addEventListener('pointerup', end); window.addEventListener('pointercancel', end);
  wrap.addEventListener('wheel', ev => {
    ev.preventDefault();
    const m = local(ev), next = Math.min(2.5, Math.max(minScale, scale * (ev.deltaY < 0 ? 1.1 : 0.91)));
    panX = m.x - (m.x - panX) * (next / scale); panY = m.y - (m.y - panY) * (next / scale); scale = next; apply();
  }, {passive: false});
  window.addEventListener('resize', () => fit());
  applyTools(true);
  if (VARS.length) setVariation(VARS[0], false); else { applyVisibility(); fit(); }
})();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
