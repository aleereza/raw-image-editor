"""FastAPI routes for Phase 4: what the app learned in the background and is ready to change (ADR 0028)."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Iterator
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel

from .. import learning

log = logging.getLogger(__name__)


class LearnedDecision(BaseModel):
    decision: learning.Decision


def learn(conn: sqlite3.Connection) -> int:
    """Let the learners look at the catalog after something changed; returns how many items wait for the owner.

    Learning never fails what triggered it (Done culling has already moved the rejects, an export has written its
    files): a failure is logged and the items stay as they were.
    """
    try:
        return len(learning.run(conn))
    except Exception:
        log.exception("learning failed")
        return learning.ready_count(conn)


def add_learning_routes(app: FastAPI, db: Callable[[], Iterator[sqlite3.Connection]]) -> None:
    @app.get("/api/learning")
    def get_learning(conn: sqlite3.Connection = Depends(db)) -> dict[str, Any]:
        return learning.overview(conn)

    @app.post("/api/learning/{item_id}")
    def decide(item_id: int, body: LearnedDecision, conn: sqlite3.Connection = Depends(db)) -> dict[str, Any]:
        try:
            item = learning.decide(conn, item_id, body.decision)
        except learning.UnknownItem as exc:
            raise HTTPException(404, str(exc)) from exc
        except learning.LearningError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"item": item, **learning.overview(conn)}
