# ADR 0027: No upfront golden set; improve from real shoots

- **Status:** accepted
- **Date:** 2026-11-29 (after Phase 3)
- **Code:** documentation only (`IMPLEMENTATION_PLAN.md`, `PROJECT_STATUS.md`)

## Context

Plan §9 asked the owner to collect and label an upfront golden set of about 200 D7100 NEFs across lighting, focus, burst and composition cases, plus gray-card or ColorChecker calibration-kit shots under daylight, shade, flash and home lamps. It backed that with the rule "no threshold goes into the code without a golden-set number behind it", and tied Phase 0–3 exit checks and agent regression tests to it.

The rest of the plan (§0, §1, §4.11, §12 decision 19) is built around the opposite workflow: start from sensible defaults, cull and review real shoots normally, and let the app improve gradually from what the owner already does. Every keep, reject, burst pick, quick reason and edit override goes into the catalog; the personal culling model retrains after each folder; the trust dial promotes a kind of decision to automatic only once it proves ≥ 95 % agreement; and Claude drafts `taste.md` updates from disagreements. Rule and agent improvements have already followed that loop on real shoots: failed flash frames (ADR 0018), centre-focus-and-recompose (ADR 0019), and GeoCalib confirming horizontal lines (ADRs 0020 and 0021).

Because the upfront golden set was never assembled, every analysis and edit threshold, several ADRs and the phase exit checks still carried "provisional until the golden set exists" notes, treating a 200-photo labelling job as open work waiting on the owner.

The owner decided not to create an upfront golden set or shoot a calibration kit: it takes too much time, and the intended workflow is starting from a reasonable baseline and improving gradually from real-shoot feedback.

## Decision

- **Drop the upfront golden set and calibration kit:** the owner is not expected to assemble or hand-label a 200-photo benchmark set, shoot gray-card or ColorChecker sets, or maintain an upfront `eval/` label directory.
- **Treat current thresholds as the baseline and refine them from real shoots:** the thresholds set from Phase 0 samples, real shoots (ADRs 0018–0021) and existing sidecars (ADRs 0016–0017) are the starting point. When normal culling or review exposes a recurring error, adjust the rule or agent against those real examples and record the change in an ADR.
- **Evaluate from normal use and existing sidecars:**
  - **Culling:** measure progress with the per-folder metrics the catalog already tracks — share decided automatically, owner change rate on automatic calls, Auto-reject rescues, burst-pick agreement (local and Claude), and minutes spent — backed by the personal model's replay check and the trust dial's ≥ 95 % gate.
  - **Editing:** measure progress with the untouched share ("no override" rate on the review page), override magnitudes, and Claude vs. local override rates in `rie claude status` and `/taste.html`.
  - **Offline checks:** keep `rie eval` against the owner's existing RawTherapee sidecars for white balance and straightening changes, and keep the read-only copies in `~/.cache/rie/samples/` for unit, integration and RawTherapee render tests. Tricky frames encountered on real shoots may be re-checked as small targeted cases when changing a rule, without building a labelled dataset up front.
- **Replace the §9 threshold rule:** a threshold change is backed by real-shoot observations, catalog outcomes or `rie eval` numbers, and recorded in an ADR, rather than waiting on a golden set.
- **Keep earlier ADRs as historical record:** ADRs 0002, 0003, 0008, 0013, 0014 and 0016–0019 stay as written; their "until the golden set exists" notes are superseded by this ADR.

## Consequences for the plan

- §4.2, §4.3, §4.6, §4.8 and §4.9: drop the golden-set calibration and calibration-kit steps; metrics are checked on real shoots and, for white balance and straightening, via `rie eval` on existing sidecars.
- §8: remove `eval/` (golden-set manifest and labels) and golden regressions from the repository layout.
- §9: replace the golden set, calibration kit and threshold rule with real-shoot feedback metrics, `rie eval` on existing sidecars and the sample-NEF test suite.
- §10: Phase 0 is complete without a golden set or calibration kit; Phase 1–3 exit checks use real shoots rather than a golden set.
- §11: skin-tone checks rely on per-person relative targets and review of real shoots instead of a golden set.
- §12: decision 25 records this ADR.
