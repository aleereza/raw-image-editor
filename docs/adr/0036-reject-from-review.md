# ADR 0036: Rejecting a photo in Review

- **Status:** accepted
- **Date:** 2026-12-11

## Context

An unwanted frame can make it through culling and only stand out on the edited preview. The owner asks to reject it from the review page and send it to the same trash as a culling reject.

## Decision

**Reject** beside **Hide** in the edit panel names the selected file for confirmation. It moves the original, any paired camera JPEG and their RawTherapee sidecars through the same `rie.fileops` path as Done culling. The review strip removes the photo and advances to the next photo in the current filter, or to the previous one at the end. Full-size copies in `jpg/` are outside the culling file set.

The catalog records the owner's reject and, when there is an existing culling outcome, updates it for the next training run. The folders page's **Restore rejects** and the single-photo restore API use the same trash log. Restoring brings the photo back as a keep with its edit history.

Both trash actions move the companions first and the original last. If a move fails, any successful moves are recorded and the original stays available for a retry or for restoring its companions. Review reports the error and keeps the photo selected.

## Consequences for the plan

The Review view in §6 gains a single-photo rejection after culling. The drive checks, same-volume trash and restoration in §3.5 apply to both entry points.
