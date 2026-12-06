"""Ledger for review loops (a critic agent, the agent's own review rounds, lighting iterations): when to stop
iterating, and when to ask the user instead of undoing an earlier change.

Why (see sensei/pipeline/lessons.md): a critic loop can sit at a flat error for many rounds (8.4-9.6 for about 25 rounds
in one run) and turn the same things back and forth (oak grey, orange, less orange; wall courses halved, then put
back) until the user stops it.

From the project root:

  python sensei/scripts/review_ledger.py <env> round --label critic_080 --error 8.6 \
         [--metric "sample-box mean error"] [--change KEY:DIR[:note]] ...
      Record one round: the tracked error after the round's changes (lower is better) and each change made.
  python sensei/scripts/review_ledger.py <env> check [--change KEY:DIR] ...
      Report a plateau and any reversals; with --change, test planned changes before making them.
      Exit code 0 = carry on, 1 = stop (plateau) or ask (reversal), 2 = usage error.
  python sensei/scripts/review_ledger.py <env> show

KEY names what changes, as "<object or material>.<property>": "oak_albedo.warmth", "wall_tile.course_height".
Reuse the same key for the same property. DIR is "+" (more, larger, warmer, brighter, denser) or "-".
A reversal is a change whose key was changed earlier in the opposite direction.
A plateau: the best error of the last N rounds beats the best error before them by less than the amount.
The amount and N come from the setting review_plateau ("5%/3" = less than 5 % over the last 3 rounds;
"0.5/3" = less than 0.5 in the metric's units; "off" = never), read from the environment's brief.md overrides,
then sensei/pipeline/settings.md; --plateau overrides both.

Ledger: environments/<env>/review_ledger.json
  {"metric": "...", "rounds": [{"label", "date", "error", "changes": [{"key", "dir", "note"}]}]}
"""
import argparse
import datetime
import json
import re
import sys
from pathlib import Path

SENSEI = Path(__file__).resolve().parent.parent  # <project>/sensei: the workflow
ROOT = SENSEI.parent  # the project: environments/, library/, .claude/
SETTING = "review_plateau"
DEFAULT = "5%/3"


def ledger_path(env):
    d = ROOT / "environments" / env
    if not d.is_dir():
        raise SystemExit(f"no environment folder {d}")
    return d / "review_ledger.json"


def load(env):
    p = ledger_path(env)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"metric": None, "rounds": []}


def save(env, data):
    ledger_path(env).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def plateau_setting(env, override=None):
    """The effective review_plateau: --plateau, then the brief's override, then settings.md, then the default."""
    if override:
        return override, "--plateau"
    pat = re.compile(r"`" + SETTING + r":\s*([^`\s]+)`")
    brief = ROOT / "environments" / env / "brief.md"
    if brief.exists():
        m = pat.search(brief.read_text(encoding="utf-8"))
        if m:
            return m.group(1), "brief.md"
    settings = SENSEI / "pipeline" / "settings.md"
    if settings.exists():
        m = re.search(r"^\|\s*`" + SETTING + r"`\s*\|\s*`([^`]+)`", settings.read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1), "settings.md"
    return DEFAULT, "default"


def parse_plateau(text):
    """'5%/3' -> (5.0, True, 3); '0.5/3' -> (0.5, False, 3); 'off' -> None."""
    if text.strip().lower() == "off":
        return None
    m = re.fullmatch(r"\s*([0-9.]+)(%?)\s*/\s*([0-9]+)\s*", text)
    if not m or int(m.group(3)) < 1:
        raise SystemExit(f"{SETTING} must look like 5%/3, 0.5/3 or off, not {text!r}")
    return float(m.group(1)), bool(m.group(2)), int(m.group(3))


def parse_change(text):
    parts = text.split(":", 2)
    if len(parts) < 2 or parts[1] not in ("+", "-") or not parts[0].strip():
        raise SystemExit(f"--change must be KEY:+ or KEY:- (optionally :note), not {text!r}")
    return {"key": parts[0].strip(), "dir": parts[1], "note": parts[2].strip() if len(parts) > 2 else ""}


