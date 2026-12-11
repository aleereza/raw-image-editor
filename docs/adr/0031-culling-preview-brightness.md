# ADR 0031: Preview brightness during culling

- **Status:** accepted
- **Date:** 2026-12-10
- **Code:** `web/src/components/{Grid,Compare,Help}.svelte`

## Context

ADR 0011 dims rejected photos to 40% opacity in the grid and 45% in burst compare. Other faces uses 75% opacity for the whole row. This makes it hard to compare exposures or judge whether to rescue a frame.

## Decision

Every culling view shows the camera preview and face close-ups at full opacity. The ✗ mark identifies a reject, filled for the owner's decision and outlined for the app's. Burst dots, counts and text also show the decision. The focus map remains available on request with `M` (ADR 0030).

## Checks

In Chromium, a synthetic image with RGB (210, 150, 90) reads (84, 60, 36) in a rejected grid tile and (95, 67, 40) in a rejected burst frame under the old rules. With those rules removed, the same sample reads (210, 150, 90) for open and rejected photos, including whole bursts, and in both face rows.
