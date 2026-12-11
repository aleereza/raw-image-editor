# ADR 0030: Aligned face strips and focus maps in burst compare

- **Status:** accepted
- **Date:** 2026-12-10
- **Code:** `web/src/App.svelte`, `web/src/components/{Compare,FocusMap,Loupe,Actions,Help}.svelte`

## Context

The person label takes an 80 px column and an 8 px gap only in the face strips, so each close-up sits off centre under its frame. The cached crop leaves a quarter of a face size on each side. Under ADR 0011, Focus map opens the selected frame in the loupe, interrupting the comparison.

## Decision

Each frame has one column through all rows, including missing faces and Other faces. The person label spans the row above the close-ups. Long bursts scroll horizontally as a unit so each frame stays over its faces.

The browser enlarges the cached full-resolution face crop by up to 1.35×. The longer side of the detected face then fills 90% of the square. The zoom decreases near an edge and stays at 1× for a face already cut off. Badges sit below the square. The cached JPEGs, face tracking and burst sheets stay unchanged.

In compare, Focus map and `M` toggle the map on every full frame while keeping the selection and the face rows unchanged. The loupe and compare use the same drawing code and size each map to the displayed image. From the grid, `M` still opens the selected photo in the loupe. In compare, double-click, `C` and `Z` still open the loupe.

## Checks

Headless Chromium checks synthetic bursts of two, three, six and eight frames, including portrait and landscape photos, a missing face and Other faces. It compares column positions and widths, checks each overlay against its photo after resizing and verifies that the button and key toggle the maps without moving the selection.
