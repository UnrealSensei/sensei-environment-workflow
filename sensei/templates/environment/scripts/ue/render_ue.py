"""This environment -> Unreal, part 3: render a camera with Movie Render Queue. Runs INSIDE the Unreal Editor:
    python sensei/scripts/unreal/ue_py.py file environments/<env-id>/scripts/ue/render_ue.py <label> [temporal_samples] [camera] [map]

Makes <content root>/Cinematics/LS_<EnvId> (one frame, camera cut to the camera, default cam_reference) and queues
a PNG render at cam_reference's Blender resolution (deferred pass, temporal samples, long warm-up so Lumen settles)
into <env>/renders/ue/<label>.png. `map` is a level name (looked up in <content root>/Maps/) or a full package
path; default: scripts/ue_config.json `level`. Console variables: r.SetNearClipPlane at Blender's clip start (for
cam_reference only), hardware ray-traced Lumen. Rendering is asynchronous (PIE executor): the caller waits for the
file. Use it for renders judged against Blender; quick check frames come from sensei/scripts/unreal/quick_shot.py.
"""
import importlib.util
import json
import os
import sys

import unreal

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = os.path.dirname(os.path.dirname(HERE))


def _module(name, path):
    """Load by path: Unreal's Python keeps modules between runs, possibly another environment's copy of the name."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


cfg = _module("env_config", os.path.join(ENV, "scripts", "env_config.py"))
level_guard = cfg.module("level_guard", os.path.join(HERE, "level_guard.py"))
MAN = json.load(open(os.path.join(ENV, "export", "ue", "manifest.json"), encoding="utf-8"))
ROOT = cfg.content_root()
_map = sys.argv[4] if len(sys.argv) > 4 else None
MAP = cfg.level() if not _map else (_map if _map.startswith("/") else f"{ROOT}/Maps/{_map}")
level_guard.require(MAP, what="render_ue.py")    # it saves the open level
SEQ_NAME = f"LS_{cfg.pascal()}"
SEQ = f"{ROOT}/Cinematics/{SEQ_NAME}"
LABEL = sys.argv[1] if len(sys.argv) > 1 else "ue_001"
TSAMPLES = int(sys.argv[2]) if len(sys.argv) > 2 else 16
CAMERA = sys.argv[3] if len(sys.argv) > 3 else "cam_reference"   # any CineCameraActor label in the level
OUT = os.path.join(ENV, "renders", "ue")
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
EAL = unreal.EditorAssetLibrary
NEAR = MAN["camera"]["clip_start_cm"] if CAMERA == "cam_reference" else 1.0   # Blender's clip start: cam_reference only
CVARS = {"r.SetNearClipPlane": NEAR, "r.Lumen.HardwareRayTracing": 1,
         "r.Lumen.Reflections.HardwareRayTracing.Translucent.Refraction.EnableForProject": 1,
         "r.VolumetricFog.GridPixelSize": 4, "r.VolumetricFog.GridSizeZ": 128}


def camera():
    for a in EAS.get_all_level_actors():
        if a.get_actor_label() == CAMERA and isinstance(a, unreal.CineCameraActor):
            return a
    raise RuntimeError(f"{CAMERA} not in the level")


def sequence(cam):
    if not EAL.does_directory_exist(f"{ROOT}/Cinematics"):
        EAL.make_directory(f"{ROOT}/Cinematics")
    if EAL.does_asset_exist(SEQ):
        EAL.delete_asset(SEQ)
    at = unreal.AssetToolsHelpers.get_asset_tools()
    seq = at.create_asset(SEQ_NAME, f"{ROOT}/Cinematics", unreal.LevelSequence, unreal.LevelSequenceFactoryNew())
    seq.set_display_rate(unreal.FrameRate(24, 1))
    seq.set_playback_start(0)
    seq.set_playback_end(1)
    binding = seq.add_possessable(cam)
    track = seq.add_track(unreal.MovieSceneCameraCutTrack)
    sec = track.add_section()
    sec.set_range(0, 1)
    sec.set_camera_binding_id(seq.get_binding_id(binding))
    EAL.save_loaded_asset(seq)
    return seq


def queue(seq):
    os.makedirs(OUT, exist_ok=True)
    w, h = MAN["camera"]["resolution"]
    sub = unreal.get_editor_subsystem(unreal.MoviePipelineQueueSubsystem)
    q = sub.get_queue()
    q.delete_all_jobs()
    job = q.allocate_new_job(unreal.MoviePipelineExecutorJob)
    job.set_editor_property("job_name", LABEL)
    job.set_editor_property("map", unreal.SoftObjectPath(MAP))
    job.set_editor_property("sequence", unreal.SoftObjectPath(SEQ))
    conf = job.get_configuration()
    o = conf.find_or_add_setting_by_class(unreal.MoviePipelineOutputSetting)
    o.set_editor_property("output_directory", unreal.DirectoryPath(OUT.replace("\\", "/")))
    o.set_editor_property("file_name_format", LABEL)
    o.set_editor_property("output_resolution", unreal.IntPoint(w, h))
    o.set_editor_property("override_existing_output", True)
    conf.find_or_add_setting_by_class(unreal.MoviePipelineDeferredPassBase)
    conf.find_or_add_setting_by_class(unreal.MoviePipelineImageSequenceOutput_PNG)
    aa = conf.find_or_add_setting_by_class(unreal.MoviePipelineAntiAliasingSetting)
    aa.set_editor_property("spatial_sample_count", 1)
    aa.set_editor_property("temporal_sample_count", TSAMPLES)
    aa.set_editor_property("override_anti_aliasing", True)
    aa.set_editor_property("anti_aliasing_method", unreal.AntiAliasingMethod.AAM_NONE)
    aa.set_editor_property("engine_warm_up_count", 120)
    aa.set_editor_property("render_warm_up_count", 120)
    aa.set_editor_property("use_camera_cut_for_warm_up", False)
    g = conf.find_or_add_setting_by_class(unreal.MoviePipelineGameOverrideSetting)
    g.set_editor_property("cinematic_quality_settings", True)
    cv = conf.find_or_add_setting_by_class(unreal.MoviePipelineConsoleVariableSetting)
    for k, v in CVARS.items():
        try:
            cv.add_or_update_console_variable(k, float(v))
        except Exception as ex:
            print("cvar skipped", k, ex)
    # r.SetNearClipPlane is a console command, not a variable: run it at the start of the render too (otherwise
    # Unreal draws what Blender's clip start cuts away)
    try:
        cmds = list(cv.get_editor_property("start_console_commands"))
        cmds.append(f"r.SetNearClipPlane {NEAR}")
        cv.set_editor_property("start_console_commands", cmds)
        # back to Unreal's default afterwards, so the editor viewport isn't left clipping near objects
        ends = list(cv.get_editor_property("end_console_commands"))
        ends.append("r.SetNearClipPlane 10")
        cv.set_editor_property("end_console_commands", ends)
    except Exception as ex:
        print("start command skipped", ex)
    sub.render_queue_with_executor(unreal.MoviePipelinePIEExecutor)
    return os.path.join(OUT, LABEL + ".png")


unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).save_current_level()
print("queued", queue(sequence(camera())))
