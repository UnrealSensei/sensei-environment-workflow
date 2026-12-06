"""Shared, versioned parent materials for the Blender -> Unreal export (pipeline phase 9). Runs inside Unreal.

One source for every environment's Unreal project: the graphs below are the M_RS_* parents that the per-environment
build scripts (environments/<id>/scripts/ue/build_assets.py) instance. Rebuilding a parent recompiles every shader
permutation in use and detaches every instance, so it is a deliberate, versioned step:

    import rs_parents
    r = rs_parents.ensure_parents("/Game/<Project>/Materials", data_tex, objnormal_tex)   # builds only if needed
    if r["rebuilt"]: rerun the instance and assign steps (build_assets.py "parents" does this itself)

Each parent carries the metadata tag `rs_parents_version`. ensure_parents() skips the build when every parent
exists with the current VERSION, rebuilds the whole set otherwise (or with force=True), and stamp() tags parents
that were built from this exact code without rebuilding them.

Bump VERSION (and add a CHANGES line) whenever a graph changes. Instances only need the parameter and switch names
below to stay stable; add new options rather than renaming old ones.

Parameters (instances set these):
  switches  UseUV1/2/3, UseBaseTex, UseRoughTex, UseMetalTex, UseNormalTex, UseObjNormal, UseEmisTex,
            UseTransmTex (glass), UsePaperTex (paper), UseDepthClip (opaque/masked)
  textures  BaseTex, RoughTex, MetalTex, NormalTex, ObjNormalTex, EmisTex, AlphaTex (masked), TransmTex (glass),
            PaperTex (paper)
  scalars/vectors  BaseColor, BaseMul/Add, Desaturate, Value, Rough*/Metal*/Alpha* Mask/Mul/Add/Gamma/SrgbDecode/
            Value, NormalStrength, EmissiveColor/Strength/Scale, Specular, Tiling, Offset, ClipDist, Transmission,
            TransmPower, OpacityGlass, PaperColor, PaperTransmission

Displacement (rule: Marso tileable height maps are used in Unreal, not in Blender; settings.md
`tile_displacement`): a separate parent M_RS_OpaqueDisp, built by ensure_disp_parent() with its own version tag
(`rs_disp_parent_version`), so adding it never rebuilds the four parents above or touches their instances.
It is M_RS_Opaque with its outputs routed through Make Material Attributes (Unreal 5.8's Python exposes no
Displacement output pin) plus Nanite tessellation:
  textures  DispTex (height, linear)      scalars  DispDepth (cm, Blender's Displacement Scale x 100),
                                                   DispMid (Blender's Midlevel, default 0.5)
  Offset along the normal = (height - DispMid) * DispDepth, within +/- DISP_MAG/2 cm. Meshes using it need Nanite
  (tessellation only runs on Nanite) and r.Nanite.Tessellation=1 (Unreal 5.8's only switch; 5.4's AllowTessellation is gone).
  The Nanite DATA must be built, not just the flag set (build_assets.finish_builds uses set_nanite_settings(..,
  apply_changes=True)); a flagged but unbuilt mesh draws as a classic mesh and never displaces. Proven in UE 5.8
  with Substrate: this attributes route displaces.

Cloth wind (banners and flags): a separate parent
M_RS_OpaqueWind, built by ensure_wind_parent() with its own version tag (`rs_wind_parent_version`), likewise
never rebuilding the parents above. It is M_RS_Opaque plus a World Position Offset that reads the mesh's vertex
colour (written in Blender by an environment script, imported with vertex_color_import_option REPLACE):
  R  how free the cloth is (0 held at its pole, cord or mast, 1 at the free edge): scales the whole offset
  G  a phase per mesh       B, A  the cloth's sheet direction in mesh space, Blender axes, x and y as 0.5 + 0.5 n
                                  (z = +sqrt(1 - x^2 - y^2)); Unreal's mesh space is Blender's with y negated
  scalars  WindAmp (cm, the ripple), WindSpeed (rad/s), WaveFreq (per cm of world position along WindDir),
           WaveCycles (ripples from the held edge to the free edge), WindPush (cm, the steady bulge downwind)
  vector   WindDir (world, the wind's heading; default 0.8, 0.6, 0)
  offset = D * R * ( (sin(p1) + 0.35 sin(p2)) * WindAmp + WindPush * (0.75 + 0.25 sin(0.6 t + ph)) * dot(D, Wn) )
  with D the sheet direction in world space, p1 = t WindSpeed - R WaveCycles 2pi + dot(P, Wn) WaveFreq + ph + instance
  phase (from the object position), p2 a faster, smaller second ripple. Every vertex of a cloth moves along the one
  direction D, so a closed (solidified) flag doesn't swell; D's sign doesn't matter (it only shifts the phase, and
  D dot(D, Wn) is the same either way).

Decals (weathering, with a switch in the Unreal material that turns them off): a separate parent M_RS_Decal, built by ensure_decal_parent() with its own version
tag (`rs_decal_parent_version`), never rebuilding the parents above. Deferred decal domain, translucent, colour and
roughness only (the surface's own normal stays), for both mesh decals (decal faces in a mesh, a material slot of
their own; the mesh must not be Nanite) and Decal Actors:
  switch    Enable (default ON; off = coverage 0, the decal draws nothing)
  textures  BaseTex (colour, sRGB)  AlphaTex (coverage in R, linear, TC_MASKS)
  scalars   Opacity (coverage multiplier, 1)  Roughness (0.9)      vector  BaseMul (colour multiplier, 1,1,1)
  coverage = AlphaTex.R * Opacity (Enable on), 0 (off); a child instance that doesn't set Enable takes its parent
  instance's, so one instance high in the chain switches a whole family (e.g. one MI_<env>_decal_all master).
"""
import unreal

