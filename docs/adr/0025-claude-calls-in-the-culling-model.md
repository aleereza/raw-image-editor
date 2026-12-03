# ADR 0025: Claude's burst calls in the personal culling model

- **Status:** accepted; not yet tried on the owner's own calls (no culled folder has Claude's burst calls); since ADR 0026, grouping a folder again keeps the calls on bursts whose frames are unchanged
- **Date:** 2026-11-29 (Phase 4)
- **Code:** `src/rie/cull/claude.py`, `src/rie/cull/model.py` (`FEATURES`, `weighs_claude`), `src/rie/cull/piles.py` (`with_claude`, `sort_folder`), `src/rie/api/claude_api.py` (the folder's Claude switch), `src/rie/api/app.py` (the culling view's Claude calls), `tests/test_cull.py`, `tests/test_assistant.py`

## Context

Plan §4.4 has the personal model combine the local scores and Claude's suggestion into the probability that the owner rejects a photo, §4.11 lists Claude's suggestion among the model's inputs, and §3.4 runs Claude's culling pass before the model sorts the three piles. Until now the model's 37 features were local measures only (ADRs 0009, 0010, 0018, 0019).

`rie claude cull` stores, for each burst Claude judged, the frame it picks, its ranking of the frames, the frames it would reject and a one-line reason (`burst_suggestions`, ADR 0022). The folder's sort then applies that call on top of the rules or the model: Claude's pick becomes a keep, and the frames Claude would reject and the burst's other keeps become rejects, all in the owner's call unless the app already rejects the frame on its own. Hard technical auto-rejects stay as they are.

Two things shape the change:

- **Missing calls are common.** The owner starts Claude's passes by hand for now (ADR 0022), so many folders have no Claude calls, and single shots never do. The model has to be at least as good on those photos as without the new features.
- **Counting twice.** A model that sees Claude's call has already weighed it. Applying the call again on top would undo what the model learned, for example that the owner rejects Claude's pick when its eyes are closed.

## Findings

- **No real data yet:** no folder culled so far has Claude's burst calls, so the tests use made-up folders.
- **Regrouping drops Claude's calls:** grouping a folder deletes and recreates its scenes and bursts, and `burst_suggestions` is deleted with its burst (`ON DELETE CASCADE` on `groups.id`). Every `rie open` groups the folder two or three times, and one regroup in a scratch catalog removed the folder's only Claude call. Running `rie claude cull` again takes the calls from `claude_cache` without asking Claude, as long as the frames, their face boxes and the taste notes are unchanged. ADR 0026 keeps the calls on bursts whose frames are unchanged.
- **Missing values on made-up folders** (`test_the_model_learns_claudes_call_and_is_as_good_without_it`, scikit-learn 1.9.1): in one culled folder without the pass, the owner keeps each burst's best-ranked frame; in one with it, Claude's pick. On a later folder without the pass, a model trained with Claude's features agrees with all of the owner's calls, and one trained without them with 96 %. To the second model, the calls that followed Claude look like noise in the ranking. On a later folder with the pass, the figures are 100 % and 71 %.

## Decision

### Features

Each frame of a burst Claude judged gets three features, 40 in all:

| Feature | Value |
|---|---|
| `claude_pick` | 1 for Claude's pick, 0 for the burst's other frames |
| `claude_rank` | the frame's place in Claude's ranking, 1 for the pick |
| `claude_reject` | 1 for a frame Claude would reject, 0 for the others |

- **Missing:** all three are missing (NaN) for a single shot, for a frame of a burst Claude has not judged (the pass did not run, or the burst changed when the folder was grouped again, ADR 0026), and for every photo of a folder whose Claude switch (`folders.claude`) is off. `claude_rank` is also missing for a frame Claude's ranking doesn't hold. Missing is not the same as "not picked": histogram gradient boosting learns where missing values go at each split, from the single shots and the folders without the pass.
- **The same values at training:** the sort adds the three features to each photo's features before the model predicts and stores them with the photo's suggestion. Done culling records those stored features as the training data, as for every other feature.

### Claude's call counts once

- **At training:** a version records whether its probability on the photos it was trained on changes when Claude's features are removed (`weighs_claude` in `cull_models.info`, and in the note Done culling shows). A version trained where no photo had Claude's call, or that never splits on it, does not weigh it.
- **In the sort (`piles.with_claude`):**
  - Without an active model, or with one that doesn't weigh Claude's call, the call applies as ADR 0022 has it.
  - With a model that weighs it, the call is already in the probability and is not applied again: it changes no decision, kind or probability. The reason adds Claude's view ("Claude picked it: …", "Claude would reject it (#3 is better): …", "Claude prefers #3: …"). Where Claude's call (a keep for its pick, a reject for the burst's other frames) points the other way from the app's call, the photo is the owner's call, as where the model and the rules disagree.
  - Either way, a hard technical auto-reject stays as it is.

### The folder's Claude switch

While a folder's switch is off, its sort leaves Claude's calls out (no features, no re-sort), and the culling view doesn't show them. Changing the switch sorts the folder again. The calls stay in the catalog, so turning the switch back on brings them back.

### Model versions

A version trained on the 37 features is set aside, as with ADRs 0010, 0018 and 0019: the rules sort until the next Done culling trains a new version, which isn't compared with the old one, and the old one can't be rolled back to (the API answers 409).

## Consequences

- **Stored versions:** every version in `cull_models` is set aside until the next Done culling.
- **Earlier outcomes:** folders culled before this change have no Claude features in their outcomes, even where the owner saw Claude's call in the sort, so they teach the model nothing about it.
- **Automatic piles:** with a model that weighs Claude's call, the call takes part in the probability that decides the piles, as plan §4.4 has it. With the default trust dial (only technical failures and duplicates automatic), Claude's pick and the frames the app would keep in a burst Claude judged stay the owner's call, as before, and the burst's other frames reach Auto-reject only as technical failures or duplicates the model is sure of. Once the owner switches expression to automatic, a pick the model is sure of can go to Auto-keep. Under ADR 0022, Claude's pick always stayed the owner's call.
- **A folder opened again** after Claude's pass keeps Claude's calls on the bursts whose frames are unchanged (ADR 0026). A burst that gained or lost a photo, or whose photo's file changed, loses its call until `rie claude cull` runs again, which needs no new answers from Claude while the frames, their face boxes and the taste notes are unchanged. Done culling records Claude's features only if they were there when the folder was last sorted.
- **Claude Code:** a burst call made interactively (`suggest_frames` through `rie mcp`) doesn't sort the folder again; it counts from the folder's next sort, as before.
- **Plan:** ADR 0009's "Claude's suggestion is not a feature yet (Phase 3)" no longer holds.
- **To measure:** how often the owner keeps Claude's pick (plan §4.4 targets 60 % of bursts) can now be read from the outcomes (`claude_pick` against the final call), and so can how much Claude's call adds to the model's agreement on the owner's folders.
