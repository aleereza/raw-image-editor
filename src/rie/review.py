"""Edited photos in the catalog, and the owner's review actions (plan §2 step 6, §6 Review).

`store_run` keeps an edit run: every proposal with what of it went into the recipe, a new recipe version per photo
(the recipe holds provenance and locks, `recipe_history` every version), and each photo's review state (why it
needs a look, QA, its as-shot and edited previews in the render cache).

The owner's actions each make a new recipe version and lock what they touch, so the next edit run keeps it
(plan §0: anything you change is locked): nudges (exposure ±0.15 EV, cooler or warmer by 10 mired, a turn of
±0.1 degrees), resetting a group to as shot, locking or unlocking a value, and applying a photo's values to its
whole scene. Every change to a value the app set is also written to `overrides`, the style model's training data
(plan §4.11).

`history` lists a photo's recipe versions, newest first, each with who made it and what it changed from the version
before: every value (old → new) by group, and every lock (ADR 0024).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from . import catalog
from .agents import baseline
from .config import Config
from .edit import EditRun, PhotoEdit
from .engine import wbmodel
from .engine.recipe import DEFAULT_BASE_PROFILE, PARAMS, SCHEMA
from .engine.recipe import parse as parse_recipe
from .render import cached_render
from .scan.folder import folder_path

SOURCE_OWNER = "human:review"
GROUPS = ("geometry", "white_balance", "exposure", "color", "tone", "detail")
AGENT_GROUP = {
    "geometry": "geometry",
    "wb": "white_balance",
    "exposure": "exposure",
    "tone": "tone",
    "color": "color",
    "baseline": "detail",
}
NUDGES = {
    "ev": ("exposure", "ev", 0.15),
    "warmth": ("white_balance", "temperature_k", 10.0),  # mired per step; positive is warmer
    "contrast": ("tone", "contrast", 5.0),
    "rotate": ("geometry", "rotate_deg", 0.1),
}
# The measurements the review page shows beside an agent's reason (the noise agent's ISO and the lens it found, on
# the Noise and Lens tabs); the rest of the evidence stays in the catalog.
SHOWN_EVIDENCE = ("iso", "effective_iso", "lens", "lensfun")
# The owner's actions as the history names them: what `change` and `reset` record in a value's provenance, and the
# locks, which record none.
ACTIONS = {
    "nudge": "nudge",
    "accept": "applied the suggestion",
    "reset": "reset to as shot",
    "scene": "applied to the scene",
    "lock": "locked",
    "unlock": "unlocked",
}


class ReviewError(RuntimeError):
    """An action that cannot be done (no edit for the photo, unknown parameter)."""


# --- storing a run ---------------------------------------------------------------------------------------------


def load_recipe(conn: sqlite3.Connection, image_id: int) -> tuple[int, dict[str, Any]]:
    row = conn.execute("SELECT version, recipe FROM recipes WHERE image_id = ?", (image_id,)).fetchone()
    if row is None:
        return 0, {"schema": SCHEMA, "params": {}, "provenance": {}}
    return int(row["version"]), catalog.loads(row["recipe"], {})


def save_recipe(conn: sqlite3.Connection, image_id: int, recipe: dict[str, Any], source: str) -> int:
    """Store a new version of a photo's recipe unless it is the same as the current one; returns the version."""
    parse_recipe(recipe)  # never store a recipe RawTherapee would misread
    version, current = load_recipe(conn, image_id)
    if version and current == recipe:
        return version
    version += 1
    text = catalog.dumps(recipe)
    now = catalog.now()
    conn.execute(
        "INSERT INTO recipes (image_id, version, recipe, updated_at) VALUES (?, ?, ?, ?) ON CONFLICT (image_id) DO "
        "UPDATE SET version = excluded.version, recipe = excluded.recipe, updated_at = excluded.updated_at",
        (image_id, version, text, now),
    )
    conn.execute(
        "INSERT INTO recipe_history (image_id, version, recipe, source, at) VALUES (?, ?, ?, ?, ?)",
        (image_id, version, text, source, now),
    )
    return version


