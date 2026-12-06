"""Which Unreal level the scripts may edit, and whether they may place actors from Blender's layout. Runs inside the
Unreal Editor (loaded by the level scripts).

  require(level=None, what)     raise unless the open level is exactly the main level (scripts/ue_config.json
                                `level`) or the one named. The scripts that change level actors (build_assets.py
                                sync / sync_file / zoo / object_materials, which record and re-baseline
                                the user's edits; replace_actors.py) or save the open level (render_ue.py,
                                check_cameras.py) call it first, so with another level open they stop before changing
                                anything (zoo.update() skips with a message instead). A level whose name merely starts
                                like the main one is not the main level.
  require_user_asked(what, argv)
                                ⚙ level_layout (brief.md, default blender). With `level_layout: user` the level's
                                arrangement is the user's and Blender's layout is a rough draft: scripts that place
                                level actors from Blender's layout (build_level.py except the pilot map,
                                replace_actors.py) stop unless the run carries the flag `user_asked` (a placement the
                                user asked for). Asset syncs and the asset zoo still run.
"""
import os

import unreal

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = os.path.dirname(os.path.dirname(HERE))


def _cfg():
    import importlib.util
    path = os.path.join(ENV, "scripts", "env_config.py")
    spec = importlib.util.spec_from_file_location("env_config", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cfg = _cfg()


def main_level():
    """The main level's package path (scripts/ue_config.json `level`; raises while it is still a placeholder)."""
    return cfg.level()


def open_level():
    w = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    return w.get_path_name().split(".")[0] if w else None


def require(level=None, what="this script"):
    """Raise unless the open level is exactly `level` (default: the main level). Returns its path."""
    level = level or main_level()
    cur = open_level()
    if cur != level:
        raise RuntimeError(f"{what}: the open level is {cur}, not {level}. Nothing was changed; open {level} in the "
                           "editor first (scripts/ue_config.json `level` names the main level).")
    return cur


def level_layout():
    """⚙ level_layout from brief.md's Settings overrides (default blender, sensei/pipeline/settings.md)."""
    return cfg.setting("level_layout", "blender")


def require_user_asked(what, argv):
    """Stop a script that places level actors from Blender's layout unless the user asked for that placement."""
    if level_layout() == "user" and "user_asked" not in argv:
        raise RuntimeError(f"{what}: level_layout is user (brief.md): the level's arrangement is the user's and "
                           "Blender's layout is a rough draft. Nothing was changed. Run it with the flag user_asked "
                           "only for a placement the user asked for.")
