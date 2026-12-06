# <env-id> — Asset manifest

Status values: `todo` → `ref-image` (generated only) → `built` / `generated` → `repaired` → `textured` → `placed` → `done` (or `deferred`). A type the user approves at the asset pass is **locked**: write `locked <date>` in its Notes; it changes only on the user's request (see brief.md "Locks").
Routes: `library` · `model` · `generate` · `generate+repair` · `kit` · `set-piece` · `hybrid-bake` · `material`. Give every material its class where one applies (transparent, tinted transparent, translucent, emissive, metal, alpha card, text/artwork; see `sensei/pipeline/PIPELINE.md` § Material classes), e.g. `glass (transparent)` in Material roles. Parse every object in the reference first, then dedupe: one row per asset type, built once, with a count of instances. Check `library/` before routing.

## Base structure (layout)

| ID | Element | Route | Dims (m) | Material | Status |
| --- | --- | --- | --- | --- | --- |
| | | model | | | todo |

## Kits

| Kit | Component ID | Purpose | Dims (m) | Connectors | Join strategy | Status |
| --- | --- | --- | --- | --- | --- | --- |
| wall-kit | | | | | | todo |

## Kit backlog (⚙ `goal: kit-first`)

One row per round: a family of 10 to 20 parts. Round status: `planned` → `masters` → `approved` → `textured` → `example` → `published`. Parts the example showed were missing are added here, never built as one-off meshes.

| Round | Family | Parts (component IDs) | Why (which guide image shows it) | Status | Library revision |
| --- | --- | --- | --- | --- | --- |
| 1 | core run | | | planned | |

## Props & generated assets

| ID | Name | Route | Count | Dims (m) | Material roles | View dist | Status | Ref image | Gen model / job / asset IDs | Repairs | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| | | | | | | | todo | refs/props/ | | | |

## Surface materials

| ID | Surface | Class | Source (swatch / retexture / procedural) | Physical repeat | Displacement (yes/no, depth, reason) | Used on | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| | | | | | | | todo |
