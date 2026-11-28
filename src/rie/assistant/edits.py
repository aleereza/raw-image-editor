"""Bounded Claude edit proposals and one-key recipe undo (plan §5 Guardrails).

Every edit from Claude:
- adjusts only parameters supported by `rie.engine.recipe` (ADR 0001 / ADR 0013),
- never changes a parameter marked locked (`provenance[key].locked == True`),
- clamps every per-pass delta to safe bounds so one bad call cannot wreck a photo,
- creates a new version in `recipe_history` (one-key undo) and records a `proposals` row so Review shows it alongside
  the local agents.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from .. import catalog, review
from ..engine import wbmodel
from ..engine.recipe import DEFAULT_BASE_PROFILE, SCHEMA, RecipeError
from ..engine.recipe import parse as parse_recipe
from . import AssistantError


@dataclass(frozen=True)
class Bound:
    max_delta: float
    low: float
    high: float
    integer: bool = False
    default: float = 0.0


# Per-pass delta bounds for Claude adjustments (plan §5: e.g. ±1 EV, ±1000 K).
BOUNDS: dict[str, dict[str, Bound]] = {
    "exposure": {
        "ev": Bound(1.0, -5.0, 12.0, default=0.0),
        "highlight_compression": Bound(25, 0, 500, integer=True, default=0),
        "highlight_threshold": Bound(25, 0, 100, integer=True, default=0),
        "shadows": Bound(25, 0, 100, integer=True, default=0),
    },
    "white_balance": {
        "temperature_k": Bound(1000.0, 1500.0, 60000.0, integer=True, default=5500.0),
        "tint": Bound(0.15, 0.02, 10.0, default=1.0),
    },
    "color": {
        "vibrance": Bound(15, -100, 100, integer=True, default=0),
        "saturation": Bound(15, -100, 100, integer=True, default=0),
    },
    "tone": {
        "contrast": Bound(15, -100, 100, integer=True, default=0),
    },
    "geometry": {
        "rotate_deg": Bound(3.0, -45.0, 45.0, default=0.0),
    },
}
MAX_WB_MIRED_DELTA = 40.0


def _clamp_delta(delta: float, limit: float) -> tuple[float, bool]:
    if abs(delta) <= limit:
        return delta, False
    return (limit if delta > 0 else -limit), True


def _current_wb(conn: sqlite3.Connection, image_id: int, params: dict[str, Any]) -> tuple[float, float] | None:
    wb = params.get("white_balance", {})
    if "temperature_k" in wb and "tint" in wb:
        return float(wb["temperature_k"]), float(wb["tint"])
    camera = review._camera_white_balance(conn, image_id)
    if camera is not None:
        return camera
    return None


def apply_bounded_deltas(
    conn: sqlite3.Connection,
    image_id: int,
    deltas: dict[str, dict[str, float | int]],
    reason: str,
    *,
    source: str = "claude:interactive",
    confidence: float = 0.8,
) -> dict[str, Any]:
    """Apply bounded parameter deltas from Claude to one photo, skipping locked keys and saving a new recipe version."""
    reason = " ".join(reason.strip().splitlines()).strip()
    if not reason:
        raise AssistantError("propose_edit requires a one-line reason")
    if not isinstance(deltas, dict) or not deltas:
        raise AssistantError("deltas must be a non-empty object of parameter groups")
    row = conn.execute("SELECT id, quick_hash FROM images WHERE id = ?", (image_id,)).fetchone()
    if row is None:
        raise AssistantError(f"no photo {image_id}")

    with catalog.transaction(conn):
        old_version, recipe = review.load_recipe(conn, image_id)
        params: dict[str, dict[str, Any]] = {g: dict(v) for g, v in recipe.get("params", {}).items()}
        provenance: dict[str, dict[str, Any]] = {k: dict(v) for k, v in recipe.get("provenance", {}).items()}
        recipe = {
            **recipe,
            "schema": SCHEMA,
            "image": recipe.get("image") or (f"quick:{row['quick_hash']}" if row["quick_hash"] else None),
            "engine": recipe.get("engine")
            or {"name": "rawtherapee", "version": "5.13", "base_profile": DEFAULT_BASE_PROFILE},
        }

        applied: dict[str, dict[str, Any]] = {}
        proposed: dict[str, dict[str, Any]] = {}
        skipped_locked: list[str] = []
        clamped: list[str] = []

        for group, items in deltas.items():
            specs = BOUNDS.get(group)
            if specs is None:
                raise AssistantError(f"unsupported parameter group {group!r}; allowed: {', '.join(BOUNDS)}")
            if not isinstance(items, dict) or not items:
                raise AssistantError(f"deltas.{group} must be a non-empty object")
            for name, raw_delta in items.items():
                spec = specs.get(name)
                if spec is None:
                    raise AssistantError(f"unsupported parameter {group}.{name}; allowed: {', '.join(specs)}")
                if isinstance(raw_delta, bool) or not isinstance(raw_delta, int | float):
                    raise AssistantError(f"deltas.{group}.{name} must be a number, got {raw_delta!r}")
                key = f"{group}.{name}"
                if provenance.get(key, {}).get("locked"):
                    skipped_locked.append(key)
                    continue
                if group == "white_balance":
                    # Lock on either WB key or as_shot protects the whole WB group.
                    if any(
                        provenance.get(f"white_balance.{k}", {}).get("locked")
                        for k in ("as_shot", "temperature_k", "tint")
                    ):
                        skipped_locked.append(key)
                        continue
                    wb_cur = _current_wb(conn, image_id, params)
                    if wb_cur is None:
                        raise AssistantError(
                            f"cannot adjust white_balance on photo {image_id}: no measured camera white balance yet"
                        )
                    cur_temp, cur_tint = wb_cur
                    target_wb = params.setdefault("white_balance", {})
                    if "temperature_k" not in target_wb:
                        target_wb.pop("as_shot", None)
                        provenance.pop("white_balance.as_shot", None)
                        target_wb["temperature_k"] = round(cur_temp)
                        target_wb["tint"] = round(cur_tint, 4)
                    if name == "temperature_k":
                        delta, was_clamped = _clamp_delta(float(raw_delta), spec.max_delta)
                        new_temp = max(spec.low, min(spec.high, float(target_wb["temperature_k"]) + delta))
                        # Also respect the mired cap so a 1000 K jump at low Kelvin cannot swing wildly.
                        m0, m1 = wbmodel.mired(float(target_wb["temperature_k"])), wbmodel.mired(new_temp)
                        if abs(m1 - m0) > MAX_WB_MIRED_DELTA:
                            m1 = max(15.0, m0 + (MAX_WB_MIRED_DELTA if m1 > m0 else -MAX_WB_MIRED_DELTA))
                            new_temp = max(spec.low, min(spec.high, wbmodel.from_mired(m1)))
                            was_clamped = True
                        final_val: float | int = round(new_temp)
                    else:
                        delta, was_clamped = _clamp_delta(float(raw_delta), spec.max_delta)
                        final_val = round(max(spec.low, min(spec.high, float(target_wb["tint"]) + delta)), 4)
                    if was_clamped:
                        clamped.append(key)
                    target_wb[name] = final_val
                    applied.setdefault("white_balance", {})["temperature_k"] = target_wb["temperature_k"]
                    applied["white_balance"]["tint"] = target_wb["tint"]
                    proposed.setdefault("white_balance", {})["temperature_k"] = target_wb["temperature_k"]
                    proposed["white_balance"]["tint"] = target_wb["tint"]
                    provenance["white_balance.temperature_k"] = {
                        "source": source,
                        "confidence": round(confidence, 3),
                        "why": reason,
                        "band": "apply",
                    }
                    provenance["white_balance.tint"] = dict(provenance["white_balance.temperature_k"])
                    continue

                delta, was_clamped = _clamp_delta(float(raw_delta), spec.max_delta)
                if was_clamped:
                    clamped.append(key)
                cur_val = float(params.get(group, {}).get(name, spec.default))
                new_val = max(spec.low, min(spec.high, cur_val + delta))
                final_val = round(new_val) if spec.integer else round(new_val, 3)
                params.setdefault(group, {})[name] = final_val
                applied.setdefault(group, {})[name] = final_val
                proposed.setdefault(group, {})[name] = final_val
                provenance[key] = {
                    "source": source,
                    "confidence": round(confidence, 3),
                    "why": reason,
                    "band": "apply",
                }

        recipe["params"] = {g: v for g, v in params.items() if v}
        recipe["provenance"] = provenance
        try:
            parse_recipe(recipe)
        except RecipeError as exc:
            raise AssistantError(f"invalid recipe after deltas: {exc}") from exc

        new_version = old_version
        if applied:
            new_version = review.save_recipe(conn, image_id, recipe, source)
            conn.execute("UPDATE edits SET updated_at = ? WHERE image_id = ?", (catalog.now(), image_id))

        edit_row = conn.execute("SELECT run_id FROM edits WHERE image_id = ?", (image_id,)).fetchone()
        run_id = edit_row["run_id"] if edit_row is not None else None
        band = "apply" if applied else "locked"
        flags = [f"clamped: {', '.join(clamped)}"] if clamped else []
        if skipped_locked:
            flags.append(f"locked: {', '.join(skipped_locked)}")
        now = catalog.now()
        # Keep one latest proposal per (image_id, run_id, agent) for Review chips while preserving full history in
        # recipe_history.
        if run_id is not None:
            conn.execute(
                "DELETE FROM proposals WHERE image_id = ? AND run_id = ? AND agent = ?",
                (image_id, run_id, source),
            )
        else:
            conn.execute(
                "DELETE FROM proposals WHERE image_id = ? AND run_id IS NULL AND agent = ?",
                (image_id, source),
            )
        conn.execute(
            "INSERT INTO proposals (image_id, run_id, agent, params, as_shot, applied, confidence, band, rationale, "
            "evidence, flags, created_at) VALUES (?, ?, ?, ?, '{}', ?, ?, ?, ?, ?, ?, ?)",
            (
                image_id,
                run_id,
                source,
                catalog.dumps(proposed),
                catalog.dumps(applied),
                round(confidence, 3),
                band,
                reason,
                catalog.dumps({"deltas": deltas, "clamped": clamped, "skipped_locked": skipped_locked}),
                catalog.dumps(flags),
                now,
            ),
        )
    return {
        "image_id": image_id,
        "version": new_version,
        "changed": bool(applied),
        "applied": applied,
        "clamped": clamped,
        "skipped_locked": skipped_locked,
        "reason": reason,
    }


def recipe_versions(conn: sqlite3.Connection, image_id: int) -> list[dict[str, Any]]:
    """Every stored version of a photo's recipe, newest first."""
    rows = conn.execute(
        "SELECT version, source, at FROM recipe_history WHERE image_id = ? ORDER BY version DESC",
        (image_id,),
    ).fetchall()
    return [{"version": int(r["version"]), "source": str(r["source"]), "at": str(r["at"])} for r in rows]


def undo_recipe(conn: sqlite3.Connection, image_id: int, *, target_version: int | None = None) -> dict[str, Any]:
    """Restore the previous recipe version (or `target_version`) as a new version in `recipe_history`."""
    rows = conn.execute(
        "SELECT version, recipe, source FROM recipe_history WHERE image_id = ? ORDER BY version DESC",
        (image_id,),
    ).fetchall()
    if len(rows) < 2:
        raise AssistantError("no earlier recipe version to restore")
    if target_version is None:
        chosen = rows[1]
    else:
        chosen = next((r for r in rows if int(r["version"]) == target_version), None)
        if chosen is None:
            raise AssistantError(f"no recipe version {target_version} for photo {image_id}")
    restored = catalog.loads(chosen["recipe"], {})
    with catalog.transaction(conn):
        new_version = review.save_recipe(conn, image_id, restored, f"human:undo@v{chosen['version']}")
        conn.execute("UPDATE edits SET updated_at = ? WHERE image_id = ?", (catalog.now(), image_id))
    return {
        "image_id": image_id,
        "restored_from": int(chosen["version"]),
        "version": new_version,
        "source": str(chosen["source"]),
    }
