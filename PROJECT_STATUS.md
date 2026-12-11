# Project status

Last updated: 2026-12-10

The state of the code. Notes about one installation, such as its photo drive and sample set, belong in the Git-ignored `local/` folder.

## Phase 4: learning in the background (in progress, merged into master as it is built)

Phase 4 (plan §10, §4.11) is built in parts, each merged into `master` when it is finished. The owner does nothing just for the learning: the app learns from normal culling and editing, and asks on the Taste page when it has enough data to change something (ADR 0028). The first run of this code moves the catalog to schema 4 (migration `0004_phase4.sql`), so an older checkout cannot open it afterwards.

- **Learners run by themselves (`src/rie/learning.py`):** after Done culling (once the personal model has retrained), after an export (the job in `rie serve` and `rie export`), after a change to the trust dial and when `rie serve` starts. A learner with enough data, whose change agrees with the owner's own calls, files an item in `learned`: a sentence with its numbers, the change and a short action. Nothing changes until the owner accepts it. Not now waits until the learner has seen more (for the trust dial, another Done culling), Never doesn't ask again until the owner asks for it again, and an item that no longer holds is withdrawn until it holds again.
- **Where it shows:**
  - a badge on the Taste link of the folders, culling and review pages, counting the ready items and Claude's pending taste proposals, with a tooltip that says which;
  - a line in Done culling's dialog when something has become ready;
  - Ready for you at the top of the Taste page, with each item's Accept, Not now and Never buttons, Still learning (how far each learner is from asking) and Your answers (with Ask me now).
