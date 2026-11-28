"""Claude taste-note drafting pass: turns culling disagreements into pending `taste_proposals` (plan §4.11)."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable

from .. import catalog
from ..config import Config
from ..mcp.server import RieTools, ServerContext
from . import prompts, runner
from .cull_pass import PassSummary, _check_enabled

type Progress = Callable[[str, int, int], None]


def run_taste_pass(
    conn: sqlite3.Connection,
    cfg: Config,
    folder_id: int,
    *,
    progress: Progress | None = None,
    claude_cli: str = "claude",
    timeout: float = runner.DEFAULT_TIMEOUT,
) -> PassSummary:
    """Draft pending `taste.md` proposals from a folder's culling disagreements; skips Claude when there are none."""
    _check_enabled(conn, cfg, folder_id)
    started = time.perf_counter()
    disagreements = RieTools(ServerContext(cfg=cfg, folder_id=folder_id)).list_disagreements(folder_id)
    if progress is not None:
        progress("claude_taste", 0, len(disagreements))

    now = catalog.now()
    with catalog.transaction(conn):
        cur = conn.execute(
            "INSERT INTO claude_runs (folder_id, kind, prompt_version, state, chunks_total, items_total, started_at) "
            "VALUES (?, 'taste', ?, 'running', ?, ?, ?)",
            (folder_id, prompts.TASTE_VERSION, 1 if disagreements else 0, len(disagreements), now),
        )
        run_id = int(cur.lastrowid or 0)

    if not disagreements:
        with catalog.transaction(conn):
            conn.execute(
                "UPDATE claude_runs SET state = 'done', finished_at = ? WHERE id = ?",
                (catalog.now(), run_id),
            )
        return PassSummary(
            run_id=run_id,
            kind="taste",
            state="done",
            items_total=0,
            items_done=0,
            seconds=round(time.perf_counter() - started, 2),
            extra={"proposed": 0},
        )

    res = runner.run_chunk(
        cfg,
        pass_kind="taste",
        prompt=prompts.taste_prompt(),
        prompt_version=prompts.TASTE_VERSION,
        folder_id=folder_id,
        run_id=run_id,
        claude_cli=claude_cli,
        timeout=timeout,
    )
    proposed = int(conn.execute("SELECT COUNT(*) FROM taste_proposals WHERE run_id = ?", (run_id,)).fetchone()[0])
    state = "done" if res.ok else ("paused" if res.paused else "failed")
    with catalog.transaction(conn):
        conn.execute(
            "UPDATE claude_runs SET state = ?, model = ?, chunks_done = ?, items_done = ?, usage = ?, "
            "rate_limits = ?, cost_usd = ?, error = ?, finished_at = ? WHERE id = ?",
            (
                state,
                res.model,
                1 if res.ok else 0,
                len(disagreements) if res.ok else 0,
                catalog.dumps(res.usage),
                catalog.dumps(res.rate_limits),
                round(res.cost_usd or 0.0, 6),
                res.error,
                catalog.now(),
                run_id,
            ),
        )
    if progress is not None:
        progress("claude_taste", len(disagreements) if res.ok else 0, len(disagreements))
    return PassSummary(
        run_id=run_id,
        kind="taste",
        state=state,
        items_total=len(disagreements),
        items_done=len(disagreements) if res.ok else 0,
        chunks_done=1 if res.ok else 0,
        chunks_total=1,
        model=res.model,
        cost_usd=round(res.cost_usd or 0.0, 6),
        usage=runner.merge_usage({}, res.usage),
        rate_limits=res.rate_limits,
        seconds=round(time.perf_counter() - started, 2),
        error=res.error,
        extra={"proposed": proposed},
    )
