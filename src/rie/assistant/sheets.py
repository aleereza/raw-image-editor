"""Numbered side-by-side burst sheets for Claude's culling pass (plan §4.4, ADR 0006).

Each sheet tiles a burst's frames (from cached upright screen previews, ~760 px each) with numbered `#1..#N` labels
and each frame's face crops (180 px) underneath, scaled to at most 1568 px on the long edge and saved inside
`<paths.cache>/claude/sheets/` with no EXIF or file paths.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .. import catalog, locations
from ..config import Config
from ..scan import previews
from . import AssistantError

SHEET_VERSION = "sheet@1"
FRAME_EDGE = 760
FACE_EDGE = 180
SHEET_MAX = 1568
JPEG_QUALITY = 85
MAX_FACES_PER_FRAME = 5


@dataclass(frozen=True)
class BurstFrame:
    image_id: int
    position: int
    name: str
    quick_hash: str
    kind: str
    orientation: int
    previews_json: dict[str, list[int]]
    faces: list[dict[str, Any]]
    focus_verdict: str | None
    focus_reason: str | None
    closed_eyes: int
    local_rank: int
    issues: list[str]


@dataclass(frozen=True)
class BurstSheet:
    burst_id: int
    folder_id: int
    cache_key: str
    path: Path
    frames: list[BurstFrame]
    width: int
    height: int
    data: bytes


def folder_bursts(conn: sqlite3.Connection, folder_id: int) -> list[dict[str, Any]]:
    """Every burst of two or more present frames in a folder, in shooting order."""
    rows = conn.execute(
        "SELECT g.id, g.parent_id, g.position, "
        "(SELECT COUNT(*) FROM group_members m JOIN images i ON i.id = m.image_id "
        " WHERE m.group_id = g.id AND i.state = 'present') AS frames, "
        "bs.best_image_id, bs.reason AS claude_reason, bs.source AS claude_source, bs.cache_key AS claude_key "
        "FROM groups g LEFT JOIN burst_suggestions bs ON bs.burst_id = g.id "
        "WHERE g.folder_id = ? AND g.kind = 'burst' ORDER BY g.position, g.id",
        (folder_id,),
    ).fetchall()
    out = []
    for row in rows:
        if int(row["frames"]) < 2:
            continue
        frames = load_burst_frames(conn, int(row["id"]))
        if len(frames) < 2:
            continue
        local_best = next((f.position for f in frames if f.local_rank == 1), 1)
        claude_best_pos = next((f.position for f in frames if f.image_id == row["best_image_id"]), None)
        out.append(
            {
                "burst_id": int(row["id"]),
                "scene_id": row["parent_id"],
                "frames": len(frames),
                "cache_key": burst_cache_key(frames),
                "local_best": local_best,
                "claude_best": claude_best_pos,
                "claude_reason": row["claude_reason"],
                "claude_source": row["claude_source"],
                "frame_summaries": [
                    {
                        "position": f.position,
                        "image_id": f.image_id,
                        "name": f.name,
                        "focus": f.focus_verdict,
                        "closed_eyes": f.closed_eyes,
                        "local_rank": f.local_rank,
                        "issues": f.issues,
                    }
                    for f in frames
                ],
            }
        )
    return out


def load_burst_frames(conn: sqlite3.Connection, burst_id: int) -> list[BurstFrame]:
    """The present frames of a burst in shooting order, with their local analysis and face boxes."""
    rows = conn.execute(
        "SELECT i.id, i.name, i.quick_hash, i.kind, i.orientation, i.previews, m.position, m.rank, "
        "fo.result AS focus, bu.result AS burst "
        "FROM group_members m JOIN images i ON i.id = m.image_id "
        "LEFT JOIN analyses fo ON fo.image_id = i.id AND fo.kind = 'focus' "
        "LEFT JOIN analyses bu ON bu.image_id = i.id AND bu.kind = 'burst' "
        "WHERE m.group_id = ? AND i.state = 'present' ORDER BY m.position, i.id",
        (burst_id,),
    ).fetchall()
    if not rows:
        return []
    ids = [int(r["id"]) for r in rows]
    marks = ",".join("?" * len(ids))
    faces_by_image: dict[int, list[dict[str, Any]]] = {i: [] for i in ids}
    for fr in conn.execute(
        f"SELECT image_id, idx, box, blink_l, blink_r, smile, sharpness, cut_off, track "
        f"FROM faces WHERE image_id IN ({marks}) ORDER BY idx",
        ids,
    ):
        box = catalog.loads(fr["box"], [0.0, 0.0, 0.0, 0.0])
        faces_by_image[int(fr["image_id"])].append(
            {
                "idx": int(fr["idx"]),
                "box": [float(v) for v in box],
                "confirmed": fr["blink_l"] is not None,
                "blink": None if fr["blink_l"] is None else max(float(fr["blink_l"]), float(fr["blink_r"])),
                "smile": fr["smile"],
                "sharpness": fr["sharpness"],
                "cut_off": bool(fr["cut_off"]),
                "track": fr["track"],
            }
        )
    out: list[BurstFrame] = []
    for idx, r in enumerate(rows, start=1):
        focus = catalog.loads(r["focus"], {}) or {}
        burst = catalog.loads(r["burst"], {}) or {}
        faces = sorted(faces_by_image[int(r["id"])], key=lambda f: (not f["confirmed"], f["box"][0]))
        out.append(
            BurstFrame(
                image_id=int(r["id"]),
                position=idx,
                name=str(r["name"]),
                quick_hash=str(r["quick_hash"]),
                kind=str(r["kind"]),
                orientation=int(r["orientation"]),
                previews_json=catalog.loads(r["previews"], {}) or {},
                faces=faces,
                focus_verdict=focus.get("verdict"),
                focus_reason=focus.get("reason"),
                closed_eyes=int(burst.get("closed_eyes") or 0),
                local_rank=int(r["rank"] or burst.get("rank") or idx),
                issues=list(burst.get("issues") or []),
            )
        )
    return out


def burst_cache_key(frames: list[BurstFrame]) -> str:
    """Content-based cache key for a burst's sheet and Claude culling suggestion."""
    digest = hashlib.sha256()
    digest.update(SHEET_VERSION.encode("utf-8"))
    for frame in frames:
        digest.update(b"\0")
        digest.update(f"{frame.position}:{frame.quick_hash}".encode())
        for face in frame.faces[:MAX_FACES_PER_FRAME]:
            box = ",".join(f"{v:.3f}" for v in face["box"])
            digest.update(f"|{face['idx']}:{box}".encode())
    return digest.hexdigest()


