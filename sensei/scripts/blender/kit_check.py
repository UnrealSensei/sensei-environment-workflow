"""Project-layer checks for a modular kit (pipeline/PIPELINE.md, "Kit-first"). Runs inside Blender.

The Marso kit skills own the kit itself (contract, connection tests, part checks, model approval). This script checks
only what the project adds on top, so a kit can be published to the library and exported to Unreal:

  check(masters="10_Kit_Masters", kit_text="Marso Kit", prefix=None)  -> {"checked", "components", "issues", "warnings"}
  gate(...)                                              -> the same dict, or RuntimeError listing the issues
  components(...)                                        -> one record per component root (dims, tris, connectors)
  kit_section(kit_id, kit_text="Marso Kit")              -> the text's head and that kit's section only, or None

`prefix` narrows all three to the components whose root name starts with it: a masters collection may hold several
kits (e.g. `<env>_street_...` and `<env>_house_...`), and a kit is published on its own.
  write_kit_md(path, kit_text="Marso Kit")               -> mirrors the contract text into the environment's kit.md

A component is a top-level object of the masters collection (its children belong to it). Its connectors are the Empty
objects below it; an Empty that is only a helper carries the custom property `kit_helper`.

Issues (block the gate):
  no_contract       the `Marso Kit` text is missing or empty
  no_components     the masters collection is missing or holds no component (a gate that checks nothing is not a pass)
  scale             a component root, one of its parents or a connector is not at unit scale (mirrors count too)
  no_connectors     a component has no connector Empty and no `kit_no_connectors` reason on its root
  undocumented      a component root or a connector is not named in the contract text
  unsafe_name       a root or mesh name that Unreal would change (anything but letters, digits and underscore)
Warnings (listed, not blocking):
  no_mesh           a component without mesh geometry
  unmarked_reason   `kit_no_connectors` is set but empty

    ns = {"__name__": "kit_check"}
    exec(open(r"<project>/sensei/scripts/blender/kit_check.py", encoding="utf-8").read(), ns)
    report = ns["gate"]()
"""
import re

import bpy
from mathutils import Vector

SAFE = re.compile(r"^[A-Za-z0-9_]+$")
SAFE_CONNECTOR = re.compile(r"^[A-Za-z0-9_.]+$")
SCALE_TOL = 1e-4


def _all_objects(coll):
    seen = {}
    for o in coll.all_objects:
        seen[o.name] = o
    return list(seen.values())


def _roots(coll):
    members = set(_all_objects(coll))
    return sorted((o for o in members if o.parent is None or o.parent not in members), key=lambda o: o.name)


def _unit_scale(obj):
    s = obj.matrix_world.to_scale()
    det = obj.matrix_world.to_3x3().determinant()
    return det > 0 and all(abs(abs(c) - 1.0) <= SCALE_TOL for c in s)


def _bounds_and_tris(objs):
    dg = bpy.context.evaluated_depsgraph_get()
    lo, hi, tris, meshes = Vector((1e18,) * 3), Vector((-1e18,) * 3), 0, 0
    for o in objs:
        if o.type != "MESH":
            continue
        meshes += 1
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        me.calc_loop_triangles()
        tris += len(me.loop_triangles)
        for v in me.vertices:
            w = ev.matrix_world @ v.co
            for i in range(3):
                lo[i] = min(lo[i], w[i])
                hi[i] = max(hi[i], w[i])
        ev.to_mesh_clear()
    dims = [round(hi[i] - lo[i], 4) for i in range(3)] if meshes else [0.0, 0.0, 0.0]
    return dims, tris, meshes


def components(masters="10_Kit_Masters", prefix=None):
    coll = bpy.data.collections.get(masters)
    if coll is None:
        return []
    bpy.context.view_layer.update()
    out = []
    for root in _roots(coll):
        if prefix and not root.name.startswith(prefix):
            continue
        hier = [root] + list(root.children_recursive)
        dims, tris, meshes = _bounds_and_tris(hier)
        conns = [o for o in hier if o is not root and o.type == "EMPTY" and "kit_helper" not in o]
        out.append({"id": root.name, "root": root, "objects": hier, "dims_m": dims, "tris": tris,
                    "meshes": meshes, "connectors": sorted(c.name for c in conns), "_connectors": conns})
    return out