def _store_photo(conn: sqlite3.Connection, run_id: int, photo: PhotoEdit, look: str) -> None:
    image_id = photo.ctx.image_id
    assert image_id is not None
    now = catalog.now()
    for name, proposal in photo.proposals.items():
        routed = photo.routed.get(name)
        band = "abstained" if proposal.abstain else routed.band if routed else "as_shot"
        if photo.ctx.is_locked(name):
            band = "locked"
        conn.execute(
            "INSERT INTO proposals (image_id, run_id, agent, params, as_shot, applied, confidence, band, rationale, "
            "evidence, flags, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                image_id,
                run_id,
                proposal.agent,
                catalog.dumps(proposal.params),
                catalog.dumps(proposal.as_shot),
                catalog.dumps(routed.applied if routed else {}),
                proposal.confidence,
                band,
                routed.reason if routed else proposal.rationale,
                catalog.dumps(proposal.evidence),
                catalog.dumps(proposal.flags),
                now,
            ),
        )
    save_recipe(conn, image_id, photo.recipe(), f"edit-run:{run_id}")
    conn.execute(
        "INSERT INTO edits (image_id, run_id, look, review, reasons, qa, before, after, reviewed_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?) ON CONFLICT (image_id) DO UPDATE SET run_id = excluded.run_id, "
        "look = excluded.look, review = excluded.review, reasons = excluded.reasons, qa = excluded.qa, "
        "before = excluded.before, after = excluded.after, reviewed_at = NULL, updated_at = excluded.updated_at",
        (
            image_id,
            run_id,
            look,
            int(photo.review),
            catalog.dumps([*photo.reasons, *photo.errors]),
            catalog.dumps([c.to_json() for c in photo.checks]),
            str(photo.before) if photo.before else None,
            str(photo.after) if photo.after else None,
            now,
        ),
    )


def store_run(conn: sqlite3.Connection, run: EditRun) -> int:
    """Keep an edit run in the catalog; returns its id. Photos that failed keep their earlier edit."""
    with catalog.transaction(conn):
        cur = conn.execute(
            "INSERT INTO edit_runs (folder_id, look, settings, metrics, started_at, finished_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                run.folder_id,
                run.settings.look.id,
                catalog.dumps({"keep_warm": run.settings.keep_warm, "qa": run.settings.qa, "size": run.settings.size}),
                catalog.dumps(run.metrics()),
                catalog.now(),
                catalog.now(),
            ),
        )
        run_id = int(cur.lastrowid or 0)
        for photo in run.photos:
            if photo.ctx.image_id is not None and not photo.errors:
                _store_photo(conn, run_id, photo, run.settings.look.id)
    return run_id


# --- reading the review state ----------------------------------------------------------------------------------