def reversals(rounds, planned=()):
    """Changes (in the last round, and the planned ones) whose key went the other way in an earlier round."""
    found = []

    def earlier_opposite(key, d, upto):
        for r in reversed(rounds[:upto]):
            for c in r.get("changes", []):
                if c["key"] == key and c["dir"] != d:
                    return r["label"]
        return None

    if rounds:
        last = len(rounds) - 1
        for c in rounds[last].get("changes", []):
            prev = earlier_opposite(c["key"], c["dir"], last)
            if prev:
                found.append({"key": c["key"], "dir": c["dir"], "round": rounds[last]["label"], "undoes": prev})
    for c in planned:
        prev = earlier_opposite(c["key"], c["dir"], len(rounds))
        if prev:
            found.append({"key": c["key"], "dir": c["dir"], "round": "planned", "undoes": prev})
    return found


def plateau(rounds, rule):
    """None when there is no rule or too few rounds; otherwise the numbers and whether the loop has stalled."""
    if rule is None:
        return {"rule": "off", "stalled": False}
    amount, relative, n = rule
    errors = [r["error"] for r in rounds]
    if len(errors) < n + 1:
        return {"rule": f"{amount:g}{'%' if relative else ''}/{n}", "stalled": False,
                "note": f"{len(errors)} round(s) recorded; a plateau needs at least {n + 1}"}
    before, recent = min(errors[:-n]), min(errors[-n:])
    gain = before - recent
    limit = before * amount / 100 if relative else amount
    return {"rule": f"{amount:g}{'%' if relative else ''}/{n}", "best_before": before, "best_recent": recent,
            "improvement": round(gain, 4), "needed": round(limit, 4), "stalled": gain < limit}


def cmd_round(a):
    data = load(a.env)
    if a.metric:
        if data.get("metric") and data["metric"] != a.metric:
            raise SystemExit(f"this ledger tracks {data['metric']!r}; one metric per environment "
                             f"(start a new ledger file if the metric really changes)")
        data["metric"] = a.metric
    if not data.get("metric"):
        raise SystemExit("name the tracked error once with --metric (e.g. 'sample-box mean error')")
    if any(r["label"] == a.label for r in data["rounds"]):
        raise SystemExit(f"round {a.label!r} is already in the ledger")
    data["rounds"].append({"label": a.label, "date": datetime.date.today().isoformat(), "error": a.error,
                           "changes": [parse_change(c) for c in a.change or []]})
    save(a.env, data)
    return report(a.env, data, a.plateau, [])


def report(env, data, plateau_override, planned):
    text, source = plateau_setting(env, plateau_override)
    p = plateau(data["rounds"], parse_plateau(text))
    rev = reversals(data["rounds"], planned)
    if p["stalled"]:
        verdict = "stop: the error has stopped improving; write what still differs in log.md and send the comparison"
    elif rev:
        verdict = "ask: a change undoes an earlier one; render A (current) and B (the change) and send the pair"
    else:
        verdict = "carry on"
    out = {"environment": env, "metric": data.get("metric"), "rounds": len(data["rounds"]),
           "setting": {"value": text, "from": source}, "plateau": p, "reversals": rev, "verdict": verdict}
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 1 if (p["stalled"] or rev) else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("env")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("round", help="record one round")
    r.add_argument("--label", required=True)
    r.add_argument("--error", type=float, required=True, help="tracked error after this round (lower is better)")
    r.add_argument("--metric")
    r.add_argument("--change", action="append", help="KEY:+ or KEY:- [:note]; repeat for each change")
    r.add_argument("--plateau")
    c = sub.add_parser("check", help="plateau and reversal report")
    c.add_argument("--change", action="append", help="a planned change to test, KEY:+ or KEY:-")
    c.add_argument("--plateau")
    sub.add_parser("show", help="print the ledger")
    a = ap.parse_args()
    if a.cmd == "round":
        sys.exit(cmd_round(a))
    data = load(a.env)
    if a.cmd == "show":
        print(json.dumps(data, indent=2, ensure_ascii=False))
        sys.exit(0)
    sys.exit(report(a.env, data, a.plateau, [parse_change(x) for x in a.change or []]))


if __name__ == "__main__":
    main()
