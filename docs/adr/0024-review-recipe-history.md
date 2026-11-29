# ADR 0024: The review page's recipe history

- **Status:** accepted
- **Date:** 2026-11-29 (after Phase 3)
- **Code:** `src/rie/review.py` (`history`, `ACTIONS`), `src/rie/api/review_api.py` (`GET /api/photos/{id}/history`), `web/src/review/` (`EditPanel.svelte`, `groups.ts`, `api.ts`, `storage.ts`, `Review.svelte`, `ReviewHelp.svelte`), `tests/test_review_api.py`

## Context

The owner first described the chips under the photo as "logs of the edits like history"; they turned out to be the agents' verdicts on the current recipe, and went into the edit panel's tabs (ADR 0023). The real history is `recipe_history`: every version of a photo's recipe with its source and time, written by each edit run, each of the owner's actions, Claude's edits, a chosen look, an imported RawTherapee sidecar and each undo. The review page showed only "recipe vN" and the one-key undo of ADR 0022, which stores the version before the newest again as a new version: a second `Ctrl+Z` puts the change back, so the undo toggles between the two newest recipes and reaches nothing older. The owner agreed to leave a history list for a later change; this is that change.

## Decision

### API

- `GET /api/photos/{id}/history` lists the photo's recipe versions newest first (`review.history`). Each has its version, its time (`at`), the stored `source`, and that source in words (`kind`, `label`):
  - `edit-run:<id>`: the agents (edit run `<id>`);
  - `human:review`: you, with the action the provenance records for the values the version changed: nudge, applied the suggestion, reset to as shot, applied to the scene. A version that changed only a lock is "locked" or "unlocked", since a lock records no action;
  - `human:undo@v<N>`: you, back to vN;
  - `claude:edit@<n>`: Claude polish, and `claude:interactive`: Claude, asked in Claude Code (a `propose_edit` outside the polish pass); both with Claude's reason from the provenance;
  - `rawtherapee-sidecar`: your RawTherapee sidecar, and `look:<id>`: you, look `<id>`;
  - any other source as stored.
- What a version changed from the one before, by group in the schema's order: each value that appeared, went or changed (old → new, with the source of the new value), the group's whole values before and after, so the page can say them in words, and the values the version locked or unlocked. A value that only gained or lost its lock is listed only there. The first version has nothing before it. A change of the base profile (the default when a recipe names none) is listed apart.
- `current` marks the recipe in use, and `same_as_current` every version whose recipe equals it, where going back would change nothing.
- Going back uses the existing `POST /api/photos/{id}/undo` with `version`: the old recipe, locks and provenance included, is stored again as a new version (`human:undo@v<N>`), and the photo is rendered again. Nothing is deleted.

### The panel

- A History section between the open tab's details and the buttons. Closed, it is one line ("▸ History · 12 versions"). Open, it lists the versions, newest first: each with its number, who made it, and when (the time today, else the date and the time, in the browser's time zone; the exact time on hover), then a line per group in the order of the tabs.
- A group's line says its values in the words of its tab (`valueLines`): the lines that changed, before → after; both whole when a version only added or only dropped lines, so that nothing reads as replaced; and the names of the values when no line shows the change (a curve's points, a turn of 0° set where none was). Then "🔒 locked" or "unlocked", naming the values when only some of the group's values changed, and "(QA)" when QA's adjustment made the change. Claude's reason shows under its version.
- The owner's versions (in the review, from a sidecar or a look) have a blue edge and Claude's a blue tint, as on the tabs; the current version says "now".
- Every other version has a **Go back** button, disabled while the page is busy, where the recipe is already the same, and until the list read after a change has arrived. A nudge still waiting to be sent goes first, so it does not land on the restored recipe.
- The browser remembers whether History is open, as it remembers the open tab and the panel (`storage.ts`, where blocked storage only forgets). While open, History is read for the photo shown and again whenever its recipe gains a version.
- ADR 0023's layout holds: the photo's column is untouched, and the buttons stay at the bottom of the panel, where they were, because History takes its room from the tab's details. Open, it takes at most 40 % of the panel and its list scrolls; when the panel is short it gives way three times as readily as the tab (`flex-shrink: 3`), whose values come first. Under 900 px, where the whole panel scrolls, the list flows with it.
- The `?` guide describes History and Go back, and says what `Ctrl+Z` does.

### Limits

- The page locks or unlocks a group one value at a time, so locking white balance adds two versions, and History lists both.
- `same_as_current` compares whole recipes, provenance included: a value unlocked again records `locked: false` where it recorded nothing before, so a version that differs from the current one only in that still offers Go back, which adds a version that renders the same.

### Measured

Six made-up photos (synthetic 1024 × 1536 and 1536 × 1024 previews in a scratch catalog with versions from every kind of source), the build before this change and this one on the same data, in the desktop app's browser pane at emulated window sizes:

| Window | Before | History closed | History open |
|---|---|---|---|
| 1920 × 1080 | portrait 689 × 1034, landscape 1420 × 947; tab's details 628 px | same photos and buttons; details 601 px | same photos and buttons; details 214 px, History 414 px |
| 1366 × 768 | portrait 481 × 722, landscape 866 × 577; details 316 px | same photos and buttons; details 289 px | same photos and buttons; details 118 and 74 px, History 198 and 242 px, on two photos |

The panel's buttons (eleven on the White balance tab) kept their positions to the pixel, in both windows, with History open or closed. While History shrank as readily as the tab, a 1000 × 760 window left the tab's details about 50 px (read off a screenshot); with `flex-shrink: 3`, 116 px, and History 155 px.

## Consequences for the plan

- §6, view 4 (Review): the panel also lists the recipe's versions, with who made each and what it changed, and goes back to any of them.
- §12: no decision changes.