def edits_of_folder(conn: sqlite3.Connection, folder_id: int) -> list[dict[str, Any]]:
    """Every edited photo of a folder with its recipe, review state and the latest run's proposals."""
    rows = conn.execute(
        "SELECT i.id, i.name, i.capture_time, e.look, e.review, e.reasons, e.qa, e.before, e.after, e.reviewed_at, "
        "e.run_id, e.updated_at, r.version, r.recipe, (SELECT g.parent_id FROM groups g JOIN group_members m ON "
        "m.group_id = g.id WHERE g.kind = 'burst' AND m.image_id = i.id) AS scene "
        "FROM edits e JOIN images i ON i.id = e.image_id LEFT JOIN recipes r ON r.image_id = i.id "
        "WHERE i.folder_id = ? AND i.state = 'present' ORDER BY i.capture_time, i.shutter_count, i.name",
        (folder_id,),
    ).fetchall()
    proposals: dict[int, list[dict[str, Any]]] = {}
    for p in conn.execute(
        "SELECT p.id, p.image_id, p.agent, p.params, p.applied, p.confidence, p.band, p.rationale, p.evidence, p.flags "
        "FROM proposals p JOIN edits e ON e.image_id = p.image_id "
        "AND (p.run_id = e.run_id OR (p.run_id IS NULL AND p.agent LIKE 'claude:%')) "
        "JOIN images i ON i.id = p.image_id WHERE i.folder_id = ? ORDER BY p.id",
        (folder_id,),
    ):
        evidence = catalog.loads(p["evidence"], {}) or {}
        item: dict[str, Any] = {
            "id": int(p["id"]),
            "agent": p["agent"],
            "params": catalog.loads(p["params"], {}),
            "applied": catalog.loads(p["applied"], {}),
            "confidence": round(p["confidence"], 3),
            "band": p["band"],
            "why": p["rationale"],
            "flags": catalog.loads(p["flags"], []),
        }
        if isinstance(evidence.get("deltas"), dict):
            item["deltas"] = evidence["deltas"]
        facts = {k: evidence[k] for k in SHOWN_EVIDENCE if k in evidence}
        if "lens" in facts:
            facts["lens"] = baseline.lens_name(facts["lens"])
        if facts:
            item["facts"] = facts
        proposals.setdefault(p["image_id"], []).append(item)
    history_counts = dict(
        conn.execute(
            "SELECT h.image_id, COUNT(*) FROM recipe_history h JOIN images i ON i.id = h.image_id "
            "WHERE i.folder_id = ? GROUP BY h.image_id",
            (folder_id,),
        ).fetchall()
    )
    out = []
    for r in rows:
        recipe = catalog.loads(r["recipe"], {}) or {}
        out.append(
            {
                "id": r["id"],
                "name": r["name"],
                "time": r["capture_time"],
                "scene": r["scene"],
                "look": r["look"],
                "review": bool(r["review"]),
                "reviewed": r["reviewed_at"] is not None,
                "reasons": catalog.loads(r["reasons"], []),
                "qa": catalog.loads(r["qa"], []),
                "has_before": bool(r["before"]) and Path(r["before"]).is_file(),
                "has_after": bool(r["after"]) and Path(r["after"]).is_file(),
                "version": r["version"],
                "can_undo": int(history_counts.get(r["id"], 0)) > 1,
                "params": recipe.get("params", {}),
                "provenance": recipe.get("provenance", {}),
                "base_profile": (recipe.get("engine") or {}).get("base_profile"),
                "proposals": proposals.get(r["id"], []),
                "v": f"{r['version']}-{r['updated_at']}",
            }
        )
    return out


def preview_path(conn: sqlite3.Connection, image_id: int, kind: str, cache_root: Path) -> Path:
    """A photo's cached as-shot ('before') or edited ('after') preview; only paths inside the render cache."""
    if kind not in ("before", "after"):
        raise ReviewError(f"unknown preview {kind!r}")
    row = conn.execute(f"SELECT {kind} AS path FROM edits WHERE image_id = ?", (image_id,)).fetchone()
    if row is None or not row["path"]:
        raise ReviewError(f"photo {image_id} has no {kind} preview")
    path = Path(row["path"]).resolve()
    if not path.is_relative_to(cache_root.resolve()) or not path.is_file():
        raise ReviewError(f"photo {image_id}'s {kind} preview is gone")
    return path


# --- the recipe's history (ADR 0024) ---------------------------------------------------------------------------


