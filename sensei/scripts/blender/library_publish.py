"""Publish an approved asset to the shared library (library/README.md → Publishing). Runs inside Blender.

  publish(root, lib_id, category, entry, project_root, thumb_src=None)

  * Writes the asset alone (root + children, their meshes, materials and images) to
    library/<category>/<lib_id>/<lib_id>.blend with bpy.data.libraries.write, root at the origin and marked as a
    Blender asset. The scene file is left as it was (location, filepaths and asset marks are restored).
  * Copies every image the asset uses into library/<category>/<lib_id>/textures/ and writes relative paths.
  * thumb_src: an image to crop/copy as thumb.png (e.g. the three-quarter PBR tile of renders/review/asset_<id>.png).
  * Adds or replaces the asset's entry in library/index.json (entry fields per library/README.md).

  publish_kit(kit_id, entry, project_root)  -> a whole modular kit as one entry of type "kit" (see its docstring)

    ns = {"__name__": "library_publish"}
    exec(open(r"<project>/sensei/scripts/blender/library_publish.py", encoding="utf-8").read(), ns)
    ns["publish"]("desk_gen_mug_v01", "mug_speckled_twotone_v01", "decor", {...}, r"<project>")
"""
import json
import os
import shutil

import bpy


def _hier(root):
    return [root] + list(root.children_recursive)


def _images_of(objs):
    imgs, mats, meshes = set(), set(), set()
    for o in objs:
        if o.type == "MESH":
            meshes.add(o.data)
            for s in o.material_slots:
                if s.material:
                    mats.add(s.material)
    for m in mats:
        if m.node_tree:
            for n in m.node_tree.nodes:
                if n.type == "TEX_IMAGE" and n.image is not None:
                    imgs.add(n.image)
    return imgs, mats, meshes


def publish(root, lib_id, category, entry, project_root, thumb_src=None, thumb_box=None):
    root = bpy.data.objects[root] if isinstance(root, str) else root
    objs = _hier(root)
    imgs, mats, meshes = _images_of(objs)
    out_dir = os.path.join(project_root, "library", category, lib_id)
    tex_dir = os.path.join(out_dir, "textures")
    os.makedirs(tex_dir, exist_ok=True)
    saved = {"loc": root.location.copy(), "paths": {i: i.filepath for i in imgs}}
    copied = []
    try:
        for img in imgs:
            src = os.path.normpath(bpy.path.abspath(img.filepath))
            if img.packed_file or not os.path.exists(src):
                continue
            dst = os.path.join(tex_dir, os.path.basename(src))
            shutil.copyfile(src, dst)
            img.filepath = dst  # absolute for the write; remapped to relative below
            copied.append(os.path.basename(dst))
        root.location = (0.0, 0.0, 0.0)
        root.asset_mark()
        path = os.path.join(out_dir, f"{lib_id}.blend")
        bpy.data.libraries.write(path, set(objs) | mats | meshes | imgs, path_remap="RELATIVE_ALL", fake_user=True)
    finally:
        root.asset_clear()
        root.location = saved["loc"]
        for img, p in saved["paths"].items():
            img.filepath = p
    if thumb_src and os.path.exists(thumb_src):
        img = bpy.data.images.load(thumb_src, check_existing=False)
        try:
            if thumb_box:  # (x0, y0, x1, y1) in pixels from the top-left
                import numpy as np
                w, h = img.size
                a = np.empty(w * h * 4, dtype=np.float32)
                img.pixels.foreach_get(a)
                a = a.reshape(h, w, 4)[::-1]
                x0, y0, x1, y1 = thumb_box
                crop = np.ascontiguousarray(a[y0:y1, x0:x1][::-1])
                t = bpy.data.images.new("thumb", width=x1 - x0, height=y1 - y0, alpha=False)
                t.pixels.foreach_set(crop.ravel())
                t.filepath_raw = os.path.join(out_dir, "thumb.png")
                t.file_format = "PNG"
                t.save()
                bpy.data.images.remove(t)
            else:
                shutil.copyfile(thumb_src, os.path.join(out_dir, "thumb.png"))
        finally:
            bpy.data.images.remove(img)
    tris = 0
    dg = bpy.context.evaluated_depsgraph_get()
    for o in objs:
        if o.type == "MESH":
            me = o.evaluated_get(dg).to_mesh()
            me.calc_loop_triangles()
            tris += len(me.loop_triangles)
            o.evaluated_get(dg).to_mesh_clear()
    index_path = os.path.join(project_root, "library", "index.json")
    index = json.load(open(index_path, encoding="utf-8")) if os.path.exists(index_path) else []
    e = dict(entry)
    e.update({"id": lib_id, "category": category, "tris": tris,
              "materials": sorted(m.name for m in mats),
              "path": f"{category}/{lib_id}/{lib_id}.blend"})
    index = [x for x in index if x.get("id") != lib_id] + [e]
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(index, f, indent=2)
    return {"id": lib_id, "blend": path, "textures": copied, "tris": tris}


