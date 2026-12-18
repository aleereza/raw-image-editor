# ADR 0038: Photo-based automatic contrast in the default edit workflow

- **Status:** accepted; thresholds are provisional and refined from real shoots (ADR 0027)
- **Date:** 2026-12-13
- **Code:** `src/rie/agents/tone.py` (`tone@1`), `src/rie/agents/harmonize.py`, `src/rie/agents/qa.py`, `src/rie/edit.py`, `src/rie/edit_report.py`, `src/rie/review.py`, `src/rie/sidecars.py`, `web/src/review/`, `tests/test_agents.py`, `tests/test_edit.py`, `tests/test_review.py`, `tests/test_review_api.py`, `tests/test_sidecars.py`

## Context

In the Phase 2 edit pipeline (ADR 0013), the base profile (`d7100-base@1`) disables RawTherapee's DCP tone curve and camera histogram matching, and every edit starts from `neutral@1`, which applies a gentle midtone-lifting Perceptual curve with `tone.contrast = 0`. No local agent adjusts contrast per photo, so flat scenes (overcast daylight, open shade, soft bounce flash, indoor ambient shots) often look slightly flat when opened in Review, whereas high-contrast sunlit or backlit shots already span shadows to highlights and should not receive a blind global contrast bump.

Measurements on two sample NEFs (`DSC_2680.NEF` and `DSC_3361.NEF`, 1024 px previews on the reference desktop CPU) show that RawTherapee 5.13's `[Exposure] Contrast` stacked on `neutral@1` pivots around the frame's mean luminance, expands the `p90 - p10` tonal spread by roughly 0.03–0.04 per 10 contrast points, adds modest chroma (+0.6 to +1.2 ΔC\* at +10 to +15), and increases highlight and shadow clipping gradually. Across all 29 Phase 0 sample copies rendered with `neutral@1` alone, shadow crushing is at most 0.2 % and many shade, indoor and soft-flash frames occupy only 0.24–0.49 of the `p90 - p10` sRGB range, while outdoor sunlit frames already span 0.71 and backlit frames clip highlights.

## Decision

Add a deterministic `tone@1` agent (`src/rie/agents/tone.py`) to the default edit pipeline that sets `tone.contrast` (already measured and compiled to `[Exposure] Contrast` in ADR 0013) on top of the look's curve, using five measurable signals predicted from the as-shot render, the look's curve and the photo's resolved exposure (after exposure harmonization, accepted learned exposure adjustments and owner locks):

- **Tonal spread:** weighted deficit of the middle 80 % (`p90 - p10`, target 0.64) and outer 96 % (`p98 - p02`, target 0.84) of predicted sRGB luminance, bounded to `0..24` (changes under 3 stay at 0). Wide frames stay at 0.
- **Shadow headroom:** tapers contrast as `p02` drops from 0.10 to 0.03 or near-black pixels (`< 0.002` linear) rise from 1 % to 5 %.
- **Highlight headroom and intent:** tapers contrast as `p90` rises from 0.72 to 0.92, `p98` rises from 0.84 to 0.99, near-clipped pixels (`>= 0.98` linear) rise from 2 % to 8 %, highlight compression is active, backlit shadow lift is active (`shadows > 0`), or the frame is low-key (`p90 < 0.55` and `p50 < 0.28`).
- **Faces:** inside trusted faces' central boxes (`0.25..0.75`, matching `exposure@1` and `qa@1`), tapers contrast when within-face `L*` spread (`p90 - p10`) exceeds 36, when the 97th-percentile peak RGB channel rises from 0.90 to 0.985 (catching warm-skin red-channel clipping before render, matching `qa.FACE_CLIP`), or when median face `L*` is below 42.
- **Noise:** tapers contrast above effective ISO 1000 (`ISO * 2^max(ev, 0)`), matching `baseline@1`'s clean-ISO threshold, down to 0.35 at effective ISO 8000 so heavy exposure pushes do not amplify shadow grain.

During `edit_folder`, `_measure` extracts a compact 320 px luminance and peak probe (`tone.Probe`) and releases `ctx.before`; after exposure harmonization and learned exposure adjustments, `tone@1` runs per photo, `harmonize.harmonize_tone` harmonizes contrast per scene using the weighted median capped by each frame's `headroom_cap`, and `compose` applies it unless the `tone` group is locked (by an owner change or an explicit Look Lab look). When `qa@1` detects clipped faces or crushed shadows on the edited render and `tone.contrast > 0`, its single adjustment also backs `tone.contrast` down (by 8 or 10, floored at 0) when `tone` is unlocked.

In Review (`src/rie/review.py` and `web/src/review/`), the Tone tab (`3`) displays `tone@1`'s proposal and reason, supports contrast nudges (`-` / `=` for ±5, `_` / `+` or `Shift+click` for ±15, with an instant CSS contrast preview), supports `A` (apply suggestion) and `R` (reset `tone.contrast` to 0 and lock it while keeping the look's curve), and `rie.sidecars` imports non-zero `[Exposure] Contrast` changes from RawTherapee sidecars.

## Checks

End-to-end on the 29 Phase 0 sample copies (`size=1024`, four workers on the reference desktop CPU, read-only copies in `~/.cache/rie/samples/`):

- `tone@1` applied on all 29 photos (`median_confidence = 0.85`), changing contrast on 20 (median `+5`, range `0` to `+21`), with flat indoor and soft-flash shots receiving `+12` to `+21`, moderate shade and indoor-flash shots receiving `+5` to `+14`, high-ISO flat shots capped by effective ISO (`+13` at effective ISO 4000, `+6` at effective ISO 3620 with dark faces), and bright sunlit outdoor bursts (`p90 - p10 = 0.71`) and a backlit window portrait staying at `0`.
- Scene harmonization matched contrast across bursts while keeping tighter-headroom frames within their own `headroom_cap` (for example, a bright-highlight frame in an indoor scene stayed at `+5` while flatter siblings shared `+12`).
- Measuring the 97th-percentile peak RGB channel inside face boxes eliminated extra face-clipping QA adjustments: QA adjusted only the 3 frames that already clipped faces at contrast 0, `clipped_faces_share` remained `0 %`, `still_failing` was empty, and maximum shadow crush remained `0.2 %`.
- Unit and integration tests cover `tone@1` signals and abstention, scene contrast harmonization with headroom caps, QA contrast back-off, Review contrast nudges and curve-preserving tone reset, sidecar import, and full-pipeline execution.
