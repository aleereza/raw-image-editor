# Done culling

Done culling ends the culling of a folder. A dialog counts the rejects, the owner's and the app's, and the photos that stay. On confirmation, each reject moves with its camera JPEG and sidecars to the trash of the drive it is on; nothing is deleted. The folders page then shows how many photos are in the trash and offers `Restore rejects`, which moves them back. Only the owner empties the trash.

## Sub-features

- `done-preview` counts in the `Done culling` dialog what will move and what stays, before anything moves.
- `done-move` moves every reject (the owner's, and the app's that the owner did not keep) to the trash with a `.trashinfo` record, and marks them `trashed` in the catalog.
- `done-result` reports in the dialog how many rejects, files and bytes moved and how many photos are kept.
- `done-list` shows the cull date, in the owner's time zone, under `Culled` and the count under `In the trash` in `Opened folders`; the Taste page's `Agreement by folder` shows the same date.
- `done-restore` moves the folder's trashed rejects back with `Restore rejects`, after a confirmation.
- `done-restore-cli` restores from a terminal with `rie restore FOLDER [--photo NAME]`.

## How to get to it (user POV)

- On the culling page, press `Done culling` in the top bar. In the dialog, press `Move N to the trash`, or `Cancel`.
- On the folders page, press `Restore rejects` in the folder's row of `Opened folders`, and confirm.
- Run `rie restore /path/to/shoot` in a terminal, or `rie restore /path/to/shoot --photo DSC_0001.NEF` for one photo.
- The desktop's file manager can restore from the trash too. The app does not drive that path.

## Driving it with harness.py

Preconditions:

- A fresh run whose synthetic shoot is not opened yet: `$S/rie_verify.py up --run NAME`, and `$S/rie_verify.py doctor --run NAME` passes. The journey opens the shoot through the UI.
- The run's trash, `~/.cache/rie/verify/runs/NAME/xdg-data/Trash/files`, is empty.

- **Ready-made journey.** Run `$S/harness.py run $J/done_culling.py --run NAME`. The output ends with `PASSED` and the evidence folder.
- **Open and wait.** Open the shoot and wait for its analysis. `folder = s.open_shoot("synthetic-shoot")`, `s.wait_idle()` and `s.culling(folder)`. `s.files("photos", "synthetic-shoot")` lists 12 files, and `s.files("xdg-data", "Trash", "files")` lists none.
- **Reject one more.** Reject `DSC_0001.JPG`, which the app keeps, with the reason blur. `s.page.locator(f'[data-photo="{photos["DSC_0001.JPG"]["id"]}"]').click()`, `s.page.keyboard.press("f")` and `s.page.keyboard.press("1")`. The group `Why you went against the app` hides.
- **Count.** Press `Done culling`. `s.page.get_by_role("button", name="Done culling").click()`. The dialog `Done culling` shows the button `Move 6 to the trash`: the 5 rejects of the app and `DSC_0001.JPG`.
- **Move.** Press `Move 6 to the trash`. `s.page.get_by_role("dialog", name="Done culling").get_by_role("button", name=re.compile(r"^Move \d+ to the trash$")).click()`. The dialog reads `Moved 6 rejects (6 files, ...) to the drive's trash. 6 photos are kept.`
- **Files moved.** List the shoot and the run's trash. `s.files("photos", "synthetic-shoot")` and `s.files("xdg-data", "Trash", "files")`. The shoot keeps 6 files, the trash holds `DSC_0001.JPG`, `DSC_0003.JPG`-`DSC_0006.JPG` and `DSC_0011.JPG`, and `s.files("xdg-data", "Trash", "info")` holds 6 `.trashinfo` files.
- **Catalog.** Read the server's answer. `s.api(f"/api/folders/{folder}/photos")`. The 6 rejects have `state` `trashed`.
- **Listed.** Close the dialog and load the folders page. `s.folders_page()`. The folder's row shows `6` under `In the trash` and today's date in the browser's time zone, `s.local_date()`, under `Culled`.
- **Restore.** Press `Restore rejects` and accept the confirmation. `s.confirm_next()`, then `row.get_by_role("button", name="Restore rejects").click()`. The page reads `restored 6 files`; the shoot holds all 12 files again, and the run's trash is empty.
- **Taste page.** Load the Taste page. `s.goto("/taste.html")`. The folder's row under `Agreement by folder` shows the same date under `Culled`.
- **CLI entry.** In a fresh run started with `up --open`, press `Done culling` and `Move 5 to the trash` with the calls of **Count** and **Move**, then restore from the terminal. Run `$S/rie_verify.py rie --run NAME -- restore ~/.cache/rie/verify/runs/NAME/photos/synthetic-shoot`. The exit status is `0`, stdout reads `restored 5 files`, the shoot holds 12 files again, and the run's trash is empty.
- **Second view.** Record the catalog and the files. Run `$S/rie_verify.py evidence after-restore --run NAME`. `state.json` lists 6 trash entries and no files in `xdg-data/Trash`.
- **Proof.** The evidence folder holds the screenshots `rejected-dsc-0001`, `done-dialog`, `done-result`, `folders-after-done`, `restored` and `taste-agreement` with ARIA snapshots, and `api-photos-before.json`, `api-photos-after-done.json` and `api-photos-after-restore.json`.

## Gotchas

- Restoring marks each restored photo as kept by the owner, so a second Done culling on the same folder moves nothing. Start a fresh run to move rejects again.
- `Restore rejects` asks with the browser's `confirm()`, which Playwright dismisses unless `s.confirm_next()` runs first. A dismissed confirmation restores nothing and shows no error.
- The run's trash is `xdg-data/Trash` inside the run, because `XDG_DATA_HOME` points there and the run is on the same filesystem. On the owner's drive the trash is the drive's own `.Trash-<uid>`, which a run does not cover.
- Never run Done culling or `rie restore` on a real shoot. `rie_verify.py rie` refuses folders outside the run.
- Done culling counts the app's own rejects too. The count changes if the analysis has not finished, so wait with `s.wait_idle()` first.
- The catalog stores the cull time in UTC, and the pages show the local date. The two dates agree for most of the day, so a date shown in UTC passes unnoticed at those hours. Run the journey with `--timezone Etc/GMT+12` before 12:00 UTC, or `--timezone Pacific/Kiritimati` after 10:00 UTC, to check the date at any hour.
- The journey opens the shoot itself, so it fails its `precondition:` check on a run started with `--open` or after another journey. Start a fresh run.
