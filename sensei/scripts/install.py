"""Install the Sensei Environment Workflow into a project folder, without removing or replacing anything in it.

Usage (from a downloaded copy of the workflow, e.g. a fresh `git clone --depth 1` in a temporary folder):

    python <copy>/sensei/scripts/install.py <project-folder>              # install, or update an earlier install
    python <copy>/sensei/scripts/install.py <project-folder> --dry-run    # only list what would happen
    python <copy>/sensei/scripts/install.py <project-folder> --light      # CLAUDE.md gets a read-when-needed line
    python <copy>/sensei/scripts/install.py <project-folder> --agents-md  # also add the pointer to an AGENTS.md
                                                                          # the project already has

What it does (README.md, "Installing it into your project"):
  * Copies the workflow into <project>/sensei/ (not sensei/Design Language/, which only the repository needs), the Blender bootstrap skill into <project>/.claude/skills/, and the
    starting files of <project>/environments/ and <project>/library/. A file that is already there is never replaced.
    Running it again updates only files it installed itself and nobody changed since (recorded with their hashes in
    sensei/.install-manifest.json); a file the user changed is kept and listed.
  * CLAUDE.md: appends one marked block that imports sensei/WORKFLOW.md (with --light: a line telling the agent to
    read it before environment, Blender or Unreal work). Creates CLAUDE.md when missing; when the project already
    has an AGENTS.md but no CLAUDE.md, the new CLAUDE.md imports that AGENTS.md first, so its rules still load.
  * AGENTS.md (read by agents other than Claude Code): created with a pointer block when missing; an existing one is
    left untouched unless --agents-md is given.
  * .gitignore, .gitattributes, .ignore: one marked block of the workflow's lines appended (or created). Git LFS rules
    are scoped to sensei/, environments/ and library/, so the project's own files are not affected.
  * .claude/settings.json: copied when missing; an existing one is left untouched (the optional hook is printed).
  * Never deletes anything, never touches Git history, never runs Git.
Re-running replaces only the text between the workflow's own markers. Standard library only.
"""
import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[2]  # the downloaded copy: sensei/, .claude/, environments/, library/
MANIFEST = "sensei/.install-manifest.json"
MD_START = "<!-- sensei-workflow:start (added by the Sensei Environment Workflow installer; delete through the end marker to remove) -->"
MD_END = "<!-- sensei-workflow:end -->"
HASH_START = "# sensei-workflow:start (added by the Sensei Environment Workflow installer)"
HASH_END = "# sensei-workflow:end"
SKIP_PARTS = {"__pycache__", ".git"}
# Repository-only folders under sensei/, never installed: the design-language page is only read when the workflow
# page is rebuilt (build_workflow_graph.py takes its fonts, and falls back without it); the built page is self-contained.
SKIP_SENSEI = {"design language"}

CLAUDE_IMPORT = ("This project uses the Sensei Environment Workflow (`sensei/`). Its rules load from the line below; "
                 "where they conflict with this project's own rules in this file, this project's rules win.\n"
                 "@sensei/WORKFLOW.md")
CLAUDE_LIGHT = ("This project uses the Sensei Environment Workflow (`sensei/`). Before any environment, Blender or Unreal "
                "work, read `sensei/WORKFLOW.md` and follow it; where it conflicts with this project's own rules in "
                "this file, this project's rules win.")
AGENTS_POINTER = ("This project uses the Sensei Environment Workflow (`sensei/`). Before any environment, Blender or "
                  "Unreal work, read `sensei/WORKFLOW.md` and follow it; where it conflicts with this project's own "
                  "rules in this file, this project's rules win.")
GITIGNORE = """# Blender backups and autosaves
*.blend1
*.blend2
*.blend@
*.autosave.blend
# Python caches
__pycache__/
*.pyc
# Local-only agent settings
.claude/settings.local.json
# Render queue lock and background-render snapshots
.render.lock
environments/*/renders/_jobs/
# Unreal projects inside environments: caches and builds are rebuildable
environments/*/*/DerivedDataCache/
environments/*/*/Intermediate/
environments/*/*/Saved/
environments/*/*/Binaries/
environments/*/*/.vs/
environments/*/*/Plugins/*/Binaries/
environments/*/*/Plugins/*/Intermediate/
# sensei/scripts/check_public.py: private terms, never published
.private-terms.txt"""
IGNORE = """# Search noise for agents (ripgrep honors this file; Git does not use it)
environments/*/scripts/lib/
environments/*/renders/
environments/*/export/ue/meshes/
environments/*/*UE/
environments/*/UE*/
sensei/pipeline/workflow-graph.html"""


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


