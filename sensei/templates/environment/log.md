# <env-id> — Log

Short dated entries: decision, why, outcome. Enough for a new session to pick up.

## Current state (updated YYYY-MM-DD)

Rewrite this block at every phase checkpoint, from what the files show (write "not recorded" where they don't say). Keep it **under 3 KB**: replace it, never add to it, and put the history in the entries below. `python sensei/scripts/check_state.py <env-id>` checks the size and that the latest Blender file below is the newest on disk.

- **Phase:** <where the pipeline stands, e.g. "phase 4, asset pass sent for review">
- **Latest Blender file:** `blend/<env-id>_v###.blend` <one clause on what it is>
- **Unreal:** <project folder and its state, or "none">
- **Locks:** <the approval locks recorded in `brief.md`, or "none recorded">
- **Open:** <unfinished work and known issues from the latest entries, or "nothing recorded">
- **Next step:** <only if an entry states one; otherwise delete this line>

## Entries (oldest first)

- YYYY-MM-DD — Created environment from template.
