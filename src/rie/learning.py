"""Learning in the background, and asking only when a change is ready (plan §4.11, §10 Phase 4; ADR 0028).

The app learns from what the owner does anyway, never from extra work. `run` lets each learner look at what the
catalog holds; the app calls it after Done culling, after an export, after a change to the trust dial and when the
server starts. A learner with enough data, whose change agrees with the owner's own calls, files a ready item in
`learned`: one sentence on what it learned with its numbers, and the change it would make. Nothing changes until
the owner accepts the item on the Taste page. "Not now" waits until the learner has seen more data, "Never" does not
ask about the same thing again, and an item that no longer holds is withdrawn. Until a learner is ready, it only
says how far along it is.

The learners:

- `trust`, the trust dial (plan §4.4): a kind of decision on "suggest" whose suggestions matched the owner's final
  call on at least 95 % of at least 20 photos of the last three culled folders is ready to go automatic. It has
  seen more data once another Done culling has run.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from . import catalog
from .cull import actions, piles

Decision = Literal["accept", "later", "never", "again"]
DECIDED = ("accepted", "later", "never")
DECIDED_SHOWN = 20  # the owner's most recent answers on the Taste page

KIND_WORDS = {
    "technical": "technical failures",
    "duplicates": "duplicates",
    "eyes": "closed eyes",
    "expression": "expression and moment",
    "composition": "composition",
}


class LearningError(ValueError):
    """A decision the item cannot take in its state."""


class UnknownItem(LookupError):
    """No learned item with that id."""


@dataclass
class Finding:
    """A change a learner is ready to make: what it learned, the numbers behind it and what accepting applies."""

    learner: str
    key: str
    title: str
    action: str
    evidence: dict[str, Any] = field(default_factory=dict)
    change: dict[str, Any] = field(default_factory=dict)
    seen: dict[str, Any] = field(default_factory=dict)


@dataclass
class Report:
    """What one learner found: the changes it is ready to make, and how far along it is on the others."""

    findings: list[Finding] = field(default_factory=list)
    progress: list[str] = field(default_factory=list)


# --- the learners --------------------------------------------------------------------------------------------------


def _folders(n: int) -> str:
    return "culled folder" if n == 1 else f"{n} culled folders"


def trust_learner(conn: sqlite3.Connection) -> Report:
    """The trust dial: kinds of decision whose suggestions agree well enough with the owner to go automatic."""
    report = Report()
    latest = conn.execute("SELECT MAX(culled_at) FROM folders WHERE culled_at IS NOT NULL").fetchone()[0]
    for a in actions.trust_agreement(conn):
        words = KIND_WORDS.get(a["kind"], a["kind"])
        share, photos, agreed = a["agreement"], a["photos"], a["agreed"]
        if a["ready"]:
            report.findings.append(
                Finding(
                    "trust",
                    a["kind"],
                    title=(
                        f"Your final call on {words} matched the app's suggestion on {agreed} of {photos} photos "
                        f"({share:.0%}) over the last {_folders(a['folders'])}."
                    ),
                    action=f"Decide {words} automatically",
                    evidence={
                        "agreement": round(share, 4),
                        "agreed": agreed,
                        "photos": photos,
                        "folders": a["folders"],
                    },
                    change={"kind": a["kind"], "mode": "automatic"},
                    seen={"culled": latest},
                )
            )
        elif photos == 0:
            report.progress.append(f"Trust dial, {words}: no culled photo of this kind yet.")
        else:
            report.progress.append(
                f"Trust dial, {words}: your final call matched the app's suggestion on {agreed} of {photos} photos "
                f"({share:.0%}) over the last {_folders(a['folders'])}; it asks at {a['target']:.0%} of at least "
                f"{a['minimum']} photos."
            )
    return report


LEARNERS: dict[str, Callable[[sqlite3.Connection], Report]] = {"trust": trust_learner}


# --- filing and answering ------------------------------------------------------------------------------------------


def _item(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "learner": str(row["learner"]),
        "key": str(row["key"]),
        "state": str(row["state"]),
        "title": str(row["title"]),
        "action": str(row["action"]),
        "evidence": catalog.loads(row["evidence"], {}),
        "change": catalog.loads(row["change"], {}),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
        "decided_at": row["decided_at"],
    }


def _latest(conn: sqlite3.Connection, learner: str) -> dict[str, sqlite3.Row]:
    """The newest item of each key the learner has filed."""
    rows = conn.execute("SELECT * FROM learned WHERE learner = ? ORDER BY id", (learner,)).fetchall()
    return {str(r["key"]): r for r in rows}


def _file(conn: sqlite3.Connection, finding: Finding, now: str, row_id: int | None = None) -> None:
    values = (
        finding.title,
        finding.action,
        catalog.dumps(finding.evidence),
        catalog.dumps(finding.change),
        catalog.dumps(finding.seen),
        now,
    )
    if row_id is None:
        conn.execute(
            "INSERT INTO learned (learner, key, state, title, action, evidence, change, seen, updated_at, created_at) "
            "VALUES (?, ?, 'ready', ?, ?, ?, ?, ?, ?, ?)",
            (finding.learner, finding.key, *values, now),
        )
    else:
        conn.execute(
            "UPDATE learned SET state = 'ready', title = ?, action = ?, evidence = ?, change = ?, seen = ?, "
            "updated_at = ?, decided_at = NULL WHERE id = ?",
            (*values, row_id),
        )


def run(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Let every learner look at the catalog and file what it is ready to change; returns the items waiting."""
    reports = {name: learner(conn) for name, learner in LEARNERS.items()}
    now = catalog.now()
    with catalog.transaction(conn):
        for name, report in reports.items():
            latest = _latest(conn, name)
            found = {f.key: f for f in report.findings}
            for key, finding in found.items():
                row = latest.get(key)
                if row is None:
                    _file(conn, finding, now)
                elif row["state"] in ("ready", "withdrawn"):
                    _file(conn, finding, now, int(row["id"]))  # fresh numbers, or back once it holds again
                elif row["state"] in ("later", "accepted") and catalog.loads(row["seen"], {}) != finding.seen:
                    _file(conn, finding, now)  # asked again only after the learner has seen more since the answer
                # "never" is not asked again, and an answer stands until the learner has seen more
            for key, row in latest.items():
                if row["state"] == "ready" and key not in found:
                    conn.execute(
                        "UPDATE learned SET state = 'withdrawn', updated_at = ? WHERE id = ?", (now, row["id"])
                    )
    return ready(conn)


