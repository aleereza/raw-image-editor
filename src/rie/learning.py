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
- `edit`, adjustments per kind of scene (plan §4.11's style memory, step 1; ADR 0029): from the photos the owner
  exported, how far they moved the exposure and the warmth from what the agents gave, by kind of scene (flash, low
  light or daylight, with or without people). When most exported photos of a kind went the same way, it offers to do
  that in future edits. It has seen more data once more photos have been exported.
"""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any, Literal

from . import catalog
from .agents.context import ImageContext, load_contexts
from .agents.harmonize import captured
from .cull import actions, piles

Decision = Literal["accept", "later", "never", "again", "off"]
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


# Edit adjustments per kind of scene (ADR 0029).

LOW_LIGHT_EV = 10.0  # light at ISO 100 below which a photo without flash counts as low light: indoors, dusk
EDIT_MINIMUM = 12  # exported photos of a kind
EDIT_FOLDERS = 2  # from at least this many folders, so one shoot's light doesn't decide
EDIT_LEAN = 2 / 3  # the share of them the owner moved the same way, by at least half a nudge
EDIT_SOURCE = "learned:edit"  # the provenance of an adjusted value in a recipe


@dataclass(frozen=True)
class EditParam:
    """A recipe value the edit learner adjusts, with one review-page nudge as its step."""

    key: str  # group.name
    step: float  # one nudge: 0.15 EV, or 10 mired of warmth
    rounding: float
    more: str  # the verb for a positive adjustment
    less: str


EXPOSURE = EditParam("exposure.ev", 0.15, 0.05, "Brighten", "Darken")
WARMTH = EditParam("white_balance.temperature_k", 10.0, 1.0, "Warm", "Cool")  # in mired, warmer above zero
EDIT_PARAMS = (EXPOSURE, WARMTH)


def ev100(meta: dict[str, Any]) -> float | None:
    """The light of the scene as an exposure value at ISO 100, from the shutter, the aperture and the ISO."""
    light = captured(meta)
    return None if light is None else math.log2(100) - light


def kind_of(ctx: ImageContext) -> tuple[str, str] | None:
    """A photo's kind of scene for edit adjustments, as (key, words): flash, low light or daylight, and people."""
    if ctx.meta.get("flash_fired"):
        light, words = "flash", "flash photos"
    else:
        ev = ev100(ctx.meta)
        if ev is None:
            return None
        light, words = ("low-light", "low-light photos") if ev < LOW_LIGHT_EV else ("daylight", "daylight photos")
    people = bool(ctx.trusted_faces)
    return f"{light}-{'people' if people else 'no-people'}", f"{words} {'of people' if people else 'without people'}"


def _value(recipe: dict[str, Any], param: EditParam) -> float | None:
    group = param.key.partition(".")[0]
    values = (recipe.get("params") or {}).get(group) or {}
    if param is EXPOSURE:
        return float(values.get("ev", 0.0))  # no exposure value: as shot
    temperature = values.get("temperature_k")
    return float(temperature) if temperature else None


def preference(param: EditParam, start: dict[str, Any], final: dict[str, Any]) -> tuple[float, bool] | None:
    """How far the owner moved a value from what the agents gave (their adjustment included), and whether by hand.

    `start` is the recipe the edit run made, `final` the one the photo was exported with. A value the owner didn't
    set by hand counts as accepted as it was. Exposure is in EV and warmth in mired, warmer above zero.
    """
    a, b = _value(start, param), _value(final, param)
    if a is None or b is None:
        return None
    given = (start.get("provenance") or {}).get(param.key) or {}
    applied = float(given.get("bias", 0.0)) if given.get("source") == EDIT_SOURCE else 0.0
    prov = (final.get("provenance") or {}).get(param.key) or {}
    if not str(prov.get("source", "")).startswith("human"):
        return applied, False
    moved = b - a if param is EXPOSURE else 1e6 / a - 1e6 / b
    return moved + applied, abs(moved) >= param.step / 2


@dataclass
class Exported:
    ctx: ImageContext
    folder_id: int
    start: dict[str, Any]  # the edit run's recipe
    final: dict[str, Any]  # the recipe it was exported with


def exported(conn: sqlite3.Connection) -> list[Exported]:
    """Every exported photo with the recipe its last edit run made and the one its latest export used."""
    rows = conn.execute(
        "SELECT e.image_id, e.recipe_version, i.folder_id FROM exports e JOIN images i ON i.id = e.image_id "
        "WHERE e.id IN (SELECT MAX(id) FROM exports GROUP BY image_id) ORDER BY e.image_id"
    ).fetchall()
    by_folder: dict[int, list[sqlite3.Row]] = {}
    for r in rows:
        by_folder.setdefault(int(r["folder_id"]), []).append(r)
    out = []
    for folder_id, items in by_folder.items():
        # The folder's path is not needed: the contexts give the metadata and the faces, and no file is read.
        contexts = {c.image_id: c for c in load_contexts(conn, folder_id, Path(), [r["image_id"] for r in items])}
        for r in items:
            final = conn.execute(
                "SELECT recipe FROM recipe_history WHERE image_id = ? AND version = ?",
                (r["image_id"], r["recipe_version"]),
            ).fetchone()
            start = conn.execute(
                "SELECT recipe FROM recipe_history WHERE image_id = ? AND version <= ? AND source LIKE 'edit-run:%' "
                "ORDER BY version DESC LIMIT 1",
                (r["image_id"], r["recipe_version"]),
            ).fetchone()
            ctx = contexts.get(int(r["image_id"]))
            if ctx is None or final is None or start is None:
                continue
            out.append(Exported(ctx, folder_id, catalog.loads(start[0], {}), catalog.loads(final[0], {})))
    return out


def adjustments(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """The edit adjustments in use, by `kind:param` key: the accepted item's change, id and action."""
    out = {}
    for r in conn.execute("SELECT * FROM learned WHERE learner = 'edit' AND state = 'accepted' ORDER BY id"):
        out[str(r["key"])] = {**catalog.loads(r["change"], {}), "item": int(r["id"]), "action": str(r["action"])}
    return out


def _amount(param: EditParam, value: float, temperatures: list[float]) -> str:
    if param is EXPOSURE:
        return f"{abs(value):g} EV"
    t = median(temperatures) if temperatures else 5000.0
    kelvin = abs(1e6 / (1e6 / t - value) - t)
    return f"about {max(50, round(kelvin / 50) * 50)} K"


def _direction(param: EditParam, value: float) -> str:
    if param is EXPOSURE:
        return "brighter" if value > 0 else "darker"
    return "warmer" if value > 0 else "cooler"


def _changes(items: list[tuple[float, bool]], param: EditParam) -> str:
    """What the owner did by hand to a kind's photos, such as "2 brighter and 1 darker"."""
    up = sum(1 for moved, by_hand in items if by_hand and moved > 0)
    down = sum(1 for moved, by_hand in items if by_hand and moved < 0)
    return f"{up} {_direction(param, 1)} and {down} {_direction(param, -1)}"


def edit_learner(conn: sqlite3.Connection) -> Report:
    """Adjustments per kind of scene: most exported photos of a kind moved the same way from the agents' value."""
    report = Report()
    photos = exported(conn)
    if not photos:
        report.progress.append("Edits: no exported photo yet; the app learns from the photos you export.")
        return report
    in_use = adjustments(conn)
    seen = {"exported": len(photos)}
    kinds: dict[str, str] = {}
    counts: dict[str, int] = {}
    folders: dict[str, set[int]] = {}
    values: dict[tuple[str, str], list[tuple[float, bool]]] = {}
    temperatures: dict[str, list[float]] = {}
    for photo in photos:
        kind = kind_of(photo.ctx)
        if kind is None:
            continue
        key, words = kind
        kinds[key] = words
        counts[key] = counts.get(key, 0) + 1
        folders.setdefault(key, set()).add(photo.folder_id)
        for param in EDIT_PARAMS:
            moved = preference(param, photo.start, photo.final)
            if moved is not None:
                values.setdefault((key, param.key), []).append(moved)
        temperature = _value(photo.start, WARMTH)
        if temperature is not None:
            temperatures.setdefault(key, []).append(temperature)
    for key, words in sorted(kinds.items()):
        n_folders = len(folders[key])
        done = []
        for param in EDIT_PARAMS:
            items = values.get((key, param.key), [])
            if not items:
                continue
            done.append(_changes(items, param))
            finding = _edit_finding(param, key, words, items, n_folders, in_use, temperatures.get(key, []), seen)
            if finding is not None:
                report.findings.append(finding)
        report.progress.append(
            f"Edits, {words}: {counts[key]} exported from {n_folders} {'folder' if n_folders == 1 else 'folders'}; "
            f"by hand you made {'; '.join(done) or 'no change'}."
        )
    report.progress.append(
        f"Edits ask once two thirds of at least {EDIT_MINIMUM} exported photos of a kind, from {EDIT_FOLDERS} folders "
        "or more, went the same way by at least half a nudge."
    )
    return report


def _edit_finding(
    param: EditParam,
    key: str,
    words: str,
    items: list[tuple[float, bool]],
    n_folders: int,
    in_use: dict[str, dict[str, Any]],
    temperatures: list[float],
    seen: dict[str, Any],
) -> Finding | None:
    """The adjustment for one kind and value, if most of its exported photos went the same way and it would change."""
    value = round(round(median(moved for moved, _ in items) / param.rounding) * param.rounding, 2)
    leaning = sum(1 for moved, _ in items if value and math.copysign(1, value) * moved >= param.step / 2)
    current = float(in_use.get(f"{key}:{param.key}", {}).get("value", 0.0))
    if (
        len(items) < EDIT_MINIMUM
        or n_folders < EDIT_FOLDERS
        or abs(value) < param.step
        or leaning < EDIT_LEAN * len(items)
        or abs(value - current) < param.step
    ):
        return None
    amount = _amount(param, value, temperatures)
    title = (
        f"You made {leaning} of {len(items)} exported {words} {_direction(param, value)} than the app had them, "
        f"over {n_folders} folders, by {amount} in the middle."
    )
    if current:
        title += f" The adjustment in use is {_amount(param, current, temperatures)} {_direction(param, current)}."
    return Finding(
        "edit",
        f"{key}:{param.key}",
        title=title,
        action=f"{param.more if value > 0 else param.less} {words} by {amount} in future edits",
        evidence={"photos": len(items), "leaning": leaning, "folders": n_folders, "value": value, "in_use": current},
        change={"kind": key, "param": param.key, "value": value},
        seen=seen,
    )


LEARNERS: dict[str, Callable[[sqlite3.Connection], Report]] = {"trust": trust_learner, "edit": edit_learner}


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
    """What is waiting, the adjustments in use, how far each learner is on the rest, and the owner's recent answers."""
    progress = [text for learner in LEARNERS.values() for text in learner(conn).progress]
    marks = ",".join("?" * len(DECIDED))
    decided = conn.execute(
        f"SELECT * FROM learned WHERE state IN ({marks}) ORDER BY decided_at DESC, id DESC LIMIT ?",
        (*DECIDED, DECIDED_SHOWN),
    ).fetchall()
    in_use = conn.execute("SELECT * FROM learned WHERE learner = 'edit' AND state = 'accepted' ORDER BY id").fetchall()
    return {
        "ready": ready(conn),
        "in_use": [_item(r) for r in in_use],
        "learning": progress,
        "decided": [_item(r) for r in decided],
    }


# What each answer may follow, by the item's state.
ALLOWED = {
    "accept": ("ready",),
    "later": ("ready",),
    "never": ("ready", "later"),
    "again": ("later", "never"),
    "off": ("accepted",),
}


def decide(conn: sqlite3.Connection, item_id: int, decision: Decision) -> dict[str, Any]:
    """The owner's answer: accept the change, not now, never, ask again, or turn an edit adjustment off."""
    row = conn.execute("SELECT * FROM learned WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise UnknownItem(f"no learned item {item_id}")
    state, learner = str(row["state"]), str(row["learner"])
    if decision not in ALLOWED:
        raise LearningError(f"unknown answer {decision!r}")
    if state not in ALLOWED[decision]:
        raise LearningError(f"this item is {state}, so it cannot take {decision!r}")
    if decision == "off" and learner != "edit":
        raise LearningError("switch a kind of decision back on the trust dial")
    now = catalog.now()
    if decision == "again":
        with catalog.transaction(conn):
            conn.execute(
                "UPDATE learned SET state = 'withdrawn', updated_at = ?, decided_at = NULL WHERE id = ?", (now, item_id)
            )
        run(conn)  # back to waiting if it still holds, else it stays withdrawn
        return _item(conn.execute("SELECT * FROM learned WHERE id = ?", (item_id,)).fetchone())
    if decision == "accept" and learner == "trust":
        change = catalog.loads(row["change"], {})
        piles.set_trust(conn, change["kind"], change["mode"])
        piles.sort_open_folders(conn)
    # An edit adjustment applies from the next edit run (`adjustments`); turned off, it waits for more data like
    # "Not now", and a new value replaces the one in use.
    new = {"accept": "accepted", "later": "later", "never": "never", "off": "later"}[decision]
    with catalog.transaction(conn):
        if decision == "accept" and learner == "edit":
            conn.execute(
                "UPDATE learned SET state = 'withdrawn', updated_at = ? "
                "WHERE learner = 'edit' AND key = ? AND state = 'accepted' AND id != ?",
                (now, row["key"], item_id),
            )
        conn.execute(
            "UPDATE learned SET state = ?, updated_at = ?, decided_at = ? WHERE id = ?", (new, now, now, item_id)
        )
    return _item(conn.execute("SELECT * FROM learned WHERE id = ?", (item_id,)).fetchone())
