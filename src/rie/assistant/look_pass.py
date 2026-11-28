"""Claude-assisted Look Lab: generate rendered look variations from a plain-language description (plan §4.12, §5)."""

from __future__ import annotations

import hashlib
import sqlite3
import time
from typing import Any

from .. import catalog, locations, looklab
from ..config import Config
from . import AssistantError, bursts, prompts, runner, taste
from .cull_pass import _check_enabled


def look_cache_key(quick_hash: str, description: str, taste_text: str) -> str:
    digest = hashlib.sha256()
    digest.update(quick_hash.encode("utf-8"))
    digest.update(b"\0")
    digest.update(" ".join(description.strip().lower().split()).encode("utf-8"))
    digest.update(b"\0")
    digest.update(taste_text.strip().encode("utf-8"))
    return digest.hexdigest()


def _variations_still_cached(cfg: Config, variations: list[dict[str, Any]]) -> bool:
    if not variations:
        return False
    for item in variations:
        key = str(item.get("key") or "")
        if not key:
            return False
        try:
            looklab.variation_path(cfg, key)
        except Exception:
            return False
    return True


def propose_looks_from_description(
    conn: sqlite3.Connection,
    cfg: Config,
    image_id: int,
    description: str,
    *,
    force: bool = False,
    claude_cli: str = "claude",
    timeout: float = runner.DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Ask Claude to design 4 look variations matching `description` for `image_id` and render them in the cache."""
    desc = " ".join(description.strip().splitlines()).strip()
    if not desc:
        raise AssistantError("describe the look you want (e.g. 'soft, warm, slightly faded for baby portraits')")
    row = conn.execute(
        "SELECT i.id, i.folder_id, i.quick_hash, f.drive_uuid, f.path AS folder_path "
        "FROM images i JOIN folders f ON f.id = i.folder_id WHERE i.id = ?",
        (image_id,),
    ).fetchone()
    if row is None:
        raise AssistantError(f"no photo {image_id}")
    folder_id = int(row["folder_id"])
    _check_enabled(conn, cfg, folder_id)
    loc = locations.Location(row["drive_uuid"], row["folder_path"])
    if not locations.available(loc, cfg):
        raise AssistantError("the photo drive is not connected; look lab variations need the raw file")

    taste_text = taste.read_notes(cfg)
    c_key = look_cache_key(str(row["quick_hash"]), desc, taste_text)
    if not force:
        hit = bursts.cache_get(conn, "look", c_key, prompts.LOOK_VERSION)
        if hit is not None and _variations_still_cached(cfg, list(hit.get("variations") or [])):
            return {
                "image_id": image_id,
                "description": desc,
                "variations": hit["variations"],
                "cached": True,
                "run_id": None,
            }

    started = time.perf_counter()
    with catalog.transaction(conn):
        cur = conn.execute(
            "INSERT INTO claude_runs (folder_id, kind, prompt_version, state, chunks_total, items_total, started_at) "
            "VALUES (?, 'look', ?, 'running', 1, 1, ?)",
            (folder_id, prompts.LOOK_VERSION, catalog.now()),
        )
        run_id = int(cur.lastrowid or 0)

    res = runner.run_chunk(
        cfg,
        pass_kind="look",
        prompt=prompts.look_prompt(image_id, desc),
        prompt_version=prompts.LOOK_VERSION,
        folder_id=folder_id,
        run_id=run_id,
        item_ids=[image_id],
        cache_key=c_key,
        claude_cli=claude_cli,
        timeout=timeout,
    )
    stored = bursts.cache_get(conn, "look", c_key, prompts.LOOK_VERSION)
    state = "done" if (res.ok and stored is not None) else ("paused" if res.paused else "failed")
    error = res.error or (None if stored is not None else "Claude did not call propose_look_variations")
    with catalog.transaction(conn):
        conn.execute(
            "UPDATE claude_runs SET state = ?, model = ?, chunks_done = ?, items_done = ?, usage = ?, "
            "rate_limits = ?, cost_usd = ?, error = ?, finished_at = ? WHERE id = ?",
            (
                state,
                res.model,
                1 if state == "done" else 0,
                1 if state == "done" else 0,
                catalog.dumps(res.usage),
                catalog.dumps(res.rate_limits),
                round(res.cost_usd or 0.0, 6),
                error,
                catalog.now(),
                run_id,
            ),
        )
    if state != "done" or stored is None:
        raise AssistantError(error or "look variation generation failed")
    return {
        "image_id": image_id,
        "description": desc,
        "variations": stored["variations"],
        "cached": False,
        "run_id": run_id,
        "seconds": round(time.perf_counter() - started, 2),
    }
