# ADR 0029: Edit adjustments per kind of scene, learned from exported photos

- **Status:** accepted
- **Date:** 2026-12-02 (Phase 4)
- **Code:** `src/rie/learning.py` (`edit_learner`, `kind_of`, `preference`, `exported`, `adjustments`), `src/rie/edit.py` (`adjust`, `compose`, `edit_folder`), `src/rie/cli.py` (`rie learn`), `web/src/taste/`, `web/src/review/groups.ts`, `tests/test_learning.py`

## Context

Plan §4.11 builds the owner's editing taste in three steps. The first is per-scene biases, such as "+0.2 EV on indoor portraits". ADR 0028 has the learners run in the background and ask on the Taste page once one is ready.

The catalog keeps every version of a photo's recipe: the edit run's (source `edit-run:N`), the owner's (`human:review`), and those imported from the owner's RawTherapee sidecars (`human:rawtherapee` in the provenance). Each export records the recipe version it used. So for every exported photo, the catalog shows how far the owner moved a value by hand from what the agents gave, undos included, without a separate log.

**On the owner's catalog** (read-only, 2026-12-02): 63 photos are exported, 62 of them flash photos of people from two folders. On none of them did the owner move the exposure or the warmth by hand; the changes in review so far are straightening.

## Decision

- **Kinds of scene:**
  - **Light:** flash (the EXIF flash fired); low light (no flash, under EV 10 at ISO 100 from the shutter, the aperture and the ISO: indoors and dusk); or daylight (EV 10 or more).
  - **People:** whether the photo has a face the agents trust (a weight of at least 0.25, as the exposure and white-balance agents use).
  - That makes six kinds, named in words such as "low-light photos of people". A photo without the shutter, the aperture or the ISO has no kind. Nothing about who the people are is used.
- **Values:** exposure in EV, and warmth in mired of the white balance's temperature, warmer above zero. These are the two values the review page nudges (`[` `]` and `,` `.`), and one nudge (0.15 EV or 10 mired) is the learner's step.
- **What the owner moved:**
  - For each exported photo, the learner compares the recipe of its latest export with the last edit run's recipe before that export. A value the owner set by hand (provenance `human:…`) gives the difference; a value not set by hand counts as accepted, so its difference is zero.
  - An adjustment the edit run had already applied counts as part of what the owner wants, so accepting it doesn't make it shrink.
  - A white balance left as shot has no temperature and doesn't count.
- **When it asks:**
  - At least 12 exported photos of a kind, from at least two folders.
  - The median of what the owner moved is at least one nudge.
  - At least two thirds of those photos moved that way by at least half a nudge.
  - The value it offers is the median, rounded to 0.05 EV or 1 mired. While an adjustment is in use, a new value is offered only when it differs from it by at least one nudge.
- **Accepting:**
  - Future edit runs (`rie edit`, Edit again on the review page) add the value to the agents' exposure, or warm the white balance by it, for photos of that kind. That happens after harmonization, and before noise reduction (which follows the exposure) and QA.
  - A value the owner locked (decision 5) or a white balance left as shot stays as it is.
  - The value's provenance says "learned from your edits", with the value and the item.
  - Photos already edited don't change until they are edited again.
- **A new value** replaces the one in use when the owner accepts it.
- **Turn off,** under In use in your edits on the Taste page, leaves the adjustment out of future edits. Like Not now, the learner then waits until more photos are exported before asking again.
- **The learner has seen more data** once more photos have been exported.

## Consequences

- The review page's edit panel names the source of an adjusted value "learned from your edits".
- `rie learn` lists the adjustments in use.
- **Limits:**
  - When the owner keeps undoing an adjustment, the learner doesn't offer to turn it off; the owner turns it off.
  - Only exposure and warmth are learned. Tint, contrast, saturation and looks are left to later learners: looks per scene, and updates to looks.
  - Kinds use only the light and the people, not the lens or the subject's distance.
- **Thresholds:** the 12 photos, two folders, two thirds, one nudge and EV 10 are starting values. As ADR 0027 has it, real-shoot evidence changes them, recorded in an ADR.
