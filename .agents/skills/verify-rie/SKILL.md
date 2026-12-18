---
name: verify-rie
description: Launch, drive and prove raw-image-editor's web UI (`rie serve`: the folders, culling, Done culling, review and Taste pages) and its `rie` CLI on a disposable instance with made-up photos, beside the owner's own server. Use when a change to the UI, the API, culling, edits, export or file handling must be shown working in the real app, not only in tests.
---

# Verify raw-image-editor in a disposable instance

The app is a local web UI served by `rie serve` (FastAPI and a Svelte build in `web/`) plus the `rie` CLI. This skill starts a private instance of the checkout under test, fills it with made-up shoots, drives it in headless Chromium with Playwright, and keeps the evidence outside the repository. Read the rules, then follow Launch, Doctor, Drive, Evidence and Cleanup. [features/README.md](features/README.md) maps each user-facing feature to a recipe and a ready-made journey.

## Rules

- The owner's own `rie serve` may run all the time on port 7317, the default, with their real shoots; `local/README.md` may say how this installation runs it. Never open, drive, restart or stop it. Never build `web/` into the main checkout's `web/dist`, which it serves. Runs listen on 7390-7399 and build into their own folder.
- A run never sees the photo drive or a real shoot folder. Its config has no `[drive]`, and its shoots are made up: drawn JPEGs (`--seed synthetic`) or hard links to the read-only sample NEFs in `~/.cache/rie/samples` (`--seed samples`), with blurred copies of their embedded JPEGs for `--seed eyes`. `rie_verify.py rie` refuses folder arguments outside the run.
- Claude passes are off in every run, because they spend the owner's Claude usage. Turn `[claude] enabled` on in a run's `config.toml` only to verify a Claude feature, and only after the owner agrees.
- Evidence stays outside the repository. Screenshots of a samples or eyes run show the owner's photos of real people: never commit, attach or upload them. A synthetic run's screenshots show drawn charts only.
- Stop only what you started. `down` stops the run's recorded process after checking its command line, then the rest of its process group. Never use `pkill` or `killall`.
- On the review page, never press `E` and never choose RawTherapee in the edit panel: both open the RawTherapee GUI on the owner's desktop. On the culling page, `E` is eye focus and safe.

## Launch

Run the commands from the root of the main checkout. A run uses its working tree as it is, so other sessions' uncommitted changes are part of what you verify: when a check fails in code you didn't change, look at `git status` first. `S` and `J` are used in every recipe:

```bash
S=.agents/skills/verify-rie/scripts J=.agents/skills/verify-rie/journeys
$S/rie_verify.py up --run fix-focus
```

`up` reaches a usable state from nothing in about 6 seconds. The last lines say where everything is:

```
READY http://127.0.0.1:7390  run=fix-focus  pid=123456
  checkout: <checkout> (<branch> <commit>)
  photos:   ~/.cache/rie/verify/runs/fix-focus/photos  shoots: synthetic-shoot
  evidence: ~/.cache/rie/verify/evidence/fix-focus
```

What `up` does, in order:

1. It checks for `src/rie`, `.venv/bin/python`, `web/node_modules`, `exiftool` and `node`, and takes the first free port in 7390-7399. It refuses 7317.
2. It creates `~/.cache/rie/verify/runs/<run>/` (set `RIE_VERIFY_HOME` to move both `runs/` and `evidence/`). The folder gets `config.toml` (its own `[paths]` for photos, cache and data, no `[drive]`, `[claude] enabled = false`, two preview and two analysis workers), `data/` with a catalog that the server creates and migrates at start, `cache/`, `photos/`, `xdg-data/` and `web-dist/`.
3. It builds the checkout's `web/` into `web-dist/` with Vite's native config loader, which writes nothing into `web/node_modules`.
4. It seeds `photos/synthetic-shoot` (default), `photos/sample-shoot` or `photos/eye-shoot`. See Seed data.
5. It starts `scripts/serve_scratch.py --config <run>/config.toml serve --port <port>` with the checkout's `.venv/bin/python`, in a session of its own, logging to `<run>/server.log`. The environment holds `PYTHONPATH=<checkout>/src`, because the venv's editable install points at the main checkout. `XDG_DATA_HOME=<run>/xdg-data` sends trashed rejects to the run's own trash. The launcher points the app at `web-dist/` and otherwise runs `rie` unchanged.
6. It waits until the server is usable. The log must say `rie: serving http://localhost:<port>`, `/api/status` must answer with this run's photos folder, and `/` must serve exactly this run's `web-dist/index.html`.