- **`rie learn`** runs the learners and lists what is ready, the edit adjustments in use and what the learners are still learning. `rie export` says when an export has made something ready.
- **API:** `GET /api/learning` (ready items, edit adjustments in use, progress, recent answers) and `POST /api/learning/{id}` (`accept`, `later`, `never`, `again`, and `off` for an edit adjustment in use); `/api/status` has `learning_ready`, `/api/taste` has `learning`, and Done culling's answer has `learning.ready`.
- **Learners so far:**
  - **The trust dial** (ADR 0009's rule: a kind on "suggest" whose suggestions matched the owner's final call on at least 95 % of at least 20 photos of the last three culled folders); its item replaces the proposal notice the trust-dial card had. The personal culling model keeps retraining after each Done culling as before, and Claude's burst calls are three of its features (ADRs 0025 and 0026); a new model version is not a knob, so it files no item.
  - **Edit adjustments per kind of scene** (ADR 0029, plan §4.11's first step of editing taste): six kinds (flash, low light under EV 10 at ISO 100, or daylight; with or without a face the agents trust). For each exported photo, how far the owner moved the exposure (EV) and the warmth (mired) by hand from the last edit run's recipe, an adjustment already applied included. Once two thirds of at least 12 exported photos of a kind, from two folders or more, went the same way by at least half a nudge, it offers the median, such as "Brighten low-light photos of people by 0.3 EV in future edits". Accepted, `rie edit` and Edit again add it after the agents and before noise reduction and QA, never over a locked value or onto a white balance left as shot, with the provenance "learned from your edits" in the review panel. The Taste page lists the adjustments in use, each with Turn off; a new value replaces the one in use when accepted.
- **On the owner's catalog** (read-only, 2026-12-02): nothing is ready. Over the two culled folders, the owner's final call matched the app's suggestion on 15 of 29 photos (52 %) for expression and moment, 1 of 1 for closed eyes and 2 of 2 for composition. Of the 63 exported photos, 62 are flash photos of people, and the owner moved neither their exposure nor their warmth by hand; the review changes so far are straightening.
- **Limits:** Claude's passes stay manual (ADR 0022) and are not part of the background learning. An edit adjustment the owner keeps undoing is not offered for turning off; the owner turns it off on the Taste page. Accepting an adjustment changes no photo already edited until it is edited again. What Claude's burst calls add to the model's agreement, and how often the owner keeps Claude's pick (plan §4.4: 60 % of bursts), can be read from the outcomes once a folder is culled after `rie claude cull`.

## Phase 3: Claude passes, MCP server and taste notes (built, merged into master)

Phase 3 (plan §5, §4.11, §4.12, §6.6, §10; ADR 0022) was built on branch `phase-3` and merged into `master` on 2026-11-28. The first run of this code moves the catalog to schema 3 (migration `0003_phase3.sql`), so an older checkout cannot open it afterwards.

- **Manual triggers for now (ADR 0022):** `rie open` and `rie edit` stay local by default until plan usage is measured on a real shoot; pass `--claude` on either, run `rie claude ...`, or click the buttons in the UI (`Claude bursts`, `Claude polish`, `Draft taste notes`, `Ask Claude` in Look Lab). `[claude].enabled` in `config.toml` and per-folder `folders.claude` toggles gate every pass and MCP call.
- **MCP server (`rie mcp`, `src/rie/mcp/`):** non-destructive stdio server on the official MCP Python SDK (`mcp>=2.3,<3`, now in `[project].dependencies`). Exposes `list_folders`, `list_photos`, `list_bursts`, `get_group_sheet`, `suggest_frames`, `get_image`, `get_preview`, `crop_zoom`, `propose_edit` (by `image_ids` or `scene_id`), `render`, `get_taste_notes`, `propose_taste_note`, `list_disagreements` and `propose_look_variations`. Works interactively from Claude Code ("ask anything") and scoped (`--pass cull|edit|taste|look`) for headless runs. No tool can delete, move, rename or touch photo folders; host paths and GPS metadata are stripped.
- **Headless runner (`src/rie/assistant/runner.py`):** invokes `claude -p` per ADR 0006 (never `--bare`, scratch `cwd` under `<cache>/tmp`), parses `stream-json`, logs token usage, API-equivalent cost and `rate_limit_event` snapshots into `claude_runs`, chunks work, pauses cleanly on rate limits or timeouts, and resumes from `claude_cache` (keyed by content hash, recipe/sheet hash, taste notes and prompt version).
- **Commands:**
  - `rie claude cull FOLDER [--chunk-size 8] [--force]` builds cached numbered burst sheets (`<cache>/claude/sheets/`, ≤ 1568 px, frames + 180 px face crops), records Claude's burst pick, ranking, reject flags and one-line reason in `burst_suggestions`, and re-sorts the folder. Claude's calls are three of the personal model's features (ADR 0025). Until an active model weighs them, the re-sort applies them on top of the sort as suggestions in `your_call`, except over local technical auto-rejects; a model that weighs them counts them in its probability instead, so they count once.
  - `rie claude edit FOLDER [--photo NAME ...] [--chunk-size 6] [--force] [--no-qa]` sends before/after 1024 px pairs and histogram/clipping stats, allows 100% `crop_zoom` on faces/eyes, applies bounded deltas (`±1.0 EV`, `±1000 K`/`±40 mired`, `±0.15` tint, `±25` highlights/shadows, `±15` vibrance/saturation/contrast, `±3.0°` rotation) without overriding locked parameters, creates an undoable `recipe_history` version, re-renders modified photos and runs QA.
  - `rie claude taste FOLDER` drafts pending `taste_proposals` from bursts and overrides where the owner disagreed with Claude or the app (skips calling Claude when there are no disagreements).
  - `rie claude look FOLDER --photo NAME DESCRIPTION [--force]` asks Claude for 4 structured look candidates matching a plain-language description and renders them into the Look Lab cache.
  - `rie claude status [FOLDER]` lists recent runs, cache hits, cost, pending taste proposals and edit A/B override rates.
- **UI updates:**
  - **Separate Taste page (`/taste.html`):** "Tell the app" quick note box, inline-editable pending Claude `taste_proposals` (approve into `<data>/taste.md` or dismiss), direct `taste.md` editor, trust-dial switches and personal model versions/rollback, folder-by-folder agreement and Claude vs. local edit override table, and recent Claude runs.
  - **Folders, Cull & Compare:** top-bar `Taste` link with pending proposal badge; per-folder Claude toggle checkbox (while it is off, the folder is sorted and shown without Claude's calls, ADR 0025); `Claude bursts` / `Resume Claude bursts` button; `★ Claude` badge and reason banner in burst compare; `A` accepts Claude's pick (falling back to local rank 1).
  - **Review & Look Lab:** `Claude polish` / `Resume Claude polish` button, a `Claude N` filter button and blue `Claude` strip badges for adjusted photos, Claude's change shown in each tab of the edit panel it touched (what it asked for, what it gave and why) with a `C` mark on the tab, one-key recipe undo (`Ctrl+Z` / Undo) and going back to any version from the panel's History (ADR 0024), a background-job progress bar, and a "Describe a look for Claude" bar in Look Lab.
- **First real-shoot measurement (`edit@1`, 54 kept photos on `claude-opus-5-5`):** 3 m 52 s across 9 chunks of 6 photos (4.3 s/photo); 5-hour plan window 38 % → 46 % (+8 %), 7-day window 5 % → 6 % (+1 %), ~$1.38 API-equivalent (~2.6¢/photo); 51 photos left untouched and 3 adjusted (flash highlight rescue and conservative white balance completion).
- **Limits:** burst-pick agreement (`rie claude cull`) and edit override reduction from Claude's editing pass on real shoots remain to be measured; interactive `propose_edit` via MCP does not automatically re-render unless Claude calls `render` (by design, so batching scene edits renders once).

## Phase 2: edit agents (built, merged into master)

Phase 2 (plan §10) was built on two branches (2026-11-21), `claude/phase-2-agents` (milestone 1: the agents and the CLI, ADR 0013) and `claude/phase-2-review` on top of it (milestone 2: catalog, review page, export, looks, sidecars, ADR 0015), then tuned (ADR 0016) and given learned estimators (ADR 0017), and merged into master on 2026-11-26. The first run of this code moves the catalog to schema 2 (migration 0002), so an older checkout cannot open it afterwards.

- `rie edit FOLDER [--all] [--photo NAME] [--no-warmth] [--no-qa] [--workers N] [--size PX]` edits the photos Done culling keeps (with `--all`, every present photo) of a folder opened with `rie open`, reading the raw files only. It stores the run in the catalog (proposals, a new recipe version per photo, what needs a look) and writes a report to `<cache>/edits/folder-<id>/index.html`.
- `rie export FOLDER [--photo NAME] [--workers N]` writes a full-size JPEG of each kept, edited photo into the folder's `jpg/` through `rie.fileops`, with the raw file's metadata (copied by exiftool inside the cache), and the photo's managed RawTherapee sidecar. A JPEG already there goes to the drive's trash first; unchanged photos are skipped.
- `rie eval FOLDER... [--agent wb|geometry|all]` compares the agents with the owner's own edits in existing sidecars, reading the folders only (raw files, sidecars, metadata) and the catalog without migrating it. White balance is scored against the owner's custom white balance (measured on probe renders) as `rie edit` applies it: flash and scenes from the metadata, harmonization and routing, neutral and with warmth kept. Straightening is scored as routed against the owner's rotations, on the turned photos and as many level ones from each folder (ADR 0016).
- **The review page** (`rie serve`, then Review edits on the folders page, or `/review.html#folder=<id>`): what needs a look first, before/after with `\`, zoom with `Z` or double-click (dragged or scrolled to pan, clamped to the photo's edges), and beside the photo an edit panel (ADR 0023) that `Hide` folds away: why the photo needs a look, each reason opening its tab, then a tab per recipe group (white balance, exposure, tone, colour, straighten, lens, noise; `1`–`7`) with its values, who set them, the agent's verdict, Claude's change, and marks for unsure, halfway or flagged, the owner's or locked, and Claude; under the tab, a History section (`GET /api/photos/{id}/history`, ADR 0024), open or closed as the browser remembers, lists the recipe's versions newest first with when, who made each (the agents' edit run, the owner's action, Claude and its reason, the RawTherapee sidecar, a look, an undo) and what it changed in each group, before → after, with its locks, and Go back makes any of them the current recipe again as a new version. The open tab stays between photos, and applying the agent's full value (`A`), reset (`R`), lock (`L`) and apply to the scene (`S`) act only on it; nudges (`[` `]` exposure, `,` `.` and `<` `>` warmth, `{` `}` and `0.5°` buttons turn, plus `Shift+click` for larger steps) open their own tab and are previewed at once and then rendered; every other action sends a waiting nudge first and waits for those on their way, so `Ctrl+Z` undoes a nudge just made and a scene copy, a sidecar or an export includes it (ADR 0024). Also the look lab (`G`), open in RawTherapee (`E`, which writes the managed sidecar first), seen (`Space`), Edit again and Export as background jobs, and a `?` guide and key reference.
- **Agents per photo:** geometry (`geometry@5`: lines on the as-shot render, GeoCalib confirming agreeing lines down to 0.4 diagonals of horizontal support up to 3° of uncertainty and acting alone up to 1°; vertical lines alone are measured, not acted on; ADRs 0016, 0017, 0020 and 0021), white balance (`wb@3`: C5 on the linear raw beside up to seven photos spread through the folder, trusted by the spread of its estimate, with the classic candidates, mixed light and confirmed faces' skin as checks; ADR 0017), exposure (the as-shot render through the look's curve, faces first), colour (vibrance from chroma), baseline (noise reduction by effective ISO); per folder: harmonization per scene, routing by confidence, the neutral look, the owner's locks, QA on the edited render with one adjustment. Renders are cached by everything that decides their pixels.
- **Looks:** neutral@1 by default; the look lab renders variations on contrast, warmth, saturation and lift, saves versioned looks, and uses a look for a photo or its scene.
- **Sidecars:** created, rewritten while unchanged, or (the owner's own) backed up once and only added to; importing a sidecar the app wrote takes only the owner's changes.
- **On the 29 samples:** 3.7 s per photo with four at a time; 38 % need no review; white balance changed on 21 and exposure on 26; no rendered face clipped; geometry abstained on every sample. The exit check (≥ 70 % of kept photos on real shoots without an override, ADR 0027) is ready to track: the review page shows the share as "untouched".
- **Against the owner's own edits** (`rie eval` on 33 shoot folders, ADRs 0013, 0016 and 0017): as `rie edit` applies it, `wb@3`'s median error is 2.00° against 539 custom white balances (camera 2.50°, target 2.5°; `wb@1` 2.16°), and 1.75° neutral (`wb@1` 2.04°); 10 % are more than 5° off neutral (`wb@1` 14 %). It is closer to the owner's pick than the camera on 58 % (neutral; `wb@1` 42 %), but more than 1° further on 19 % (`wb@1` 13 %). Straightening (`geometry@3`) turns 86 of the 309 photos the owner turned (99 % the owner's way, median error 0.24°; `geometry@2`: 22 photos, 0.48°), 64 of them by GeoCalib, and 46 of 297 the owner left level (median 0.93°); the owner judged GeoCalib's turns of such photos right on the examples checked. Two thresholds of `wb@3` were set on ADR 0016's tuning half; on its test half `wb@3` cuts the picks more than 5° off from 16 % to 10 % but leaves 23 % more than 1° worse than the camera (`wb@1` 11 %).
- **Limits:** GeoCalib runs one photo at a time, about 0.4 s each on the GPU (2 s on the CPU, when the GPU has less than 1 GiB free), so `rie edit` is a little slower on big folders; `uv run python scripts/fetch_models.py` must fetch the C5 and GeoCalib weights (118 MB) before `rie edit` uses them; edited previews take about four times the plan's hoped-for 1 s per photo; no output sharpening or hot-pixel filter; sidecars are written at export and on open in RawTherapee, not as soon as a photo is edited.

## Built (Phase 1)

Phase 1 ("fast, partly automatic culling", plan §10) is built on the branch `claude/phase-1-culling` and waits for the owner's review and a first real shoot. ADRs 0007–0009 record its decisions.

### Commands

- `rie open FOLDER [--no-analysis] [--workers N]` scans a shoot folder, caches previews, imports RawTherapee sidecars, analyses the photos, groups them and sorts them into the three piles that decide what the app does on its own. It only reads the folder.
- `rie serve [--open]` starts the culling UI at http://localhost:7317; folders can be opened from there too.
- `rie restore FOLDER [--photo NAME]` moves a folder's trashed rejects, or one photo's files, back from the trash.
- `rie check` also shows the drive's trash size and free space, and anything that empties the trash automatically.

### Opening a folder

- **Catalog** (`rie.catalog`): SQLite in WAL mode at `<paths.data>/catalog.db`, with plain SQL migrations in `src/rie/catalog/migrations/` tracked by `PRAGMA user_version`. Migration 0001 holds the Phase 1 tables: folders, images, sidecars, recipes, analyses, faces, groups, suggestions, decisions, the decision log, culling outcomes, the trust dial, culling models, the trash log and jobs. Each `rie open`, each job in `rie serve` and each Done culling backs the catalog up into `<paths.data>/backups/`, keeping the newest ten copies.
- **Scan** (`rie.scan`): the folder is listed one level deep, skipping dot files and `._*` AppleDouble files. A camera JPEG with the same name as a NEF is the NEF's pair; a JPEG on its own is a photo too.
  - New and changed files are hashed: SHA-256 of the size and the first 64 KiB (EXIF, maker notes, thumbnail). A file whose hash matches a photo whose old file is gone is re-linked with its decisions and analysis; a moved or renamed folder is recognised the same way. Files that disappear are marked missing. Re-opening an unchanged folder reads no file.
  - Metadata comes from one `exiftool -stay_open` process per folder, in chunks of 25: `-json -n -G1 -a` for everything, stored whole, plus a printed pass for the lens name, AF point names and shooting mode. The wrapper refuses write options and passes absolute paths only.
- **Photo drive** (`rie.locations`): a folder under the drive's mount point is stored as the drive's UUID plus a relative path. Its state is checked from the device and the mount table before anything reads it; an unplugged drive is reported without touching the mount point. Analysis pauses when the drive goes away and resumes when the folder is opened again; cached previews keep culling possible.
- **Previews** (`rie.scan.previews`): upright copies of the camera's embedded JPEGs, cached under `<cache>/previews/<hash>/`: a 512 px grid thumbnail from the 1620 × 1080 `OtherImage` and a 2048 px loupe copy from the 6000 × 4000 `JpgFromRaw`, read with one sequential read per file and made six at a time with libvips (`[previews]` in `config.toml`). Each frame's look (an 8 × 8 CIELAB layout, a difference hash, mean luminance and clipping) is measured for grouping, along with the darkest 1 %, the median and the brightest 1 % of its luminance for the exposure checks (`look@2`, ADR 0018); a look an older version measured is measured again on the cached thumbnail, without reading the photo. 100% zoom serves the `JpgFromRaw` bytes as they are, with an EXIF orientation tag inserted so the browser turns portrait shots upright without re-encoding.
- The folder is grouped and sorted right after the scan, again after the previews, and again after the analysis, so the grid can be browsed within seconds while the rest runs.

### Analysis (ADR 0008)

Run in `analysis.workers` processes (3 by default), each photo read once:

- a blur map from the raw green channel: 32 × 32 tiles of the half-resolution green, fine gradient energy against the same after a 2-pixel blur, minus a noise floor measured in flat tiles, with clipped highlights left out; plus the direction of any directional blur;
- faces, eyes and smiles per ADR 0003: YuNet at 1600 px, a tiled pass for group shots kept only with landmark confirmation and containment suppression, a 640 px pass for close-ups, and the MediaPipe landmarker per face for blink, smile, head pose and iris positions; a face counts only when its irises lie inside the box, a second look finds a box's own face when the first face found is a neighbour's, and two boxes never read the same face (ADR 0012);
- a focus verdict (sharp, soft, missed, motion, shake or unknown) at the eyes of the focused face, else the AF point the camera used, else the sharpest detail, with the background's sharpness, the shutter against the handheld limit, and per-face sharpness;
- the photo's SHA-256 content hash;
- then, per folder: scenes and bursts from capture time, lens settings, light and the look descriptor; near-duplicates inside bursts; faces followed through each burst by how far they move relative to their size, with small faces in the background left out of the people (ADR 0014); every frame ranked with a one-line reason ("#4 is better: 1 of 3 blinking, 62% as sharp as the sharpest frame").

### RawTherapee sidecars

`rie open` reads each `.pp3` that is new or changed since the app last read it (`rie.sidecars`). The app only reads sidecars, and it ignores their ratings (ADR 0010).

- Values the recipe can express that differ from RawTherapee's neutral defaults become the owner's locked parameters in the photo's recipe, versioned in `recipe_history`: exposure compensation, highlight compression, shadows, saturation, vibrance, custom white balance, rotation and crop. Other changed settings (auto levels, sharpening, coarse rotation and so on) are listed and kept as they are.

### Culling (ADR 0009)

- The rule-based sort (`rules@4`) gives every photo a suggestion, a kind and a reason. Rejects are technical failures (an almost black, blown or very dark frame, a clearly soft, shaken or blurred subject, a clearly missed focus), near-duplicates of a better frame, closed eyes where a sibling has them open, other non-best frames of a burst (expression and moment), and a face cut by the frame edge (composition). A dark frame that an edit may rescue is the owner's call, with a reject suggestion. So is a missed focus on faces when the AF point itself is sharp and no face lies within 4 face sizes of it: the camera focused on something else, perhaps on purpose (ADR 0019). The AF point's own blur and its distance to the nearest face come from the stored blur map when a folder is sorted, so no photo is read again. Keeps are the best of a burst and good single shots. Ratings, the app's own or RawTherapee's, play no part (ADR 0010).
- Exposure (ADR 0018): a frame is very dark when the brightest 1 % of the camera JPEG's luminance is below 0.30 and its median below 0.12, and dark below 0.40 and 0.15; the reason estimates how far under it is ("very dark: about 4 EV under"). A very dark frame keeps 0.3 of its score in its burst's ranking. On the shoot it was set on, the rule moves five failed flash frames from Auto-keep to Auto-reject and changes nothing else.
- The three piles follow the trust dial. A photo goes to auto-reject or auto-keep only when its kind is automatic and the probability of a reject is at least 0.8 or at most 0.2. Technical failures and duplicates start automatic; everything else starts on suggest. A kind is proposed for automatic once it matched the owner's final call 95 % of the time over the last three folders (20 photos or more); only the owner switches it.
- Decisions, burst picks (picking a frame rejects the burst's open frames and leaves the frames already kept, so each pick adds a keep), whole-burst rejects and clears, and the optional quick reasons go to `decision_log` with the pile and suggestion the photo had at that moment. A pick or a whole-burst reject leaves a frame the app rejects on its own as the app's call (ADR 0011).
- Done culling first shows how many rejects there are and how much space they take, and how many photos and bursts are still open (they are kept). It then moves each reject's raw, paired JPEG and sidecars to the drive's trash through `rie.fileops`, records where every file went, keeps undecided photos, writes one outcome per photo, backs up the catalog and retrains the personal model. The UI and `rie restore` bring files back.
- The personal model is scikit-learn's histogram gradient boosting on 40 features. It trains after Done culling once 60 photos (10 keeps and 10 rejects) are culled, and is cross-validated by burst. It becomes active only if it agrees with the owner on the latest folder at least as well as the app's suggestions and the previous version; every version is kept for rollback. A version trained on other features (before ADR 0010, which dropped the rating, before ADR 0018, which added the luminance measures, before ADR 0019, which added the AF point's own blur and distance to the faces, or before ADR 0025, which added Claude's burst calls) is set aside until the next Done culling trains a new one, and can't be rolled back to.
- Claude's burst calls (ADR 0025): each frame of a burst Claude judged has `claude_pick`, `claude_rank` and `claude_reject`, missing (NaN) for single shots, for bursts Claude has not judged and in folders whose Claude switch is off. The sort stores them with the suggestion, so Done culling trains on the values the sort used. A version records at training whether its probability moves with them; while the active version does, Claude's call changes no decision in the sort, the reason gives Claude's view, and where Claude points the other way the photo is the owner's call. Otherwise the sort applies Claude's call as ADR 0022 does.
- Per folder, the app reports the share decided automatically, how often the owner changed the app's sort, the minutes spent, and agreement per kind.

### Culling UI (`rie serve`, `src/rie/api/`, `web/`)

FastAPI serves the API and a Svelte 5 app (built once with `npm run build` in `web/`). The top bar names the app, Raw Image Editor, which leads back to the folders, and then the page: Folders or Culling. ADR 0011 describes the culling view.

- **Folders:** the subfolders of the photos folder (most recently modified first), each opened with one click, with a path field for anything else; opening runs as a background job with progress. Also the folders opened before, the photo drive's state, the trash's size and free space, warnings about anything that empties the trash, and a button that restores a folder's rejects.
- **The server:** `rie serve --open` opens the browser once the server answers. `Ctrl+C` stops it within a second even while a page is open, and the page then shows a banner until the server is back. The analysis workers' native log lines (OpenCV, MediaPipe) go to `<cache>/logs/analysis.log`, not the terminal. The browser checks the page with the server on every load (`Cache-Control: no-cache`, answered with a 304 while it is unchanged) and keeps the built files under `assets/`, which are named after their content, so a new build shows at the next reload. The API's JSON answers carry `Cache-Control: no-store`, so a tab that comes back through history (restored after the browser restarts, a closed tab reopened, Back) asks the server for the folder instead of showing the copy the browser kept from its last load; the images keep their own caching.
- **Cull:**
  - every photo in one grid, grouped by scene, with scene headers that count what's still to decide; a folder opens on the first photo or burst still to decide;
  - three filter chips with counts instead of pile tabs: To decide, Rejected by the app (the Auto-reject pile) and Kept by the app (the Auto-keep pile); `Tab` cycles them and `Esc` turns them off;
  - a mark on every photo for what Done culling will do with it: filled ✓ or ✗ for the owner's decision, outlined for the app's own call, an empty ring while it is open. All culling views show photos and face close-ups at full opacity regardless of the decision (ADR 0031).
  - each burst as one tile with all of its frames: stacked edges, a dot per frame with its mark and the counts ("1 keep · 2 reject"), showing its kept frame, else the app's best, or whichever frame is selected; a click selects it and a double-click opens burst compare, as for a single photo and the loupe, and on the tile `G` picks the frame shown, `F` rejects every frame and `U` clears every frame;
  - a loupe that shows the cached 2048 px copy and prefetches and decodes the five photos on either side;
  - the loupe and burst compare as one walk in shooting order (ADR 0011, 2026-11-27): a single photo shows in the loupe and a burst in compare, and a move onto another photo or burst, or a filter change, switches between them by itself; `←` `→` enter a burst at its first frame (at its last going back), go through it frame by frame and on past its ends, and `↑` `↓`, `N` and `PgUp` `PgDn` move to the previous or next photo or burst, the next one to decide and the next scene, the same in both; compare decodes the photos on either side of its burst, so the walk leaves it as quickly as the loupe flips;
  - `Z` for 100% on the eyes or AF point (the full-size JPEG is prefetched after 0.3 s on a photo), moved by dragging or scrolling (a mouse wheel or two fingers on a touchpad) and never past the image's edges, and `M` for the focus heatmap with faces, eyes and the AF point;
  - `↑` and `↓` follow the rows on screen across scene breaks, `PgUp` and `PgDn` jump between scenes, and `N` goes to the next photo or burst still to decide;
  - an action panel on the right with a button for every key (keep, reject, clearing, burst compare and the app's pick, opening, the focus map, zoom, moving around and the filters) that looks the same for a photo, a burst tile and a frame of a burst, in every view: the same buttons and labels in the same places, without notes, and disabled where they do nothing; it can be hidden, and the browser remembers that;
  - badges for focus verdict, closed eyes, clipping and the burst's best; the bottom bar gives the mark in words, the app's suggestion and reason, and for a burst every frame's mark ("#2 kept by you; #1 rejected by the app");
  - an optional question in a bar at the bottom when the owner overrules the app ("Why reject DSC_0001.NEF?", answered with `1`–`6` or Skip: blur, eyes, expression, duplicate, composition or exposure): the photo stays on screen until it is answered or skipped, and then the view moves on; any other key, or selecting another photo, drops the question;
  - Done culling with a preview of what moves to the trash.
- **Burst compare (`C`, ADR 0030)** shows one column per frame. Each person seen in at least two frames has a row of square close-ups directly underneath the corresponding photos, with eyes, smile and sharpness badges below. The rows scroll sideways together for long bursts. Faces seen in one frame only or small in the background fold under Other faces (ADR 0014). Focus map (`M`) toggles the overlay on all the top-row photos and leaves the face rows clear. `G` keeps a frame and rejects the burst's open frames, leaving earlier keeps and the app's own rejects alone. `G`, `F` and `U` stay on the frame so the result shows. `→` walks on through the frames and `↓` skips to the next photo or burst. `Esc` goes back to the grid. Double-click or `C` opens the frame in the loupe, and `Z` opens it at 100%. There `←` `→` go on frame by frame until the walk enters another burst, and `G` picks the frame and moves to the next one.
- **Keyboard and guide:** the map of plan §6 and ADR 0011, where `G` keeps or picks and `F` rejects (`P`, `Shift+P` and `X` until 2026-11-22); `A` accepts the app's pick for a burst; `D` shows flip and zoom timings. The mouse's back button, the browser's Back and `Alt+←` work like `Esc`, one step at a time (the guide, 100%, the loupe or compare, a filter), and from the grid showing every photo they go back to the folders; for this the culling page keeps one history entry of its own above the folders page's. The address names the open folder (`#folder=N`), so a reload comes back to it. `?` opens a guide to the marks, what the app decides on its own, the filters, every sign on a photo, bursts, the walk through the loupe and burst compare, burst compare, the bottom bar, the focus map and Done culling, next to a table of the keys in the grid, the loupe and burst compare.

### Safe file operations (ADR 0007)

- `rie.fileops` is the only code that changes a photo folder:
  - It moves a file to its volume's freedesktop.org trash (`.Trash-<uid>` at the drive's top), after checking that the trash is on the same device, and records where the file went.
  - It restores a file without overwriting anything.
  - It creates new files and updates `.pp3` sidecars through temporary names; a sidecar the app did not create is updated only after a backup.
  - It never deletes anything except a restored file's `.trashinfo`.
- A static test fails on any delete, rename or write outside that module unless it is a reviewed cache or data-folder write. An audit-hook test watches real runs (scan, sidecar import, analysis, Done culling, restore) on copies.
- `rie render -o` refuses outputs inside the photos folder.

## Measured against the targets

Measured on the reference machine (Ryzen 7 3700X, 32 GB) with the 29 sample NEFs on the internal disk, not the USB drive; the UI in headless Chromium at 1920 × 1080.

| Target (plan §9, §10) | Measured | Notes |
|---|---|---|
| Next photo ≤ 50 ms | median 18 ms, 90th percentile 32 ms (8 ms when flipping fast) | the next five photos are prefetched and decoded |
| 100% zoom ≤ 150 ms | 7 ms after 0.3 s on a photo; 123–227 ms (median 142 ms) when `Z` follows a flip | the second case fetches and decodes 24 megapixels; on the USB drive add the read of 1.4–2.5 MB |
| Grid browsable within seconds; 500 photos in ≤ 30 s | first thumbnail on screen 1.4 s, all visible thumbnails 2.6 s after Open (29 photos) | scan 0.8 s and previews 1.3 s for 29 photos: about 50 ms per photo, so about 25 s for 500 before USB reads |
| Analysis ≤ 0.5 s per photo | 0.58 s per photo with 3 workers (16.8 s for 29, including model loading) | 0.8–1.3 s per photo per process; a USB drive adds about 0.25 s per 30 MB read, overlapped |
| ≥ 30 % decided automatically | 62 % of the samples landed in automatic piles | says nothing about agreement; the samples are not a shoot |
| Owner changes < 5 % of those | not measured | needs a real shoot |
| Focus verdicts match the owner on real shoots | tracked via Auto-reject rescues | upfront golden set dropped (ADR 0027) |
| Originals untouched | tests: audit hook and file snapshots on copies | the owner's real run confirms it |

## Built (Phase 0)

- **Scaffolding:**
  - a uv project on Python 3.13 (ADR 0004);
  - ruff, pyright (standard mode) and pytest;
  - the `rie` command;
  - `config.example.toml`, `AGENTS.md` and `CLAUDE.md`;
  - a `.gitignore` that keeps models, samples, photos, renders and installation settings out of Git.
- **Settings:** `config.toml` (optional, ignored by Git) names the photo folder and drive UUID, the cache and data folders, RawTherapee's command, settings folder, base profiles and timeout, the preview and render sizes and JPEG options, the analysis workers, the free-space warning, the server's address, and whether Claude's passes run. Unknown keys and bad values are errors.
- **`rie render NEF --recipe RECIPE.json`:**
  - It validates the recipe (schema `rie.recipe/1`) and compiles it into a per-image partial `.pp3`.
  - It stacks that profile on the versioned base profile `profiles/rawtherapee/d7100-base.pp3` (`d7100-base@1`) and renders a JPEG (quality 95, 4:4:4) with rawtherapee-cli.
  - RawTherapee runs with the app's own settings folder, and the JPEG goes through a temporary name.
  - Output goes to `<cache>/renders/<name>.jpg` unless `-o` names another file. `--preview` or `--size PX` resizes by the long edge.
  - `--profile-out` saves the per-image profile, which also works in a plain `rawtherapee-cli -p base -p image` call. `--dry-run` prints the profiles and the command.
  - It warns when the recipe was made for another RawTherapee version.
  - The parameters it supports are the ones confirmed in ADR 0001: custom or as-shot white balance, exposure compensation, highlight compression, shadows, vibrance, saturation, rotation, crop, lensfun corrections, AMaZE or RCD demosaicing, capture sharpening, and luma or chroma noise reduction.
  - Unknown parameters are errors, because RawTherapee would ignore them silently.
- **`rie check`:** rawtherapee-cli's version and settings folder, the D7100 camera profile, the base profile, exiftool, Claude Code, and the photo drive's state.
- **Drive detection** (`rie.drive`, ADR 0005): connected, not mounted, unplugged, wrong device or unconfigured. It is decided from `/dev/disk/by-uuid` and `/proc/self/mountinfo` without touching the photo folders.
- **Phase 0 spikes**, each with an ADR in `docs/adr/` and a script in `scripts/spikes/`: RawTherapee keys, timings and demosaicing; NEF metadata; faces, eyes and smiles; Python version; drive detection; Claude Code headless with a throwaway MCP server.
- **Models:** `models/manifest.toml` lists YuNet and the MediaPipe Face Landmarker with their sources, hashes and licenses; `scripts/fetch_models.py` downloads and checks them.

## Not built yet

- **Phase 1 checks that need the owner:**
  - culling a real 300-frame shoot end to end, against Geeqie;
  - the share decided automatically and the owner's change rate on that shoot.
- **Parts of Phase 1 left for later:**
  - embeddings (DINOv2 or SigLIP) for scenes and near-duplicates across a whole shoot;
  - the pairwise burst ranker (picks are recorded for it);
  - a noise floor per ISO bucket, and depth of field from the focus distance;
  - per-scene smile weights;
  - Playwright smoke tests in the test suite (the UI was checked with a scratch script in headless Chromium).
- **Phase 4, the rest:** suggesting a look per scene, updating looks from repeated nudges, style memory v2 (nearest neighbours over finished edits) and learned tint, contrast and saturation, the pairwise burst ranker, a performance pass, resumable jobs and a systemd user service.
- **Phase 3 checks that need a live run on the owner's account:** burst-pick agreement on a real shoot, actual Claude plan usage share per folder, edit-pass override reduction on real shoots, and interactive `rie mcp` scene edit verification in Claude Code.

## Next steps

1. **Use on real shoots at the owner's own pace (ADRs 0027 and 0028):** cull, edit, review and export real shoot folders. The personal culling model trains, taste notes accumulate, Claude usage and override rates are measured, recurring misses feed targeted rule or agent updates, and the Taste link's badge says when a learner is ready to change something.
2. **Phase 4, next parts:** looks per scene and looks updated from repeated nudges, each filing ready items like the trust dial and the edit adjustments; then the pairwise burst ranker, the performance pass, resumable jobs and a systemd user service.

## Known limits

- **Baseline thresholds:** the focus, grouping, ranking, sorting and edit thresholds started from the 29 Phase 0 samples, real shoots (ADRs 0018–0021) and `rie eval` on existing sidecars (ADRs 0016–0017), and are refined gradually from real-shoot feedback rather than an upfront golden set (ADR 0027); over-exposure still has only the rule for a mostly blown frame.
- **AF points:** the 51-point layout is estimated from Nikon's statement that the points cover the 1.3× crop frame. Its spacing is not measured. A missed focus counts as unclear only when the camera recorded an AF point: without one (manual focus, such as the Tokina macro), soft eyes with a sharp detail elsewhere are still an automatic reject (ADR 0019).
- **Faces:**
  - The landmarker does not confirm some faces (babies in profile or lying sideways, adults in profile or under a cap, a 100 mm flash close-up); those have no blink or smile scores and do not count as people in a burst.
  - A false box the landmarker does not confirm (a foot, a toy, decorations) still makes a photo count as a group shot, which starts the tiled pass (ADR 0012).
  - A person whose face jumps more than about its own size between two frames, as when the camera reframes, becomes a new person, in burst compare and in the ranking's "faces hidden" count (ADR 0014).
- **Timings:** all were measured from the internal disk. On the USB hard disk, exiftool took about 39 ms per file in Phase 0, and every photo's analysis reads its whole file (about 30 MB).
- **Sidecars from earlier builds:** before ADR 0010, rating a photo in the app wrote `[General] Rank` into its sidecar, or created a sidecar holding only the rating. Those files stay as they are, and the RawTherapee GUI's handling of a rating-only sidecar has not been checked by eye.
- **Renders** (from Phase 0):
  - The base profile has no tone curve, so renders look flatter than the camera's JPEG. The gentle neutral curve is Phase 2 work (§4.7).
  - Render times on the reference machine:

    | Render | Time |
    |---|---|
    | 2048 px preview, base profile | 3.0–3.2 s |
    | 2048 px preview, with noise reduction | about 5 s |
    | full size | 3.7–4.0 s (5.7 s with noise reduction) |

    A render costs about 3 s however small the output, because RawTherapee demosaics and sharpens the whole frame.
  - lensfun's entry for the Tokina 100 mm macro has no vignetting data, so its vignetting is not corrected.
  - Renders keep only part of the EXIF: the sub-seconds and the lens name are lost, and the orientation is baked into the pixels.
  - A recipe's `image` hash is not checked yet, and a different RawTherapee version only prints a warning.
  - Automatic chroma noise reduction (`nr_chroma: "auto"`) writes keys that change the render, but it is not verified that they adapt to the image rather than acting like a fixed value.
- **Saving decisions:** a keep, reject or clear on a single photo shows at once, before the server has stored it, and nothing marks it as unsaved while the request is on its way, so a browser that dies in that moment loses it (burst picks and whole-burst decisions show only once stored). Live updates across open pages share one `/api/events` stream through Web Locks + `BroadcastChannel` and close it on `pagehide`/`beforeunload`, so navigating between pages or keeping many tabs open no longer exhausts the browser's six-connection HTTP/1.1 limit.
- **Review page:** the edit panel takes 320 px beside the photo, so in a window narrower than about 1200 px a landscape photo shows smaller than it did under the old chip block (25 % less area at 1024 × 768) unless the panel is hidden; portrait photos gain at every size measured (ADR 0023). The Tone, Colour, Lens and Noise tabs have no nudges, and Lens has no per-photo settings yet. `Ctrl+Z` restores the recipe from before the newest version, so a second press puts the change back; History's Go back reaches older versions. Locking a group locks its values one at a time, so it adds a version per value (two for white balance), and going back restores a whole recipe, locks included. The panel's last message has a two-line slot under its buttons, so it never moves them; a longer message is cut short and shows whole on hover.
- **Claude's burst calls:** grouping a folder again, as every `rie open` does, keeps each call on the new burst of exactly the frames it ranked (ADR 0026). A burst that gained or lost a photo, or whose photo's file changed, loses its call until `rie claude cull` runs again (from its cache, without asking Claude, while the frames and the taste notes are unchanged). Done culling moves the rejects to the trash, so a folder opened again after Done culling loses the calls on almost every burst Claude judged, and `rie claude taste` and `list_disagreements`, which read them, find fewer disagreements there. Done culling records the calls only if they were there at the folder's last sort. A call made interactively through `rie mcp` counts from the folder's next sort (ADR 0025).
- **Drive:** detection has not been tried by unplugging the drive; unit tests cover each mount-table state.
- **MediaPipe:** 1.x runs out of memory creating the Face Landmarker here, so the project pins 0.10.35 (ADR 0003).
- **libvips:** it warns at start-up that its OpenSlide module cannot load; the warning is harmless.