def _changes(old: dict[str, Any] | None, new: dict[str, Any]) -> list[dict[str, Any]]:
    """What a recipe version changed from the one before, by group: each value (old → new) and each lock.

    A group's `old` and `new` are its whole values, so the page can say them in words; `old` is None in the first
    version. A value that only gained or lost its lock is listed under `locked` or `unlocked`, not as a change.
    """
    old_params = (old or {}).get("params") or {}
    new_params = new.get("params") or {}
    old_prov = (old or {}).get("provenance") or {}
    new_prov = new.get("provenance") or {}
    names = set(old_params) | set(new_params)
    out: list[dict[str, Any]] = []
    for group in [g for g in PARAMS if g in names] + sorted(names - set(PARAMS)):
        before, after = old_params.get(group) or {}, new_params.get(group) or {}
        keys = set(before) | set(after)
        order = [n for n in PARAMS.get(group, {}) if n in keys] + sorted(keys - set(PARAMS.get(group, {})))
        values = [
            {
                "name": name,
                "old": before.get(name),
                "new": after.get(name),
                "source": (new_prov.get(f"{group}.{name}") or {}).get("source") if name in after else None,
            }
            for name in order
            if name not in before or name not in after or before[name] != after[name]
        ]
        locked: list[str] = []
        unlocked: list[str] = []
        for name in [n for n in order if n in after]:
            was = bool((old_prov.get(f"{group}.{name}") or {}).get("locked"))
            now = bool((new_prov.get(f"{group}.{name}") or {}).get("locked"))
            if now != was:
                (locked if now else unlocked).append(name)
        if values or locked or unlocked:
            out.append(
                {
                    "group": group,
                    "old": None if old is None else before,
                    "new": after,
                    "values": values,
                    "locked": locked,
                    "unlocked": unlocked,
                }
            )
    return out


def _made_by(source: str, changes: list[dict[str, Any]], recipe: dict[str, Any]) -> tuple[str, str, str | None]:
    """Who made a recipe version, in words: (kind, label, why), from its source and what it changed."""
    provenance = recipe.get("provenance") or {}
    changed = [provenance.get(f"{c['group']}.{v['name']}") or {} for c in changes for v in c["values"]]
    kind, _, rest = source.partition(":")
    if kind == "edit-run":
        return "agents", f"the agents (edit run {rest})", None
    if source == SOURCE_OWNER:
        if changed:
            actions = [p["action"] for p in changed if p.get("source") == SOURCE_OWNER and p.get("action")]
        else:  # a lock changes no value and records no action
            actions = ["lock" if any(c["locked"] for c in changes) else "unlock"] if changes else []
        words = ", ".join(dict.fromkeys(ACTIONS.get(a, a) for a in actions))
        return "owner", f"you: {words}" if words else "you", None
    if source.startswith("human:undo@v"):
        return "owner", f"you: back to v{source.removeprefix('human:undo@v')}", None
    if kind == "claude":
        why = next((p["why"] for p in changed if p.get("source") == source and p.get("why")), None)
        if rest == "interactive":
            return "claude", "Claude, asked in Claude Code", why
        return "claude", f"Claude polish ({rest})" if rest.startswith("edit@") else f"Claude ({rest})", why
    if source == "rawtherapee-sidecar":
        return "sidecar", "your RawTherapee sidecar", None
    if kind == "look":
        return "look", f"you: look {rest}", None
    return "other", source, None


def _base_profile(recipe: dict[str, Any]) -> str:
    return (recipe.get("engine") or {}).get("base_profile") or DEFAULT_BASE_PROFILE


def history(conn: sqlite3.Connection, image_id: int) -> list[dict[str, Any]]:
    """Every version of a photo's recipe, newest first: when, who made it, and what it changed (ADR 0024)."""
    current_version, current = load_recipe(conn, image_id)
    out: list[dict[str, Any]] = []
    previous: dict[str, Any] | None = None
    for row in conn.execute(
        "SELECT version, recipe, source, at FROM recipe_history WHERE image_id = ? ORDER BY version, id", (image_id,)
    ):
        recipe = catalog.loads(row["recipe"], {}) or {}
        changes = _changes(previous, recipe)
        kind, label, why = _made_by(str(row["source"]), changes, recipe)
        base = None
        if previous is not None and _base_profile(previous) != _base_profile(recipe):
            base = {"old": _base_profile(previous), "new": _base_profile(recipe)}
        out.append(
            {
                "version": int(row["version"]),
                "at": row["at"],
                "source": row["source"],
                "kind": kind,
                "label": label,
                "why": why,
                "first": previous is None,
                "current": int(row["version"]) == current_version,
                "same_as_current": recipe == current,  # going back to it would change nothing
                "groups": changes,
                "base_profile": base,
            }
        )
        previous = recipe
    out.reverse()
    return out