| `up` option | Effect |
| --- | --- |
| `--run NAME` | Names the run; the default is a timestamp. Name runs after the change under test. |
| `--seed synthetic` (default), `samples`, `eyes` or `none` | Picks what goes into the first shoot folder. |
| `--count N` | Sets the number of photos: synthetic 12 by default; samples every top-level NEF by default; eyes 4 NEFs by default, each with a soft copy. |
| `--open` | Also opens the shoot through the API and waits for the analysis: a precondition for journeys that start on an opened folder. Opening is a feature too; when it is under test, press Open in the UI instead. |

Seed data:

- **synthetic** (`scripts/make_shoot.py`): 12 drawn camera-like JPEGs with Nikon D7100 EXIF go through the app's real scan, previews, focus analysis, grouping and sorting in about 3 seconds. They form two scenes and seven tiles: A1; burst B1-B4 with B3 blurred; C1 very dark; burst D1-D3; then E1, F1 (blurred) and G1. After analysis, 4 photos are your call, 5 are auto-reject (B2-B4, C1 and F1) and 3 are auto-keep (A1, E1 and G1). File names run from `DSC_0001.JPG` (A1) to `DSC_0012.JPG` (G1). The shoot has no faces and no raw files, so face crops and RawTherapee edits need samples, and eye focus needs the eyes seed.
- **samples**: the first N NEFs in `~/.cache/rie/samples` (or `$RIE_SAMPLES`), hard-linked, so they cost no space and stay read-only (a scan skips symlinks). Analysis takes about 5 seconds a photo. Edits and exports need `rawtherapee-cli`.
- **eyes** (`scripts/soften.py`): the first N sample NEFs (default 4), hard-linked, and beside each `<stem>-soft.JPG`, its embedded JPEG blurred by 6 px with the raw file's tags. Each copy joins its original's burst. No sample photo's sharpest eye scores below the eye cutoff of 34 (ADR 0034); the copies with faces score 12 to 31, so the app rejects them for their eyes. Opening the 8 photos takes about 10 seconds. `down` removes the copies with the run.
- `$S/rie_verify.py seed --run NAME --kind synthetic|samples|eyes [--count N] [--shoot NAME]` adds another shoot folder to a running run.

After you change code while a run is up, use `$S/rie_verify.py restart --run NAME` for Python (the catalog and shoots stay) or `$S/rie_verify.py rebuild --run NAME` for `web/`, then load the page again. `doctor` says when either is due.

## Doctor

```bash
$S/rie_verify.py doctor --run fix-focus
```

It is read-only and answers "is this instance worth driving?". Each check prints `ok` or `FAIL`, and the exit status is 1 unless all pass. Run it before the first drive, after anything surprising, and after a failed journey.

- **process**: the recorded pid is alive and runs `serve_scratch.py` with this run's config, so a reused pid never counts.
- **port**: that process, and nothing outside its process group, listens on the run's port, read from `/proc`.
- **code**: `server.log` shows `rie-verify: rie from <checkout>/src/rie`, so the server runs the checkout under test.
- **api**: `/api/status` names this run's photos folder and no configured drive.
- **claude off**: Claude passes are off.
- **web build**: `/` serves this run's build.
- **jobs**: the latest job (open, edit, export) did not fail.
- **fresh**: no Python or web file changed after the server started or the UI was built. Otherwise it says whether to `restart` or `rebuild`.

## Drive

### The browser: `harness.py`

```bash
$S/harness.py smoke --run fix-focus                                   # the folders page of this run loads
$S/harness.py run $J/done_culling.py --run fix-focus                  # a ready-made journey
$S/harness.py run /path/to/scratch/my_journey.py --run fix-focus --headed --viewport 1366x768
$S/harness.py run $J/done_culling.py --run fix-focus --timezone Etc/GMT+12   # the browser a day behind UTC
```

The script runs under `uv run --script` in an environment of its own that holds only Playwright 1.64.0, never the project's environment. uv downloads Playwright from PyPI on first use. It uses Playwright's own headless Chromium when it is installed (`uvx playwright@1.64.0 install chromium-headless-shell`), else the system `chromium` or Google Chrome. The browser uses the system's time zone unless `--timezone` names another, so that a date the catalog stores in UTC can be checked at any hour: `Etc/GMT+12` is a day behind UTC from 00:00 to 12:00 UTC, and `Pacific/Kiritimati` a day ahead from 10:00 to 24:00 UTC. A journey is a Python file with `journey(s)`. Write new ones in your scratch folder, or in `journeys/` when they should become part of the map:

```python
def journey(s):
    s.folders_page()
    folder = s.open_shoot("synthetic-shoot")  # presses Open beside it, as the owner does
    s.wait_idle()  # the analysis runs in the background
    s.culling(folder)

    def stored(name):  # the server's record of one photo: a second view of what the page shows
        return next(p for p in s.api(f"/api/folders/{folder}/photos") if p["name"] == name)

    s.page.locator(f'[data-photo="{stored("DSC_0001.JPG")["id"]}"]').click()
    s.page.keyboard.press("f")  # the app keeps this photo, so the page asks why
    s.page.get_by_role("group", name="Why you went against the app").wait_for()
    s.shot("reason-question")
    s.page.keyboard.press("1")
    s.until(lambda: stored("DSC_0001.JPG")["decision"] == "reject", "F rejected DSC_0001.JPG")
```

| `s.` | What it does |
| --- | --- |
| `page` | The Playwright page: `get_by_role`, `locator`, `keyboard.press`, and so on. |
| `goto(path)` | Loads a page of the run afresh. A change of `#fragment` alone goes through `about:blank`, because the culling page reads it as Back. |
| `folders_page()`, `culling(folder_id)`, `open_shoot(name)` | Go to the folders page, an opened folder's culling page, or press Open beside a shoot in the folder browser; `open_shoot` returns the folder id. |
| `heading(name)` | The page's level-1 heading, matched exactly: `Folders`, `Culling`, `Review` or `Taste & Claude`. |
| `wait_idle(timeout)` | Waits until the run's catalog has no queued or running job (open, edit, export). |
| `current_name()` | Returns the file name under the cursor, from the culling page's footer. |
| `local_date()` | Returns today's date in the browser's time zone as `YYYY-MM-DD`, the form the pages show dates in. |
| `shot(name, locator=None)` | Saves a numbered screenshot and the ARIA snapshot of `locator` (default: the page). |
| `check(ok, what)` / `until(predicate, what)` | Records PASS or FAIL in `checks.md`; `until` polls first, for what the server stores a moment after a click. A FAIL fails the session without stopping it. |
| `api(path, save=None)` | GETs the run's API, a second view of what the page shows, and saves it as `api-<save>.json` when named. |
| `files(*parts)`, `run_path(*parts)` | List or locate files in the run: `files("photos", "synthetic-shoot")`, `files("xdg-data", "Trash", "files")`, `run_path("data", "taste.md")`. |
| `confirm_next(accept=True)` | Answers the next browser `confirm()`, which Restore rejects and Reject in Review ask: accepts it, or dismisses it with `accept=False`, as Playwright otherwise does. Returns a list that receives the question, and notes the answer in `notes.md`. |
| `note(text)` | Adds a line to `notes.md`. |

Stable handles: page headings (`heading` level 1 `Folders`, `Culling`, `Review` and `Taste & Claude`), the folder browser (the one `list`, each row with an `Open` button and a button named after the folder), the `Opened folders` table (`row` per folder), the `navigation` named `Filters` (chips with `aria-pressed`), grid tiles `[data-tile]` and `[data-photo="<image id>"]`, the `complementary` named `Actions` (`✓ Keep G`, `✗ Reject F`, `Focus map M`, `Eye focus E`, ...) with `aria-pressed` on the overlay buttons, the eye squares `.eye-map .square` and each tile's `.eye-score`, the reason `group` named `Why you went against the app` (`1 blur` ... `6 exposure`, `Skip`), the `dialog` named `Done culling`, on the review page the `tablist` named `Parameter groups`, the `complementary` named `Edits` (with `Reject` and `Hide` at its top), the `status` that reports a reject, and the `progressbar` named `Background job`. Keys are listed in each feature file.

Ready-made journeys, one per feature (see the feature map for preconditions and gotchas):

| Journey | Feature | Precondition |
| --- | --- | --- |
| `open_folder.py` | open a shoot folder | fresh `up` (shoot not opened) |
| `culling_keys.py` | decide on the culling page | `up --open`, no decisions yet |
| `eye_focus.py` | eye scores, `E`'s squares and the eye cutoff | `up --seed eyes --open` |
| `done_culling.py` | Done culling and Restore rejects | fresh `up` (it opens the shoot itself) |
| `review_edits.py` | edit, review, contrast, Reject and export | `up --seed samples --count 4 --open`, `rawtherapee-cli` |
| `taste_note.py` | the Taste page | any run |

The output ends with `PASSED` or `FAILED` and the evidence folder. The exit status is 1 when a check failed, the page threw, the server answered 5xx or the journey raised.