VERSION = "1.0"
CHANGES = {
    "1.0": "first versioned set (UV0-3, packed channels, affine "
           "remaps, object-space normals with inward-flip, depth clip, glass transmission power, paper, tint)",
}
PARENTS = [("M_RS_Opaque", "opaque"), ("M_RS_Masked", "masked"), ("M_RS_Glass", "glass"), ("M_RS_Paper", "paper")]
ALL_NAMES = [n for n, _ in PARENTS] + ["M_RS_Tint"]
TAG = "rs_parents_version"
DISP_NAME = "M_RS_OpaqueDisp"
DISP_VERSION = "1.0"
DISP_TAG = "rs_disp_parent_version"
DISP_MAG = 20.0      # cm: the material's displacement range (Unreal maps the pin's 0..1 to -MAG/2..+MAG/2)
WIND_NAME = "M_RS_OpaqueWind"
WIND_VERSION = "1.0"
WIND_TAG = "rs_wind_parent_version"
WIND_MAX_CM = 60.0   # cm: the parent's max World Position Offset (Nanite and shadow caching bound it by this)

DECAL_NAME = "M_RS_Decal"
DECAL_VERSION = "1.0"
DECAL_TAG = "rs_decal_parent_version"

AT = unreal.AssetToolsHelpers.get_asset_tools()
EAL = unreal.EditorAssetLibrary
MEL = unreal.MaterialEditingLibrary
MP = unreal.MaterialProperty
ST = unreal.MaterialSamplerType


def new_material(folder, name):
    path = f"{folder}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    return AT.create_asset(name, folder, unreal.Material, unreal.MaterialFactoryNew())


def X(mat, cls, x, y, **props):
    e = MEL.create_material_expression(mat, cls, x, y)
    for k, v in props.items():
        e.set_editor_property(k, v)
    return e


def C(a, ao, b, bi):
    MEL.connect_material_expressions(a, ao, b, bi)


def sp(mat, name, v, x, y, g="Surface"):
    return X(mat, unreal.MaterialExpressionScalarParameter, x, y, parameter_name=name, default_value=v, group=g)


def vp(mat, name, v, x, y, g="Surface"):
    v = list(v) + [1.0] * (4 - len(v))
    return X(mat, unreal.MaterialExpressionVectorParameter, x, y, parameter_name=name,
             default_value=unreal.LinearColor(*v[:4]), group=g)


def sw(mat, name, x, y, g="Switches"):
    return X(mat, unreal.MaterialExpressionStaticSwitchParameter, x, y, parameter_name=name, default_value=False,
             group=g)


def op(mat, cls, a, ao, b, bo, x, y):
    e = X(mat, cls, x, y)
    C(a, ao, e, "A")
    C(b, bo, e, "B")
    return e


DEF_COLOR = "/Engine/EngineResources/DefaultTexture"
DEF_NORMAL = "/Engine/EngineMaterials/DefaultNormal"


def uv_chain(m, x, y):
    """TexCoord (UV0, or UV1 = UE_box) * Tiling + Offset."""
    t0 = X(m, unreal.MaterialExpressionTextureCoordinate, x, y, coordinate_index=0)
    t1 = X(m, unreal.MaterialExpressionTextureCoordinate, x, y + 80, coordinate_index=1)
    t2 = X(m, unreal.MaterialExpressionTextureCoordinate, x, y + 160, coordinate_index=2)
    t3 = X(m, unreal.MaterialExpressionTextureCoordinate, x, y + 240, coordinate_index=3)
    s1 = sw(m, "UseUV1", x + 100, y)
    C(t1, "", s1, "True")
    C(t0, "", s1, "False")
    s2 = sw(m, "UseUV2", x + 100, y + 160)
    C(t2, "", s2, "True")
    C(s1, "", s2, "False")
    s = sw(m, "UseUV3", x + 150, y + 240)
    C(t3, "", s, "True")
    C(s2, "", s, "False")
    til = vp(m, "Tiling", (1, 1, 0, 0), x + 150, y + 120, "UV")
    off = vp(m, "Offset", (0, 0, 0, 0), x + 150, y + 260, "UV")
    tm = X(m, unreal.MaterialExpressionComponentMask, x + 330, y + 120, r=True, g=True, b=False, a=False)
    C(til, "", tm, "")
    om = X(m, unreal.MaterialExpressionComponentMask, x + 330, y + 260, r=True, g=True, b=False, a=False)
    C(off, "", om, "")
    mul = op(m, unreal.MaterialExpressionMultiply, s, "", tm, "", x + 480, y)
    return op(m, unreal.MaterialExpressionAdd, mul, "", om, "", x + 620, y)


