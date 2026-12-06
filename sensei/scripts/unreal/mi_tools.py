"""Material-instance helpers for environment steps that adjust what build_assets.py made (runs inside Unreal).
Rule: emissive values are given in Blender units and every edit reaches a material's per-mesh variants too.

    variants(root, ue_name)   the instance and all its variants: bake variants (<name>__B000...), near-clip children
                              (<name>__NC) and any other <name>__* sibling
    set_emissive(root, ue_name, color, blender_strength, emissive_scale)
                              EmissiveColor, EmissiveStrength = the Blender emission strength, EmissiveScale = the
                              environment's ue_lighting.json emissive_scale (the level builder's Blender -> Unreal
                              factor), on the instance and all its variants

Why: fire strengths typed in Unreal units get multiplied by emissive_scale (600) into white blocks, and baked
variants (e.g. of burning logs) keep the old values when only the base instance is edited.
"""
import unreal

EAL = unreal.EditorAssetLibrary
MEL = unreal.MaterialEditingLibrary


def variants(root, ue_name):
    folder = f"{root}/Materials/Instances"
    out = []
    for p in EAL.list_assets(folder, recursive=False):
        n = p.split(".")[0].rsplit("/", 1)[-1]
        if n == ue_name or n.startswith(ue_name + "__"):
            a = unreal.load_asset(p.split(".")[0])
            if a is not None:
                out.append(a)
    return out


def set_emissive(root, ue_name, color, blender_strength, emissive_scale):
    mis = variants(root, ue_name)
    for mi in mis:
        MEL.set_material_instance_vector_parameter_value(mi, "EmissiveColor", unreal.LinearColor(*(list(color) + [1.0])[:4]))
        MEL.set_material_instance_scalar_parameter_value(mi, "EmissiveStrength", float(blender_strength))
        MEL.set_material_instance_scalar_parameter_value(mi, "EmissiveScale", float(emissive_scale))
        EAL.save_loaded_asset(mi, only_if_is_dirty=False)
    return [mi.get_name() for mi in mis]