# --- the owner's actions ---------------------------------------------------------------------------------------


def _camera_white_balance(conn: sqlite3.Connection, image_id: int) -> tuple[float, float] | None:
    row = conn.execute(
        "SELECT evidence FROM proposals WHERE image_id = ? AND agent LIKE 'wb@%' ORDER BY id DESC LIMIT 1", (image_id,)
    ).fetchone()
    camera = (catalog.loads(row["evidence"], {}) or {}).get("camera") if row else None
    return (float(camera["temp"]), float(camera["green"])) if camera else None


def _record(conn: sqlite3.Connection, image_id: int, key: str, old: Any, new: Any, source: Any, action: str) -> None:
    conn.execute(
        "INSERT INTO overrides (image_id, param, app_value, owner_value, source, action, at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            image_id,
            key,
            None if old is None else catalog.dumps(old),
            None if new is None else catalog.dumps(new),
            source,
            action,
            catalog.now(),
        ),
    )


def change(conn: sqlite3.Connection, image_id: int, values: dict[str, dict[str, Any]], action: str) -> int:
    """Set recipe values as the owner's (locked), recording each change; returns the new recipe version."""
    with catalog.transaction(conn):
        _version, recipe = load_recipe(conn, image_id)
        params = recipe.setdefault("params", {})
        provenance = recipe.setdefault("provenance", {})
        recipe.setdefault("schema", SCHEMA)
        recipe.setdefault("engine", {"name": "rawtherapee", "version": "5.13", "base_profile": DEFAULT_BASE_PROFILE})
        for group, items in values.items():
            if group not in GROUPS:
                raise ReviewError(f"unknown parameter group {group!r}")
            target = params.setdefault(group, {})
            if group == "white_balance" and "temperature_k" in items:
                target.pop("as_shot", None)
                provenance.pop("white_balance.as_shot", None)
            for name, value in items.items():
                key = f"{group}.{name}"
                old = target.get(name)
                if old != value:
                    _record(conn, image_id, key, old, value, (provenance.get(key) or {}).get("source"), action)
                target[name] = value
                provenance[key] = {"source": SOURCE_OWNER, "locked": True, "action": action}
        recipe["params"] = {g: v for g, v in params.items() if v}
        version = save_recipe(conn, image_id, recipe, SOURCE_OWNER)
        conn.execute("UPDATE edits SET updated_at = ? WHERE image_id = ?", (catalog.now(), image_id))
    return version


def nudge(conn: sqlite3.Connection, image_id: int, kind: str, steps: int) -> int:
    """Exposure, warmth, contrast or rotation by `steps` steps (negative: darker, cooler, less contrast, clockwise)."""
    if kind not in NUDGES:
        raise ReviewError(f"unknown nudge {kind!r}; known: {', '.join(NUDGES)}")
    group, name, step = NUDGES[kind]
    _version, recipe = load_recipe(conn, image_id)
    current = recipe.get("params", {}).get(group, {})
    if kind == "warmth":
        if "temperature_k" in current:
            temp, green = float(current["temperature_k"]), float(current["tint"])
        else:
            camera = _camera_white_balance(conn, image_id)
            if camera is None:
                raise ReviewError("no white balance to start from; edit the folder first")
            temp, green = camera
        mired = max(wbmodel.mired(temp) - step * steps, 15.0)
        values: dict[str, dict[str, Any]] = {
            "white_balance": {"temperature_k": round(wbmodel.from_mired(mired)), "tint": round(green, 4)}
        }
    elif kind == "contrast":
        value = max(-100, min(100, round(float(current.get(name, 0)) + step * steps)))
        values = {group: {name: value}}
    else:
        value = round(float(current.get(name, 0.0)) + step * steps, 3)
        values = {group: {name: value}}
    return change(conn, image_id, values, "nudge")


