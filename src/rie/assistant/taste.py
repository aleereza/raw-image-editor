"""The owner's taste notes (`<paths.data>/taste.md`) and Claude's proposed updates to them (plan §4.11, §5).

Taste notes are plain Markdown describing the owner's culling and editing preferences. Claude reads them in every
pass, and may propose new notes from disagreements or interactive sessions; proposed notes sit in `taste_proposals`
until the owner approves (optionally edited) or dismisses them.
"""

from __future__ import annotations

import os
import secrets
import sqlite3
from pathlib import Path
from typing import Any

from .. import catalog
from ..config import Config
from . import AssistantError

TASTE_FILENAME = "taste.md"
STARTER_TEMPLATE = (
    "# Taste notes\n\n"
    "Plain-language preferences read by Claude in culling and editing passes.\n\n"
    "## Culling\n\n"
    "## Editing\n"
)


def taste_path(cfg: Config) -> Path:
    return cfg.paths.data / TASTE_FILENAME


def read_notes(cfg: Config) -> str:
    """Read `<data>/taste.md`; returns an empty string if the file does not exist yet."""
    path = taste_path(cfg)
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def write_notes(cfg: Config, text: str) -> Path:
    """Write `<data>/taste.md` atomically under `<paths.data>`."""
    path = taste_path(cfg)
    data_root = Path(os.path.abspath(cfg.paths.data))
    resolved = Path(os.path.abspath(path))
    if data_root not in resolved.parents:
        raise AssistantError(f"refusing to write taste notes outside the data folder: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = text.rstrip("\n") + "\n" if text.strip() else ""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    tmp.write_text(normalized, encoding="utf-8")
    tmp.replace(path)
    return path


def append_note(cfg: Config, note: str, *, section: str | None = None) -> str:
    """Append a bullet point to `<data>/taste.md` (creating the file if missing) and return the new contents."""
    cleaned = " ".join(note.strip().splitlines()).strip()
    if not cleaned:
        raise AssistantError("taste note cannot be empty")
    bullet = cleaned if cleaned.startswith("- ") else f"- {cleaned}"
    current = read_notes(cfg)
    if not current.strip():
        current = STARTER_TEMPLATE
    lines = current.rstrip("\n").splitlines()
    if bullet in [line.strip() for line in lines]:
        return current
    if section:
        heading = f"## {section.strip()}"
        for idx, line in enumerate(lines):
            if line.strip().lower() == heading.lower():
                insert_at = idx + 1
                while insert_at < len(lines) and not lines[insert_at].startswith("## "):
                    insert_at += 1
                while insert_at > idx + 1 and not lines[insert_at - 1].strip():
                    insert_at -= 1
                lines.insert(insert_at, bullet)
                updated = "\n".join(lines) + "\n"
                write_notes(cfg, updated)
                return updated
    if lines and lines[-1].strip():
        lines.append("")
    lines.append(bullet)
    updated = "\n".join(lines) + "\n"
    write_notes(cfg, updated)
    return updated


def propose_note(
    conn: sqlite3.Connection,
    text: str,
    *,
    examples: list[str] | None = None,
    folder_id: int | None = None,
    run_id: int | None = None,
) -> dict[str, Any]:
    """Store a proposed taste note awaiting the owner's approval."""
    cleaned = " ".join(text.strip().splitlines()).strip()
    if not cleaned:
        raise AssistantError("proposed taste note cannot be empty")
    if len(cleaned) > 500:
        raise AssistantError("proposed taste note must be 500 characters or fewer")
    clean_examples = [str(e).strip() for e in (examples or []) if str(e).strip()][:10]
    existing = conn.execute(
        "SELECT id, folder_id, run_id, text, examples, status, created_at, decided_at "
        "FROM taste_proposals WHERE status = 'pending' AND lower(text) = lower(?)",
        (cleaned,),
    ).fetchone()
    if existing is not None:
        return _proposal_dict(existing)
    now = catalog.now()
    with catalog.transaction(conn):
        cur = conn.execute(
            "INSERT INTO taste_proposals (folder_id, run_id, text, examples, status, created_at) "
            "VALUES (?, ?, ?, ?, 'pending', ?)",
            (folder_id, run_id, cleaned, catalog.dumps(clean_examples), now),
        )
        row_id = int(cur.lastrowid or 0)
    row = conn.execute("SELECT * FROM taste_proposals WHERE id = ?", (row_id,)).fetchone()
    assert row is not None
    return _proposal_dict(row)


def list_proposals(conn: sqlite3.Connection, *, status: str | None = "pending") -> list[dict[str, Any]]:
    if status is None:
        rows = conn.execute("SELECT * FROM taste_proposals ORDER BY id DESC").fetchall()
    else:
        rows = conn.execute("SELECT * FROM taste_proposals WHERE status = ? ORDER BY id DESC", (status,)).fetchall()
    return [_proposal_dict(r) for r in rows]


def decide_proposal(
    conn: sqlite3.Connection,
    cfg: Config,
    proposal_id: int,
    action: str,
    *,
    edited_text: str | None = None,
    section: str | None = None,
) -> dict[str, Any]:
    """Approve (appending to `taste.md`) or dismiss a pending taste-note proposal."""
    if action not in ("approve", "dismiss"):
        raise AssistantError(f"action must be 'approve' or 'dismiss', got {action!r}")
    row = conn.execute("SELECT * FROM taste_proposals WHERE id = ?", (proposal_id,)).fetchone()
    if row is None:
        raise AssistantError(f"no taste proposal {proposal_id}")
    if row["status"] != "pending":
        raise AssistantError(f"taste proposal {proposal_id} is already {row['status']}")
    final_text = (edited_text if edited_text is not None else str(row["text"])).strip()
    if action == "approve":
        if not final_text:
            raise AssistantError("approved taste note cannot be empty")
        append_note(cfg, final_text, section=section)
    new_status = "approved" if action == "approve" else "dismissed"
    now = catalog.now()
    with catalog.transaction(conn):
        conn.execute(
            "UPDATE taste_proposals SET text = ?, status = ?, decided_at = ? WHERE id = ?",
            (final_text or row["text"], new_status, now, proposal_id),
        )
    updated = conn.execute("SELECT * FROM taste_proposals WHERE id = ?", (proposal_id,)).fetchone()
    assert updated is not None
    return _proposal_dict(updated)


def _proposal_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "folder_id": row["folder_id"],
        "run_id": row["run_id"],
        "text": str(row["text"]),
        "examples": catalog.loads(row["examples"], []),
        "status": str(row["status"]),
        "created_at": str(row["created_at"]),
        "decided_at": row["decided_at"],
    }
