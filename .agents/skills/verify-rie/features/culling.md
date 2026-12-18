# Cull with the keyboard

The culling page shows every photo of an opened folder by scene, in shooting order, with a burst as one tile. The owner decides with keys or with the buttons of the `Actions` panel: `G` keeps, `F` rejects and `U` clears. A decision against the app's own call asks why, so the app can learn. Filters narrow the grid to the app's piles, the loupe shows one photo with an optional focus map, and burst compare shows a burst's frames side by side. Decisions are only flags until Done culling.

## Sub-features

- `cull-grid` shows every photo by scene; each burst is one tile, marked with the app's or the owner's verdict.
- `cull-filters` narrows the grid with the chips `To decide N`, `Rejected by the app N` and `Kept by the app N` in the `Filters` navigation; `Esc` or a second click shows every photo, and `Tab` goes through the chips.
- `cull-decide` keeps (`G`), rejects (`F`) or clears (`U`) the photo under the cursor; on a burst's tile, `F` and `U` act on every frame.
- `cull-reason` asks `Why you went against the app` when a decision overrules the app's call: keys `1` blur, `2` eyes, `3` expression, `4` duplicate, `5` composition and `6` exposure, or `Skip`.
- `cull-advance` moves the cursor to the next tile after a decision that needs no question, and after the question is answered or skipped.
- `cull-loupe` opens one photo with `Enter` and goes back to the grid with `Esc`; the footer names the photo.
- `cull-focus-map` toggles the focus map with `M` in the loupe (and in burst compare, on every frame). It takes turns with the eye squares that `E` draws ([Eye focus](./eye-focus.md)).
- `cull-compare` opens a burst's frames side by side with `C` (or `Enter`); `A` accepts the app's pick: it keeps the app's best frame and rejects the burst's other open frames.
- `cull-guide` opens the `Guide and keys` dialog with `?`.

## How to get to it (user POV)

- Open a shoot on the folders page, or press its name in `Opened folders`. The culling page's address is `/#folder=<id>`.
- Press the keys in the grid, the loupe or burst compare; the `?` guide lists them all.
- Use the buttons of the `Actions` panel on the right, each named with its key: `✓ Keep`, `✗ Reject`, `Clear my decision`, `Compare frames`, `Accept the app's pick`, `Open`, `Focus map`, `Eye focus`, `100 % on the eyes`, `Next to decide`, `Show every photo` and `Guide and keys`, among others.
- Double-click a tile: a photo opens in the loupe and a burst in burst compare. The mouse's back button does what `Esc` does.
- There is no CLI entry for decisions.

## Driving it with harness.py

Preconditions:

- A run whose synthetic shoot is opened and analysed, with no decisions yet: `$S/rie_verify.py up --run NAME --open`, and `$S/rie_verify.py doctor --run NAME` passes.
- `folder` is the shoot's id from `s.api("/api/folders")`, `photos` maps names to the records of `s.api(f"/api/folders/{folder}/photos")`, and `stored(name)` reads one record again.

- **Ready-made journey.** Run `$S/harness.py run $J/culling_keys.py --run NAME`. The output ends with `PASSED` and the evidence folder.
- **Grid.** Load the culling page. `s.culling(folder)`. The heading `Culling` shows with 7 tiles `[data-tile]`.
- **Filter.** Press the `Rejected by the app` chip. `s.page.get_by_role("navigation", name="Filters").get_by_role("button", name=re.compile(r"^Rejected by the app \d+")).click()`. The chip has `aria-pressed="true"`, and the tiles' image `alt` texts include `DSC_0006.JPG`.
- **Every photo again.** Press `Esc`. `s.page.keyboard.press("Escape")`. The chip has `aria-pressed="false"`.
- **Reject against the app.** Select `DSC_0001.JPG`, which the app keeps, and press `F`. `s.page.locator(f'[data-photo="{photos["DSC_0001.JPG"]["id"]}"]').click()` and `s.page.keyboard.press("f")`. The group `Why you went against the app` appears.
- **Give the reason.** Press `2`. `s.page.keyboard.press("2")`. The group hides; `stored("DSC_0001.JPG")` has `decision` `reject` and `owner_reason` `eyes`; `s.current_name()` names another photo.
- **Clear.** Select `DSC_0001.JPG` again and press `U`. `s.page.locator(f'[data-photo="{photos["DSC_0001.JPG"]["id"]}"]').click()` and `s.page.keyboard.press("u")`. `stored("DSC_0001.JPG")["decision"]` is `None`.
- **Keep against the app, skip the reason.** Select `DSC_0006.JPG`, which the app rejects, press `G` and choose `Skip`. `s.page.keyboard.press("g")` and `s.page.get_by_role("group", name="Why you went against the app").get_by_role("button", name="Skip").click()`. `stored("DSC_0006.JPG")["decision"]` is `keep`.
- **Loupe.** Select `DSC_0006.JPG` and press `Enter`. `s.page.keyboard.press("Enter")`. No `[data-tile]` remains, and `s.current_name()` is `DSC_0006.JPG`.
- **Focus map.** Press `M` twice. `s.page.keyboard.press("m")`. The `Actions` button `s.page.get_by_role("complementary", name="Actions").get_by_role("button", name=re.compile(r"^Focus map"))` has `aria-pressed="true"`, then `"false"`. `Escape` returns to the grid.
- **Burst compare.** Select the tile of the burst `DSC_0007.JPG`-`DSC_0009.JPG`, which shows the app's best frame `DSC_0009.JPG`, and press `C`. `s.page.locator(f'[data-photo="{photos["DSC_0009.JPG"]["id"]}"]').click()` and `s.page.keyboard.press("c")`. `s.page.locator(".compare .frame .shot img")` has the `alt` texts `DSC_0007.JPG`, `DSC_0008.JPG` and `DSC_0009.JPG`.
- **Accept the app's pick.** Press `A`. `s.page.keyboard.press("a")`. `DSC_0009.JPG` has `decision` `keep`, `DSC_0007.JPG` and `DSC_0008.JPG` have `reject`, and no question appears. `Escape` returns to the grid.
- **Guide.** Press `?`, then `Esc`. `s.page.keyboard.press("?")`. The dialog `Guide and keys` appears with the section heading `Done culling` (`get_by_role("heading", name="Done culling", exact=True)`), and `Escape` closes it.
- **Proof.** The evidence folder holds the screenshots `filter-rejected-by-the-app`, `reason-question`, `after-keep`, `loupe-focus-map`, `burst-compare`, `burst-picked` and `guide` with ARIA snapshots, and `api-photos-before.json` and `api-photos-after.json`.

## Gotchas

- The cursor moves on after a decision, and after the reason question. Click the photo's tile again before the next key, or the key acts on the next photo.
- A decision is saved a moment after the key. Check it with `s.until(...)`, not with a single read.
- Answering the question needs the keys `1`-`6` or `Skip`. Any other key skips the question and does its own job.
- `s.page.goto` to the culling page with only another `#fragment` is read as Back, which returns to the folders page. Use `s.culling(folder)`, which loads the page afresh.
- Keys do nothing while a text field has focus. Click a tile first.
- The synthetic photos have no faces or AF points, so `Z` (100 % on the eyes) and face rows in burst compare show nothing useful, and every tile reads `Eyes in focus —`. Drive them on `--seed samples`, and eye focus on `--seed eyes` ([Eye focus](./eye-focus.md)).
- A journey that needs a shoot without decisions fails after `culling_keys.py` has run once. Start a fresh run.
