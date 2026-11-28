"""Claude culling pass: chunked burst-sheet evaluation with caching, pause/resume, and re-sorting (plan §4.4, §5)."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .. import catalog
from ..config import Config
from ..cull import piles
from . import AssistantError, bursts, prompts, runner, sheets, taste

type Progress = Callable[[str, int, int], None]

DEFAULT_CHUNK_SIZE = 8


@dataclass
class PassSummary:
    run_id: int
    kind: str
    state: str  # done, paused, failed
    items_total: int = 0
    items_done: int = 0
    cached_hits: int = 0
    chunks_done: int = 0
    chunks_total: int = 0
    model: str | None = None
    cost_usd: float = 0.0
    usage: dict[str, int] = field(default_factory=dict)
    rate_limits: list[dict[str, Any]] = field(default_factory=list)
    seconds: float = 0.0
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _check_enabled(conn: sqlite3.Connection, cfg: Config, folder_id: int) -> None:
    if not cfg.claude.enabled:
        raise AssistantError("Claude passes are turned off in config.toml ([claude] enabled = false)")
    row = conn.execute("SELECT claude FROM folders WHERE id = ?", (folder_id,)).fetchone()
    if row is None:
        raise AssistantError(f"no folder {folder_id} in the catalog")
    if not int(row["claude"]):
        raise AssistantError(f"Claude passes are turned off for folder {folder_id}")


def run_cull_pass(
    conn: sqlite3.Connection,
    cfg: Config,
    folder_id: int,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    force: bool = False,
    progress: Progress | None = None,
    claude_cli: str = "claude",
    timeout: float = runner.DEFAULT_TIMEOUT,
) -> PassSummary:
    """Run Claude's culling pass across a folder's bursts in resumable, cached chunks."""
    _check_enabled(conn, cfg, folder_id)
    if chunk_size < 1:
        raise AssistantError("chunk_size must be at least 1")
    started = time.perf_counter()
    taste_text = taste.read_notes(cfg)
    all_bursts = sheets.folder_bursts(conn, folder_id)
    total = len(all_bursts)

    def report(done: int) -> None:
        if progress is not None:
            progress("claude_cull", done, total)

    report(0)
    now = catalog.now()
    with catalog.transaction(conn):
        cur = conn.execute(
            "INSERT INTO claude_runs (folder_id, kind, prompt_version, state, items_total, started_at) "
            "VALUES (?, 'cull', ?, 'running', ?, ?)",
            (folder_id, prompts.CULL_VERSION, total, now),
        )
        run_id = int(cur.lastrowid or 0)

    cached_hits = 0
    todo: list[int] = []
    for b in all_bursts:
        c_key = bursts.cull_cache_key(str(b["cache_key"]), taste_text)
        hit = None if force else bursts.cache_get(conn, "cull", c_key, prompts.CULL_VERSION)
        if hit is not None:
            bursts.apply_cached_burst_suggestion(
                conn,
                int(b["burst_id"]),
                hit,
                source=f"claude:{prompts.CULL_VERSION}",
                prompt_version=prompts.CULL_VERSION,
                taste_text=taste_text,
                run_id=run_id,
            )
            cached_hits += 1
        else:
            todo.append(int(b["burst_id"]))

    chunks = [todo[i : i + chunk_size] for i in range(0, len(todo), chunk_size)]
    done_count = cached_hits
    report(done_count)

    state = "done"
    model: str | None = None
    usage: dict[str, int] = {}
    rate_limits: list[dict[str, Any]] = []
    cost_usd = 0.0
    chunks_done = 0
    error: str | None = None

    with catalog.transaction(conn):
        conn.execute(
            "UPDATE claude_runs SET chunks_total = ?, items_done = ?, cached_hits = ? WHERE id = ?",
            (len(chunks), done_count, cached_hits, run_id),
        )

    for chunk in chunks:
        seen_in_chunk: set[int] = set()

        def on_tool(
            name: str,
            payload: dict[str, Any],
            _seen: set[int] = seen_in_chunk,
            _base: int = done_count,
        ) -> None:
            if name.endswith("suggest_frames") and isinstance(payload.get("burst_id"), int):
                _seen.add(int(payload["burst_id"]))
                report(_base + len(_seen))

        res = runner.run_chunk(
            cfg,
            pass_kind="cull",
            prompt=prompts.cull_prompt(),
            prompt_version=prompts.CULL_VERSION,
            folder_id=folder_id,
            run_id=run_id,
            item_ids=chunk,
            on_tool=on_tool,
            claude_cli=claude_cli,
            timeout=timeout,
        )
        model = res.model or model
        usage = runner.merge_usage(usage, res.usage)
        rate_limits.extend(res.rate_limits)
        if res.cost_usd is not None:
            cost_usd += res.cost_usd

        # Count how many bursts of this chunk actually landed in burst_suggestions.
        marks = ",".join("?" * len(chunk))
        recorded = int(
            conn.execute(
                f"SELECT COUNT(*) FROM burst_suggestions WHERE burst_id IN ({marks}) AND run_id = ?",
                [*chunk, run_id],
            ).fetchone()[0]
        )
        done_count += recorded
        if res.ok:
            chunks_done += 1
        else:
            error = res.error
            state = "paused" if res.paused else "failed"
            with catalog.transaction(conn):
                conn.execute(
                    "UPDATE claude_runs SET state = ?, model = ?, chunks_done = ?, items_done = ?, "
                    "usage = ?, rate_limits = ?, cost_usd = ?, error = ?, finished_at = ? WHERE id = ?",
                    (
                        state,
                        model,
                        chunks_done,
                        done_count,
                        catalog.dumps(usage),
                        catalog.dumps(rate_limits),
                        round(cost_usd, 6),
                        error,
                        catalog.now(),
                        run_id,
                    ),
                )
            break

        with catalog.transaction(conn):
            conn.execute(
                "UPDATE claude_runs SET model = ?, chunks_done = ?, items_done = ?, usage = ?, "
                "rate_limits = ?, cost_usd = ? WHERE id = ?",
                (
                    model,
                    chunks_done,
                    done_count,
                    catalog.dumps(usage),
                    catalog.dumps(rate_limits),
                    round(cost_usd, 6),
                    run_id,
                ),
            )
        report(done_count)

    if state == "done":
        with catalog.transaction(conn):
            conn.execute(
                "UPDATE claude_runs SET state = 'done', model = ?, chunks_done = ?, items_done = ?, "
                "cached_hits = ?, usage = ?, rate_limits = ?, cost_usd = ?, finished_at = ? WHERE id = ?",
                (
                    model,
                    chunks_done,
                    done_count,
                    cached_hits,
                    catalog.dumps(usage),
                    catalog.dumps(rate_limits),
                    round(cost_usd, 6),
                    catalog.now(),
                    run_id,
                ),
            )

    if done_count > 0:
        piles.sort_folder(conn, folder_id)

    return PassSummary(
        run_id=run_id,
        kind="cull",
        state=state,
        items_total=total,
        items_done=done_count,
        cached_hits=cached_hits,
        chunks_done=chunks_done,
        chunks_total=len(chunks),
        model=model,
        cost_usd=round(cost_usd, 6),
        usage=usage,
        rate_limits=rate_limits,
        seconds=round(time.perf_counter() - started, 2),
        error=error,
    )