class Installer:
    def __init__(self, dst, dry):
        self.dst, self.dry = dst, dry
        self.added, self.updated, self.kept, self.edited, self.notes = [], [], [], [], []
        mp = dst / MANIFEST
        self.old = json.loads(mp.read_text(encoding="utf-8")).get("files", {}) if mp.exists() else {}
        self.new = dict(self.old)

    # -- files -------------------------------------------------------------------------------------------------
    def copy(self, src, rel):
        """Copy src to <project>/rel unless something the installer didn't put there (or the user changed) is there."""
        out = self.dst / rel
        h = sha(src)
        if out.exists():
            cur = sha(out)
            if cur == h:
                self.new[rel] = h
                return
            if self.old.get(rel) == cur:  # installed by us and unchanged since: safe to update
                self.updated.append(rel)
            else:
                self.kept.append(rel)
                return
        else:
            self.added.append(rel)
        self.new[rel] = h
        if not self.dry:
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out)

    def tree(self, src_dir, rel_dir, skip_top=()):
        for p in sorted(src_dir.rglob("*")):
            rel = p.relative_to(src_dir)
            if rel.parts and rel.parts[0].lower() in skip_top:
                continue
            if p.is_file() and not SKIP_PARTS & set(p.parts) and p.name != Path(MANIFEST).name:
                self.copy(p, (Path(rel_dir) / rel).as_posix())

    # -- marked blocks -----------------------------------------------------------------------------------------
    def block(self, rel, body, start, end, prefix="", create=True):
        """Append (or refresh) the workflow's marked block in <project>/rel. Text outside the markers is never changed."""
        out = self.dst / rel
        text = out.read_text(encoding="utf-8") if out.exists() else None
        blk = f"{start}\n{body.strip()}\n{end}\n"
        if text is None:
            if not create:
                return False
            new, how = prefix + blk, "created"
        elif start.split(" (")[0] in text and end in text:
            a = text.index(start.split(" (")[0])
            b = text.index(end, a) + len(end)
            if b < len(text) and text[b] == "\n":
                b += 1
            new, how = text[:a] + blk + text[b:], "block refreshed"
        else:
            sep = "" if text.endswith("\n\n") or not text else ("\n" if text.endswith("\n") else "\n\n")
            new, how = text + sep + blk, "block appended"
        if new != text:
            self.edited.append(f"{rel} ({how})")
            if not self.dry:
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(new, encoding="utf-8", newline="\n")
        return True

    def has_block(self, rel):
        out = self.dst / rel
        return out.exists() and MD_START.split(" (")[0] in out.read_text(encoding="utf-8")

    def save_manifest(self, version):
        if not self.dry:
            mp = self.dst / MANIFEST
            mp.parent.mkdir(parents=True, exist_ok=True)
            mp.write_text(json.dumps({"version": version, "files": dict(sorted(self.new.items()))}, indent=1) + "\n",
                          encoding="utf-8", newline="\n")


def lfs_lines():
    """The repository's Git LFS rules, scoped to the workflow's own folders."""
    out = []
    for line in (SRC / ".gitattributes").read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[0].startswith("*.") and "filter=lfs" in line:
            rest = " ".join(parts[1:])
            out += [f"{d}/**/{parts[0]} {rest}" for d in ("sensei", "environments", "library")]
    return "# Git LFS for the workflow's large files only\n" + "\n".join(out)


