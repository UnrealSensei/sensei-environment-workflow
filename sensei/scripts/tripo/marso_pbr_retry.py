"""Retry Marso PBR on <asset>_MARSO copies whose Tripo Smart UVs overlap (Marso refuses overlapping UVs).

    blender -b <tripo_marso_pbr.blend> --python-exit-code 1 --python sensei/scripts/tripo/marso_pbr_retry.py -- <obj> [<obj> ...]

Per object: a fresh copy of the untouched _TRIPO object, Tripo's own UVs copied into `MarsoUV` and repaired with
sensei/scripts/blender/uv_islands.repair_folds(): the generator's islands stay, only islands that fold are unwrapped again
inside their own borders, and only faces that still fold are split off. The Tripo base colour is baked onto MarsoUV
at 4K (keeps the look), uv_islands.gate() runs, then one `pbr_generate` on all of them. Only the _MARSO copies are
touched; the _TRIPO objects and their `__tripo__orig__` materials stay as they are (project rule).

**Never per-face UVs.** An earlier version of this script lowered Smart UV's angle limit until nothing overlapped and
then cut every still-folded face out as its own island: assets came out with 30-99 % of their faces in islands of one
to three faces. The gate now refuses that result.
"""
import importlib, json, os, sys, time
import bpy

names = sys.argv[sys.argv.index("--") + 1:]
mod = next(n for n in bpy.context.preferences.addons.keys() if n.endswith("marso"))
commands = importlib.import_module(mod + ".bridge.commands")
mt = importlib.import_module(mod + ".bridge.main_thread")
commands.load()
mt.bind_main_thread()


def follow(job_id, limit=3600):
    box = {}
    def done():
        box["s"] = commands.execute("get_job", {"job_id": job_id})
        return box["s"].get("status") in ("succeeded", "failed", "cancelled")
    t0 = time.time()
    while not mt.run_until(done, timeout_s=30) and time.time() - t0 < limit:
        print("WAIT", round(time.time() - t0), box["s"].get("message"), flush=True)
    return box["s"]


UVI = {"__name__": "uv_islands"}
exec(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "blender", "uv_islands.py"),
          encoding="utf-8").read(), UVI)


def rebake_unique_uvs(obj, size=4096):
    """Overlap-free UVs that keep Tripo's islands: Tripo's map copied into MarsoUV and repaired by
    uv_islands.repair_folds(), Tripo's base colour baked across (Cycles CPU, diffuse colour only), the old UV map
    removed from THIS copy only, material rebuilt on the baked colour."""
    me = obj.data
    old = me.uv_layers.active.name
    mat = obj.material_slots[0].material
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    base = next(l.from_node for l in nt.links if l.to_node == bsdf and l.to_socket.name == "Base Color")
    uvn = nt.nodes.new("ShaderNodeUVMap"); uvn.uv_map = old
    nt.links.new(uvn.outputs["UV"], base.inputs["Vector"])
    me.uv_layers.new(name="MarsoUV")          # a copy of the active (Tripo) layer
    me.uv_layers.active = me.uv_layers["MarsoUV"]
    bpy.context.view_layer.update()
    rep = UVI["repair_folds"](obj, "MarsoUV")
    print("  repair_folds", obj.name, json.dumps({k: rep[k] for k in ("before", "after", "log")}), flush=True)
    img = bpy.data.images.new(f"{obj.name}_tripo_colour_rebake", size, size)
    tgt = nt.nodes.new("ShaderNodeTexImage"); tgt.image = img
    nt.nodes.active = tgt
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    s = bpy.context.scene
    s.render.engine = "CYCLES"; s.cycles.device = "CPU"; s.cycles.samples = 4
    s.render.bake.use_pass_direct = False; s.render.bake.use_pass_indirect = False
    s.render.bake.margin = 16
    bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, uv_layer="MarsoUV")
    img.pack()
    # rebuild: baked colour on the new map; drop the old map (copy only) so no overlapping map remains
    nt.nodes.remove(uvn)
    for l in list(nt.links):
        if l.to_node == bsdf and l.to_socket.name == "Base Color":
            nt.links.remove(l)
    nt.links.new(tgt.outputs["Color"], bsdf.inputs["Base Color"])
    me.uv_layers.remove(me.uv_layers[old])
    me.uv_layers["MarsoUV"].active = True
    me.uv_layers["MarsoUV"].active_render = True
    return {"image": img.name, "uv": {k: rep[k] for k in ("before", "after")}}


def fresh_copy(name):
    """Rebuild <asset>_MARSO from the untouched <asset>_TRIPO (own mesh and material copies)."""
    src = bpy.data.objects[name.replace("_MARSO", "_TRIPO")]
    old = bpy.data.objects.get(name)
    loc = old.matrix_world.translation.copy() if old else None
    if old:
        bpy.data.objects.remove(old, do_unlink=True)
    o = src.copy(); o.data = src.data.copy(); o.name = name
    bpy.context.scene.collection.objects.link(o)
    for sl in o.material_slots:
        if sl.material:
            sl.material = sl.material.copy()
            sl.material.name = name.replace("_MARSO", "__marso_pbr_input__v01")
            sl.material.use_fake_user = False
    if loc is not None:
        o.matrix_world.translation = loc
    return o


out = {}
for n in names:
    out[n] = {"rebake": rebake_unique_uvs(fresh_copy(n))}
    print("REBAKED", n, flush=True)
UVI["gate"]([bpy.data.objects[n] for n in names])      # never hand Marso fragmented or overlapping UVs
bpy.ops.wm.save_mainfile()
commands.execute("pbr_clear", {})
r = commands.execute("pbr_generate", {"object_names": names, "condition_image_path": ""})
s = follow(r["job_id"])
out["pbr"] = {k: s.get(k) for k in ("status", "message", "result")}
for n in names:
    o = bpy.data.objects[n]
    out[n]["materials"] = [sl.material.name for sl in o.material_slots if sl.material]
    out[n]["images"] = sorted({(nd.image.name, nd.image.size[0]) for sl in o.material_slots if sl.material
                               for nd in sl.material.node_tree.nodes if nd.type == "TEX_IMAGE" and nd.image})
bpy.ops.wm.save_mainfile()
print("REPORT", json.dumps(out, indent=1, default=str), flush=True)
