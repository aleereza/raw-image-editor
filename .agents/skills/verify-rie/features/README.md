# raw-image-editor verification map

This directory is the maintained source for verifying the user-facing behaviour of raw-image-editor: the `rie serve` web UI and the `rie` CLI. Read this index before driving the app, then use the matching feature file as the recipe. [../SKILL.md](../SKILL.md) explains how to launch, check and tear down a run.

## Baseline preconditions

- Run every command from the root of the main checkout, with `S=.agents/skills/verify-rie/scripts J=.agents/skills/verify-rie/journeys`.
- Start a run of your own with `$S/rie_verify.py up --run NAME`. It serves `http://127.0.0.1:<port>` (7390-7399, printed as `READY`) from `~/.cache/rie/verify/runs/NAME/`, with its own catalog, cache, trash (`xdg-data/`) and web build.
- The run's photos folder holds `synthetic-shoot`: 12 drawn JPEGs that sort into two scenes, bursts `DSC_0002.JPG`-`DSC_0005.JPG` and `DSC_0007.JPG`-`DSC_0009.JPG`, 3 photos kept by the app (`DSC_0001.JPG`, `DSC_0010.JPG` and `DSC_0012.JPG`), 5 rejected by the app (`DSC_0003.JPG`-`DSC_0006.JPG` and `DSC_0011.JPG`) and 4 to decide. A feature that needs real raw files says `--seed samples`, and eye focus says `--seed eyes`.
- `$S/rie_verify.py doctor --run NAME` prints `doctor: OK, worth driving`.
- Claude passes are off, and the run has no photo drive.
- Never drive the owner's own `rie serve` on port 7317, or any instance this run did not start.

## Driving conventions

- Start every recipe from the state in its `Preconditions:`. Each feature has a ready-made journey in `journeys/`. It checks the preconditions first and fails with a `precondition:` check when one is missing.
- A browser step is a Playwright call inside a journey's `journey(s)`, run with `$S/harness.py run JOURNEY.py --run NAME`. Copy the calls from the recipes into a scratch journey to drive a step on its own.
- Find elements by role and accessible name, by `[data-tile]` and `[data-photo="<image id>"]` in the culling grid, or by a field's placeholder. Do not use coordinates or tab order.
- A name matches as a substring unless you pass `exact=True`: `name="Done culling"` also finds the heading `Marks: what Done culling does`.
- Take image ids and piles from `s.api(f"/api/folders/{folder}/photos")`. They depend on the order of the scan, so never hard-code them.
- Drive the CLI with `$S/rie_verify.py rie --run NAME -- COMMAND ARGS`, with folder paths inside `~/.cache/rie/verify/runs/NAME/photos/`.
- Load pages with `s.goto`, `s.folders_page()` or `s.culling(folder)`, never with `s.page.goto` to the same page with another `#fragment`.
- Treat every command, key and name as literal.
- A run's changes stay in the run. Start a fresh run (`down`, then `up`) rather than undoing a feature's changes by hand.

## Proof and skip reporting

- Capture the user action and the resulting state with `s.shot(...)` after each step: a screenshot and an ARIA snapshot. The page's heading or page title identifies the page.
- Back each visible result with a second view: `s.api(...)` saved as JSON, files listed with `s.files(...)`, or `$S/rie_verify.py evidence LABEL --run NAME` for catalog rows and files.
- CLI proof is the `<HHMMSS>-cli-<command>.txt` file that `rie_verify.py rie` writes, with the command, stdout, stderr and exit status.
- Name the sub-feature IDs and the entry point (key, button or CLI) you drove next to the evidence folder in your report.
- Report a journey that fails a `precondition:` check as not verified, with the command you ran and the missing state.
- Do not report an entry point as verified when you drove the same feature through a different one.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behaviour. It then uses exactly four H2 sections in this order.

1. `Sub-features` lists short IDs with one line for each behaviour.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with harness.py` starts with `Preconditions:` and uses labelled bullets that pair each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

Keep implementation details out of the map. Name only user paths, stable handles, required state, commands and observable proof.

## Features

- [Open a shoot folder](./open-folder.md) covers the folder browser, the open job and its analysis, the `Opened folders` table and `rie open`.
- [Cull with the keyboard](./culling.md) covers filters, keep and reject with the owner's reason, clear, the loupe, the focus map, burst compare and the guide.
- [Eye focus](./eye-focus.md) covers the eye score under each photo, the squares that `E` draws in the loupe and burst compare, the cutoff's technical reject, the burst ranking and the guide's section.
- [Done culling](./done-culling.md) covers moving rejects to the trash, the folders page's `Restore rejects` and `rie restore`.
- [Review and export edits](./review-edits.md) covers the automated edits, before and after, the edit panel with its nudges and contrast, Reject beside Hide, and the export to `jpg/`, from the review page and the CLI.
- [Taste](./taste.md) covers taste notes and the trust dial on the Taste page, and `rie learn`.

The map describes the app at commit `969c235`. Update a feature file in the same change as the behaviour it describes.
