"""This environment's identity and Unreal settings, shared by every script in this folder. Plain Python (no bpy, no
unreal), so it runs in the shell, in Blender and inside the Unreal Editor.

Where things come from:
  environment id   the folder this file sits in: environments/<env-id>/scripts/env_config.py
  name prefix      the <env> part of object names (`<env>_<kind>_<name>_v##`): ue_config.json `name_prefix`, else the
                   environment id with every non-alphanumeric character turned into _
  Unreal project, main level, content root, engine
                   ue_config.json (see its "_help"); the scripts stop with a clear message while a value is still
                   the template's <placeholder>
  settings         brief.md's "Settings overrides" section (`level_layout: user`, `asset_zoo: on`, `ue_nanite: dense`
                   ...), defaults in sensei/pipeline/settings.md

From the shell (for the .sh scripts):
    python scripts/env_config.py env_id | prefix | project | project_dir | engine_root | content_root | level |
                                 level_name | pilot_level | pilot_level_name | setting <name> [default]
Prints the value; exits 1 with the reason when it can't be resolved.
"""
import glob
import json
import os
import re
import sys

ENV = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_ID = os.path.basename(ENV)
CONFIG = os.path.join(ENV, "scripts", "ue_config.json")


class ConfigError(RuntimeError):
    pass


def load():
    if not os.path.exists(CONFIG):
        raise ConfigError(f"{CONFIG} is missing: copy it from sensei/templates/environment/scripts/ue_config.json")
    data = json.load(open(CONFIG, encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def _placeholder(v):
    return not isinstance(v, str) or not v.strip() or ("<" in v and ">" in v)


def get(key, required=True):
    """A value from ue_config.json. Required values fail while empty or still a <placeholder>."""
    v = load().get(key, "")
    if _placeholder(v):
        if required:
            raise ConfigError(f"scripts/ue_config.json: `{key}` is not set ({v!r}). Fill it in for this environment "
                              "before running the Unreal scripts (its \"_help\" key explains each value).")
        return ""
    return v.strip()


def prefix():
    p = get("name_prefix", required=False)
    return p or re.sub(r"[^a-z0-9]+", "_", ENV_ID.lower()).strip("_")


def pascal():
    """The environment id in PascalCase (old-alley -> OldAlley), for Unreal folder and asset names."""
    return "".join(w[:1].upper() + w[1:] for w in re.split(r"[^A-Za-z0-9]+", ENV_ID) if w) or "Env"


def project():
    """Absolute path of the .uproject (ue_config.json `ue_project`, absolute or relative to the environment)."""
    p = get("ue_project")
    p = p if os.path.isabs(p) else os.path.join(ENV, p)
    if os.path.isdir(p):
        found = sorted(glob.glob(os.path.join(p, "*.uproject")))
        if not found:
            raise ConfigError(f"scripts/ue_config.json `ue_project`: no .uproject in {p}")
        p = found[0]
    return os.path.normpath(p)


def project_dir():
    return os.path.dirname(project())


def engine_root():
    """ue_config.json `engine_root`, else the UE_ROOT environment variable, else the engine the .uproject names."""
    r = get("engine_root", required=False) or os.environ.get("UE_ROOT", "")
    if r:
        return r
    up = project()
    if not os.path.exists(up):
        raise ConfigError(f"{up} does not exist (scripts/ue_config.json `ue_project`)")
    eng = json.load(open(up, encoding="utf-8")).get("EngineAssociation", "")
    cand = f"C:/Program Files/Epic Games/UE_{eng}"
    if re.fullmatch(r"\d+\.\d+", eng or "") and os.path.isdir(cand):
        return cand
    raise ConfigError(f"engine {eng!r} of {os.path.basename(up)} not found at {cand}: set `engine_root` in "
                      "scripts/ue_config.json or the UE_ROOT environment variable")


def content_root():
    r = get("content_root", required=False)
    return (r or f"/Game/{pascal()}").rstrip("/")


def level():
    """The main level's package path, e.g. /Game/MyEnv/Maps/L_MyEnv."""
    lv = get("level")
    lv = lv.split(".")[0]
    return lv if lv.startswith("/") else f"{content_root()}/Maps/{lv}"


def level_name():
    return level().rsplit("/", 1)[-1]


def pilot_level():
    """The pilot's own map, so the pilot never disturbs the main level."""
    return level() + "_Pilot"


def pilot_level_name():
    return pilot_level().rsplit("/", 1)[-1]


def setting(name, default):
    """A setting from brief.md's "Settings overrides" section (`name: value` in backticks); `default` otherwise.
    Template example lines ("- <e.g. ...>") are ignored."""
    path = os.path.join(ENV, "brief.md")
    if not os.path.exists(path):
        return default
    text = open(path, encoding="utf-8").read()
    m = re.search(r"^##\s+Settings overrides\s*$(.*?)(?=^##\s|\Z)", text, re.M | re.S)
    if not m:
        return default
    for line in m.group(1).splitlines():
        if line.lstrip("-* ").startswith("<"):
            continue
        for k, v in re.findall(r"`([\w-]+):\s*([\w.-]+)`", line):
            if k == name:
                return v
    return default


def module(name, path):
    """Load a sibling script as a module by its path. Unreal's Python keeps modules between runs, possibly another
    environment's copy of the same name; loading by path always takes this environment's file."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    what = argv[1]
    keys = {"env_id": lambda: ENV_ID, "prefix": prefix, "project": project, "project_dir": project_dir,
            "engine_root": engine_root, "content_root": content_root, "level": level, "level_name": level_name,
            "pilot_level": pilot_level, "pilot_level_name": pilot_level_name}
    if what != "setting" and what not in keys:
        print(f"env_config: unknown key {what!r}", file=sys.stderr)
        return 1
    try:
        if what == "setting":
            print(setting(argv[2], argv[3] if len(argv) > 3 else ""))
        else:
            print(str(keys[what]()).replace("\\", "/"))
    except ConfigError as ex:
        print(f"env_config: {ex}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