### The CLI: `rie_verify.py rie`

```bash
$S/rie_verify.py rie --run fix-focus -- open ~/.cache/rie/verify/runs/fix-focus/photos/synthetic-shoot --no-claude
$S/rie_verify.py rie --run fix-focus -- learn
```

It runs `python -m rie.cli --config <run config> ARGS` with the run's environment (`PYTHONPATH` and the trash), echoes the output, and saves the command, exit status, stdout and stderr as `<HHMMSS>-cli-<command>.txt` in the evidence folder. `open`, `restore`, `edit`, `export`, `eval` and `claude` must name a shoot inside the run. The CLI and the server share the run's catalog, and the UI shows CLI changes after a reload. `rie_verify.py rie --run NAME -- check` checks `rawtherapee-cli`, the camera profile, exiftool and Claude Code without touching the photo drive, because the run's config names none. Warnings from libvips about modules it cannot load are harmless.

### Looking by hand

In the Claude desktop app, the built-in browser pane can open the run's URL, for example with `preview_start` and `url` set to `http://127.0.0.1:7390`, for a look. A proof still comes from a journey with checks.

## Evidence

```
~/.cache/rie/verify/evidence/<run>/
  <HHMMSS>-<journey>/   NN-<step>.png and NN-<step>.aria.txt, api-*.json, checks.md, notes.md,
                        events.jsonl (console, page errors, failed requests, HTTP errors), trace.zip
  <HHMMSS>-<label>/     state.json, photos-<folder id>.json, server.log    (rie_verify.py evidence LABEL)
  <HHMMSS>-cli-<cmd>.txt                                                  (rie_verify.py rie)
  run/                  server.log, build.log, config.toml, run.json      (copied by down)
```

`$S/rie_verify.py evidence after-done --run NAME` records the server's side read-only: `/api/status`, every folder and its photos, catalog rows (images with the owner's decision and the app's pile, trash entries, jobs), and the files in the shoots and the run's trash. `uvx playwright@1.64.0 show-trace <dir>/trace.zip` replays a session step by step.

What makes a proof:

- Drive the path the owner uses: keys and buttons in the page, or the `rie` CLI. API calls serve only as preconditions (`up --open`) and as second views. Test-only shortcuts never count.
- Capture the action and the resulting state: a screenshot and ARIA snapshot after each step, not only the last screen.
- Check the side effects through a second view: files in the shoot folder and in `xdg-data/Trash/files`, catalog rows (`evidence`), `data/taste.md`, and `jpg/` after an export.
- A journey that cannot meet its precondition fails with a `precondition:` check. Report that as not verified; never weaken the journey to make it pass.
- Report which entry point you drove. A feature with several entry points (a key, a button and the CLI) is verified only for the ones driven.

## Cleanup

```bash
$S/rie_verify.py down --run fix-focus
$S/rie_verify.py list
```

`down` stops the server (Ctrl+C, then SIGTERM, then SIGKILL, only within its own process group), copies `server.log`, `build.log`, `config.toml` and `run.json` into `evidence/<run>/run/`, removes `runs/<run>/` (catalog, cache, shoots, trash, build), and prints how many evidence files remain. Removing a run's shoot removes its hard links, never the samples. `--keep-state` keeps the run folder for inspection. A failed `up` leaves a half-made run, which `down` also removes. Run `down` after every failed iteration as well, and check with `list` that no run is left `up`.

## Helpers

All of them are in `scripts/`. They are executable and run from any directory.

- `rie_verify.py` (standard library only): `up`, `doctor`, `seed`, `open`, `evidence`, `rie`, `restart`, `rebuild`, `down` and `list`. `rie_verify.py COMMAND --help` lists the options.
- `harness.py` (Playwright through `uv run --script`): `smoke` and `run JOURNEY.py`.
- `serve_scratch.py`: the launcher that `up` and `restart` start with the checkout's Python. Run by hand, it only says so.
- `make_shoot.py FOLDER [--count N]`: writes the synthetic shoot. `up` and `seed` run it with the checkout's `.venv/bin/python`. Run by hand, for example `$S/make_shoot.py /tmp/shoot --count 5`, it gets Pillow and NumPy through `uv run --script`.
- `soften.py FOLDER NEF... [--blur PX]`: writes the eyes seed's blurred copies, `FOLDER/<stem>-soft.JPG`, reading the NEFs only. `up` and `seed` run it like `make_shoot.py`; by hand it gets Pillow through `uv run --script`.
