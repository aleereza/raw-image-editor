"""Claude's calls on bursts in culling: its pick, ranking and rejects as features of the personal model (ADR 0025).

`rie claude cull` stores, for each burst Claude judged, the frame it picks, its ranking of the frames, the frames it
would reject and a one-line reason (`burst_suggestions`, ADR 0022). When a folder is sorted, each frame of such a
burst gets three features from that call. A photo without one has them missing (NaN): a single shot, a frame of a
burst Claude has not judged (the pass did not run, or the burst changed when the folder was grouped again, ADR 0026),
and every photo of a folder whose Claude switch is off. The sort stores them with the photo's other features, so Done
culling trains on the values the sort used.

Claude's call counts once in a folder's sort (`piles.with_claude`): through the model's probability when the active
model weighs it, else as ADR 0022's re-sort.
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass

from .. import catalog

FEATURES = ("claude_pick", "claude_rank", "claude_reject")


@dataclass(frozen=True)
class BurstCall:
    """Claude's call on one burst."""

    best: int  # the image id of the frame Claude picks
    ranking: tuple[int, ...]  # image ids, Claude's pick first
    rejects: frozenset[int]  # image ids of the frames Claude would reject
    reason: str

    def says(self, image_id: int) -> str:
        """Claude's call on one frame: keep for its pick, reject for the burst's other frames."""
        return "keep" if image_id == self.best else "reject"

    def features(self, image_id: int) -> dict[str, float]:
        """The frame's features: whether Claude picks it, its place in Claude's ranking (1 for the pick; missing for a
        frame the ranking doesn't hold), and whether Claude would reject it."""
        return {
            "claude_pick": float(image_id == self.best),
            "claude_rank": float(self.ranking.index(image_id) + 1) if image_id in self.ranking else math.nan,
            "claude_reject": float(image_id in self.rejects),
        }

    def view(self, image_id: int, best_position: int) -> str:
        """Claude's call on one frame in words, for the reason of a suggestion that already weighs it."""
        if image_id == self.best:
            return f"Claude picked it: {self.reason}"
        if image_id in self.rejects:
            return f"Claude would reject it (#{best_position} is better): {self.reason}"
        return f"Claude prefers #{best_position}: {self.reason}"


def folder_calls(conn: sqlite3.Connection, folder_id: int) -> dict[int, BurstCall]:
    """Claude's calls on the folder's bursts, by burst id; none while the folder's Claude switch is off."""
    folder = conn.execute("SELECT claude FROM folders WHERE id = ?", (folder_id,)).fetchone()
    if folder is None or not folder["claude"]:
        return {}
    calls: dict[int, BurstCall] = {}
    for r in conn.execute(
        "SELECT burst_id, best_image_id, ranking, reject_ids, reason FROM burst_suggestions WHERE folder_id = ?",
        (folder_id,),
    ):
        best = int(r["best_image_id"])
        ranking = [int(i) for i in catalog.loads(r["ranking"], [])]
        calls[int(r["burst_id"])] = BurstCall(
            best=best,
            ranking=(best, *(i for i in ranking if i != best)),
            rejects=frozenset(int(i) for i in catalog.loads(r["reject_ids"], []) if int(i) != best),
            reason=str(r["reason"]),
        )
    return calls


def features(call: BurstCall | None, image_id: int) -> dict[str, float]:
    """Claude's features for one photo, missing where Claude has no call on its burst."""
    if call is None:
        return dict.fromkeys(FEATURES, math.nan)
    return call.features(image_id)