def tex_param(m, name, tex, sampler, uv, x, y):
    t = X(m, unreal.MaterialExpressionTextureSampleParameter2D, x, y, parameter_name=name, texture=tex,
          sampler_type=sampler, group="Textures")
    C(uv, "", t, "UVs")
    return t


def affine(m, val, prefix, x, y, vec=True):
    """val * <prefix>Mul + <prefix>Add (per-instance remap folded from Blender's Math/Map Range/Mix nodes)."""
    if vec:
        mu, ad = vp(m, prefix + "Mul", (1, 1, 1), x, y), vp(m, prefix + "Add", (0, 0, 0), x, y + 120)
        mu_m = X(m, unreal.MaterialExpressionComponentMask, x + 160, y, r=True, g=True, b=True, a=False)
        C(mu, "", mu_m, "")
        ad_m = X(m, unreal.MaterialExpressionComponentMask, x + 160, y + 120, r=True, g=True, b=True, a=False)
        C(ad, "", ad_m, "")
        mu, ad = mu_m, ad_m
    else:
        mu, ad = sp(m, prefix + "Mul", 1.0, x, y), sp(m, prefix + "Add", 0.0, x, y + 100)
    e = op(m, unreal.MaterialExpressionMultiply, val, "", mu, "", x + 300, y)
    return op(m, unreal.MaterialExpressionAdd, e, "", ad, "", x + 420, y)


def scalar_from_tex(m, tex, prefix, x, y):
    """dot(tex.rgba, <prefix>Mask) -> optional sRGB decode -> affine."""
    mask = vp(m, prefix + "Mask", (1, 0, 0, 0), x, y + 160, "Channels")
    app = X(m, unreal.MaterialExpressionAppendVector, x + 160, y)
    C(tex, "RGB", app, "A")
    C(tex, "A", app, "B")
    d = op(m, unreal.MaterialExpressionDotProduct, app, "", mask, "", x + 300, y)
    pw = X(m, unreal.MaterialExpressionPower, x + 420, y + 120)
    C(d, "", pw, "Base")
    C(sp(m, prefix + "Gamma", 2.2, x + 300, y + 220, "Channels"), "", pw, "Exponent")
    dec = X(m, unreal.MaterialExpressionLinearInterpolate, x + 560, y)
    C(d, "", dec, "A")
    C(pw, "", dec, "B")
    C(sp(m, prefix + "SrgbDecode", 0.0, x + 420, y + 300, "Channels"), "", dec, "Alpha")
    return affine(m, dec, prefix, x + 700, y, vec=False)


