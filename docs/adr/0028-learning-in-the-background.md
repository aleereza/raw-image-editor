# ADR 0028: Learning in the background, asking only when a change is ready

- **Status:** accepted; ADR 0029 adds the second learner, edit adjustments per kind of scene
- **Date:** 2026-12-02 (Phase 4)
- **Code:** `src/rie/learning.py`, `src/rie/catalog/migrations/0004_phase4.sql`, `src/rie/api/learning_api.py`, `src/rie/api/app.py` (start, status, Done culling, trust dial), `src/rie/api/review_api.py` (export), `src/rie/api/claude_api.py` (`/api/taste`), `src/rie/cull/actions.py` (`trust_agreement`), `src/rie/cull/piles.py` (`sort_open_folders`), `src/rie/cli.py` (`rie learn`, `rie export`), `web/src/taste/`, `web/src/lib/api.ts`, `web/src/App.svelte`, `web/src/components/DoneDialog.svelte`, `web/src/review/Review.svelte`, `tests/test_learning.py`

## Context

Plan §10's Phase 4, "Keep learning", widens the trust dial as each kind of decision earns it, suggests a look per scene, updates looks from repeated nudges and builds an editing style memory from the owner's changes. Its exit check is that over consecutive folders the share of photos decided automatically goes up and the override rate goes down. Plan §4.11 already says that most feedback comes from culling and reviewing as usual.

After Phase 3 the catalog held about one shoot's worth of data: two culled folders with 68 photos, 24 changes to edits and no saved look. The learners will have little to work with for a while. The owner decided not to do anything just to feed them: they keep culling and editing at their own pace, and the app learns in the background and says when it has enough data to adjust something.

Until now, the trust dial's proposals (ADR 0009: a kind on "suggest" whose suggestions matched the owner's final call on at least 95 % of at least 20 photos of the last three culled folders) showed only inside the Taste page's trust-dial card. Nothing pointed there, and a proposal the owner didn't want stayed on screen.

## Decision

- **No work for the learning:** every learner learns only from what the owner does anyway. That is culling decisions and burst picks, changes to edits and looks, all of which the catalog already records (`cull_outcomes`, `decision_log`, `overrides`, `recipe_history`).
- **Learners run by themselves:** `learning.run` runs after Done culling (once the personal model has retrained), after an export (the job in `rie serve` and `rie export`), after a change to the trust dial and when the server starts. It takes milliseconds, and a failure in it is logged without failing what triggered it.
- **Ready items:** a learner with enough data, whose change agrees with the owner's own calls, files an item in `learned` (migration 0004). The item has one sentence with the numbers behind it, the change it would make and a short action, such as "Decide closed eyes automatically". Nothing changes until the owner accepts it.
- **Answers:**
  - **Accept** applies the change.
  - **Not now** waits until the learner has seen more data; for the trust dial, that is another Done culling.
  - **Never** doesn't ask about the same thing again until the owner asks for it again ("Ask me now" under Your answers).
  - An item that no longer holds is withdrawn, and it comes back if it holds again.
- **Where it shows:**
  - The Taste link on the culling, folders and review pages carries a badge counting what waits (ready items and Claude's pending taste proposals), with a tooltip that says which.
  - Done culling's dialog says when something has become ready.
  - The Taste page lists the items first, under Ready for you, with Still learning (how far each learner is from asking) and Your answers.
  - Nothing pops up during culling or review. `rie learn` lists the same in the terminal.
- **The first learner is the trust dial,** with ADR 0009's rule unchanged. Its item replaces the proposal notice in the trust-dial card; the switches stay there for changing a kind by hand.
- **The personal culling model** keeps retraining after each Done culling, and a new version replaces the active one only when it agrees at least as well (ADR 0009). That isn't a knob, so it files no item.
- **Claude stays out of the background:** its passes stay manual (ADR 0022).
- **Next learners:** edit adjustments per kind of scene from the owner's changes to edits, looks per scene, looks updated from repeated nudges, and the pairwise burst ranker. Each will file items the same way.

## Consequences

- **Catalog:** the first run of this code moves the catalog to schema 4, so an older checkout can't open it afterwards.
- **On the owner's catalog** (read-only, 2026-12-02): nothing is ready. Over the two culled folders, the owner's final call matched the app's suggestion on 15 of 29 photos (52 %) for expression and moment, on 1 of 1 for closed eyes and on 2 of 2 for composition. Technical failures and duplicates are already automatic.
- **The badge** also counts Claude's pending taste proposals, as the Taste link's badge did before.
- **API:** `GET /api/learning` lists the ready items, the progress lines and the recent answers, and `POST /api/learning/{id}` takes `accept`, `later`, `never` or `again`. `/api/status` adds `learning_ready`, `/api/taste` adds `learning`, and Done culling's answer adds `learning.ready`.
