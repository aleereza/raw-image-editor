"""Claude editing pass: chunked review of kept, edited photos with bounded edits, re-render, and QA (plan §5)."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .. import catalog, locations, review
from ..agents import colorspace as cs
from ..agents import qa
from ..agents.context import Face
from ..config import Config
from . import AssistantError, bursts, prompts, runner, taste
from .cull_pass import PassSummary, _check_enabled

type Progress = Callable[[str, int, int], None]
type RerenderFn = Callable[[sqlite3.Connection, Config, int], Path]

DEFAULT_CHUNK_SIZE = 6
QA_EDGE = 1024


def _load_linear_render(path: Path, edge: int = QA_EDGE) -> np.ndarray:
    data = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if data is None:
        raise AssistantError(f"cannot read render {path}")
    rgb = cv2.cvtColor(data, cv2.COLOR_BGR2RGB)
    if max(rgb.shape[:2]) > edge:
        h, w = rgb.shape[:2]
        scale = edge / max(h, w)
        rgb = cv2.resize(rgb, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    return cs.decode_srgb(rgb)


def _trusted_faces(conn: sqlite3.Connection, image_id: int) -> list[Face]:
    rows = conn.execute(
        "SELECT box, score, blink_l, cut_off FROM faces WHERE image_id = ? ORDER BY idx",
        (image_id,),
    ).fetchall()
    out: list[Face] = []
    for r in rows:
        if r["blink_l"] is None:
            continue
        box = tuple(float(v) for v in catalog.loads(r["box"], [0.0, 0.0, 0.0, 0.0]))
        if len(box) != 4:
            continue
        out.append(
            Face(
                box=(box[0], box[1], box[2], box[3]),
                score=float(r["score"]),
                confirmed=True,
                cut_off=bool(r["cut_off"]),
            )
        )
    return out


def _post_claude_render_and_qa(
    conn: sqlite3.Connection,
    cfg: Config,
    image_id: int,
    *,
    rerender_fn: RerenderFn,
    qa_check: bool,
) -> list[dict[str, Any]]:
    """Re-render a photo Claude modified and run deterministic QA on the result."""
    after_path = rerender_fn(conn, cfg, image_id)
    if not qa_check:
        return []
    _version, recipe = review.load_recipe(conn, image_id)
    checks = qa.check(
        _load_linear_render(after_path),
        recipe.get("params", {}),
        _trusted_faces(conn, image_id),
        None,
        None,
    )
    serialized = [c.to_json() for c in checks]
    edit_row = conn.execute("SELECT reasons, review FROM edits WHERE image_id = ?", (image_id,)).fetchone()
    existing_reasons = [
        str(r) for r in catalog.loads(edit_row["reasons"] if edit_row else "[]", []) if not str(r).startswith("QA: ")
    ]
    qa_reasons = [f"QA: {c.message}" for c in checks if not c.ok]
    all_reasons = [*existing_reasons, *qa_reasons]
    needs_review = int(bool(edit_row["review"]) if edit_row else False or bool(qa_reasons))
    with catalog.transaction(conn):
        conn.execute(
            "UPDATE edits SET qa = ?, reasons = ?, review = ?, updated_at = ? WHERE image_id = ?",
            (catalog.dumps(serialized), catalog.dumps(all_reasons), needs_review, catalog.now(), image_id),
        )
    return serialized


def run_edit_pass(
    conn: sqlite3.Connection,
    cfg: Config,
    folder_id: int,
    *,
    image_ids: list[int] | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    force: bool = False,
    qa_check: bool = True,
    progress: Progress | None = None,
    claude_cli: str = "claude",
    rerender_fn: RerenderFn | None = None,
    timeout: float = runner.DEFAULT_TIMEOUT,
) -> PassSummary:
    """Run Claude's editing pass over kept, edited photos in resumable, cached chunks."""
    _check_enabled(conn, cfg, folder_id)
    if chunk_size < 1:
        raise AssistantError("chunk_size must be at least 1")
    row = conn.execute("SELECT drive_uuid, path FROM folders WHERE id = ?", (folder_id,)).fetchone()
    assert row is not None
    if rerender_fn is None:
        loc = locations.Location(row["drive_uuid"], row["path"])
        if not locations.available(loc, cfg):
            raise AssistantError(
                "the photo drive is not connected; Claude's editing pass needs it to re-render changes"
            )
    do_render: RerenderFn = rerender_fn or review.rerender

    started = time.perf_counter()
    taste_text = taste.read_notes(cfg)
    query = (
        "SELECT i.id, i.name, i.quick_hash, e.run_id FROM edits e JOIN images i ON i.id = e.image_id "
        "WHERE i.folder_id = ? AND i.state = 'present' ORDER BY i.capture_time, i.shutter_count, i.name"
    )
    edited_rows = conn.execute(query, (folder_id,)).fetchall()
    if image_ids is not None:
        wanted = set(image_ids)
        edited_rows = [r for r in edited_rows if int(r["id"]) in wanted]
    if not edited_rows:
        raise AssistantError("no edited photos in this folder; run `rie edit` first")

    total = len(edited_rows)
    source_tag = f"claude:{prompts.EDIT_VERSION}"

    def report(done: int) -> None:
        if progress is not None:
            progress("claude_edit", done, total)

    report(0)
    with catalog.transaction(conn):
        cur = conn.execute(
            "INSERT INTO claude_runs (folder_id, kind, prompt_version, state, items_total, started_at) "
            "VALUES (?, 'edit', ?, 'running', ?, ?)",
            (folder_id, prompts.EDIT_VERSION, total, catalog.now()),
        )
        run_id = int(cur.lastrowid or 0)

    cached_hits = 0
    todo: list[tuple[int, str, int]] = []  # (image_id, cache_key, pre_version)
    for r in edited_rows:
        pid = int(r["id"])
        version, recipe = review.load_recipe(conn, pid)
        c_key = bursts.edit_cache_key(str(r["quick_hash"]), recipe, taste_text)
        already_for_run = (
            r["run_id"] is not None
            and conn.execute(
                "SELECT 1 FROM proposals WHERE image_id = ? AND run_id = ? AND agent = ?",
                (pid, r["run_id"], source_tag),
            ).fetchone()
            is not None
        )
        cache_hit = None if force else bursts.cache_get(conn, "edit", c_key, prompts.EDIT_VERSION)
        if not force and (already_for_run or cache_hit is not None):
            cached_hits += 1
        else:
            todo.append((pid, c_key, version))

    chunks = [todo[i : i + chunk_size] for i in range(0, len(todo), chunk_size)]
    done_count = cached_hits
    adjusted_ids: list[int] = []
    render_errors: list[str] = []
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
        chunk_ids = [pid for pid, _, _ in chunk]
        seen_in_chunk: set[int] = set()

        def on_tool(
            name: str,
            payload: dict[str, Any],
            _seen: set[int] = seen_in_chunk,
            _base: int = done_count,
        ) -> None:
            if name.endswith("get_preview") and isinstance(payload.get("image_id"), int):
                _seen.add(int(payload["image_id"]))
                report(min(total, _base + len(_seen)))

        res = runner.run_chunk(
            cfg,
            pass_kind="edit",
            prompt=prompts.edit_prompt(),
            prompt_version=prompts.EDIT_VERSION,
            folder_id=folder_id,
            run_id=run_id,
            item_ids=chunk_ids,
            on_tool=on_tool,
            claude_cli=claude_cli,
            timeout=timeout,
        )
        model = res.model or model
        usage = runner.merge_usage(usage, res.usage)
        rate_limits.extend(res.rate_limits)
        if res.cost_usd is not None:
            cost_usd += res.cost_usd

        # Re-render and QA any photos in this chunk whose recipe changed (even if the chunk later paused).
        for pid, c_key, pre_version in chunk:
            post_version, _ = review.load_recipe(conn, pid)
            changed = post_version > pre_version
            if changed:
                adjusted_ids.append(pid)
                try:
                    _post_claude_render_and_qa(conn, cfg, pid, rerender_fn=do_render, qa_check=qa_check)
                except Exception as exc:
                    render_errors.append(f"photo {pid}: {exc}")
            if res.ok or changed:
                bursts.cache_put(
                    conn,
                    "edit",
                    c_key,
                    prompts.EDIT_VERSION,
                    {"image_id": pid, "changed": changed, "version": post_version},
                    run_id=run_id,
                )

        if res.ok:
            chunks_done += 1
            done_count += len(chunk)
        else:
            done_count += sum(1 for pid, _, pre_v in chunk if review.load_recipe(conn, pid)[0] > pre_v)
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

    return PassSummary(
        run_id=run_id,
        kind="edit",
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
        extra={"adjusted": len(adjusted_ids), "adjusted_ids": adjusted_ids, "render_errors": render_errors},
    )