def build_parent(folder, name, kind, dtex, ntex_obj, disp=False, wind=False):
    m = new_material(folder, name)
    attrs = None
    if disp:
        m.set_editor_property("use_material_attributes", True)
        m.set_editor_property("enable_tessellation", True)
        m.set_editor_property("displacement_scaling", unreal.DisplacementScaling(magnitude=DISP_MAG, center=0.5))
        attrs = X(m, unreal.MaterialExpressionMakeMaterialAttributes, -200, 0)
        MEL.connect_material_property(attrs, "", MP.MP_MATERIAL_ATTRIBUTES)
    pin = {MP.MP_BASE_COLOR: "BaseColor", MP.MP_ROUGHNESS: "Roughness", MP.MP_METALLIC: "Metallic",
           MP.MP_NORMAL: "Normal", MP.MP_EMISSIVE_COLOR: "EmissiveColor", MP.MP_SPECULAR: "Specular",
           MP.MP_OPACITY_MASK: "OpacityMask", MP.MP_OPACITY: "Opacity", MP.MP_SUBSURFACE_COLOR: "SubsurfaceColor"}

    def out(node, prop):
        if attrs is None:
            MEL.connect_material_property(node, "", prop)
        else:
            C(node, "", attrs, pin[prop])
    if kind == "masked":
        m.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED)
    if kind == "glass":
        m.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
        m.set_editor_property("translucency_lighting_mode",
                              unreal.TranslucencyLightingMode.TLM_SURFACE_PER_PIXEL_LIGHTING)
        # one-sided: a two-sided translucent mesh can't sort its own faces (the beer bottle's label tore, ue_002)
        m.set_editor_property("two_sided", False)
    if kind == "paper":
        m.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_TWO_SIDED_FOLIAGE)
        m.set_editor_property("two_sided", True)
    ctex = unreal.load_asset(DEF_COLOR)
    ntex = unreal.load_asset(DEF_NORMAL)
    uv = uv_chain(m, -2600, 0)

    # base colour
    bt = tex_param(m, "BaseTex", ctex, ST.SAMPLERTYPE_COLOR, uv, -1800, -400)
    bsel = X(m, unreal.MaterialExpressionComponentMask, -1600, -400, r=True, g=True, b=True, a=False)
    C(bt, "RGB", bsel, "")
    ba = affine(m, bsel, "Base", -1450, -400)
    desat = X(m, unreal.MaterialExpressionDesaturation, -900, -400)
    C(ba, "", desat, "")
    C(sp(m, "Desaturate", 0.0, -1050, -250, "HSV"), "", desat, "Fraction")
    val = op(m, unreal.MaterialExpressionMultiply, desat, "", sp(m, "Value", 1.0, -900, -250, "HSV"), "", -750, -400)
    bconst = vp(m, "BaseColor", (0.5, 0.5, 0.5), -750, -550)
    bsw = sw(m, "UseBaseTex", -550, -450)
    C(val, "", bsw, "True")
    C(bconst, "", bsw, "False")
    base_out = bsw

    # roughness / metallic
    outs = {}
    for i, (pname, prefix, dflt) in enumerate([("RoughTex", "Rough", 0.5), ("MetalTex", "Metal", 0.0)]):
        y = 200 + i * 500
        t = tex_param(m, pname, dtex, ST.SAMPLERTYPE_MASKS, uv, -1800, y)
        v = scalar_from_tex(m, t, prefix, -1600, y)
        s = sw(m, "Use" + pname, -550, y)
        C(v, "", s, "True")
        C(sp(m, prefix + "Value", dflt, -750, y + 150), "", s, "False")
        outs[prefix] = s

    # normal
    nt = tex_param(m, "NormalTex", ntex, ST.SAMPLERTYPE_NORMAL, uv, -1800, 1300)
    flat = X(m, unreal.MaterialExpressionConstant3Vector, -1500, 1450, constant=unreal.LinearColor(0, 0, 1, 1))
    nl = X(m, unreal.MaterialExpressionLinearInterpolate, -1300, 1300)
    C(flat, "", nl, "A")
    C(nt, "RGB", nl, "B")
    C(sp(m, "NormalStrength", 1.0, -1500, 1550), "", nl, "Alpha")
    nsw0 = sw(m, "UseNormalTex", -700, 1300)
    C(nl, "", nsw0, "True")
    C(flat, "", nsw0, "False")
    # baked object-space normal (Blender object space, 0..1) -> Unreal local (Y mirrored) -> tangent space
    ot = tex_param(m, "ObjNormalTex", ntex_obj, ST.SAMPLERTYPE_LINEAR_COLOR, uv, -1800, 1550)
    om = X(m, unreal.MaterialExpressionComponentMask, -1600, 1550, r=True, g=True, b=True, a=False)
    C(ot, "RGB", om, "")
    sc = op(m, unreal.MaterialExpressionMultiply, om,  "", X(m, unreal.MaterialExpressionConstant3Vector, -1600, 1650,
            constant=unreal.LinearColor(2, -2, 2, 1)), "", -1450, 1550)
    bias = op(m, unreal.MaterialExpressionAdd, sc, "", X(m, unreal.MaterialExpressionConstant3Vector, -1450, 1650,
              constant=unreal.LinearColor(-1, 1, -1, 1)), "", -1300, 1550)
    tv = X(m, unreal.MaterialExpressionTransform, -1150, 1550,
           transform_source_type=unreal.MaterialVectorCoordTransformSource.TRANSFORMSOURCE_LOCAL,
           transform_type=unreal.MaterialVectorCoordTransform.TRANSFORM_TANGENT)
    C(bias, "", tv, "")
    # Solidified planes share one UV area for both sides, so the bake holds whichever side was written last:
    # a normal pointing into the surface (tangent z < 0) is the other side's -> flip it
    tz = X(m, unreal.MaterialExpressionComponentMask, -1000, 1650, r=False, g=False, b=True, a=False)
    C(tv, "", tz, "")
    tzb = op(m, unreal.MaterialExpressionAdd, tz, "", X(m, unreal.MaterialExpressionConstant, -1000, 1750, r=1e-4), "", -900, 1650)
    sg = X(m, unreal.MaterialExpressionSign, -800, 1650)
    C(tzb, "", sg, "")
    tvf = op(m, unreal.MaterialExpressionMultiply, tv, "", sg, "", -700, 1550)
    nsw = sw(m, "UseObjNormal", -550, 1400)
    C(tvf, "", nsw, "True")
    C(nsw0, "", nsw, "False")

    # emission: colour * strength * (texture) * global scale
    et = tex_param(m, "EmisTex", ctex, ST.SAMPLERTYPE_COLOR, uv, -1800, 1800)
    one = X(m, unreal.MaterialExpressionConstant3Vector, -1500, 1950, constant=unreal.LinearColor(1, 1, 1, 1))
    esw = sw(m, "UseEmisTex", -1300, 1800)
    C(et, "RGB", esw, "True")
    C(one, "", esw, "False")
    ec = op(m, unreal.MaterialExpressionMultiply, esw, "", vp(m, "EmissiveColor", (0, 0, 0), -1300, 2000, "Emission"),
            "", -1100, 1800)
    es = op(m, unreal.MaterialExpressionMultiply, ec, "", sp(m, "EmissiveStrength", 0.0, -1100, 2000, "Emission"), "",
            -900, 1800)
    eg = op(m, unreal.MaterialExpressionMultiply, es, "", sp(m, "EmissiveScale", 1.0, -900, 2000, "Emission"), "",
            -700, 1800)

    out(base_out, MP.MP_BASE_COLOR)
    out(outs["Rough"], MP.MP_ROUGHNESS)
    out(outs["Metal"], MP.MP_METALLIC)
    out(nsw, MP.MP_NORMAL)
    out(eg, MP.MP_EMISSIVE_COLOR)
    out(sp(m, "Specular", 0.5, -550, 2300), MP.MP_SPECULAR)

    if kind in ("opaque", "masked"):
        # Blender's camera clip start (1 m) cuts near objects; Unreal's movie render ignores r.SetNearClipPlane,
        # so near objects get a masked child instance with UseDepthClip (pixels nearer than ClipDist vanish).
        # In an opaque instance the mask pin is ignored.
        one = X(m, unreal.MaterialExpressionConstant, -900, 3100, r=1.0)
        if kind == "masked":
            at = tex_param(m, "AlphaTex", dtex, ST.SAMPLERTYPE_MASKS, uv, -1800, 2500)
            amask = scalar_from_tex(m, at, "Alpha", -1600, 2500)
        else:
            amask = one
        pd = X(m, unreal.MaterialExpressionPixelDepth, -1300, 3200)
        dd = op(m, unreal.MaterialExpressionSubtract, pd, "", sp(m, "ClipDist", 100.0, -1300, 3300, "Clip"), "",
                -1150, 3200)
        dk = op(m, unreal.MaterialExpressionMultiply, dd, "", X(m, unreal.MaterialExpressionConstant, -1150, 3350,
                r=1000.0), "", -1000, 3200)
        dc = X(m, unreal.MaterialExpressionSaturate, -900, 3200)   # 0 nearer than ClipDist, 1 beyond
        C(dk, "", dc, "")
        dsw = sw(m, "UseDepthClip", -700, 3200, "Clip")
        C(dc, "", dsw, "True")
        C(one, "", dsw, "False")
        mm = op(m, unreal.MaterialExpressionMultiply, amask, "", dsw, "", -500, 3100)
        out(mm, MP.MP_OPACITY_MASK)
    if kind == "glass":
        # Blender transmission → Unreal opacity: opaque where transmission is 0, OpacityGlass where it is 1
        trc = sp(m, "Transmission", 1.0, -1100, 2700, "Glass")
        ttx = tex_param(m, "TransmTex", dtex, ST.SAMPLERTYPE_MASKS, uv, -1500, 2700)
        tr0 = sw(m, "UseTransmTex", -1000, 2600)
        C(ttx, "R", tr0, "True")
        C(trc, "", tr0, "False")
        # partly transmissive areas (a bottle label baked at ~0.5) read as opaque in Cycles; Unreal's opacity
        # is linear, so steepen it
        tr = X(m, unreal.MaterialExpressionPower, -900, 2650)
        C(tr0, "", tr, "Base")
        C(sp(m, "TransmPower", 1.0, -1100, 2850, "Glass"), "", tr, "Exponent")
        lp = X(m, unreal.MaterialExpressionLinearInterpolate, -700, 2700)
        C(X(m, unreal.MaterialExpressionConstant, -900, 2850, r=1.0), "", lp, "A")
        C(sp(m, "OpacityGlass", 0.15, -900, 2950, "Glass"), "", lp, "B")
        C(tr, "", lp, "Alpha")
        out(lp, MP.MP_OPACITY)
    if kind == "paper":
        pt = tex_param(m, "PaperTex", ctex, ST.SAMPLERTYPE_COLOR, uv, -1800, 2500)
        psw = sw(m, "UsePaperTex", -1300, 2500)
        C(pt, "RGB", psw, "True")
        C(vp(m, "PaperColor", (1, 0.9, 0.8), -1500, 2650, "Paper"), "", psw, "False")
        pm = op(m, unreal.MaterialExpressionMultiply, psw, "", sp(m, "PaperTransmission", 1.0, -1300, 2700, "Paper"), "",
                -1100, 2500)
        out(pm, MP.MP_SUBSURFACE_COLOR)
    if disp:
        # height (linear) -> pin value: 0.5 + (h - DispMid) * DispDepth / DISP_MAG  (centre 0.5 = no offset)
        dt = tex_param(m, "DispTex", dtex, ST.SAMPLERTYPE_MASKS, uv, -1800, 3600)
        # displacement runs without screen-space derivatives: sample at a fixed mip ("Error on property
        # Displacement" otherwise)
        dt.set_editor_property("mip_value_mode", unreal.TextureMipValueMode.TMVM_MIP_LEVEL)
        dt.set_editor_property("const_mip_value", 0)
        h = X(m, unreal.MaterialExpressionComponentMask, -1600, 3600, r=True, g=False, b=False, a=False)
        C(dt, "RGB", h, "")
        hm = op(m, unreal.MaterialExpressionSubtract, h, "", sp(m, "DispMid", 0.5, -1600, 3750, "Displacement"), "",
                -1450, 3600)
        ratio = op(m, unreal.MaterialExpressionDivide, sp(m, "DispDepth", 2.0, -1450, 3750, "Displacement"), "",
                   X(m, unreal.MaterialExpressionConstant, -1450, 3850, r=DISP_MAG), "", -1300, 3750)
        hd = op(m, unreal.MaterialExpressionMultiply, hm, "", ratio, "", -1150, 3600)
        hv = op(m, unreal.MaterialExpressionAdd, hd, "", X(m, unreal.MaterialExpressionConstant, -1150, 3750, r=0.5),
                "", -1000, 3600)
        hs = X(m, unreal.MaterialExpressionSaturate, -850, 3600)
        C(hv, "", hs, "")
        C(hs, "", attrs, "Displacement")
    if wind:
        wpo = wind_graph(m, -1800, 4300)
        m.set_editor_property("max_world_position_offset_displacement", WIND_MAX_CM)
        if attrs is None:
            MEL.connect_material_property(wpo, "", MP.MP_WORLD_POSITION_OFFSET)
        else:
            C(wpo, "", attrs, "WorldPositionOffset")
    MEL.layout_material_expressions(m)
    MEL.recompile_material(m)
    EAL.save_loaded_asset(m)
    return m