def ready(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """The items waiting for the owner's answer, oldest first."""
    return [_item(r) for r in conn.execute("SELECT * FROM learned WHERE state = 'ready' ORDER BY id")]


def ready_count(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM learned WHERE state = 'ready'").fetchone()[0])


def overview(conn: sqlite3.Connection) -> dict[str, Any]:
    """What is waiting, how far each learner is on the rest, and the owner's recent answers."""
    progress = [text for learner in LEARNERS.values() for text in learner(conn).progress]
    marks = ",".join("?" * len(DECIDED))
    decided = conn.execute(
        f"SELECT * FROM learned WHERE state IN ({marks}) ORDER BY decided_at DESC, id DESC LIMIT ?",
        (*DECIDED, DECIDED_SHOWN),
    ).fetchall()
    return {"ready": ready(conn), "learning": progress, "decided": [_item(r) for r in decided]}


def _apply(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    change = catalog.loads(row["change"], {})
    if row["learner"] == "trust":
        piles.set_trust(conn, change["kind"], change["mode"])
        piles.sort_open_folders(conn)
    else:
        raise LearningError(f"no learner {row['learner']!r} to apply this")


def decide(conn: sqlite3.Connection, item_id: int, decision: Decision) -> dict[str, Any]:
    """The owner's answer: accept the change, not now, never, or ask again about an earlier answer."""
    row = conn.execute("SELECT * FROM learned WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise UnknownItem(f"no learned item {item_id}")
    state = str(row["state"])
    allowed = {"accept": ("ready",), "later": ("ready",), "never": ("ready", "later"), "again": ("later", "never")}
    if decision not in allowed:
        raise LearningError(f"unknown answer {decision!r}")
    if state not in allowed[decision]:
        raise LearningError(f"this item is {state}, so it cannot take {decision!r}")
    now = catalog.now()
    if decision == "again":
        with catalog.transaction(conn):
            conn.execute(
                "UPDATE learned SET state = 'withdrawn', updated_at = ?, decided_at = NULL WHERE id = ?", (now, item_id)
            )
        run(conn)  # back to waiting if it still holds, else it stays withdrawn
    else:
        if decision == "accept":
            _apply(conn, row)
        new = {"accept": "accepted", "later": "later", "never": "never"}[decision]
        with catalog.transaction(conn):
            conn.execute(
                "UPDATE learned SET state = ?, updated_at = ?, decided_at = ? WHERE id = ?", (new, now, now, item_id)
            )
    return _item(conn.execute("SELECT * FROM learned WHERE id = ?", (item_id,)).fetchone())
