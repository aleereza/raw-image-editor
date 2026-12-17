# Taste

The Taste page is where the owner tells the app what they like and decides how far it may act alone. A note added under `Tell the app` goes into the plain-text `taste.md` in the app's data folder, which Claude reads in its culling and editing passes. The trust dial switches each kind of culling decision between suggestions only and automatic. `Ready for you` lists what the app has learned from culling and edits and waits for the owner's answer before changing anything.

## Sub-features

- `taste-note` adds a note to `taste.md` under `## Culling`, `## Editing` or no section, from `Tell the app`.
- `taste-notes-edit` edits `taste.md` in the `Taste notes` text area and saves it with `Save changes`.
- `taste-trust` switches a kind of decision (`technical`, `duplicates`, `eyes`, `expression`, `composition`) between `suggest` and `automatic` on the trust dial.
- `taste-learning` lists what the app is ready to change under `Ready for you (N)`, with the answers `Not now` and `Never`, what is `In use in your edits`, and what it is `Still learning`.
- `taste-history` shows `Agreement by folder`, `Personal model versions` and `Recent Claude runs`.
- `taste-learn-cli` runs the learners and lists what waits for an answer with `rie learn`.

## How to get to it (user POV)

- Press the `Taste` link in the top bar of the folders, culling or review page, or load `/taste.html`.
- After Done culling, the dialog links to the Taste page when the app has learned enough to change something.
- Run `rie learn` in a terminal.

## Driving it with harness.py

Preconditions:

- Any run that is up: `$S/rie_verify.py up --run NAME`, and `$S/rie_verify.py doctor --run NAME` passes.
- The run's `data/taste.md` holds no note with the journey's text.

- **Ready-made journey.** Run `$S/harness.py run $J/taste_note.py --run NAME`. The output ends with `PASSED` and the evidence folder.
- **Open the page.** Load the Taste page. `s.goto("/taste.html")`. The heading `Taste & Claude` shows, with the section heading `Tell the app`.
- **Add a note.** Choose `Culling`, type the note and press `Add note`. `s.page.get_by_role("combobox", name="Section").select_option("Culling")`, `s.page.get_by_placeholder("e.g. Keep candid laughs").fill(NOTE)` and `s.page.get_by_role("button", name="Add note").click()`. The page reads `Added to taste.md.`
- **Stored.** Read the file and the editor. `s.run_path("data", "taste.md").read_text()` and `s.page.locator("textarea").input_value()`. The file holds `- NOTE` below `## Culling`, and the text area shows it.
- **Trust dial.** Press the button of `technical`, which a fresh run shows as `automatic`. `s.page.locator(".trust-item").filter(has=s.page.get_by_text("technical", exact=True)).get_by_role("button", name="automatic", exact=True).click()`. The page reads `technical is now on suggest.`, `s.api("/api/trust")["modes"]["technical"]` is `suggest`, and the button now reads `suggest`.
- **CLI entry.** Run `$S/rie_verify.py rie --run NAME -- learn`. The exit status is `0`. On a fresh run, stdout starts with `Nothing is ready to change yet; the app keeps learning from your culling and edits.` and lists what the app is `Still learning`.
- **Proof.** The evidence folder holds the screenshots `taste`, `note-added` and `trust-switched` with ARIA snapshots, and `api-trust-before.json` and `api-trust-after.json`.

## Gotchas

- A run's seed gives the learners too little history, so `Ready for you` reads `Nothing to decide right now.`, and no personal model is trained before 60 culled photos. `taste-learning` and most of `taste-history` stay unverified in a fresh run; `done_culling.py` checks the `Culled` date of `Agreement by folder`.
- A trust dial button is named after the mode it shows, not after its kind. Find the kind's `.trust-item` by its text first.
- A fresh run starts with `technical` and `duplicates` on `automatic` and the other kinds on `suggest`. The journeys that check piles (`open_folder.py`, `culling_keys.py` and `done_culling.py`) expect these modes, so run `taste_note.py` after them or in a run of its own.
- `Approve into taste.md` and `Dismiss` act on Claude's proposals, which need Claude passes. Runs keep Claude off, so the list stays empty.
- The note goes into the run's `data/taste.md`, never the owner's. Check the run's file, not the main checkout's data folder.