def apply_proposal(conn: sqlite3.Connection, image_id: int, group: str) -> int:
    """Apply the latest edit run's full proposed values for one group and lock them."""
    if group not in GROUPS:
        raise ReviewError(f"unknown parameter group {group!r}")
    edit = conn.execute("SELECT run_id FROM edits WHERE image_id = ?", (image_id,)).fetchone()
    if edit is not None and edit["run_id"] is not None:
        rows = conn.execute(
            "SELECT agent, params FROM proposals WHERE image_id = ? AND run_id = ? ORDER BY id DESC",
            (image_id, edit["run_id"]),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT agent, params FROM proposals WHERE image_id = ? ORDER BY run_id DESC, id DESC",
            (image_id,),
        ).fetchall()
    for row in rows:
        if AGENT_GROUP.get(str(row["agent"]).split("@", 1)[0]) != group:
            continue
        params = catalog.loads(row["params"], {}) or {}
        proposed = params.get(group)
        if not isinstance(proposed, dict) or not proposed:
            raise ReviewError(f"no suggested values for {group!r}")
        return change(conn, image_id, {group: dict(proposed)}, "accept")
    raise ReviewError(f"no proposal for {group!r}")


def reset(conn: sqlite3.Connection, image_id: int, group: str) -> int:
    """Back to as shot for one group (white balance, exposure, tone contrast, geometry, colour), locked."""
    if group == "tone":
        with catalog.transaction(conn):
            _version, recipe = load_recipe(conn, image_id)
            params, provenance = recipe.setdefault("params", {}), recipe.setdefault("provenance", {})
            tone = params.setdefault("tone", {})
            key = "tone.contrast"
            old = tone.get("contrast")
            _record(conn, image_id, key, old, 0, (provenance.get(key) or {}).get("source"), "reset")
            tone["contrast"] = 0
            provenance[key] = {"source": SOURCE_OWNER, "locked": True, "action": "reset"}
            recipe["params"] = {g: v for g, v in params.items() if v}
            version = save_recipe(conn, image_id, recipe, SOURCE_OWNER)
            conn.execute("UPDATE edits SET updated_at = ? WHERE image_id = ?", (catalog.now(), image_id))
        return version
    as_shot: dict[str, dict[str, Any]] = {
        "white_balance": {"as_shot": True},
        "exposure": {"ev": 0.0, "highlight_compression": 0, "shadows": 0},
        "geometry": {"rotate_deg": 0.0},
        "color": {"vibrance": 0, "saturation": 0},
    }
    if group not in as_shot:
        raise ReviewError(f"cannot reset {group!r}; one of {', '.join((*as_shot, 'tone'))}")
    with catalog.transaction(conn):
        _version, recipe = load_recipe(conn, image_id)
        params, provenance = recipe.setdefault("params", {}), recipe.setdefault("provenance", {})
        for key in [k for k in provenance if k.startswith(f"{group}.")]:
            name = key.split(".", 1)[1]
            _record(conn, image_id, key, params.get(group, {}).get(name), None, provenance[key].get("source"), "reset")
            provenance.pop(key)
        params[group] = dict(as_shot[group])
        for name in params[group]:
            provenance[f"{group}.{name}"] = {"source": SOURCE_OWNER, "locked": True, "action": "reset"}
        recipe["params"] = {g: v for g, v in params.items() if v}
        version = save_recipe(conn, image_id, recipe, SOURCE_OWNER)
        conn.execute("UPDATE edits SET updated_at = ? WHERE image_id = ?", (catalog.now(), image_id))
    return version


