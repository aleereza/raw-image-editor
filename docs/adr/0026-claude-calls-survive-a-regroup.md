# ADR 0026: Claude's burst calls survive a regroup

- **Status:** accepted
- **Date:** 2026-11-29 (Phase 4)
- **Code:** `src/rie/analysis/folder.py` (`run_grouping`, `_claude_calls`, `_keep_claude_calls`), `src/rie/cull/claude.py`, `tests/test_assistant.py`

## Context

Claude's calls on bursts (`burst_suggestions`, ADR 0022) belong to a burst in `groups` and are deleted with it (`ON DELETE CASCADE` on `groups.id`). Grouping a folder deletes and recreates its scenes and bursts, and every `rie open` groups the folder two or three times: after the scan, after the previews and after the analysis. So opening a folder again dropped every call Claude had made on it, and with them the three Claude features of the personal culling model (ADR 0025), until `rie claude cull` ran again. That run takes the calls from `claude_cache` without asking Claude, but only while the frames, their face boxes and the taste notes are unchanged.

## Decision

- **A call stays with the same frames:** `run_grouping` reads the folder's calls inside its transaction, before it deletes the groups. After it creates the new bursts, it attaches each call, with every column as it was (the pick, the ranking, the rejects, the reason, the source and the run), to the new burst whose frames are exactly the frames the call ranked. A call's ranking holds every frame its burst had, so the frames identify the burst.
- **A stale call stays deleted:** a call whose frames no new burst has, because a photo joined or left the burst or went to the trash, judged other frames. So did a call on a burst one of whose photos the scan read again after the call (`images.scanned_at` later than the call's `created_at`): the scan does that only for a file whose content changed under the same name, and it throws away that photo's analysis too.
- **The cascade stays:** deleting a burst in any other way still deletes its call (migration 0003).

## Tests

`test_grouping_a_folder_again_keeps_claudes_calls` checks that two calls survive two regroups with every column unchanged, and that the sort still gets the three Claude features. `test_grouping_a_folder_again_drops_claudes_calls_on_bursts_that_changed` checks that the calls go when a photo joins a burst, a photo goes to the trash or a photo's file changes, while an unchanged burst keeps its call. Both fail on the old code, and the second also fails without the rule for changed files.

## Consequences

- Opening a folder again keeps Claude's calls on every burst whose frames are unchanged, so the sort, the culling view and the model's Claude features keep them without another `rie claude cull`.
- A burst that gained or lost a photo, or whose photo's file changed, loses its call until `rie claude cull` runs again.
- **After Done culling:** Done culling moves the rejects to the trash, so most bursts Claude judged lose frames, and a folder opened again afterwards loses the calls on almost all of them. `rie claude taste` and the MCP tool `list_disagreements` read the calls, so they find fewer disagreements on such a folder. This is no regression, since before this change every regroup dropped every call. Keeping the calls past Done culling is possible later work.
