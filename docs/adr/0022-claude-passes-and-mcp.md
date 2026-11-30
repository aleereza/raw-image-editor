# ADR 0022: Claude Code passes, stdio MCP server, and taste notes

- **Status:** accepted; since ADR 0025, Claude's burst calls are features of the personal model, a model that weighs them takes the place of the re-sort below, and a folder whose Claude switch is off is sorted and shown without them
- **Date:** 2026-11-28 (Phase 3)
- **Code:** `src/rie/catalog/migrations/0003_phase3.sql`, `src/rie/assistant/`, `src/rie/mcp/`, `src/rie/api/claude_api.py`, `src/rie/api/app.py`, `src/rie/api/review_api.py`, `src/rie/cull/piles.py`, `src/rie/review.py`, `src/rie/looklab.py`, `src/rie/cli.py`, `web/taste.html`, `web/src/taste/`, `web/src/App.svelte`, `web/src/components/Compare.svelte`, `web/src/components/Folders.svelte`, `web/src/review/`, `tests/test_assistant.py`

## Context

Phase 0 validated running Claude Code headless (`claude -p`) against a stdio MCP server on the owner's account without an API key (ADR 0006). Phase 3 builds the production MCP server, the chunked headless runner with response caching and pause/resume, the culling, editing, taste-drafting and look-variation passes, `<data>/taste.md`, and the web UI integration across Folders, Culling, Review, Look Lab and a dedicated Taste view.

## Decision

### Catalog (migration 0003)

- `claude_runs` records every headless pass (`cull`, `edit`, `taste`, `look`), its prompt version, model, state (`running`, `paused`, `done`, `failed`), chunk and item progress, cache hits, token usage, `rate_limit_event` snapshots, API-equivalent cost and error detail.
- `claude_cache` caches Claude's answers by `(kind, cache_key, prompt_version)` so re-runs and resumed passes skip bursts or photos whose inputs and `taste.md` have not changed.
- `burst_suggestions` stores Claude's per-burst pick (`best_image_id`), ranking, reject flags and one-line reason separately from `suggestions` (which `sort_folder` rebuilds), with `ON DELETE CASCADE` on `groups.id`.
- `taste_proposals` stores proposed updates to `<data>/taste.md` with example photo names and status (`pending`, `approved`, `dismissed`); nothing enters `taste.md` without the owner's approval or direct edit.

### Production MCP server (`rie mcp`, `src/rie/mcp/`)

- Built on `MCPServer` from `mcp>=2.3,<3` (moved from the `spikes` group into `[project].dependencies`) over stdio.
- Interactive `rie mcp` exposes the full non-destructive toolset: `list_folders`, `list_photos`, `list_bursts`, `get_group_sheet`, `suggest_frames`, `get_image`, `get_preview`, `crop_zoom`, `propose_edit`, `render`, `get_taste_notes`, `propose_taste_note`, `list_disagreements` and `propose_look_variations`. Scoped headless passes pass `--pass cull|edit|taste|look` plus chunk item IDs alongside `--allowedTools` on `claude -p`.
- No MCP tool can delete, move, rename or write in a photo folder, and host filesystem paths and GPS tags are stripped from responses. All returned JPEGs are re-encoded without EXIF.
- `propose_edit` accepts `image_ids` or `scene_id` with parameter deltas, never touches locked parameters (`provenance[key].locked == True`), clamps every delta to per-pass bounds (`±1.0 EV`, `±25` highlights/shadows, `±1000 K` and `±40 mired`, `±0.15` tint, `±15` vibrance/saturation/contrast, `±3.0°` rotation), creates a new undoable `recipe_history` version, and writes a `proposals` row shown as a Claude chip in Review.

### Headless runner and passes (`src/rie/assistant/`)

- Follows ADR 0006's `claude -p` invocation (never `--bare`), runs with `cwd` in a temporary directory under `<cache>/tmp` so repository instructions do not load, streams `stream-json` events, records `rate_limit_event` readings, and marks rate-limited or timed-out runs as `paused` so running the pass again resumes from `claude_cache`.
- **Manual triggers for now:** unlike plan §5's automatic runs inside `rie open` and `rie edit`, Claude passes are triggered manually (`rie claude cull|edit|taste|look`, `--claude` opt-in on `rie open` and `rie edit`, or the `Claude bursts` / `Claude polish` / `Draft taste notes` / `Ask Claude` UI controls) until real-shoot plan usage is measured on the owner's account. Per-folder opt-out (`folders.claude`) and `[claude].enabled` are enforced everywhere.
- **Culling integration:** `piles.sort_folder` surfaces Claude's burst pick and reject flags without overriding hard local technical auto-rejects (almost black, blown, very dark, soft/motion/shake/missed focus) and keeps Claude's calls in `your_call` as suggestions. `Compare.svelte` shows a `★ Claude` badge and reason banner, and `A` accepts Claude's pick (falling back to the local best).
- **Editing integration:** `edit_pass` evaluates edited photos in chunks of 6, re-renders photos Claude adjusted, and runs deterministic `qa.check` on the new render. `Review.svelte` shows Claude chips alongside local agents and adds one-key recipe undo (`Ctrl+Z` / `undo recipe`). `edit_pass.ab_summary` reports override rates on Claude-adjusted vs. local-only photos.

### Separate Taste page (`/taste.html`)

- Implemented as a third Vite entry (`/taste.html`), matching `/review.html` (ADR 0015), linked from the top bar of Folders, Culling and Review.
- Combines the "Tell the app" quick note box, pending Claude `taste_proposals` (editable inline before approval), direct editing of `<data>/taste.md`, trust-dial switches and personal model versions/rollback, folder-by-folder culling and Claude A/B override agreement, and recent `claude_runs` with API-equivalent cost and rate-limit logs.

## Live measurement (first real shoot)

Measured on the reference machine (Ryzen 7 3700X, 32 GB, GTX 1650) on a culled 54-photo shoot (`claude-opus-5-5`, `edit@1`, 9 chunks of 6 photos, triggered manually from Review):

- **Wall time:** 3 m 52 s (4.3 s per photo, including MCP preview generation and RawTherapee re-renders for modified frames).
- **Plan usage:** 5-hour window moved from 38 % to 46 % (+8 %), 7-day window from 5 % to 6 % (+1 %), API-equivalent cost $1.38 (~2.6¢ per photo).
- **Edits:** 51 of 54 photos left untouched; 3 photos adjusted and re-rendered (one flash-clipped face pulled −0.15 EV with +20 highlight compression; two conservative white-balance frames finished to their scene temperature).

## Consequences for the plan

- **Plan §5 / §10 deviation (owner decision):** automatic triggering of Claude passes inside `rie open` and after Done culling is deferred until culling and editing plan usage are weighed across several shoots; manual CLI flags (`--claude`, `rie claude ...`) and UI buttons drive the passes in the meantime.
- **Plan §6 deviation (owner decision):** Taste is a separate `/taste.html` page rather than a tab inside the culling Svelte app.
- **Schema bump:** the first run migrates `catalog.db` to schema 3 (`0003_phase3.sql`), so older checkouts cannot open it afterwards.
- **Still to measure:** real-shoot burst-pick agreement (`rie claude cull`) and edit-pass override reduction (A/B on the golden set).