def publish_kit(kit_id, entry, project_root, masters="10_Kit_Masters", kit_text="Marso Kit", thumb_src=None,
                library_root=None):
    """Publish a whole modular kit as one library entry (library/README.md, "Kits").

    Writes every component of the masters collection, with its connector empties, materials, images and the
    `Marso Kit` contract text, to library/kits/<kit_id>/<kit_id>.blend, mirrors the contract to kit.md beside it, and
    adds an index entry of type "kit" that lists each component with its dimensions, triangles and connectors.
    A kit stays together: its parts are only useful with the contract that says how they join.

    Refuses to publish while kit_check.gate() fails. Masters keep their origins (the contract sets them, not the
    library's bottom-centre rule) and the scene file is left as it was.

    A masters collection that holds several kits (e.g. <env>_street and <env>_house): only the components whose
    root name starts with "<kit_id>_" are published, in a collection of the same name as the scene's, with the
    contract text cut down to the head and that kit's section ("## Kit `<kit_id>`"). The result carries "of_kits".
    """
    ns = {"__name__": "kit_check"}
    exec(open(os.path.join(project_root, "sensei", "scripts", "blender", "kit_check.py"), encoding="utf-8").read(), ns)
    every = ns["components"](masters)
    own = [c for c in every if c["id"].startswith(kit_id + "_")]
    prefix = kit_id + "_" if own and len(own) < len(every) else None      # several kits in one collection
    report = ns["gate"](masters, kit_text, prefix)
    comps = ns["components"](masters, prefix)
    scene_coll = bpy.data.collections[masters]
    text = bpy.data.texts[kit_text]
    full_text = text.as_string()
    section = ns["kit_section"](kit_id, kit_text) if prefix else None
    if prefix and section is None:
        raise RuntimeError(f"the masters collection holds other kits too, but '{kit_text}' has no section \"## Kit `{kit_id}`\"")
    objs = [o for c in comps for o in c["objects"]]
    coll, masters_name = scene_coll, scene_coll.name
    if prefix:                                           # this kit's objects in a collection of their own for the write
        scene_coll.name = masters_name + "__scene"
        coll = bpy.data.collections.new(masters_name)
        for o in objs:
            coll.objects.link(o)
    imgs, mats, meshes = _images_of(objs)
    library_root = library_root or os.path.join(project_root, "library")
    out_dir = os.path.join(library_root, "kits", kit_id)
    tex_dir = os.path.join(out_dir, "textures")
    os.makedirs(tex_dir, exist_ok=True)
    saved = {i: i.filepath for i in imgs}
    roots = [c["root"] for c in comps]
    marked = [r for r in roots if r.asset_data is None]
    copied = []
    path = os.path.join(out_dir, f"{kit_id}.blend")
    try:
        for img in imgs:
            src = os.path.normpath(bpy.path.abspath(img.filepath))
            if img.packed_file or not os.path.exists(src):
                continue
            dst = os.path.join(tex_dir, os.path.basename(src))
            shutil.copyfile(src, dst)
            img.filepath = dst
            copied.append(os.path.basename(dst))
        for r in marked:
            r.asset_mark()
        if section is not None:
            text.clear()
            text.write(section)
        bpy.data.libraries.write(path, {coll, text} | set(objs) | mats | meshes | imgs,
                                 path_remap="RELATIVE_ALL", fake_user=True)
        ns["write_kit_md"](os.path.join(out_dir, "kit.md"), kit_text)
    finally:
        for r in marked:
            r.asset_clear()
        for img, p in saved.items():
            img.filepath = p
        if section is not None:
            text.clear()
            text.write(full_text)
        if coll is not scene_coll:
            bpy.data.collections.remove(coll)
            scene_coll.name = masters_name
    if thumb_src and os.path.exists(thumb_src):
        shutil.copyfile(thumb_src, os.path.join(out_dir, "thumb.png"))
    index_path = os.path.join(library_root, "index.json")
    index = json.load(open(index_path, encoding="utf-8")) if os.path.exists(index_path) else []
    e = dict(entry)
    e.update({"id": kit_id, "type": "kit", "category": "kits",
              "components": report["components"],
              "tris": sum(c["tris"] for c in report["components"]),
              "materials": sorted(m.name for m in mats),
              "contract": f"kits/{kit_id}/kit.md",
              "path": f"kits/{kit_id}/{kit_id}.blend"})
    index = [x for x in index if x.get("id") != kit_id] + [e]
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(index, f, indent=2)
    return {"id": kit_id, "blend": path, "textures": copied, "components": len(comps), "tris": e["tris"],
            "of_kits": sorted({c["id"].split("_kit_")[0] for c in every}) if prefix else [kit_id]}
