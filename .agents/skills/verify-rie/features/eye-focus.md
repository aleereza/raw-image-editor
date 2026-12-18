# Eye focus

The culling page scores how sharp each photo's eyes are, from the border between iris and white, on a scale of 0 to 100. A photo scores its sharpest measured eye, shown as `Eyes in focus N` under its tile and in burst compare. `E` draws a square and a score on every eye. When the sharpest measured eye scores below the cutoff (34, ADRs 0033 and 0034), the app rejects the photo as a technical fault, ahead of the personal model and the burst's pick, and ranks it behind every other frame of its burst.

## Sub-features

- `eye-score` shows `Eyes in focus N` under every tile and under each frame in burst compare: the photo's sharpest measured eye, or `—` when no eye could be measured.
- `eye-squares` toggles a square and a score on every eye with `E` or the `Eye focus` button of the `Actions` panel, in the loupe and on every frame of burst compare. In the grid, `E` opens the selected photo in the loupe with the squares on.
- `eye-overlay-swap` makes the squares and the focus map take turns: `M` replaces the squares with the focus map, and `E` replaces the map with the squares.
- `eye-cutoff` rejects a photo whose sharpest measured eye scores below the cutoff. The app files it under `Rejected by the app` while technical decisions are automatic, and the footer gives the reason `sharpest eye scores N/100, below 34`. `G` keeps it anyway.
- `eye-burst-rank` ranks frames below the cutoff behind every other frame of their burst, so the burst's `★ best` frame is never one of them while another frame is not.
- `eye-guide` describes eye focus and names the cutoff in the `Eyes in focus` section of the `Guide and keys` dialog.
- `eye-refresh` measures eyes again when a folder opened before eye focus is opened again with **Open** or `rie open`. Until then its tiles read `—`, with a tooltip that asks for this.

## How to get to it (user POV)

- Open a shoot on the folders page: the analysis scores the eyes, and the tiles fill in as it runs.
- In the grid, read the score under each tile. Select a tile and press `E`, or open the loupe with `Enter` and press `E` or the `Eye focus` button in `Actions`.
- Select a burst's tile and press `C` for burst compare, then `E` for the squares on every frame. Click a frame to read the app's call and reason in the footer.
- Press `?` for the guide.
- `rie open FOLDER` scores the eyes as the folders page's Open does. The CLI shows no scores.

## Driving it with harness.py

Preconditions:

- A run with an eye shoot, opened and analysed: `$S/rie_verify.py up --run NAME --seed eyes --open`, and `$S/rie_verify.py doctor --run NAME` passes. `eye-shoot` holds the first 4 sample NEFs and, beside each, `<stem>-soft.JPG`, a copy of its embedded JPEG blurred by 6 px. Each copy has the camera's tags, so it joins its original's burst, and its eyes score lower.
- `folder` is the id of `eye-shoot` from `s.api("/api/folders")`, `photos` maps names to the records of `s.api(f"/api/folders/{folder}/photos")`, and `cutoff` is `s.api("/api/status")["eye_reject_below"]`. A record's `focus.eye_score` is the photo's score, and `focus.eye_scores` lists every eye with its `score`, which is `None` for an eye that could not be measured.

- **Ready-made journey.** Run `$S/harness.py run $J/eye_focus.py --run NAME`. It takes a few seconds, decides nothing, and the output ends with `PASSED` and the evidence folder. It covers every sub-feature but `eye-refresh`, which needs a folder analysed by an older version of the app.
- **Scores and the rule, from the server.** Read `photos`. Each `focus.eye_score` is the highest measured `score` in `focus.eye_scores`. Each photo below `cutoff` has `pile` `auto_reject`, `kind` `technical` and a `reason` that ends `N/100, below 34`. No other photo's reason mentions the cutoff. Within each burst, every frame below the cutoff has a higher `burst.rank` than every other frame.
- **Grid.** Load the culling page. `s.culling(folder)`. Under each tile, `s.page.locator(f'[data-photo="{id}"] .eye-score')` reads `Eyes in focus N` with the stored score of the photo the tile shows, or `—`.
- **Squares in the loupe.** Select a tile whose photo scores at or above the cutoff and press `E`. `s.page.locator(f'[data-photo="{id}"]').click()` and `s.page.keyboard.press("e")`. The `Actions` button `get_by_role("button", name=re.compile(r"^Eye focus"))` has `aria-pressed="true"`, no `[data-tile]` remains, and `s.current_name()` names the photo. `s.page.locator(".eye-map .square")` counts one per entry of `focus.eye_scores`, and the labels `.eye-map .score` are those scores, with `—` for `None`.
- **Swap with the focus map.** Press `M`, click `Eye focus`, then press `E`. `s.page.keyboard.press("m")`. The `Focus map` button is pressed, `Eye focus` is not, and no square remains. Clicking `Eye focus` brings the squares back and releases `Focus map`, and `E` takes them away. `Escape` returns to the grid.
- **Burst compare.** Select the tile of a burst with frames on both sides of the cutoff and press `C`, then `E`. `s.page.keyboard.press("c")`. Each frame `.compare .frame` reads `Eyes in focus N` in its `.eye-score`, the frame with the badge `★ best` is not below the cutoff, and after `E` the squares count every eye of every frame.
- **The app's call on a soft frame.** Click the frame with the lowest score. `frames.filter(has=s.page.locator(f'img[alt="{name}"]')).click()`. `s.current_name()` names it, `footer .verdict` reads `rejected by the app`, and `footer .suggestion` reads `app: reject (technical, …) sharpest eye scores N/100, below 34`.
- **Guide.** Press `?`, then `Esc`. The dialog `Guide and keys` has the heading `Eyes in focus E` and the text `When the best measured eye scores below 34`.
- **Proof.** The evidence folder holds `api-status.json` and `api-photos.json`, and the screenshots `grid-eye-scores`, `loupe-eye-focus`, `compare-eye-focus`, `compare-soft-frame` and `guide-eye-focus` with ARIA snapshots.

## Gotchas

- None of the sample photos scores below the cutoff by itself (ADR 0034), so `--seed samples` cannot show `eye-cutoff` or `eye-burst-rank`. Use `--seed eyes`, whose blurred copies score between 12 and 31 on the reference samples. A blur of 4 px left one copy at 37, so the journey checks the rule on whichever photos fall below the cutoff, and fails its precondition when none do.
- The synthetic shoot has no faces, so every tile reads `—` there.
- On the culling page `E` is eye focus and is safe. On the review page `E` opens the RawTherapee GUI on the owner's desktop: never press it there.
- A burst shows as one tile with its best frame, so the soft copies show in the grid only after the cursor moves to them. Reach them through burst compare.
- The squares appear only once the loupe or compare image has loaded. Wait for them with `s.until(...)`.
- `Rejected by the app` holds the soft frames only while `technical` is `automatic` on the Taste page's trust dial, as in a fresh run. On `suggest` they go under `To decide`, with the same reason. `taste_note.py` switches it, so run it after this journey or in a run of its own.
- The screenshots show the samples, family photos with faces, and blurred copies of them. Keep them in the evidence folder; never commit, attach or upload them. `down` removes the blurred copies with the run.
