# Review and export edits

The review page edits a folder's kept photos with the app's agents: white balance, exposure, tone, colour, straightening, lens corrections and noise. RawTherapee renders a preview of each recipe. The owner then looks at every edited photo next to the photo as shot, adjusts a group with a key, and exports full-size JPEGs into the shoot's `jpg/` folder. The raw files are only read; the recipe goes into a RawTherapee sidecar next to each raw file.

## Sub-features

- `review-edit` runs the agents on the kept photos (`Edit the kept photos`) or on every photo (`Edit every photo`), with a `Background job` progress bar; `Edit again` runs them once more.
- `review-filter` shows `Needs a look N`, the photos whose edits the app is unsure of, or `All N`; `N` goes to the next photo that needs a look, and `Tab` switches the filter.
- `review-before-after` switches the photo between `edited` and `as shot` with `\`.
- `review-panel` shows the `Edits` panel: a tab per recipe group in `Parameter groups` (keys `1`-`7`), with the agent's value, confidence and reason, and the `Recipe history`.
- `review-adjust` changes the open group: `[` `]` exposure, `,` `.` warmth, `{` `}` rotation, `A` applies the agent's suggestion, `R` resets the group to as shot, `L` locks it and `S` applies it to the whole scene; each change is a new recipe version, and `Ctrl+Z` undoes it.
- `review-export` writes a full-size JPEG of each edited, kept photo into the shoot's `jpg/` folder, and the button then reads `Export (N done)`.
- `review-cli` edits and exports from a terminal with `rie edit FOLDER` and `rie export FOLDER`.

## How to get to it (user POV)

- On the folders page, press `Review edits` in the folder's row of `Opened folders`. The review page's address is `/review.html#folder=<id>`.
- On a folder without edits, press `Edit the kept photos` or `Edit every photo`. Otherwise use `Edit again` in the top bar.
- Use the keys on the review page, or the buttons of the `Edits` panel (`[ darker`, `] brighter`, `, cooler`, `. warmer`, `Apply suggestion A`, `Reset to as shot R`, `Lock L`, `Apply to scene S`, `Undo Ctrl+Z`, `Seen, next Space`); `?` lists the keys.
- Press `Export` in the top bar.
- Run `rie edit /path/to/shoot` (`--all` for every photo, `--photo NAME` for one) and `rie export /path/to/shoot` in a terminal.

## Driving it with harness.py

Preconditions:

- A run with real raw files, opened and analysed: `$S/rie_verify.py up --run NAME --seed samples --count 4 --open`, and `$S/rie_verify.py doctor --run NAME` passes.
- `rawtherapee-cli` and the D7100 camera profile are installed, as `$S/rie_verify.py rie --run NAME -- check` shows, and no edit has run in the folder.

- **Ready-made journey.** Run `$S/harness.py run $J/review_edits.py --run NAME`. It takes about a minute, and the output ends with `PASSED` and the evidence folder.
- **No edits yet.** Press `Review edits` in the shoot's row. `s.folders_page()`, then `s.page.get_by_role("row").filter(has=s.page.get_by_role("button", name="sample-shoot", exact=True)).get_by_role("link", name="Review edits").click()`. The heading `Review` shows with `No edits in this folder yet.`
- **Edit.** Press `Edit the kept photos`. `s.page.get_by_role("button", name="Edit the kept photos").first.click()`, then `s.wait_idle(timeout=900)`. The progress bar `Background job` shows while the job runs, and the button `All N` appears with N equal to the length of `s.api(f"/api/folders/{folder}/edits")["edits"]`.
- **Before and after.** Press `\`. `s.page.keyboard.press("\\")`. The button under the photo, `s.page.get_by_role("button", name=re.compile(r"^(edited|as shot)"))`, changes from `edited` to `as shot`, and back on the next `\`.
- **Panel.** Open the second tab. `s.page.get_by_role("tablist", name="Parameter groups").get_by_role("tab").nth(1).click()`. The tabs are `White balance`, `Exposure`, `Tone`, `Colour`, `Straighten`, `Lens` and `Noise`, and the panel `Edits` shows the exposure the agent set and why.
- **Brighten and undo.** Press `]`, then `Ctrl+Z`. `s.page.keyboard.press("]")` and `s.page.keyboard.press("Control+z")`. After `]`, the photo's row in `/api/folders/<id>/edits` has its `version` raised by one and `params.exposure.ev` raised by 0.15; after `Ctrl+Z`, `ev` is back.
- **Export.** Press `Export`. `s.page.get_by_role("button", name=re.compile(r"^Export")).click()`, then `s.wait_idle(timeout=900)`. `s.files("photos", "sample-shoot", "jpg")` lists one JPEG of over 100 kB per edited photo, and the button reads `Export (N done)`.
- **CLI entry.** On a fresh samples run, edit and export from the terminal. Run `$S/rie_verify.py rie --run NAME -- edit ~/.cache/rie/verify/runs/NAME/photos/sample-shoot --no-claude`, then `$S/rie_verify.py rie --run NAME -- export ~/.cache/rie/verify/runs/NAME/photos/sample-shoot`. Both exit with status `0`. The edit prints `edited 2 of 2 photos` and `stored as edit run 1`, with a report page in the run's cache. The export prints `exported 2 JPEGs` and writes them into `photos/sample-shoot/jpg/`.
- **Proof.** The evidence folder holds the screenshots `review-empty`, `review-edited`, `as-shot`, `panel-tab`, `brighter` and `exported` with ARIA snapshots, and `api-edits.json`. `$S/rie_verify.py evidence after-export --run NAME` lists the sidecars and `jpg/` files.

## Gotchas

- Never press `E` or the `RawTherapee E` button: they open the RawTherapee GUI on the owner's desktop.
- `Claude polish` is disabled because Claude passes are off in a run. Leave it so unless the owner agrees to spend Claude usage.
- The synthetic shoot has no raw files, so edits need `--seed samples`. Without `rawtherapee-cli` the edit job fails; the journey then fails at **Edit**, and the reason shows in `server.log`.
- "Kept photos" means every photo that Done culling would keep, including those still to decide. A samples run of 4 photos edits only the 2 that the app does not reject.
- Each change renders the preview again, so a check after a key needs up to a minute: use `s.until(..., timeout)`.
- Screenshots of a samples run show family photos. Keep them in the evidence folder; never commit, attach or upload them.