def set_lock(conn: sqlite3.Connection, image_id: int, key: str, locked: bool) -> int:
    """Lock a value so the agents keep it, or unlock it so the next edit run may change it."""
    with catalog.transaction(conn):
        _version, recipe = load_recipe(conn, image_id)
        group, _, name = key.partition(".")
        if name not in recipe.get("params", {}).get(group, {}):
            raise ReviewError(f"{key} is not set for photo {image_id}")
        prov = dict(recipe.setdefault("provenance", {}).get(key) or {})
        if bool(prov.get("locked")) == locked:
            return int(_version)
        prov["locked"] = locked
        recipe["provenance"][key] = prov
        _record(conn, image_id, key, None, None, prov.get("source"), "lock" if locked else "unlock")
        version = save_recipe(conn, image_id, recipe, SOURCE_OWNER)
        conn.execute("UPDATE edits SET updated_at = ? WHERE image_id = ?", (catalog.now(), image_id))
    return version


def scene_of(conn: sqlite3.Connection, image_id: int) -> list[int]:
    """The edited photos of the photo's scene, itself included."""
    row = conn.execute(
        "SELECT g.parent_id FROM groups g JOIN group_members m ON m.group_id = g.id "
        "WHERE g.kind = 'burst' AND m.image_id = ?",
        (image_id,),
    ).fetchone()
    if row is None or row["parent_id"] is None:
        return [image_id]
    return [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT m.image_id FROM groups g JOIN group_members m ON m.group_id = g.id "
            "JOIN edits e ON e.image_id = m.image_id WHERE g.parent_id = ? AND g.kind = 'burst'",
            (row["parent_id"],),
        )
    ]


def apply_to_scene(conn: sqlite3.Connection, image_id: int, groups: tuple[str, ...]) -> list[int]:
    """Give the photo's values of these groups to every edited photo of its scene; returns the photos changed."""
    _version, recipe = load_recipe(conn, image_id)
    values = {g: dict(recipe.get("params", {}).get(g, {})) for g in groups}
    changed = []
    for other in scene_of(conn, image_id):
        if other == image_id:
            continue
        _v, theirs = load_recipe(conn, other)
        if all(theirs.get("params", {}).get(g, {}) == values[g] for g in groups):
            continue
        for group in groups:
            if not values[group]:
                reset(conn, other, group)
        change(conn, other, {g: v for g, v in values.items() if v}, "scene")
        changed.append(other)
    return changed


def mark_reviewed(conn: sqlite3.Connection, image_id: int, reviewed: bool = True) -> None:
    conn.execute("UPDATE edits SET reviewed_at = ? WHERE image_id = ?", (catalog.now() if reviewed else None, image_id))


def rerender(conn: sqlite3.Connection, cfg: Config, image_id: int) -> Path:
    """Render the photo's current recipe as its edited preview."""
    row = conn.execute("SELECT folder_id, name, quick_hash FROM images WHERE id = ?", (image_id,)).fetchone()
    if row is None:
        raise ReviewError(f"no photo {image_id}")
    _version, recipe = load_recipe(conn, image_id)
    raw = folder_path(conn, row["folder_id"], cfg) / row["name"]
    result = cached_render(
        raw, parse_recipe(recipe), cfg, image_key=row["quick_hash"], size=cfg.render.preview_size, preview=True
    )
    conn.execute(
        "UPDATE edits SET after = ?, updated_at = ? WHERE image_id = ?", (str(result.output), catalog.now(), image_id)
    )
    return result.output


def overrides_count(conn: sqlite3.Connection, folder_id: int) -> int:
    return int(
        conn.execute(
            "SELECT COUNT(DISTINCT o.image_id) FROM overrides o JOIN images i ON i.id = o.image_id "
            "WHERE i.folder_id = ? AND i.state = 'present' AND o.action NOT IN ('lock', 'unlock')",
            (folder_id,),
        ).fetchone()[0]
    )


def no_override_share(conn: sqlite3.Connection, folder_id: int) -> float | None:
    """The plan's Phase 2 exit metric: the share of edited photos the owner did not override (plan §10)."""
    edited = conn.execute(
        "SELECT COUNT(*) FROM edits e JOIN images i ON i.id = e.image_id WHERE i.folder_id = ? AND i.state = 'present'",
        (folder_id,),
    ).fetchone()[0]
    if not edited:
        return None
    return round(1 - overrides_count(conn, folder_id) / edited, 3)
