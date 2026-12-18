# ADR 0034 — Iris border sharpness

- **Status** Accepted, with provisional calibration
- **Date** 2026-12-11
- **Code** `rie.analysis.faces`, `rie.analysis.focus`, `rie.analysis.sharpness`, culling and photo API readers

## Why the eye score changes

Two consecutive flash photos, which the owner judges similarly sharp, score 47 and 90 with ADR 0033. The whole-eye measurement removes clipped catchlights but counts the edges of almost-clipped catchlights as fine detail. Testing only the brightness of the highest pixel leaves the eye's shape unchanged and shifts one eye from 90 to 36 at the clipping limit. The owner asks to use the border between the coloured iris and the white sclera, called the limbus.

[ISO 12233](https://www.iso.org/obp/ui/en/#iso:std:iso:12233:ed-5:v1:en) measures camera sharpness from a controlled test edge. The iris is a natural edge whose contrast and transition width vary with the eye and the angle. The app uses the edge spread principle to estimate local sharpness in a portrait.

## Decision

`faces@4` reads the four iris rim landmarks along with the iris centre and eyelid outline. `focus@3` samples perpendicular to the estimated iris rim on both sides, inside the lid opening. It looks for the iris-to-sclera rise close to the predicted boundary, matches the crossing to Gaussian-blurred step edges, and takes the median width from the usable profiles. A profile must have enough contrast over the RAW noise floor and a good fit to a dark-to-light edge. Near-clipped values and points hidden by the lid are excluded. If enough usable samples are absent, the eye has no score.

The score stays on a 0–100 scale. An iris in a close-up naturally has a wider transition in pixels, so the width is divided by `max(1, iris_radius / 15)` before scoring. The scale starts from the read-only sample copies. A score below 34 still triggers the technical rule. Readers ignore earlier eye scores when showing or applying the rule. The app refreshes older data on **Open** or `rie open`. The per-photo maximum and the squares under `E` use the new scores.

## Verification and limits

On read-only D7100 copies on the reference Ryzen 7 3700X, the two reported frames score 72 and 69. The scorer measures 137 eyes in 28 of the 29 Phase 0 photos and 33 eyes in the 18 frames of the reported burst. None of the unmodified samples score below 34. With the landmarks held constant and blur of 1, 2 or 3 half-resolution pixels added to the eye regions in memory, restoring noise at the original floor, respectively 2, 13 and 15 Phase 0 photos score below 34. In the burst the corresponding counts are 2, 7 and 12. Closed or poorly exposed eyes may remain unscored. Scores are strongest evidence when comparing the same eye across a burst. Large, naturally gradual iris boundaries can be less sensitive to added blur.

Tests cover sharp and blurred synthetic iris edges, an obscured iris, noise, bright flash reflections in the pupil, RAW-to-preview coordinates, and older cached scores. The owner's keep and reject decisions, and the completed cull's outcomes, stay authoritative.
