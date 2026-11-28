# ADR 0021: Moderate horizontal lines confirmed by GeoCalib

- **Status:** accepted; threshold provisional until the golden set exists (plan §9)
- **Date:** 2026-11-28 (Phase 2)
- **Code:** `src/rie/agents/geometry.py` (`geometry@5`, `CONFIRM_SUPPORT`, `horizontal_peak`), `tests/test_agents.py`

## Context

Even after ADR 0020 (`geometry@4`), a clearly tilted portrait frame in a real shoot still abstained. Horizontal lines measured `-3.00°` with `0.89` frame diagonals of agreeing line length (1.6 full portrait frame widths), and GeoCalib measured `-2.99° ± 2.65°` — agreeing within `0.02°`.

Because `estimate_lines()` requires `SINGLE_SUPPORT = 1.0` frame diagonals to return horizontal-only lines, it discarded the `-3.00°` horizontal peak and returned `"none"` before GeoCalib could check agreement. Line support is normalized by the frame diagonal: a full-width horizontal line spans `0.83` diagonals in landscape (3:2) but only `0.55` diagonals in portrait (2:3), so portrait shots with clear horizontal references routinely fall between `0.4` and `1.0` diagonals.

When horizontal and vertical lines corroborate each other (`lines == "both"`), each axis only needs `MIN_SUPPORT = 0.3` diagonals. Horizontal lines corroborated by GeoCalib within `0.5°` are similarly two independent estimates agreeing.

## Findings

Measured on all 54 edited photos of the shoot (cached `before` renders) and on 91 of the 92 candidate photos in ADR 0017's 33-folder `rie eval` report whose cached 2048 px renders were present (`lines == "none"`, `support >= 0.3`, `geocalib_uncertainty <= 3.0°`, not already applied). No raw files were re-rendered.

- **On the 91 cached `rie eval` candidates** (`53` turned by the owner, `39` left level), sweeping the minimum horizontal-line support (`h_sup` in frame diagonals) when GeoCalib agrees within `0.5°` at `uncertainty <= 3.0°`:
  - `h_sup >= 0.3`: +12 turned photos acted on (12/12 in the owner's direction, median error `0.20°`, `+17.2°` of error saved), +8 level photos turned (median `1.09°`).
  - `h_sup >= 0.4`: +12 turned photos acted on (12/12 in the owner's direction, median error `0.20°`, `+17.2°` of error saved), +6 level photos turned (median `1.14°`) — a 2.0:1 turned-to-level ratio, better than standalone GeoCalib's 1.6:1 in ADR 0017, while dropping two weak level matches (`0.31` and `0.39`).
  - `h_sup >= 0.5`: +8 turned photos (`0.20°` median, `+10.9°` saved), +5 level photos — drops four accurate turned photos (`0.41–0.46`, errors `0.03°–0.43°`) to avoid one level turn.
- **On the 54-photo shoot:** at `h_sup >= 0.4`, exactly three previously abstained photos agree with GeoCalib within `0.5°` — the `-3.00°` portrait frame (`h_sup = 0.89`, `0.02°` apart), a `+2.42°` portrait frame (`h_sup = 0.53`, `0.04°` apart), and a `+0.61°` landscape frame (`h_sup = 0.51`, `0.18°` apart). All 12 other frames with `h_sup >= 0.3` disagree with GeoCalib by `0.70°–6.51°` and stay abstained.

## Decision

- **`geometry@5` adds `CONFIRM_SUPPORT = 0.4`:** when `estimate_lines()` returns `"none"` and standalone GeoCalib is not sure (`1.0° < uncertainty <= 3.0°`), `propose()` checks the horizontal line peak from the same detected segments. When `h_support >= 0.4` and GeoCalib agrees within `AGREE_AXES` (`0.5°`), the horizontal line roll is applied with `GEOCALIB_CONFIDENCE * portrait`.
- **Not changed:** `SINGLE_SUPPORT = 1.0` stays unchanged when horizontal lines act without GeoCalib confirmation; `"disagree"` and `"verticals"` are not eligible; standalone `GEOCALIB_SURE = 1.0°`, `PORTRAIT_FACTOR`, face-crop protection and the `0.2°–8.0°` bounds stay unchanged.

## Consequences

- Portrait and sparse-line shots where horizontal lines and GeoCalib agree within `0.5°` now straighten automatically instead of abstaining.
- Because `propose()` detects LSD segments once and passes them to `estimate_lines()` and `horizontal_peak()`, there is no extra runtime cost.
- Like ADR 0020, `CONFIRM_SUPPORT` rests on the cached replay and one real shoot and stays provisional until the golden set exists.