def check(masters="10_Kit_Masters", kit_text="Marso Kit", prefix=None):
    issues, warnings = [], []
    text = bpy.data.texts.get(kit_text)
    contract = text.as_string() if text else ""
    if not contract.strip():
        issues.append({"kind": "no_contract", "what": kit_text,
                       "fix": "record the kit contract in the Text datablock (marso-blender-kit, kit-contract.md)"})
    comps = components(masters, prefix)
    if not comps:
        issues.append({"kind": "no_components", "what": masters + (f" (prefix {prefix})" if prefix else ""),
                       "fix": "component roots go in the masters collection, one root per component"})
    for c in comps:
        root = c["root"]
        if not SAFE.match(root.name):
            issues.append({"kind": "unsafe_name", "what": root.name, "fix": "letters, digits and underscore only"})
        for o in c["objects"]:
            if o.type == "MESH" and o is not root and not SAFE.match(o.name):
                issues.append({"kind": "unsafe_name", "what": o.name, "fix": "letters, digits and underscore only"})
        if not _unit_scale(root):
            issues.append({"kind": "scale", "what": root.name,
                           "fix": "bake scale into the master's geometry; build a handed part instead of mirroring"})
        for e in c["_connectors"]:
            if not _unit_scale(e):
                issues.append({"kind": "scale", "what": e.name, "fix": "connector frames stay at unit scale"})
            if not SAFE_CONNECTOR.match(e.name):
                issues.append({"kind": "unsafe_name", "what": e.name, "fix": "letters, digits, underscore and dot"})
            if contract and e.name not in contract:
                issues.append({"kind": "undocumented", "what": e.name, "fix": "list the connector in the contract"})
        if contract and root.name not in contract:
            issues.append({"kind": "undocumented", "what": root.name, "fix": "list the component in the contract"})
        if not c["_connectors"]:
            if "kit_no_connectors" not in root:
                issues.append({"kind": "no_connectors", "what": root.name,
                               "fix": "add connector empties, or set kit_no_connectors to the reason"})
            elif not str(root["kit_no_connectors"]).strip():
                warnings.append({"kind": "unmarked_reason", "what": root.name})
        if not c["meshes"]:
            warnings.append({"kind": "no_mesh", "what": root.name})
    public = [{k: v for k, v in c.items() if k not in ("root", "objects", "_connectors")} for c in comps]
    return {"checked": len(comps), "components": public, "issues": issues, "warnings": warnings}


def gate(masters="10_Kit_Masters", kit_text="Marso Kit", prefix=None):
    report = check(masters, kit_text, prefix)
    if report["issues"]:
        lines = [f"{i['kind']}: {i['what']} ({i['fix']})" for i in report["issues"]]
        raise RuntimeError(f"kit_check failed on {len(lines)} issue(s), {report['checked']} component(s) checked:\n  "
                           + "\n  ".join(lines))
    return report


def kit_section(kit_id, kit_text="Marso Kit"):
    """The contract text cut down to one kit: the text's head and the section that starts with "## Kit `<kit_id>`".
    None when the text has no such section (a text that holds a single kit without that heading)."""
    text = bpy.data.texts.get(kit_text)
    if text is None:
        return None
    parts = re.split(r"(?m)^(?=## Kit `)", text.as_string())
    own = [s for s in parts[1:] if s.startswith(f"## Kit `{kit_id}`")]
    if not own:
        return None
    return parts[0].rstrip("\n") + "\n\n" + own[0].strip("\n") + "\n"


def write_kit_md(path, kit_text="Marso Kit"):
    text = bpy.data.texts.get(kit_text)
    if text is None or not text.as_string().strip():
        raise RuntimeError(f"no '{kit_text}' text to mirror")
    with open(path, "w", encoding="utf-8", newline="\n") as f:      # LF on Windows too (.gitattributes eol=lf)
        f.write(text.as_string().rstrip() + "\n")
    return path