def sheet_path(cfg: Config, cache_key: str) -> Path:
    return cfg.paths.cache / "claude" / "sheets" / cache_key[:2] / f"{cache_key}.jpg"


def _load_frame_bgr(conn: sqlite3.Connection, cfg: Config, folder_id: int, frame: BurstFrame) -> np.ndarray:
    """Load the upright preview for a frame from cache (or generate previews if missing and drive is connected)."""
    for candidate in (previews.screen_path(cfg, frame.quick_hash), previews.thumb_path(cfg, frame.quick_hash)):
        if candidate.is_file():
            img = cv2.imread(str(candidate), cv2.IMREAD_COLOR)
            if img is not None:
                return img
    row = conn.execute("SELECT drive_uuid, path FROM folders WHERE id = ?", (folder_id,)).fetchone()
    if row is not None:
        loc = locations.Location(row["drive_uuid"], row["path"])
        if locations.available(loc, cfg):
            source = locations.resolve(loc, cfg) / frame.name
            if source.is_file():
                res = previews.make_previews(
                    frame.image_id,
                    source,
                    frame.kind,
                    frame.previews_json,
                    frame.orientation,
                    frame.quick_hash,
                    cfg,
                )
                if not res.error:
                    screen = previews.screen_path(cfg, frame.quick_hash)
                    img = cv2.imread(str(screen), cv2.IMREAD_COLOR)
                    if img is not None:
                        return img
    raise AssistantError(f"no cached preview available for {frame.name} (photo {frame.image_id})")


def _face_crop_bgr(cfg: Config, frame: BurstFrame, face: dict[str, Any], img: np.ndarray) -> np.ndarray | None:
    """Use cached 100% face crop if present, otherwise crop from the upright screen preview."""
    digest = frame.quick_hash.split(":")[-1]
    cached = cfg.paths.cache / "faces" / digest[:2] / digest / f"{face['idx']}.jpg"
    if cached.is_file():
        crop = cv2.imread(str(cached), cv2.IMREAD_COLOR)
        if crop is not None and crop.size:
            return cv2.resize(crop, (FACE_EDGE, FACE_EDGE), interpolation=cv2.INTER_AREA)
    h, w = img.shape[:2]
    x, y, bw, bh = face["box"]
    cx, cy = (x + bw / 2) * w, (y + bh / 2) * h
    side = max(bw * w, bh * h) * 1.5
    x0 = max(int(cx - side / 2), 0)
    y0 = max(int(cy - side / 2), 0)
    x1 = min(int(cx + side / 2), w)
    y1 = min(int(cy + side / 2), h)
    if x1 <= x0 or y1 <= y0:
        return None
    crop = img[y0:y1, x0:x1]
    return cv2.resize(crop, (FACE_EDGE, FACE_EDGE), interpolation=cv2.INTER_AREA)


