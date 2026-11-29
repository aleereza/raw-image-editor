# ADR 0023: The review page's edit panel: seven tabs beside the photo

- **Status:** accepted; since ADR 0024 the panel lists the recipe's history, its message has a fixed slot, and every action waits for a nudge made before it
- **Date:** 2026-11-28 (after Phase 3)
- **Code:** `web/src/review/` (`Review.svelte`, `EditPanel.svelte`, `groups.ts`, `ReviewHelp.svelte`, `api.ts`), `src/rie/review.py` (`SHOWN_EVIDENCE`, `base_profile`), `src/rie/agents/baseline.py` (`lens_name`), `tests/test_review_api.py`, `tests/test_agents.py`

## Context

The review page of ADR 0015 showed a chip per agent under the photo, in a block that could take 38 % of the middle column's height, and an action panel on the right whose group buttons (`A`, `R`, `L`, `S`) acted on the chip clicked last. The owner raised two problems (2026-11-28):

- The block under the photo took its height. Most photos are 3:2 landscapes on a 16:9 screen, so their height limits them, and they shrank in both directions.
- The chips both explained the edit and chose the group the buttons acted on, and that group changed on its own: a nudge switched it, moving to another photo jumped it to the group with a suggestion or a flag, and `A` applied another group's suggestion when the chosen group had none. The only sign was the panel's small heading. `R` resets and locks, so pressing it on the wrong group is a real mistake.

The owner asked for the chips to move to the right, collapsible, and for tabs at the top of the right panel to move between the groups, the buttons depending on the tab instead of the chips; and for seven tabs, one per recipe group, rather than the five with an agent, so that the panel is complete. In the discussion before building it, the chips turned out to be the agents' verdicts on the current recipe rather than a history (the history is `recipe_history`, which the page does not list), so each verdict went into its group's tab, and the whole panel, not a log, can be hidden.

## Decision

### Layout

- The photo takes the whole middle column. The panel beside it (320 px wide, where the action panel was 240 px) holds, from the top: the photo's name, scene, look and recipe version; why it needs a look, each reason naming its tab and opening it when clicked (QA's findings are about the whole photo); the seven tabs; the open tab's details; the group's buttons; and the photo's buttons (zoom, look lab, RawTherapee, undo, seen).
- `Hide` folds the panel away and a `Panel` button in the top bar brings it back; the browser remembers which, as it does for the culling page's action panel. While it is hidden, the keys still work and their messages show on the photo for a few seconds.
- Under 900 px the panel goes under the photo, at most 45 % of the window's height, and scrolls as a whole.

### Seven tabs

- White balance, Exposure, Tone, Colour, Straighten, Lens and Noise: the recipe's groups `white_balance`, `exposure`, `tone`, `color`, `geometry`, `lens` and `detail`, opened with a click or `1`–`7`.
- A tab shows the group's values, who set them (an agent, the look, Claude, QA, the owner in the review, the owner's RawTherapee sidecar) and whether they are locked; the agent's verdict (band, confidence, reason and flags); what `A` would apply, said according to the band (a suggestion routing held back, or the agent's own value when the recipe has changed since); and Claude's change to that group (what it asked for, what it gave, and why). A Claude change to several groups shows in each of them.
- Tone has no agent: the look sets its curve, mode and contrast, and Claude's polish may change the contrast. The tab draws the curve.
- Lens has no per-photo values today: the base profile applies lensfun's corrections. The tab shows the lens and what lensfun has data for, from the noise agent's evidence, and any lens values a recipe does hold.
- Noise shows the noise agent's noise reduction with the ISO and the effective ISO it was chosen for.
- Marks on the tabs say where to look: red when the agent was unsure and left the group as shot, amber when it applied the group halfway or flagged it, blue when the owner set it or it is locked, and a `C` when Claude changed it. Only these exceptions are marked, so a confident edit leaves its tab plain.

### The buttons act on the open tab

- The open tab stays when another photo is selected, and the browser remembers it.
- `A`, `R`, `L` and `S` act only on the open tab. `A` with nothing to apply there says which tab has a suggestion instead of applying it. The nudge keys work from any tab and open their own, so the tab always shows what was just changed.
- The buttons stay in the same places on every tab and are disabled where they do nothing, as in the culling page's action panel: no reset for tone, lens and noise (`review.reset` knows no as-shot values for them), nothing for lens (`review.change` does not take the group), and no apply to scene for a photo outside a scene or for an empty group that cannot be reset.

### API

- Each proposal carries `facts`, the evidence keys the panel shows (`review.SHOWN_EVIDENCE`: `iso`, `effective_iso`, `lens`, `lensfun`), and each edit its recipe's `base_profile`. A lens exiftool does not name (`Unknown (<lens ID>)`) gets the name the noise agent knows (`baseline.lens_name`, also used by `lens_corrections`). Recipes, routing and the owner's actions do not change.

### Measured

The photo's size on screen before and after, on six made-up photos (synthetic 1536 × 1024 and 1024 × 1536 previews in a scratch catalog) in headless Chromium:

| Window | 3:2 landscape | 2:3 portrait |
|---|---|---|
| 1920 × 1080 | 1167 × 778 → 1420 × 947 (+48 % area) | 541 × 812 → 690 × 1035 (+63 %) |
| 1366 × 768 | 699 × 466 → 866 × 577 (+53 %) | 333 × 500 → 482 × 723 (+109 %) |
| 1024 × 768 | 604 × 403 → 524 × 349 (−25 %) | 300 × 450 → 458 × 687 (+133 %) |

The old block's height depended on the photo's chips and reasons; these photos had four or five chips and up to two reasons, under the cap. In a narrow window a landscape photo is limited by the column's width, which the wider panel takes; `Hide` gives it back.

## Consequences for the plan

- §6, view 4 (Review): instead of a chip per changed parameter, a tab per recipe group in a panel beside the photo carries the agent's reason and confidence, Claude's change and the owner's actions; the keyboard gains `1`–`7` for the tabs.
- §12: no decision changes.
