# ADR 0032 — Focus warnings in culling

- **Status** Accepted, with a provisional minimum of 20 measured tiles
- **Date** 2026-12-10
- **Code** `src/rie/analysis/focus.py`, `src/rie/cull/piles.py`, `src/rie/cull/rules.py`, `tests/test_cull.py`

## What goes wrong

The owner flags an out-of-focus portrait in a shoot of 207 photos. The app suggests keeping it while reporting “the sharpest detail is soft”. The photo is in Your call. The owner rejects it. No personal model or Claude call contributes to this suggestion.

The focus check finds the eyes but gets no usable measurement in any of the 437 tiles over the face. The camera uses contrast-detect face priority and supplies no named AF point for the app to measure. The check falls back to the fifth percentile of blur across the frame. The result is 1.554, above the sharp limit of 1.0 but below the 1.8 cutoff for a clear technical reject. Of 5,828 tiles, 136 have enough structure to measure. Even the sharpest measures about 1.39.

In `rules@4`, any single frame that reaches the last rule gets a keep suggestion. A focus warning only lowers the confidence. A burst winner can also get a keep because it ranks first among soft frames.

## Decision

`rules@5` keeps the existing thresholds for clear failures. For soft, motion or shake verdicts below the 1.8 cutoff, the sort also checks the stored blur map. If at least 20 tiles have finite measurements and every one exceeds 1.0, the frame gets a technical reject with confidence 0.85. The reason gives the number of measured regions. This works without an AF point and needs no new photo analysis.

The minimum follows the existing guard for a frame-wide shake verdict. It keeps a handful of measurements on a low-detail photo from deciding the whole frame. A single sharp tile rules out this extra automatic rejection, which matters for close-ups with a very narrow plane of focus. An absent or empty map gives no evidence.

After the other reject rules, a remaining soft, missed, motion or shake verdict gets a technical reject suggestion with confidence 0.4, including on a burst winner. That leaves the photo in Your call under the rules alone. Unknown focus has no such warning. Burst ranking, the trust dial, personal model features, Claude's pass and the owner's decisions stay as before.

## Checks and limits

Replaying both versions on an in-memory catalog copy changes nine keep suggestions in the 207-photo shoot. Two move from Your call to Auto-reject, with zero sharp tiles among 136 and 55 measurements respectively. The owner already rejects both. Seven stay in Your call, six with owner rejects and one undecided. All 51 Auto-keeps and every final call stay the same.

Across 597 stored maps, 11 have at least 20 measured tiles and none sharp. Nine already qualify as clear failures, including one frame the owner keeps. The two new automatic rejects come from one shoot, so further rescues matter (ADR 0027). Replaying the 29 read-only Phase 0 samples changes no suggestion or pile.

This refines the rules in ADR 0009 under plan §4.3 and §4.4. The change takes effect when the folder is sorted again. Done culling still keeps undecided photos by default.