def wind_graph(m, x, y):
    """The cloth wind's World Position Offset (see the module docstring). Returns its output node."""
    g = "Wind"
    TWO_PI = 6.283185

    def k(v, xx, yy):
        return X(m, unreal.MaterialExpressionConstant, xx, yy, r=v)

    def mul(a, ao, b, bo, xx, yy):
        return op(m, unreal.MaterialExpressionMultiply, a, ao, b, bo, xx, yy)

    def add(a, ao, b, bo, xx, yy):
        return op(m, unreal.MaterialExpressionAdd, a, ao, b, bo, xx, yy)

    def mulc(a, ao, c, xx, yy):
        e = X(m, unreal.MaterialExpressionMultiply, xx, yy, const_b=c)
        C(a, ao, e, "A")
        return e

    def addc(a, ao, c, xx, yy):
        e = X(m, unreal.MaterialExpressionAdd, xx, yy, const_b=c)
        C(a, ao, e, "A")
        return e

    def sine(a, xx, yy):
        e = X(m, unreal.MaterialExpressionSine, xx, yy, period=TWO_PI)    # sin(x), x in radians
        C(a, "", e, "")
        return e

    def dot(a, ao, b, bo, xx, yy):
        return op(m, unreal.MaterialExpressionDotProduct, a, ao, b, bo, xx, yy)

    def norm(a, ao, xx, yy):
        e = X(m, unreal.MaterialExpressionNormalize, xx, yy)
        C(a, ao, e, "")
        return e

    def rgb(a, xx, yy):
        e = X(m, unreal.MaterialExpressionComponentMask, xx, yy, r=True, g=True, b=True, a=False)
        C(a, "", e, "")
        return e

    vc = X(m, unreal.MaterialExpressionVertexColor, x, y)
    t = X(m, unreal.MaterialExpressionTime, x, y + 250)
    wp = X(m, unreal.MaterialExpressionWorldPosition, x, y + 350)
    wp.set_editor_property("world_position_shader_offset",
                           unreal.WorldPositionIncludedOffsets.WPT_EXCLUDE_ALL_SHADER_OFFSETS)
    obj = X(m, unreal.MaterialExpressionObjectPositionWS, x, y + 450)
    amp = sp(m, "WindAmp", 5.0, x, y + 600, g)
    speed = sp(m, "WindSpeed", 1.7, x, y + 700, g)
    freq = sp(m, "WaveFreq", 0.01, x, y + 800, g)
    cyc = sp(m, "WaveCycles", 0.6, x, y + 900, g)
    push = sp(m, "WindPush", 4.0, x, y + 1000, g)
    wn = norm(rgb(vp(m, "WindDir", (0.8, 0.6, 0.0), x, y + 1100, g), x + 150, y + 1100), "", x + 300, y + 1100)
    # sheet direction D: Blender mesh space (x, y) from B, A; z = +sqrt(1 - x^2 - y^2); Unreal mesh space = (x, -y, z)
    dx = addc(mulc(vc, "B", 2.0, x + 150, y + 100), "", -1.0, x + 300, y + 100)
    dy = addc(mulc(vc, "A", -2.0, x + 150, y + 175), "", 1.0, x + 300, y + 175)
    dxy = op(m, unreal.MaterialExpressionAppendVector, dx, "", dy, "", x + 450, y + 100)
    zz = X(m, unreal.MaterialExpressionSaturate, x + 600, y + 175)
    C(addc(mulc(dot(dxy, "", dxy, "", x + 450, y + 175), "", -1.0, x + 525, y + 175), "", 1.0, x + 575, y + 175),
      "", zz, "")
    dz = X(m, unreal.MaterialExpressionSquareRoot, x + 700, y + 175)
    C(zz, "", dz, "")
    dl = op(m, unreal.MaterialExpressionAppendVector, dxy, "", dz, "", x + 800, y + 100)
    tr = X(m, unreal.MaterialExpressionTransform, x + 950, y + 100,
           transform_source_type=unreal.MaterialVectorCoordTransformSource.TRANSFORMSOURCE_LOCAL,
           transform_type=unreal.MaterialVectorCoordTransform.TRANSFORM_WORLD)
    C(dl, "", tr, "")
    d = norm(tr, "", x + 1100, y + 100)
    # phases
    ph = mulc(vc, "G", TWO_PI, x + 150, y + 250)
    ts = mul(t, "", speed, "", x + 150, y + 300)
    rr = mulc(mul(vc, "R", cyc, "", x + 150, y + 375), "", -TWO_PI, x + 300, y + 375)
    pw = mul(dot(wp, "", wn, "", x + 300, y + 450), "", freq, "", x + 450, y + 450)
    po = dot(obj, "", X(m, unreal.MaterialExpressionConstant3Vector, x + 150, y + 525,
                        constant=unreal.LinearColor(0.013, 0.017, 0.0, 0.0)), "", x + 300, y + 525)
    p1 = add(add(add(ts, "", rr, "", x + 600, y + 300), "", pw, "", x + 700, y + 300), "",
             add(ph, "", po, "", x + 600, y + 400), "", x + 800, y + 300)
    s1 = sine(p1, x + 900, y + 300)
    w2 = dot(wp, "", X(m, unreal.MaterialExpressionConstant3Vector, x + 150, y + 600,
                       constant=unreal.LinearColor(0.7, -0.5, 0.5, 0.0)), "", x + 300, y + 600)
    p2 = add(add(mulc(ts, "", 2.3, x + 450, y + 300), "", mulc(rr, "", 1.9, x + 450, y + 375), "", x + 600, y + 600), "",
             add(mulc(mul(w2, "", freq, "", x + 450, y + 600), "", 2.7, x + 525, y + 600), "",
                 mulc(add(ph, "", po, "", x + 450, y + 675), "", 1.7, x + 525, y + 675), "", x + 650, y + 650), "",
             x + 800, y + 600)
    s2 = sine(p2, x + 900, y + 600)
    wave = mul(add(s1, "", mulc(s2, "", 0.35, x + 1000, y + 600), "", x + 1100, y + 300), "", amp, "", x + 1200, y + 300)
    gust = addc(mulc(sine(add(mulc(t, "", 0.6, x + 600, y + 800), "", ph, "", x + 700, y + 800), x + 800, y + 800), "",
                     0.25, x + 900, y + 800), "", 0.75, x + 1000, y + 800)
    gust = mul(mul(gust, "", push, "", x + 1100, y + 800), "", dot(d, "", wn, "", x + 1100, y + 900), "",
               x + 1200, y + 800)
    amount = mul(add(wave, "", gust, "", x + 1300, y + 300), "", vc, "R", x + 1400, y + 300)
    return mul(d, "", amount, "", x + 1500, y + 200)


