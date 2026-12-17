# Open a shoot folder

Opening a folder scans it into the catalog without writing to it, makes previews and analyses every photo in the background (focus, exposure, faces and bursts). The app then groups the photos into scenes and bursts and sorts them into its piles: to decide, rejected by the app and kept by the app. The culling page shows the folder as soon as the scan has sorted it, and the folders page lists it under `Opened folders`.

## Sub-features

- `open-browse` lists the folders under the photos folder in `Open a shoot folder`: a folder's name goes inside it and `↑` goes up a folder.
- `open-button` opens a folder with the `Open` button beside it and shows its culling page.
- `open-path` opens a typed path with the `/path/to/shoot folder` field and `Open this path`.
- `open-progress` shows the running job under the form as `<folder>: <step> <done> of <total>`.
- `open-sort` groups the photos into scenes and shows each burst as one tile, then sorts every photo into a pile with a reason.
- `open-list` lists the folder under `Opened folders` with its photo count, `Analysed` and `Culled` state, the Claude toggle, its photos in the trash, and the `Review edits` link; the browser marks it `opened before`.
- `open-cli` does the same from a terminal with `rie open FOLDER`.

## How to get to it (user POV)

- Load the folders page, `/` of the server.
- In `Open a shoot folder`, press `Open` beside the shoot, or press its name first to go into a parent folder.
- Type the shoot's path into the `/path/to/shoot folder` field and press `Open this path`.
- In `Opened folders`, press the folder's name to go back to its culling page.
- Run `rie open /path/to/shoot` in a terminal. `--no-analysis` only scans and makes previews.

## Driving it with harness.py

Preconditions:

- A fresh run, without `--open`: `$S/rie_verify.py up --run NAME`, and `$S/rie_verify.py doctor --run NAME` passes.
- `photos/synthetic-shoot` holds the 12 made-up photos, and no folder is opened yet.

- **Ready-made journey.** Run `$S/harness.py run $J/open_folder.py --run NAME`. The output ends with `PASSED` and the evidence folder.
- **Nothing opened.** Load the folders page. `s.folders_page()`. The heading `Folders` shows, and the `Opened folders` table holds the cell `None yet: open one above.`
- **Open.** Press `Open` beside `synthetic-shoot`. `folder = s.open_shoot("synthetic-shoot")`, which clicks `s.page.locator("li").filter(has=s.page.get_by_role("button", name="synthetic-shoot", exact=True)).get_by_role("button", name="Open", exact=True)`. The heading `Culling` shows with tiles `[data-photo]`, and the address ends in `#folder=<id>`.
- **Analysis.** Wait for the background job and load the page again. `s.wait_idle()` and `s.culling(folder)`. The grid shows 7 tiles `[data-tile]` for 12 photos: each burst is one tile.
- **Piles.** Read the server's answer. `s.api(f"/api/folders/{folder}/photos", save="photos")`. It lists 12 photos in 2 scenes, and `DSC_0006.JPG` has `pile` `auto_reject` with the reason `very dark: about 5 EV under`.
- **Listed.** Load the folders page. `s.folders_page()`, then `s.page.get_by_role("row").filter(has=s.page.get_by_role("button", name="synthetic-shoot", exact=True)).get_by_role("cell").all_inner_texts()`. The second and third cells are `12` and `yes`, and the browser shows `opened before` beside the shoot.
- **CLI entry.** Add a second shoot and open it from the terminal. Run `$S/rie_verify.py seed --run NAME --kind synthetic --shoot cli-shoot`, then `$S/rie_verify.py rie --run NAME -- open ~/.cache/rie/verify/runs/NAME/photos/cli-shoot --no-claude`. The exit status is `0`, and stdout reports `previews: 12 made`, `analysis: 12 analysed` and `groups: 2 scenes`. After a reload of the folders page, `cli-shoot` is a row of `Opened folders`.
- **Proof.** The journey's evidence folder holds `folders-before`, `culling-after-scan`, `culling-analysed` and `folders-after` screenshots with ARIA snapshots, and `api-photos.json`.

## Gotchas

- The culling page shows the folder before its analysis ends. Piles, reasons and burst tiles change when the analysis finishes, so wait with `s.wait_idle()` and load the page again before checking them.
- `Open` and `Open this path` are disabled while an open job runs.
- The scan skips symbolic links, so a shoot made of symlinks opens empty. `seed` hard-links or copies files for that reason.
- The synthetic photos have no faces and no raw files. Face boxes, eye focus, `+ JPG` pairs and edits need `up --seed samples`, whose analysis takes about 5 s a photo.
- A run has no photo drive, so the status line reads `Photo drive: not configured`. Drive states, the drive check and the trash on the drive's own volume stay unverified in a run.
- `--no-claude` is the default today. Never pass `--claude`: it spends the owner's Claude usage.
