"""Check this repository is safe and whole to publish.

Usage:  python sensei/scripts/check_public.py            # exit 1 on any error
        python sensei/scripts/check_public.py --quiet    # errors only

Run it before every push. It fails when:
* a text file, a file name or the built workflow page holds a local path, an email address, or a term from your
  private list (see PRIVATE_TERMS);
* a rule still carries a dated "user decision" tag: the workflow reads as plain defaults;
* a relative Markdown link points at a file or a heading that doesn't exist;
* a file is over 50 MB.
Dates and anything else that reads as history are listed as warnings, not errors.

PRIVATE_TERMS is `.private-terms.txt` at the repository root, which Git ignores so the list itself is never
published: one case-insensitive regular expression per line (names of your private projects, people, machines,
asset prefixes), `#` starts a comment. Without the file only the generic checks run.
"""
import re
import sys
from pathlib import Path
from urllib.parse import unquote

SENSEI = Path(__file__).resolve().parent.parent  # <project>/sensei: the workflow
ROOT = SENSEI.parent  # the project: environments/, library/, .claude/
SKIP_DIRS = {".git", "__pycache__"}
TEXT_EXT = {".md", ".py", ".json", ".html", ".sh", ".ps1", ".txt", ".toml", ".yml", ".yaml", ".cfg", ".ini", ""}
TEXT_NAMES = {".gitignore", ".gitattributes", ".ignore", "LICENSE"}

PRIVATE_TERMS = ROOT / ".private-terms.txt"
GENERIC = [
    (r"[A-Za-z]:[\\/]+Users[\\/]|/c/Users/|/Users/[A-Za-z]+/|/home/[a-z]+/", "local path"),
    (r"[\w.+-]+@(?!anthropic\.com)[\w-]+\.(?:com|net|org|io|app)\b", "email address"),
]


def private_patterns():
    pats = list(GENERIC)
    if PRIVATE_TERMS.exists():
        for line in PRIVATE_TERMS.read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                pats.append((line, "private term"))
    return pats


DATED_TAG = re.compile(r"\b(?:user|users?'s?)\s+(?:rule|decision|request|feedback|choice)[^.\n|]{0,60}?20\d\d-\d\d-\d\d", re.I)
DATE = re.compile(r"\b20\d\d-\d\d-\d\d\b")
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
MAX_BYTES = 50 * 1024 * 1024


def files():
    for p in sorted(ROOT.rglob("*")):
        rel = p.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts[:-1]) or not p.is_file():
            continue
        yield p, rel


def slug(heading):
    """GitHub's anchor for a Markdown heading."""
    h = re.sub(r"[`*]|<[^>]+>", "", heading.strip().lower())
    h = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", h)
    h = re.sub(r"[^\w\- ]", "", h)
    return h.replace(" ", "-")


def anchors(path, cache={}):
    if path not in cache:
        found, seen = set(), {}
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"#{1,6}\s+(.*?)\s*#*\s*$", line)
            if m:
                s = slug(m.group(1))
                n = seen.get(s, 0)
                found.add(s if n == 0 else f"{s}-{n}")
                seen[s] = n + 1
            for a in re.findall(r'<a\s+(?:name|id)="([^"]+)"', line):
                found.add(a)
        cache[path] = found
    return cache[path]


def main():
    quiet = "--quiet" in sys.argv
    errors, warnings = [], []
    PRIVATE = private_patterns()
    if not PRIVATE_TERMS.exists():
        warnings.append(f"{PRIVATE_TERMS.name} not found: only generic checks for private text ran")
    for p, rel in files():
        name = rel.as_posix()
        if name == PRIVATE_TERMS.name:
            continue
        for pat, why in PRIVATE:
            if re.search(pat, name, re.I):
                errors.append(f"{name}: file name: {why}")
        if p.stat().st_size > MAX_BYTES:
            errors.append(f"{name}: over 50 MB")
        if p.suffix.lower() not in TEXT_EXT and p.name not in TEXT_NAMES:
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        is_page = p.suffix.lower() == ".html"
        for i, line in enumerate(text.splitlines(), 1):
            # the built pages embed images as base64; only their readable text is checked
            probe = re.sub(r"data:[a-z/+-]+;base64,[A-Za-z0-9+/=]+", "", line) if is_page else line
            for pat, why in (PRIVATE if p.name != "check_public.py" else PRIVATE[len(GENERIC):]):
                for m in re.finditer(pat, probe, re.I):
                    errors.append(f"{name}:{i}: {why}: {m.group(0)!r}")
            if p.name != "check_public.py":
                for m in DATED_TAG.finditer(probe):
                    errors.append(f"{name}:{i}: dated user-decision tag: {m.group(0)!r}")
                if DATE.search(probe) and not DATED_TAG.search(probe):
                    warnings.append(f"{name}:{i}: date (history?)")
            if p.suffix.lower() == ".md":
                for target in LINK.findall(line):
                    if re.match(r"[a-z]+:", target) or target.startswith("#") and not target[1:]:
                        continue
                    path_part, _, anchor = target.partition("#")
                    dest = (p.parent / unquote(path_part)).resolve() if path_part else p
                    if path_part and not dest.exists():
                        errors.append(f"{name}:{i}: broken link: {target}")
                    elif anchor and dest.suffix == ".md" and anchor.lower() not in anchors(dest):
                        errors.append(f"{name}:{i}: broken anchor: {target}")
    if not quiet:
        for w in warnings:
            print("warn ", w)
    for e in errors:
        print("ERROR", e)
    print(f"{len(errors)} errors, {len(warnings)} warnings")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