def build_tint(folder):
    """Coloured liquids/glass: Cycles transmission multiplies what's behind by the colour (dark amber beer);
    Unreal translucency adds colour instead. Unlit modulate = background * lerp(1, Tint, Strength)."""
    m = new_material(folder, "M_RS_Tint")
    m.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    m.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MODULATE)
    lp = X(m, unreal.MaterialExpressionLinearInterpolate, -300, 0)
    C(X(m, unreal.MaterialExpressionConstant3Vector, -600, -100, constant=unreal.LinearColor(1, 1, 1, 1)), "", lp, "A")
    C(vp(m, "BaseColor", (0.85, 0.48, 0.08), -600, 50), "", lp, "B")
    C(sp(m, "TintStrength", 1.0, -600, 200), "", lp, "Alpha")
    # `out` is local to build_parent: it isn't used here, or a first build of the parents in a new project stops
    # with a NameError
    MEL.connect_material_property(lp, "", MP.MP_EMISSIVE_COLOR)
    MEL.recompile_material(m)
    EAL.save_loaded_asset(m)




def current_versions(folder):
    out = {}
    for n in ALL_NAMES:
        a = unreal.load_asset(f"{folder}/{n}") if EAL.does_asset_exist(f"{folder}/{n}") else None
        out[n] = EAL.get_metadata_tag(a, TAG) if a else None
    return out