def ab_summary(conn: sqlite3.Connection, folder_id: int) -> dict[str, Any]:
    """Compare owner override rates between Claude-adjusted edits and local-only edits in a folder (plan §10)."""
    edited = [
        int(r[0])
        for r in conn.execute(
            "SELECT e.image_id FROM edits e JOIN images i ON i.id = e.image_id "
            "WHERE i.folder_id = ? AND i.state = 'present'",
            (folder_id,),
        )
    ]
    if not edited:
        return {"edited": 0, "claude_adjusted": 0, "override_rate_claude": None, "override_rate_local": None}
    marks = ",".join("?" * len(edited))
    claude_ids = {
        int(r[0])
        for r in conn.execute(
            f"SELECT DISTINCT image_id FROM proposals WHERE image_id IN ({marks}) AND agent LIKE 'claude:%' "
            f"AND band = 'apply'",
            edited,
        )
    }
    overridden_ids = {
        int(r[0])
        for r in conn.execute(
            f"SELECT DISTINCT image_id FROM overrides WHERE image_id IN ({marks}) AND action NOT IN ('lock', 'unlock')",
            edited,
        )
    }
    local_ids = set(edited) - claude_ids
    return {
        "edited": len(edited),
        "claude_adjusted": len(claude_ids),
        "claude_overridden": len(claude_ids & overridden_ids),
        "local_only": len(local_ids),
        "local_overridden": len(local_ids & overridden_ids),
        "override_rate_claude": round(len(claude_ids & overridden_ids) / len(claude_ids), 3) if claude_ids else None,
        "override_rate_local": round(len(local_ids & overridden_ids) / len(local_ids), 3) if local_ids else None,
    }