def _label(tile: np.ndarray, text: str) -> None:
    box_w = 24 + 28 * len(text)
    cv2.rectangle(tile, (0, 0), (box_w, 52), (0, 0, 0), -1)
    cv2.putText(tile, text, (8, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.3, (255, 255, 255), 3, cv2.LINE_AA)


def build_burst_sheet(conn: sqlite3.Connection, cfg: Config, burst_id: int) -> BurstSheet:
    """Build or load from cache the numbered side-by-side JPEG sheet for a burst."""
    row = conn.execute("SELECT folder_id, kind FROM groups WHERE id = ?", (burst_id,)).fetchone()
    if row is None or row["kind"] != "burst":
        raise AssistantError(f"no burst {burst_id}")
    folder_id = int(row["folder_id"])
    frames = load_burst_frames(conn, burst_id)
    if len(frames) < 2:
        raise AssistantError(f"burst {burst_id} has fewer than two present frames")
    key = burst_cache_key(frames)
    path = sheet_path(cfg, key)
    if path.is_file():
        data = path.read_bytes()
        w, h = previews.jpeg_size(data)
        return BurstSheet(burst_id, folder_id, key, path, frames, w, h, data)

    tiles: list[np.ndarray] = []
    for frame in frames:
        img = _load_frame_bgr(conn, cfg, folder_id, frame)
        scale = min(1.0, FRAME_EDGE / max(img.shape[:2]))
        if scale < 1.0:
            new_size = (max(1, round(img.shape[1] * scale)), max(1, round(img.shape[0] * scale)))
            resized = cv2.resize(img, new_size, interpolation=cv2.INTER_AREA)
        else:
            resized = img.copy()
        max_slots = max(1, resized.shape[1] // (FACE_EDGE + 4))
        selected = [f for f in frame.faces if f["confirmed"]] or frame.faces
        crops = []
        for face in selected[: min(MAX_FACES_PER_FRAME, max_slots)]:
            crop = _face_crop_bgr(cfg, frame, face, img)
            if crop is not None:
                crops.append(crop)
        strip_h = FACE_EDGE + 6 if crops else 0
        tile = np.full((resized.shape[0] + strip_h, resized.shape[1], 3), 255, dtype=np.uint8)
        tile[: resized.shape[0]] = resized
        for j, crop in enumerate(crops):
            x0 = j * (FACE_EDGE + 4)
            tile[resized.shape[0] + 6 : resized.shape[0] + 6 + FACE_EDGE, x0 : x0 + FACE_EDGE] = crop
        _label(tile, f"#{frame.position}")
        tiles.append(tile)

    tile_h = max(t.shape[0] for t in tiles)
    tile_w = max(t.shape[1] for t in tiles)
    padded = [
        cv2.copyMakeBorder(
            t, 0, tile_h - t.shape[0] + 6, 0, tile_w - t.shape[1] + 6, cv2.BORDER_CONSTANT, value=(255, 255, 255)
        )
        for t in tiles
    ]
    cols = 2 if len(padded) <= 4 else 3
    while len(padded) % cols:
        padded.append(np.full_like(padded[0], 255))
    full = np.vstack([np.hstack(padded[i : i + cols]) for i in range(0, len(padded), cols)])
    down = min(1.0, SHEET_MAX / max(full.shape[:2]))
    if down < 1.0:
        final_size = (max(1, round(full.shape[1] * down)), max(1, round(full.shape[0] * down)))
        full = cv2.resize(full, final_size, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", full, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        raise AssistantError(f"failed to encode burst sheet for burst {burst_id}")
    data = buf.tobytes()
    previews.write_cached(path, data, cfg.paths.cache)
    return BurstSheet(burst_id, folder_id, key, path, frames, int(full.shape[1]), int(full.shape[0]), data)