def stamp(folder):
    """Tag existing parents with VERSION without rebuilding (only for parents built from this exact code)."""
    n = 0
    for name in ALL_NAMES:
        a = unreal.load_asset(f"{folder}/{name}")
        if a is None:
            continue
        EAL.set_metadata_tag(a, TAG, VERSION)
        EAL.save_loaded_asset(a, only_if_is_dirty=False)
        n += 1
    return {"stamped": n, "version": VERSION}


def ensure_parents(folder, data_tex, objnormal_tex, force=False):
    """Build the parent set in `folder` unless every parent is already at VERSION. Returns
    {"rebuilt": bool, "version": VERSION, "found": {name: version or None}}."""
    found = current_versions(folder)
    if not force and all(v == VERSION for v in found.values()):
        return {"rebuilt": False, "version": VERSION, "found": found}
    if not EAL.does_directory_exist(folder):
        EAL.make_directory(folder)
    for name, kind in PARENTS:
        m = build_parent(folder, name, kind, data_tex, objnormal_tex)
        EAL.set_metadata_tag(m, TAG, VERSION)
        EAL.save_loaded_asset(m, only_if_is_dirty=False)
    build_tint(folder)
    t = unreal.load_asset(f"{folder}/M_RS_Tint")
    EAL.set_metadata_tag(t, TAG, VERSION)
    EAL.save_loaded_asset(t, only_if_is_dirty=False)
    return {"rebuilt": True, "version": VERSION, "found": found}


