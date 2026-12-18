# ADR 0033 — Eyes in focus

- **Status** Accepted. ADR 0034 replaces the measurement with an iris border measurement and keeps the provisional cutoff of 34 out of 100.
- **Date** 2026-12-10
- **Code** `rie.analysis.faces`, `rie.analysis.sharpness`, `rie.analysis.focus`, `rie.analysis.run`, `rie.analysis.burst`, `rie.analysis.folder`, `rie.cull.rules`, `rie.cull.piles`, `rie.api.app` and the culling UI

## What the score measures

The owner wants the sharpest eye across everyone in each photo, the individual measurements on demand and a reject when even the sharpest eye scores too low. The subject verdict in ADR 0008 uses the sharpest tile near the selected face's eyes and can fall back to a face, AF point or other detail. A tile spans 64 sensor pixels and may cover much more than one eye.

`faces@3` uses the existing YuNet detections and MediaPipe results, including the checks for neighbours and duplicate boxes in ADR 0012. Each confirmed eye supplies an iris centre and 16 points along the lids. The worker maps these points onto the upright half-resolution green channel. On the D7100 the 3000 × 2000 half-size JPEG fits centrally in 3018 × 2010 green samples. Comparing patches in ten sample copies gives the expected offset of 9 × 5 pixels in landscape and 5 × 9 in portrait at 29 of 30 locations. JPEG-only photos use the existing linearized JPEG green channel.

`focus@2` measures the area inside each outline plus a narrow band for the lashes. It compares gradient energy before and after a two-pixel Gaussian blur as in ADR 0008, subtracting the frame's noise floor at each scale. Clipped pixels contribute zero weight to the comparison blur and the mask excludes their immediate neighbours. Otherwise an isolated clipped reflection can produce a false zero on a flat eye.

Each 13 × 13 patch needs at least 40 usable samples and structure above the noise floor at both scales. The strongest quarter of patch centres by coarse contrast, at least 40, contribute their median energy ratio. Centres within a fifth of the eye width of the iris centre count twice. This favours edges in a close-up where smooth areas can dominate a median across the whole eye. An eye narrower than 16 half-size pixels, with an implausible iris position, a clipped outline or too few valid measurements has a missing score. A closed lid can still have measurable lashes.

Each score is `round(100 / (1 + blur²))`, with blur in half-resolution pixels. The photo takes the maximum across all measured eyes, including people outside the burst's main tracks. The maximum of an empty set is missing. Motion and defocus can both lower the score. A high value can come from a background face.

## Culling

The new rule extends plan §4.3 and §4.4. A measured maximum **below 34** is a technical reject with confidence 0.85 (rejection probability 0.925). Exposure failures still get their more specific reasons first. This cutoff takes priority over the AF-distance exception (ADR 0019), a personal model prediction and Claude's pick. Technical trust controls the pile and an explicit keep wins at Done culling. This is a deterministic rule alongside the existing 40-feature model. A score of 34 or above, or a missing score, leaves the other rules in charge.

`burst@4` ranks frames below the cutoff after the others, retaining the original ordering within each set. This protects a passing frame from automatic rejection as a duplicate of a failing frame. If every frame fails, each receives its own technical reject.

The worker saves the maximum and per-eye squares, face indices and scores in the versioned focus result. Both photo list and analysis expose them. **Open** and `rie open` refresh older results once. Cached browsing works offline. The grid and loupe show the displayed frame's maximum and compare shows each frame's maximum above its face rows. `E` switches to the eye overlay, including while zooming and panning, and `M` selects the heatmap. The close-ups give the scores in left-to-right order.

## Checks

On the reference Ryzen 7 3700X with 32 GB of RAM and a 4 GB GTX 1650, the 29 read-only NEF samples give 162 detected eyes, 157 measurable, across 28 photos. The other photo has no confirmed eyes. The additional measurement takes a median 2.4 ms per photo in one process. A three-worker analysis in a scratch catalog takes 15.6 s. Marking one analysis as an older version and reopening the folder refreshes that row and skips the other 28.

The cutoff corresponds to the rounded score at the existing missed-focus threshold of 1.4 pixels. At 40, two originals with a sharp subject verdict would receive a new reject. One scores 34 and the other 39. At 34, all 28 originals with measurable eyes pass. With the same eye positions and Gaussian blur of 1, 2 and 3 half-size pixels added to the green plane in memory, restoring noise at the measured fine floor, the cutoff rejects 2, 10 and 24 of those 28 photos respectively. These checks measure the response to added blur. Real-shoot rescues and misses guide later tuning (ADR 0027).

Tests cover noise, reflections, missing eyes, a sharp brow, the maximum, the threshold boundary, ranking, trust, competing picks, an explicit keep and both API responses. Headless Chromium checks synthetic singles and a six-frame burst at device pixel ratios 1 and 2, including portrait frames, resizing, map switching, zoom, pan and the transition from pending analysis to scores.
