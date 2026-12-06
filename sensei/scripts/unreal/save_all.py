"""Save everything changed in the open Unreal editor: every dirty asset and the open level. Runs INSIDE the editor:

    python sensei/scripts/unreal/ue_py.py file sensei/scripts/unreal/save_all.py [dry] [skip=/Game/Path/Pkg ...]

Project rule: always save when a task is done. Not saving the user's level leaves synced assets and placements only
in the editor's memory. Saving writes the level as the user has it, hand edits included: it never moves, reverts or
overwrites them.

  dry          list what is unsaved, save nothing
  skip=<pkg>   never save this package (e.g. a protected checkpoint copy of the level; pass each protected package
               the same way)

Prints SAVE_ALL {...}: saved, failed, skipped, still_dirty. A failed save is usually a second editor on the project
holding the files: close it without saving, then run this again.
"""
import json
import sys

import unreal

ELS = unreal.EditorLoadingAndSavingUtils


def _dirty():
    maps = [p for p in ELS.get_dirty_map_packages()]
    content = [p for p in ELS.get_dirty_content_packages()]
    return maps, content


def main(argv):
    dry = "dry" in argv
    skip = {a.split("=", 1)[1] for a in argv if a.startswith("skip=")}
    maps, content = _dirty()
    names = lambda ps: sorted(p.get_name() for p in ps)
    out = {"dry": dry, "maps": names(maps), "content": names(content), "saved": [], "failed": [], "skipped": []}
    todo = [p for p in maps + content if p.get_name() not in skip]
    out["skipped"] = sorted(p.get_name() for p in maps + content if p.get_name() in skip)
    if not dry and todo:
        for p in todo:
            ok = ELS.save_packages([p], True)
            (out["saved"] if ok else out["failed"]).append(p.get_name())
        m2, c2 = _dirty()
        out["still_dirty"] = sorted(n for n in names(m2) + names(c2) if n not in skip)
    print("SAVE_ALL " + json.dumps(out))


main(sys.argv[1:])