def ensure_disp_parent(folder, data_tex, objnormal_tex, force=False):
    """Build M_RS_OpaqueDisp in `folder` unless it exists at DISP_VERSION. Independent of ensure_parents():
    the shared set and its instances are never rebuilt for it. Returns {"rebuilt", "version", "found"}."""
    path = f"{folder}/{DISP_NAME}"
    found = EAL.get_metadata_tag(unreal.load_asset(path), DISP_TAG) if EAL.does_asset_exist(path) else None
    if not force and found == DISP_VERSION:
        return {"rebuilt": False, "version": DISP_VERSION, "found": found}
    m = build_parent(folder, DISP_NAME, "opaque", unreal.load_asset(data_tex) if isinstance(data_tex, str) else data_tex,
                     unreal.load_asset(objnormal_tex) if isinstance(objnormal_tex, str) else objnormal_tex, disp=True)
    EAL.set_metadata_tag(m, DISP_TAG, DISP_VERSION)
    EAL.save_loaded_asset(m)
    return {"rebuilt": True, "version": DISP_VERSION, "found": found}


def ensure_wind_parent(folder, data_tex, objnormal_tex, force=False):
    """Build M_RS_OpaqueWind in `folder` unless it exists at WIND_VERSION. Independent of ensure_parents() and
    ensure_disp_parent(). Returns {"rebuilt", "version", "found"}."""
    path = f"{folder}/{WIND_NAME}"
    found = EAL.get_metadata_tag(unreal.load_asset(path), WIND_TAG) if EAL.does_asset_exist(path) else None
    if not force and found == WIND_VERSION:
        return {"rebuilt": False, "version": WIND_VERSION, "found": found}
    m = build_parent(folder, WIND_NAME, "opaque", unreal.load_asset(data_tex) if isinstance(data_tex, str) else data_tex,
                     unreal.load_asset(objnormal_tex) if isinstance(objnormal_tex, str) else objnormal_tex, wind=True)
    EAL.set_metadata_tag(m, WIND_TAG, WIND_VERSION)
    EAL.save_loaded_asset(m)
    return {"rebuilt": True, "version": WIND_VERSION, "found": found}


def build_decal(folder, data_tex):
    """M_RS_Decal, updated in place when it exists (deleting it would detach its instances)."""
    path = f"{folder}/{DECAL_NAME}"
    if EAL.does_asset_exist(path):
        m = unreal.load_asset(path)
        MEL.delete_all_material_expressions(m)
    else:
        m = AT.create_asset(DECAL_NAME, folder, unreal.Material, unreal.MaterialFactoryNew())
    m.set_editor_property("material_domain", unreal.MaterialDomain.MD_DEFERRED_DECAL)
    m.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    # no decal_blend_mode: protected in UE 5.8, which picks the decal's blending from the outputs wired below
    # (base colour + roughness + opacity: colour and roughness blended into the DBuffer, the surface normal kept)
    uv = X(m, unreal.MaterialExpressionTextureCoordinate, -1200, 0, coordinate_index=0)
    bt = tex_param(m, "BaseTex", unreal.load_asset(DEF_COLOR), ST.SAMPLERTYPE_COLOR, uv, -950, -200)
    at = tex_param(m, "AlphaTex", data_tex, ST.SAMPLERTYPE_MASKS, uv, -950, 200)
    mul = vp(m, "BaseMul", (1, 1, 1), -950, -420)
    base = op(m, unreal.MaterialExpressionMultiply, bt, "RGB", mul, "", -600, -250)
    cov = op(m, unreal.MaterialExpressionMultiply, at, "R", sp(m, "Opacity", 1.0, -800, 420), "", -600, 220)
    en = X(m, unreal.MaterialExpressionStaticSwitchParameter, -380, 220, parameter_name="Enable", default_value=True,
           group="Switches")
    C(cov, "", en, "True")
    C(X(m, unreal.MaterialExpressionConstant, -600, 380, r=0.0), "", en, "False")
    MEL.connect_material_property(base, "", MP.MP_BASE_COLOR)
    MEL.connect_material_property(sp(m, "Roughness", 0.9, -600, 60), "", MP.MP_ROUGHNESS)
    MEL.connect_material_property(en, "", MP.MP_OPACITY)
    MEL.recompile_material(m)
    return m


def ensure_decal_parent(folder, data_tex, force=False):
    """Build M_RS_Decal in `folder` unless it exists at DECAL_VERSION. Independent of the other parents.
    Returns {"rebuilt", "version", "found"}."""
    path = f"{folder}/{DECAL_NAME}"
    found = EAL.get_metadata_tag(unreal.load_asset(path), DECAL_TAG) if EAL.does_asset_exist(path) else None
    if not force and found == DECAL_VERSION:
        return {"rebuilt": False, "version": DECAL_VERSION, "found": found}
    m = build_decal(folder, unreal.load_asset(data_tex) if isinstance(data_tex, str) else data_tex)
    EAL.set_metadata_tag(m, DECAL_TAG, DECAL_VERSION)
    EAL.save_loaded_asset(m, only_if_is_dirty=False)
    return {"rebuilt": True, "version": DECAL_VERSION, "found": found}
