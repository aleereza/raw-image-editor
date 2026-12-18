# ADR 0035: Standalone GeoCalib uncertainty up to 1.1°

- **Status:** accepted
- **Date:** 2026-12-11
- **Code:** `src/rie/agents/geometry.py` (`geometry@6`, `GEOCALIB_SURE`), `tests/test_agents.py`

## Context

A tilted frame has 0.31 diagonals of agreeing horizontal line length, below the 0.4 required for GeoCalib to corroborate a moderate horizontal peak. GeoCalib reads a 3.99° clockwise correction at 1.071° uncertainty, just over the 1.0° standalone cutoff. Geometry abstains and the frame stays out of Needs a look.

## Decision

Allow up to and including 1.1° uncertainty when GeoCalib acts alone. The agent uses this cutoff on the next edit run, and the catalog keeps the agent version with each proposal.

## Checks

A replay using the as-shot render and the saved GeoCalib reading from a GTX 1650 applies the full 3.99° correction. All 12 saved `geometry@5` proposals with uncertainty in the added interval receive different rotation values in the replay. Eleven are abstentions at the 1.0° cutoff. The regression test accepts 1.1° and abstains at 1.101° when there are no usable lines.

Among 606 photos in the cached 33-folder sidecar evaluation, 15 photos with an owner's turn and 7 left level have GeoCalib readings in the added uncertainty interval and the eligible roll range, with insufficient or conflicting lines in that report. This screen counts candidate turns before current line confirmation, portrait weighting and crop protection. Fourteen of the 15 candidates with an owner's turn point in the same direction.
