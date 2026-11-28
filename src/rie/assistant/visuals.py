"""Sanitized image summaries, before/after previews, histogram stats, and 100% crops for Claude (plan §5).

Privacy rule: Claude never sees raw files, filesystem paths containing shoot/people names, GPS coordinates, or
person identities. All returned JPEGs are re-encoded without EXIF.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pyvips

from .. import catalog, locations, review
from ..config import Config
from ..scan import previews
from . import AssistantError

PREVIEW_EDGE = 1024
PAIR_MAX_EDGE = 1568
CROP_MAX_EDGE = 1024
JPEG_QUALITY = 88

# Metadata keys safe to show Claude (no GPS, paths, owner names, or serial numbers).
_SAFE_META = (
    "lens",
    "focal_length",
    "fnumber",
    "exposure_time",
    "iso",
    "exposure_compensation",
    "flash_fired",
    "active_d_lighting",
    "white_balance",
    "picture_control",
    "af_area_mode",
)


def _encode_bgr(img: np.ndarray, quality: int = JPEG_QUALITY) -> bytes:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise AssistantError("failed to encode preview JPEG")
    return buf.tobytes()


def _resize_long_edge(img: np.ndarray, long_edge: int) -> np.ndarray:
    h, w = img.shape[:2]
    edge = max(h, w)
    if edge <= long_edge:
        return img
    scale = long_edge / edge
    return cv2.resize(img, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)


def _stats_bgr(img: np.ndarray) -> dict[str, Any]:
    """Compact luminance histogram percentiles and clipping percentages on an sRGB BGR image."""
    rgb = img[:, :, ::-1].astype(np.float32) / 255.0
    luma = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]
    p01, p05, p50, p95, p99 = (float(v) for v in np.quantile(luma, (0.01, 0.05, 0.50, 0.95, 0.99)))
    max_ch = rgb.max(axis=2)
    min_ch = rgb.min(axis=2)
    return {
        "width": int(img.shape[1]),
        "height": int(img.shape[0]),
        "luma_mean": round(float(luma.mean()), 4),
        "luma_p01": round(p01, 4),
        "luma_p05": round(p05, 4),
        "luma_p50": round(p50, 4),
        "luma_p95": round(p95, 4),
        "luma_p99": round(p99, 4),
        "clip_high_pct": round(float((max_ch >= 250 / 255.0).mean()) * 100, 3),
        "clip_low_pct": round(float((min_ch <= 5 / 255.0).mean()) * 100, 3),
        "rgb_mean": [round(float(rgb[:, :, c].mean()), 4) for c in range(3)],
    }


def _photo_row(conn: sqlite3.Connection, image_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT i.*, f.drive_uuid, f.path AS folder_path FROM images i JOIN folders f ON f.id = i.folder_id "
        "WHERE i.id = ?",
        (image_id,),
    ).fetchone()
    if row is None:
        raise AssistantError(f"no photo {image_id}")
    return row


def _load_preview_bgr(conn: sqlite3.Connection, cfg: Config, image_id: int, kind: str) -> tuple[np.ndarray, str]:
    if kind in ("before", "after"):
        try:
            path = review.preview_path(conn, image_id, kind, cfg.paths.cache)
        except review.ReviewError as exc:
            raise AssistantError(str(exc)) from exc
        img = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if img is None:
            raise AssistantError(f"cannot read {kind} preview for photo {image_id}")
        return img, kind
    if kind == "embedded":
        row = _photo_row(conn, image_id)
        for candidate in (previews.screen_path(cfg, row["quick_hash"]), previews.thumb_path(cfg, row["quick_hash"])):
            if candidate.is_file():
                img = cv2.imread(str(candidate), cv2.IMREAD_COLOR)
                if img is not None:
                    return img, "embedded"
        raise AssistantError(f"no cached embedded preview for photo {image_id}")
    raise AssistantError(f"preview kind must be 'before', 'after', 'pair', or 'embedded', got {kind!r}")


def _stamp_banner(img: np.ndarray, text: str) -> np.ndarray:
    out = img.copy()
    w = min(out.shape[1], 18 + 14 * len(text))
    cv2.rectangle(out, (0, 0), (w, 34), (0, 0, 0), -1)
    cv2.putText(out, text, (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2, cv2.LINE_AA)
    return out


def get_preview(
    conn: sqlite3.Connection,
    cfg: Config,
    image_id: int,
    *,
    kind: str = "after",
    size: int = PREVIEW_EDGE,
) -> tuple[bytes, dict[str, Any]]:
    """Return a clean JPEG preview (without EXIF) and its luminance/clipping stats."""
    clamped_size = max(256, min(int(size), 1568))
    if kind == "pair":
        before, _ = _load_preview_bgr(conn, cfg, image_id, "before")
        after, _ = _load_preview_bgr(conn, cfg, image_id, "after")
        half_edge = min(clamped_size, PAIR_MAX_EDGE // 2)
        b_small = _stamp_banner(_resize_long_edge(before, half_edge), "BEFORE (as shot)")
        a_small = _stamp_banner(_resize_long_edge(after, half_edge), "AFTER (edited)")
        h = max(b_small.shape[0], a_small.shape[0])
        if b_small.shape[0] != h:
            b_small = cv2.copyMakeBorder(
                b_small, 0, h - b_small.shape[0], 0, 0, cv2.BORDER_CONSTANT, value=(24, 24, 24)
            )
        if a_small.shape[0] != h:
            a_small = cv2.copyMakeBorder(
                a_small, 0, h - a_small.shape[0], 0, 0, cv2.BORDER_CONSTANT, value=(24, 24, 24)
            )
        divider = np.full((h, 6, 3), 240, dtype=np.uint8)
        composite = _resize_long_edge(np.hstack([b_small, divider, a_small]), PAIR_MAX_EDGE)
        return _encode_bgr(composite), {
            "kind": "pair",
            "before": _stats_bgr(before),
            "after": _stats_bgr(after),
        }
    img, resolved = _load_preview_bgr(conn, cfg, image_id, kind)
    resized = _resize_long_edge(img, clamped_size)
    return _encode_bgr(resized), {"kind": resolved, **_stats_bgr(img)}


def _load_full_embedded_bgr(cfg: Config, row: sqlite3.Row) -> np.ndarray | None:
    loc = locations.Location(row["drive_uuid"], row["folder_path"])
    if not locations.available(loc, cfg):
        return None
    source = locations.resolve(loc, cfg) / row["name"]
    if not source.is_file():
        return None
    try:
        raw_bytes = previews.full_size(source, row["kind"], catalog.loads(row["previews"], {}), int(row["orientation"]))
        vimg = pyvips.Image.new_from_buffer(raw_bytes, "", access="sequential").autorot()
        if vimg.interpretation != "srgb":
            vimg = vimg.colourspace("srgb")
        if vimg.bands > 3:
            vimg = vimg.extract_band(0, n=3)
        rgb = np.ndarray(buffer=vimg.write_to_memory(), dtype=np.uint8, shape=(vimg.height, vimg.width, vimg.bands))
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    except (OSError, previews.PreviewError, pyvips.Error):
        return None


def crop_zoom(
    conn: sqlite3.Connection,
    cfg: Config,
    image_id: int,
    bbox: list[float],
    *,
    kind: str = "after",
) -> tuple[bytes, dict[str, Any]]:
    """Return a 100% crop for normalized `[x, y, w, h]` in `[0, 1]` of the upright frame (capped at 1024 px)."""
    if len(bbox) != 4:
        raise AssistantError("bbox must be [x, y, w, h] with four normalized coordinates in 0..1")
    x, y, w, h = (float(v) for v in bbox)
    if not (0.0 <= x < 1.0 and 0.0 <= y < 1.0 and 0.01 <= w <= 1.0 and 0.01 <= h <= 1.0):
        raise AssistantError(f"invalid normalized bbox {bbox!r}; expected x,y in [0,1) and w,h in [0.01,1]")
    source_label = kind
    if kind == "embedded":
        row = _photo_row(conn, image_id)
        full = _load_full_embedded_bgr(cfg, row)
        if full is not None:
            img, source_label = full, "full_embedded"
        else:
            img, source_label = _load_preview_bgr(conn, cfg, image_id, "embedded")
    else:
        img, source_label = _load_preview_bgr(conn, cfg, image_id, kind)
    ih, iw = img.shape[:2]
    x0 = max(0, min(iw - 1, round(x * iw)))
    y0 = max(0, min(ih - 1, round(y * ih)))
    x1 = max(x0 + 1, min(iw, round((x + w) * iw)))
    y1 = max(y0 + 1, min(ih, round((y + h) * ih)))
    cropped = _resize_long_edge(img[y0:y1, x0:x1], CROP_MAX_EDGE)
    return _encode_bgr(cropped), {
        "source": source_label,
        "bbox": [round(x, 4), round(y, 4), round(w, 4), round(h, 4)],
        "pixels": [int(cropped.shape[1]), int(cropped.shape[0])],
    }


def image_summary(conn: sqlite3.Connection, image_id: int) -> dict[str, Any]:
    """Structured metadata, local analysis, current recipe, locks, and agent proposals for Claude (no paths/GPS)."""
    row = _photo_row(conn, image_id)
    raw_meta = catalog.loads(row["meta"], {}) or {}
    meta = {k: raw_meta[k] for k in _SAFE_META if k in raw_meta and raw_meta[k] is not None}
    analyses = {
        r["kind"]: catalog.loads(r["result"], {})
        for r in conn.execute("SELECT kind, result FROM analyses WHERE image_id = ?", (image_id,))
    }
    faces = [
        {
            "idx": int(r["idx"]),
            "box": [round(float(v), 4) for v in catalog.loads(r["box"], [])],
            "blink": None if r["blink_l"] is None else round(max(float(r["blink_l"]), float(r["blink_r"])), 3),
            "smile": None if r["smile"] is None else round(float(r["smile"]), 3),
            "yaw": None if r["yaw"] is None else round(float(r["yaw"]), 1),
            "sharpness": None if r["sharpness"] is None else round(float(r["sharpness"]), 3),
            "cut_off": bool(r["cut_off"]),
            "track": r["track"],
        }
        for r in conn.execute("SELECT * FROM faces WHERE image_id = ? ORDER BY idx", (image_id,))
    ]
    version, recipe = review.load_recipe(conn, image_id)
    provenance = recipe.get("provenance", {})
    locked = sorted(k for k, v in provenance.items() if isinstance(v, dict) and v.get("locked"))
    edit = conn.execute("SELECT * FROM edits WHERE image_id = ?", (image_id,)).fetchone()
    proposals = []
    if edit is not None and edit["run_id"] is not None:
        p_rows = conn.execute(
            "SELECT agent, params, applied, confidence, band, rationale, flags FROM proposals "
            "WHERE image_id = ? AND run_id = ? ORDER BY id",
            (image_id, edit["run_id"]),
        ).fetchall()
    else:
        p_rows = conn.execute(
            "SELECT agent, params, applied, confidence, band, rationale, flags FROM proposals "
            "WHERE image_id = ? ORDER BY id DESC LIMIT 10",
            (image_id,),
        ).fetchall()
    for p in p_rows:
        proposals.append(
            {
                "agent": p["agent"],
                "params": catalog.loads(p["params"], {}),
                "applied": catalog.loads(p["applied"], {}),
                "confidence": round(float(p["confidence"]), 3),
                "band": p["band"],
                "why": p["rationale"],
                "flags": catalog.loads(p["flags"], []),
            }
        )
    scene_row = conn.execute(
        "SELECT g.id FROM groups g JOIN group_members m ON m.group_id = g.id WHERE g.kind = 'scene' AND m.image_id = ?",
        (image_id,),
    ).fetchone()
    burst_row = conn.execute(
        "SELECT g.id, m.position, m.rank FROM groups g JOIN group_members m ON m.group_id = g.id "
        "WHERE g.kind = 'burst' AND m.image_id = ?",
        (image_id,),
    ).fetchone()
    focus = analyses.get("focus", {})
    look = analyses.get("look", {})
    return {
        "id": int(row["id"]),
        "folder_id": int(row["folder_id"]),
        "name": str(row["name"]),
        "state": str(row["state"]),
        "capture_time": row["capture_time"],
        "size": [row["width"], row["height"]],
        "scene_id": int(scene_row["id"]) if scene_row else None,
        "burst": (
            {"id": int(burst_row["id"]), "position": int(burst_row["position"]), "rank": burst_row["rank"]}
            if burst_row
            else None
        ),
        "meta": meta,
        "focus": {
            k: focus[k] for k in ("verdict", "subject", "subject_blur", "background_blur", "reason") if k in focus
        },
        "look_stats": {
            k: look[k] for k in ("luma", "clip_high", "clip_low", "lum_p01", "lum_p50", "lum_p99") if k in look
        },
        "faces": faces,
        "recipe_version": version,
        "params": recipe.get("params", {}),
        "locked": locked,
        "edit": (
            {
                "run_id": edit["run_id"],
                "look": edit["look"],
                "review": bool(edit["review"]),
                "reviewed": edit["reviewed_at"] is not None,
                "reasons": catalog.loads(edit["reasons"], []),
                "qa": catalog.loads(edit["qa"], []),
                "has_before": bool(edit["before"]) and Path(edit["before"]).is_file(),
                "has_after": bool(edit["after"]) and Path(edit["after"]).is_file(),
            }
            if edit
            else None
        ),
        "proposals": proposals,
    }