def version():
    head = SRC / ".git" / "HEAD"
    try:
        ref = head.read_text().strip()
        if ref.startswith("ref: "):
            return (SRC / ".git" / ref[5:]).read_text().strip()[:12]
        return ref[:12]
    except OSError:
        return "unknown"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Install the Sensei Environment Workflow into a project folder.")
    ap.add_argument("project", help="the project folder (created if it doesn't exist)")
    ap.add_argument("--light", action="store_true", help="CLAUDE.md gets a read-when-needed line, not an import")
    ap.add_argument("--agents-md", action="store_true", help="also add the pointer block to an existing AGENTS.md")
    ap.add_argument("--dry-run", action="store_true", help="list what would happen, change nothing")
    a = ap.parse_args(argv)

    dst = Path(a.project).expanduser().resolve()
    if not (SRC / "sensei" / "WORKFLOW.md").exists():
        sys.exit(f"not a copy of the workflow: {SRC}")
    if dst == SRC or SRC in dst.parents:
        sys.exit("install into a project folder outside the downloaded copy of the workflow")
    if dst.exists() and not dst.is_dir():
        sys.exit(f"not a folder: {dst}")
    if not dst.exists() and not a.dry_run:
        dst.mkdir(parents=True)

    their_agents = (dst / "AGENTS.md").exists() and not (dst / "AGENTS.md").read_text(encoding="utf-8").count(MD_START.split(" (")[0])
    claude_missing = not (dst / "CLAUDE.md").exists()

    ins = Installer(dst, a.dry_run)
    ins.tree(SRC / "sensei", "sensei", skip_top=SKIP_SENSEI)
    ins.copy(SRC / "LICENSE", "sensei/LICENSE")
    ins.tree(SRC / ".claude" / "skills" / "blender-marso-bootstrap", ".claude/skills/blender-marso-bootstrap")
    ins.copy(SRC / ".claude" / "blender-bootstrap.json", ".claude/blender-bootstrap.json")
    for rel in ("environments/README.md", "library/README.md", "library/index.json"):
        ins.copy(SRC / rel, rel)

    settings = dst / ".claude" / "settings.json"
    if settings.exists() and ".claude/settings.json" not in ins.old:
        hook = json.loads((SRC / ".claude" / "settings.json").read_text(encoding="utf-8"))
        ins.notes.append("Your .claude/settings.json was left as it is. Optional: add this SessionStart hook to it, which "
                         "reports Blender's status at the start of a session:\n"
                         + json.dumps(hook["hooks"]["SessionStart"][0]["hooks"][0], indent=2))
    else:
        ins.copy(SRC / ".claude" / "settings.json", ".claude/settings.json")

    # CLAUDE.md: their AGENTS.md keeps loading when we have to create CLAUDE.md
    prefix = "@AGENTS.md\n\n" if claude_missing and their_agents else ""
    ins.block("CLAUDE.md", CLAUDE_LIGHT if a.light else CLAUDE_IMPORT, MD_START, MD_END, prefix=prefix)
    if not (dst / "AGENTS.md").exists() or ins.has_block("AGENTS.md") or a.agents_md:
        ins.block("AGENTS.md", AGENTS_POINTER, MD_START, MD_END)
    else:
        ins.notes.append("Your AGENTS.md was left as it is (Claude Code reads CLAUDE.md). If you also use another agent, "
                         "run the installer again with --agents-md to add a one-paragraph pointer to it.")
    ins.block(".gitignore", GITIGNORE, HASH_START, HASH_END)
    ins.block(".gitattributes", lfs_lines(), HASH_START, HASH_END)
    ins.block(".ignore", IGNORE, HASH_START, HASH_END)
    ins.save_manifest(version())

    head = "Dry run, nothing changed" if a.dry_run else "Installed"
    print(f"{head}: Sensei Environment Workflow {version()} -> {dst}")
    print(f"  added {len(ins.added)} files, updated {len(ins.updated)}, kept {len(ins.kept)} already there")
    for rel in ins.kept[:25]:
        print(f"    kept (yours, not replaced): {rel}")
    if len(ins.kept) > 25:
        print(f"    ... and {len(ins.kept) - 25} more")
    for e in ins.edited:
        print(f"  edited: {e}")
    for n in ins.notes:
        print("  note: " + n.replace("\n", "\n        "))
    print("Next: open the project folder in your agent (start a new session so CLAUDE.md loads), then follow "
          "sensei/pipeline/setup.md. Nothing outside the workflow's own files and marked blocks was changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
