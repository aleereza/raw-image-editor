"""Persistence and caching helpers for Claude's burst suggestions and response cache (migration 0003)."""

from __future__ import annotations

import hashlib
import sqlite3
from typing import Any

from .. import catalog
from . import AssistantError, sheets


def cache_get(conn: sqlite3.Connection, kind: str, cache_key: str, prompt_version: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT response FROM claude_cache WHERE kind = ? AND cache_key = ? AND prompt_version = ?",
        (kind, cache_key, prompt_version),
    ).fetchone()
    if row is None:
        return None
    return catalog.loads(row["response"], None)


def cache_put(
    conn: sqlite3.Connection,
    kind: str,
    cache_key: str,
    prompt_version: str,
    response: dict[str, Any],
    *,
    run_id: int | None = None,
) -> None:
    with catalog.transaction(conn):
        conn.execute(
            "INSERT INTO claude_cache (kind, cache_key, prompt_version, response, run_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (kind, cache_key, prompt_version) DO UPDATE SET "
            "response = excluded.response, run_id = excluded.run_id, created_at = excluded.created_at",
            (kind, cache_key, prompt_version, catalog.dumps(response), run_id, catalog.now()),
        )


def edit_cache_key(quick_hash: str, recipe: dict[str, Any], taste_text: str) -> str:
    """Content key for Claude's edit pass: photo hash + recipe params + taste notes."""
    digest = hashlib.sha256()
    digest.update(quick_hash.encode("utf-8"))
    digest.update(b"\0")
    digest.update(catalog.dumps(recipe.get("params", {})).encode("utf-8"))
    digest.update(b"\0")
    digest.update(taste_text.strip().encode("utf-8"))
    return digest.hexdigest()


def cull_cache_key(sheet_key: str, taste_text: str) -> str:
    """Content key for Claude's culling pass: burst sheet hash + taste notes."""
    digest = hashlib.sha256()
    digest.update(sheet_key.encode("utf-8"))
    digest.update(b"\0")
    digest.update(taste_text.strip().encode("utf-8"))
    return digest.hexdigest()


def record_burst_suggestion(
    conn: sqlite3.Connection,
    burst_id: int,
    best: int,
    reason: str,
    *,
    ranking: list[int] | None = None,
    rejects: list[int] | None = None,
    source: str = "claude:cull@1",
    prompt_version: str = "cull@1",
    taste_text: str = "",
    run_id: int | None = None,
) -> dict[str, Any]:
    """Validate 1-based frame positions for `burst_id`, save to `burst_suggestions`, and cache the answer."""
    row = conn.execute("SELECT folder_id, kind FROM groups WHERE id = ?", (burst_id,)).fetchone()
    if row is None or row["kind"] != "burst":
        raise AssistantError(f"no burst {burst_id}")
    folder_id = int(row["folder_id"])
    frames = sheets.load_burst_frames(conn, burst_id)
    n = len(frames)
    if n < 2:
        raise AssistantError(f"burst {burst_id} has fewer than two present frames")
    if not 1 <= best <= n:
        raise AssistantError(f"best frame must be 1..{n}, got {best}")
    reason = " ".join(reason.strip().splitlines()).strip()
    if not reason:
        raise AssistantError("reason cannot be empty")
    by_pos = {f.position: f.image_id for f in frames}
    rank_pos: list[int] = [best]
    for p in ranking or []:
        if not 1 <= int(p) <= n:
            raise AssistantError(f"ranking frame must be 1..{n}, got {p}")
        if int(p) not in rank_pos:
            rank_pos.append(int(p))
    for p in range(1, n + 1):
        if p not in rank_pos:
            rank_pos.append(p)
    reject_pos: list[int] = []
    for p in rejects or []:
        ip = int(p)
        if not 1 <= ip <= n:
            raise AssistantError(f"reject frame must be 1..{n}, got {p}")
        if ip != best and ip not in reject_pos:
            reject_pos.append(ip)

    best_image_id = by_pos[best]
    rank_ids = [by_pos[p] for p in rank_pos]
    reject_ids = [by_pos[p] for p in reject_pos]
    sheet_key = sheets.burst_cache_key(frames)
    c_key = cull_cache_key(sheet_key, taste_text)
    now = catalog.now()

    with catalog.transaction(conn):
        conn.execute(
            "INSERT INTO burst_suggestions (burst_id, folder_id, best_image_id, ranking, reject_ids, reason, source, "
            "cache_key, run_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (burst_id) DO UPDATE SET best_image_id = excluded.best_image_id, ranking = excluded.ranking, "
            "reject_ids = excluded.reject_ids, reason = excluded.reason, source = excluded.source, "
            "cache_key = excluded.cache_key, run_id = excluded.run_id, created_at = excluded.created_at",
            (
                burst_id,
                folder_id,
                best_image_id,
                catalog.dumps(rank_ids),
                catalog.dumps(reject_ids),
                reason,
                source,
                c_key,
                run_id,
                now,
            ),
        )
    payload = {"best": best, "ranking": rank_pos, "rejects": reject_pos, "reason": reason}
    cache_put(conn, "cull", c_key, prompt_version, payload, run_id=run_id)
    return {
        "burst_id": burst_id,
        "best": best,
        "best_image_id": best_image_id,
        "ranking": rank_pos,
        "rejects": reject_pos,
        "reason": reason,
        "cache_key": c_key,
    }


def apply_cached_burst_suggestion(
    conn: sqlite3.Connection,
    burst_id: int,
    cached: dict[str, Any],
    *,
    source: str,
    prompt_version: str,
    taste_text: str,
    run_id: int | None = None,
) -> dict[str, Any]:
    """Populate `burst_suggestions` from a cached `claude_cache` payload."""
    return record_burst_suggestion(
        conn,
        burst_id,
        int(cached["best"]),
        str(cached["reason"]),
        ranking=[int(p) for p in cached.get("ranking") or []],
        rejects=[int(p) for p in cached.get("rejects") or []],
        source=source,
        prompt_version=prompt_version,
        taste_text=taste_text,
        run_id=run_id,
    )


def folder_burst_suggestions(conn: sqlite3.Connection, folder_id: int) -> dict[int, dict[str, Any]]:
    """Map burst_id -> stored Claude suggestion for a folder."""
    rows = conn.execute(
        "SELECT burst_id, best_image_id, ranking, reject_ids, reason, source, created_at "
        "FROM burst_suggestions WHERE folder_id = ?",
        (folder_id,),
    ).fetchall()
    return {
        int(r["burst_id"]): {
            "burst_id": int(r["burst_id"]),
            "best_image_id": int(r["best_image_id"]),
            "ranking": catalog.loads(r["ranking"], []),
            "reject_ids": catalog.loads(r["reject_ids"], []),
            "reason": str(r["reason"]),
            "source": str(r["source"]),
            "created_at": str(r["created_at"]),
        }
        for r in rows
    }
