"""FastAPI routes for Phase 3: Claude passes, per-folder toggle, taste notes, and the Taste page (/taste.html)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel

from .. import catalog, learning
from ..assistant import AssistantError, cull_pass, edit_pass, taste, taste_pass
from ..config import Config
from ..cull import actions, piles
from .jobs import JobRunner


class FolderClaudeRequest(BaseModel):
    enabled: bool


class ClaudePassRequest(BaseModel):
    force: bool = False
    chunk_size: int | None = None


class TasteNotesRequest(BaseModel):
    text: str


class TasteNoteAppendRequest(BaseModel):
    text: str
    section: str | None = None


class TasteProposalDecisionRequest(BaseModel):
    action: str  # approve | dismiss
    text: str | None = None
    section: str | None = None


def _run_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "folder_id": row["folder_id"],
        "kind": str(row["kind"]),
        "prompt_version": str(row["prompt_version"]),
        "model": row["model"],
        "state": str(row["state"]),
        "chunks_done": int(row["chunks_done"]),
        "chunks_total": int(row["chunks_total"]),
        "items_done": int(row["items_done"]),
        "items_total": int(row["items_total"]),
        "cached_hits": int(row["cached_hits"]),
        "usage": catalog.loads(row["usage"], {}),
        "rate_limits": catalog.loads(row["rate_limits"], []),
        "cost_usd": row["cost_usd"],
        "error": row["error"],
        "started_at": str(row["started_at"]),
        "finished_at": row["finished_at"],
    }


def latest_folder_runs(conn: sqlite3.Connection, folder_id: int) -> dict[str, dict[str, Any]]:
    """Latest Claude run per pass kind (`cull`, `edit`, `taste`) for a folder."""
    out: dict[str, dict[str, Any]] = {}
    for kind in ("cull", "edit", "taste"):
        row = conn.execute(
            "SELECT * FROM claude_runs WHERE folder_id = ? AND kind = ? ORDER BY id DESC LIMIT 1",
            (folder_id, kind),
        ).fetchone()
        if row is not None:
            out[kind] = _run_dict(row)
    return out


def add_claude_routes(
    app: FastAPI,
    cfg: Config,
    db: Callable[[], Iterator[sqlite3.Connection]],
    runner: JobRunner | None,
) -> None:
    def folder_row(conn: sqlite3.Connection, folder_id: int) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM folders WHERE id = ?", (folder_id,)).fetchone()
        if row is None:
            raise HTTPException(404, f"no folder {folder_id}")
        return row

    def needs_runner() -> JobRunner:
        if runner is None:
            raise HTTPException(503, "background jobs are off")
        return runner

    @app.patch("/api/folders/{folder_id}/claude")
    def set_folder_claude(
        folder_id: int, body: FolderClaudeRequest, conn: sqlite3.Connection = Depends(db)
    ) -> dict[str, Any]:
        folder_row(conn, folder_id)
        with catalog.transaction(conn):
            conn.execute("UPDATE folders SET claude = ? WHERE id = ?", (int(body.enabled), folder_id))
        piles.sort_folder(conn, folder_id)  # Claude's calls count in a folder's sort only while it allows Claude
        return {"folder_id": folder_id, "claude": body.enabled}

    @app.post("/api/folders/{folder_id}/claude/cull")
    def start_claude_cull(
        folder_id: int, body: ClaudePassRequest, conn: sqlite3.Connection = Depends(db)
    ) -> dict[str, Any]:
        folder = folder_row(conn, folder_id)
        if not cfg.claude.enabled:
            raise HTTPException(409, "Claude passes are turned off in config.toml")
        if not int(folder["claude"]):
            raise HTTPException(409, "Claude passes are turned off for this folder")
        jobs = needs_runner()
        chunk_size = body.chunk_size or cull_pass.DEFAULT_CHUNK_SIZE

        def task(job_conn: sqlite3.Connection, progress: Callable[[str, int, int], None]) -> str:
            summary = cull_pass.run_cull_pass(
                job_conn, cfg, folder_id, chunk_size=chunk_size, force=body.force, progress=progress
            )
            if summary.state == "failed":
                raise AssistantError(summary.error or "Claude culling pass failed")
            if summary.state == "paused":
                return (
                    f"Claude culling paused at {summary.items_done}/{summary.items_total} bursts "
                    f"({summary.error or 'rate limit'}); run again to resume"
                )
            return (
                f"Claude suggested frames for {summary.items_done}/{summary.items_total} bursts "
                f"({summary.cached_hits} cached)"
            )

        return jobs.submit_task("claude_cull", folder_id, f"Claude cull {folder['name']}", task).to_json()

    @app.post("/api/folders/{folder_id}/claude/edit")
    def start_claude_edit(
        folder_id: int, body: ClaudePassRequest, conn: sqlite3.Connection = Depends(db)
    ) -> dict[str, Any]:
        folder = folder_row(conn, folder_id)
        if not cfg.claude.enabled:
            raise HTTPException(409, "Claude passes are turned off in config.toml")
        if not int(folder["claude"]):
            raise HTTPException(409, "Claude passes are turned off for this folder")
        jobs = needs_runner()
        chunk_size = body.chunk_size or edit_pass.DEFAULT_CHUNK_SIZE

        def task(job_conn: sqlite3.Connection, progress: Callable[[str, int, int], None]) -> str:
            summary = edit_pass.run_edit_pass(
                job_conn, cfg, folder_id, chunk_size=chunk_size, force=body.force, progress=progress
            )
            if summary.state == "failed":
                raise AssistantError(summary.error or "Claude editing pass failed")
            adjusted = int(summary.extra.get("adjusted", 0))
            if summary.state == "paused":
                return (
                    f"Claude editing paused at {summary.items_done}/{summary.items_total} photos "
                    f"({adjusted} adjusted); run again to resume"
                )
            return (
                f"Claude reviewed {summary.items_done}/{summary.items_total} photos "
                f"({adjusted} adjusted, {summary.cached_hits} cached)"
            )

        return jobs.submit_task("claude_edit", folder_id, f"Claude edit {folder['name']}", task).to_json()

    @app.post("/api/folders/{folder_id}/claude/taste")
    def start_claude_taste(folder_id: int, conn: sqlite3.Connection = Depends(db)) -> dict[str, Any]:
        folder = folder_row(conn, folder_id)
        if not cfg.claude.enabled:
            raise HTTPException(409, "Claude passes are turned off in config.toml")
        if not int(folder["claude"]):
            raise HTTPException(409, "Claude passes are turned off for this folder")
        jobs = needs_runner()

        def task(job_conn: sqlite3.Connection, progress: Callable[[str, int, int], None]) -> str:
            summary = taste_pass.run_taste_pass(job_conn, cfg, folder_id, progress=progress)
            if summary.state == "failed":
                raise AssistantError(summary.error or "Claude taste pass failed")
            proposed = int(summary.extra.get("proposed", 0))
            if summary.items_total == 0:
                return "no disagreements found in this folder"
            return f"Claude proposed {proposed} taste note(s) from {summary.items_total} disagreement(s)"

        return jobs.submit_task("claude_taste", folder_id, f"Claude taste {folder['name']}", task).to_json()

    @app.get("/api/taste")
    def get_taste(conn: sqlite3.Connection = Depends(db)) -> dict[str, Any]:
        models = [
            dict(r)
            for r in conn.execute(
                "SELECT id, created_at, n_train, agreement, baseline, active FROM cull_models ORDER BY id DESC"
            )
        ]
        folder_rows = conn.execute(
            "SELECT id, name, culled_at, claude FROM folders ORDER BY COALESCE(culled_at, opened_at) DESC"
        ).fetchall()
        folder_stats = []
        for f in folder_rows:
            fid = int(f["id"])
            m = actions.metrics(conn, fid) if f["culled_at"] else None
            ab = edit_pass.ab_summary(conn, fid)
            folder_stats.append(
                {
                    "id": fid,
                    "name": str(f["name"]),
                    "culled_at": f["culled_at"],
                    "claude": bool(f["claude"]),
                    "metrics": (
                        {
                            "photos": m.photos,
                            "automatic": m.automatic,
                            "changed": m.changed,
                            "share_automatic": m.share_automatic,
                            "change_rate": m.change_rate,
                            "minutes": m.minutes,
                            "agreement": {k: {"agreed": a, "total": t} for k, (a, t) in m.agreement.items()},
                        }
                        if m is not None
                        else None
                    ),
                    "ab": ab,
                }
            )
        runs = [_run_dict(r) for r in conn.execute("SELECT * FROM claude_runs ORDER BY id DESC LIMIT 30").fetchall()]
        return {
            "notes": taste.read_notes(cfg),
            "path": str(taste.taste_path(cfg).name),
            "proposals": taste.list_proposals(conn, status=None),
            "trust": {
                "modes": piles.trust_modes(conn),
                "proposals": actions.trust_proposals(conn),
                "models": models,
            },
            "folders": folder_stats,
            "runs": runs,
            "claude": {"enabled": cfg.claude.enabled, "model": cfg.claude.model},
            "learning": learning.overview(conn),
        }

    @app.put("/api/taste/notes")
    def save_taste_notes(body: TasteNotesRequest) -> dict[str, Any]:
        try:
            taste.write_notes(cfg, body.text)
        except AssistantError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"notes": taste.read_notes(cfg)}

    @app.post("/api/taste/note")
    def append_taste_note(body: TasteNoteAppendRequest) -> dict[str, Any]:
        try:
            updated = taste.append_note(cfg, body.text, section=body.section)
        except AssistantError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"notes": updated}

    @app.post("/api/taste/proposals/{proposal_id}")
    def decide_taste_proposal(
        proposal_id: int, body: TasteProposalDecisionRequest, conn: sqlite3.Connection = Depends(db)
    ) -> dict[str, Any]:
        try:
            proposal = taste.decide_proposal(
                conn, cfg, proposal_id, body.action, edited_text=body.text, section=body.section
            )
        except AssistantError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"proposal": proposal, "notes": taste.read_notes(cfg)}
