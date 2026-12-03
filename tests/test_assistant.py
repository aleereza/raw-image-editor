"""Tests for Phase 3 assistant building blocks: migration 0003, taste notes, burst sheets, visuals, bounded edits,
MCP tools, and mocked headless passes (cull, taste, look).
"""

from __future__ import annotations

import stat
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest

from rie import catalog, config, review
from rie.analysis.folder import run_grouping
from rie.assistant import AssistantError, bursts, cull_pass, edits, sheets, taste, taste_pass
from rie.cull import claude, piles
from rie.mcp.server import PASS_TOOLS, ServerContext, create_mcp_server
from rie.scan import previews


def _make_cfg(tmp_path: Path) -> config.Config:
    return config.Config(
        paths=config.Paths(photos=tmp_path / "photos", cache=tmp_path / "cache", data=tmp_path / "data"),
        claude=config.Claude(enabled=True, model=""),
    )


def _write_jpeg(path: Path, color: tuple[int, int, int], size: tuple[int, int] = (320, 240)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = np.full((size[1], size[0], 3), color, dtype=np.uint8)
    cv2.rectangle(img, (60, 40), (140, 140), (200, 180, 160), -1)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    assert ok
    path.write_bytes(buf.tobytes())


def _seed_folder_with_burst(conn, cfg: config.Config) -> dict[str, Any]:
    assert cfg.paths.photos is not None
    now = catalog.now()
    cur = conn.execute(
        "INSERT INTO folders (drive_uuid, path, name, opened_at, scanned_at, analyzed_at, claude) "
        "VALUES ('', ?, 'shoot-1', ?, ?, ?, 1)",
        (str(cfg.paths.photos / "shoot-1"), now, now, now),
    )
    folder_id = int(cur.lastrowid or 0)
    scene_id = int(
        conn.execute("INSERT INTO groups (folder_id, kind, position) VALUES (?, 'scene', 1)", (folder_id,)).lastrowid
        or 0
    )
    burst_id = int(
        conn.execute(
            "INSERT INTO groups (folder_id, kind, parent_id, position) VALUES (?, 'burst', ?, 1)",
            (folder_id, scene_id),
        ).lastrowid
        or 0
    )
    image_ids: list[int] = []
    for idx, (name, qhash, color) in enumerate(
        [
            ("DSC_0001.NEF", "sha256:" + "1" * 64, (80, 100, 140)),
            ("DSC_0002.NEF", "sha256:" + "2" * 64, (90, 110, 150)),
            ("DSC_0003.NEF", "sha256:" + "3" * 64, (100, 120, 160)),
        ],
        start=1,
    ):
        iid = int(
            conn.execute(
                "INSERT INTO images (folder_id, name, kind, size, mtime_ns, quick_hash, state, capture_time, "
                "width, height, meta, scanned_at) VALUES (?, ?, 'raw', 1000, 1, ?, 'present', ?, 6000, 4000, ?, ?)",
                (
                    folder_id,
                    name,
                    qhash,
                    f"2026-11-20T10:00:0{idx}.0",
                    catalog.dumps({"iso": 400, "fnumber": 2.0, "exposure_time": 0.005, "focal_length": 35.0}),
                    now,
                ),
            ).lastrowid
            or 0
        )
        image_ids.append(iid)
        conn.execute("INSERT INTO group_members (group_id, image_id, position) VALUES (?, ?, ?)", (scene_id, iid, idx))
        conn.execute(
            "INSERT INTO group_members (group_id, image_id, position, rank, score) VALUES (?, ?, ?, ?, ?)",
            (burst_id, iid, idx, idx, 1.0 - idx * 0.1),
        )
        conn.execute(
            "INSERT INTO analyses (image_id, kind, version, input_hash, result, created_at) "
            "VALUES (?, 'focus', 'focus@1', ?, ?, ?)",
            (iid, qhash, catalog.dumps({"verdict": "sharp", "subject_blur": 0.7, "reason": "sharp at eyes"}), now),
        )
        conn.execute(
            "INSERT INTO analyses (image_id, kind, version, input_hash, result, created_at) "
            "VALUES (?, 'burst', 'burst@3', ?, ?, ?)",
            (
                iid,
                qhash,
                catalog.dumps(
                    {
                        "burst_id": burst_id,
                        "size": 3,
                        "rank": idx,
                        "position": idx,
                        "best": image_ids[0],
                        "gap": 0.1 * (idx - 1),
                        "closed_eyes": 1 if idx == 1 else 0,
                        "issues": ["1 blinking"] if idx == 1 else [],
                    }
                ),
                now,
            ),
        )
        conn.execute(
            "INSERT INTO analyses (image_id, kind, version, input_hash, result, created_at) "
            "VALUES (?, 'look', 'look@2', ?, ?, ?)",
            (
                iid,
                qhash,
                catalog.dumps(
                    {
                        "luma": 0.45,
                        "clip_high": 0.01,
                        "clip_low": 0.01,
                        "lum_p01": 0.05,
                        "lum_p50": 0.45,
                        "lum_p99": 0.9,
                    }
                ),
                now,
            ),
        )
        conn.execute(
            "INSERT INTO faces (image_id, idx, box, score, source, blink_l, blink_r, smile, sharpness, cut_off, track) "
            "VALUES (?, 0, ?, 0.95, 'yunet', ?, ?, 0.7, 0.7, 0, 1)",
            (iid, catalog.dumps([0.2, 0.15, 0.25, 0.35]), 0.8 if idx == 1 else 0.1, 0.8 if idx == 1 else 0.1),
        )
        _write_jpeg(previews.screen_path(cfg, qhash), color)
        _write_jpeg(previews.thumb_path(cfg, qhash), color, (160, 120))
    return {"folder_id": folder_id, "scene_id": scene_id, "burst_id": burst_id, "image_ids": image_ids}


def _seed_edit(conn, cfg: config.Config, folder_id: int, image_id: int) -> int:
    now = catalog.now()
    run_id = int(
        conn.execute(
            "INSERT INTO edit_runs (folder_id, look, started_at, finished_at) VALUES (?, 'neutral@1', ?, ?)",
            (folder_id, now, now),
        ).lastrowid
        or 0
    )
    recipe = {
        "schema": "rie.recipe/1",
        "engine": {"name": "rawtherapee", "version": "5.13", "base_profile": "d7100-base@1"},
        "params": {
            "white_balance": {"temperature_k": 5200, "tint": 1.0},
            "exposure": {"ev": 0.3, "highlight_compression": 10, "shadows": 15},
            "color": {"vibrance": 8, "saturation": 0},
            "geometry": {"rotate_deg": 0.0},
        },
        "provenance": {
            "white_balance.temperature_k": {"source": "agent:wb@3", "confidence": 0.85},
            "white_balance.tint": {"source": "agent:wb@3", "confidence": 0.85},
            "exposure.ev": {"source": "agent:exposure@1", "confidence": 0.82},
            "geometry.rotate_deg": {"source": "human:review", "locked": True},
        },
    }
    review.save_recipe(conn, image_id, recipe, f"edit-run:{run_id}")
    conn.execute(
        "INSERT INTO proposals (image_id, run_id, agent, params, as_shot, applied, confidence, band, rationale, "
        "evidence, flags, created_at) VALUES (?, ?, 'wb@3', ?, '{}', ?, 0.85, 'apply', 'C5 warm indoor', ?, '[]', ?)",
        (
            image_id,
            run_id,
            catalog.dumps({"white_balance": {"temperature_k": 5200, "tint": 1.0}}),
            catalog.dumps({"white_balance": {"temperature_k": 5200, "tint": 1.0}}),
            catalog.dumps({"camera": {"temp": 5500, "green": 1.02}}),
            now,
        ),
    )
    before = cfg.paths.cache / "renders" / "cache" / "aa" / f"before_{image_id}.jpg"
    after = cfg.paths.cache / "renders" / "cache" / "bb" / f"after_{image_id}.jpg"
    _write_jpeg(before, (90, 90, 90), (640, 480))
    _write_jpeg(after, (130, 125, 120), (640, 480))
    conn.execute(
        "INSERT INTO edits (image_id, run_id, look, review, reasons, qa, before, after, updated_at) "
        "VALUES (?, ?, 'neutral@1', 1, '[]', '[]', ?, ?, ?)",
        (image_id, run_id, str(before), str(after), now),
    )
    return run_id


def test_migration_0003_creates_phase3_tables(tmp_path):
    conn = catalog.connect(tmp_path / "catalog.db")
    assert catalog.schema_version(conn) >= 3
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"claude_runs", "claude_cache", "burst_suggestions", "taste_proposals"} <= tables


def test_taste_notes_and_proposals(tmp_path):
    cfg = _make_cfg(tmp_path)
    conn = catalog.connect(cfg.catalog_path)
    assert taste.read_notes(cfg) == ""

    taste.append_note(cfg, "Keep candid laughs even with squinted eyes", section="Culling")
    assert "Keep candid laughs" in taste.read_notes(cfg)

    p1 = taste.propose_note(conn, "Prefer slightly warmer indoor portraits", examples=["DSC_0001.NEF"])
    p_dup = taste.propose_note(conn, "prefer slightly warmer indoor portraits")
    assert p_dup["id"] == p1["id"]
    assert len(taste.list_proposals(conn, status="pending")) == 1

    approved = taste.decide_proposal(
        conn, cfg, p1["id"], "approve", edited_text="Keep indoor skin warm", section="Editing"
    )
    assert approved["status"] == "approved"
    assert "Keep indoor skin warm" in taste.read_notes(cfg)

    p2 = taste.propose_note(conn, "Reject all tight crops")
    dismissed = taste.decide_proposal(conn, cfg, p2["id"], "dismiss")
    assert dismissed["status"] == "dismissed"
    assert "Reject all tight crops" not in taste.read_notes(cfg)


def test_burst_sheet_and_culling_sort_integration(tmp_path):
    cfg = _make_cfg(tmp_path)
    conn = catalog.connect(cfg.catalog_path)
    seed = _seed_folder_with_burst(conn, cfg)

    built = sheets.build_burst_sheet(conn, cfg, seed["burst_id"])
    assert built.path.is_file()
    assert max(built.width, built.height) <= sheets.SHEET_MAX
    assert len(built.frames) == 3
    # Second build hits the sheet cache directly.
    again = sheets.build_burst_sheet(conn, cfg, seed["burst_id"])
    assert again.cache_key == built.cache_key

    rec = bursts.record_burst_suggestion(
        conn,
        seed["burst_id"],
        best=2,
        reason="#2: open eyes and natural smile; #1 is blinking",
        ranking=[2, 3, 1],
        rejects=[1],
        source="claude:cull@1",
        prompt_version="cull@1",
    )
    assert rec["best_image_id"] == seed["image_ids"][1]

    piles.sort_folder(conn, seed["folder_id"])
    rows = {r["image_id"]: dict(r) for r in conn.execute("SELECT image_id, pile, decision, reason FROM suggestions")}
    assert rows[seed["image_ids"][1]]["decision"] == "keep"
    assert rows[seed["image_ids"][1]]["pile"] == "your_call"
    assert rows[seed["image_ids"][1]]["reason"].startswith("Claude:")
    assert rows[seed["image_ids"][0]]["decision"] == "reject"
    assert rows[seed["image_ids"][0]]["pile"] == "your_call"


# --- Claude's calls when a folder is grouped again (ADR 0026) -------------------------------------------------------

# Four bursts of one scene: frames 0.3-0.4 s apart, 10 s between bursts.
SHOOT = {
    "DSC_0001.NEF": "2026-11-20T10:00:00.0",
    "DSC_0002.NEF": "2026-11-20T10:00:00.3",
    "DSC_0003.NEF": "2026-11-20T10:00:00.6",
    "DSC_0004.NEF": "2026-11-20T10:00:10.0",
    "DSC_0005.NEF": "2026-11-20T10:00:10.4",
    "DSC_0006.NEF": "2026-11-20T10:00:20.0",
    "DSC_0007.NEF": "2026-11-20T10:00:20.4",
    "DSC_0008.NEF": "2026-11-20T10:00:30.0",
    "DSC_0009.NEF": "2026-11-20T10:00:30.4",
}


def _add_photo(conn, folder_id: int, name: str, taken: str) -> int:
    """A photo as the scan and the analysis leave it: sharp, well exposed, no faces."""
    now = catalog.now()
    image_id = int(
        conn.execute(
            "INSERT INTO images (folder_id, name, kind, size, mtime_ns, quick_hash, state, capture_time, meta, "
            "scanned_at) VALUES (?, ?, 'raw', 1000, 1, ?, 'present', ?, ?, ?)",
            (folder_id, name, f"sha256:{name}", taken, catalog.dumps({"focal_length": 35.0, "fnumber": 2.0}), now),
        ).lastrowid
        or 0
    )
    results = {
        "focus": {"verdict": "sharp", "subject_blur": 0.5, "reason": "sharp at the AF point"},
        "look": {"luma": 0.45, "clip_high": 0.0, "clip_low": 0.0, "lum_p01": 0.05, "lum_p50": 0.45, "lum_p99": 0.9},
    }
    for kind, result in results.items():
        conn.execute(
            "INSERT INTO analyses (image_id, kind, version, input_hash, result, created_at) "
            "VALUES (?, ?, 'v', ?, ?, ?)",
            (image_id, kind, f"sha256:{name}", catalog.dumps(result), now),
        )
    return image_id


def _seed_shoot(conn) -> tuple[int, dict[str, int]]:
    """A folder of the `SHOOT` photos, analysed and not grouped yet; the image ids by name."""
    now = catalog.now()
    folder_id = int(
        conn.execute(
            "INSERT INTO folders (drive_uuid, path, name, opened_at, scanned_at, analyzed_at, claude) "
            "VALUES ('', '/path/to/shoot', 'shoot', ?, ?, ?, 1)",
            (now, now, now),
        ).lastrowid
        or 0
    )
    return folder_id, {name: _add_photo(conn, folder_id, name, taken) for name, taken in SHOOT.items()}


def _cull_run(conn, folder_id: int) -> int:
    """A finished `rie claude cull` run, for Claude's calls to name."""
    return int(
        conn.execute(
            "INSERT INTO claude_runs (folder_id, kind, prompt_version, state, started_at) "
            "VALUES (?, 'cull', 'cull@1', 'done', ?)",
            (folder_id, catalog.now()),
        ).lastrowid
        or 0
    )


def _photos(ids: dict[str, int], *numbers: int) -> frozenset[int]:
    """The image ids of DSC_0001.NEF and so on, by number."""
    return frozenset(ids[f"DSC_{n:04d}.NEF"] for n in numbers)


def _frames_of(conn, group_id: int) -> frozenset[int]:
    return frozenset(
        int(r[0]) for r in conn.execute("SELECT image_id FROM group_members WHERE group_id = ?", (group_id,))
    )


def _folder_bursts(conn, folder_id: int) -> dict[int, frozenset[int]]:
    """The folder's bursts in shooting order, each with its frames."""
    rows = conn.execute(
        "SELECT id FROM groups WHERE folder_id = ? AND kind = 'burst' ORDER BY position", (folder_id,)
    ).fetchall()
    return {int(r["id"]): _frames_of(conn, int(r["id"])) for r in rows}


def _claude_calls(conn) -> dict[frozenset[int], dict[str, Any]]:
    """Claude's calls by the frames of the burst each is on, with every column but the burst's id."""
    return {
        _frames_of(conn, int(row["burst_id"])): {name: value for name, value in dict(row).items() if name != "burst_id"}
        for row in conn.execute("SELECT * FROM burst_suggestions").fetchall()
    }


def test_grouping_a_folder_again_keeps_claudes_calls(tmp_path):
    """Every `rie open` groups the folder two or three times; Claude's calls stay with the bursts they judged."""
    cfg = _make_cfg(tmp_path)
    conn = catalog.connect(cfg.catalog_path)
    folder_id, ids = _seed_shoot(conn)
    run_grouping(conn, folder_id)
    first, second = list(_folder_bursts(conn, folder_id))[:2]
    run_id = _cull_run(conn, folder_id)
    bursts.record_burst_suggestion(
        conn, first, best=2, reason="#2: eyes open; #1 blinks", ranking=[2, 3, 1], rejects=[1], run_id=run_id
    )
    bursts.record_burst_suggestion(conn, second, best=1, reason="#1: sharper", run_id=run_id)
    before = _claude_calls(conn)
    assert len(before) == 2

    run_grouping(conn, folder_id)
    run_grouping(conn, folder_id)
    assert _claude_calls(conn) == before  # each on the new burst of its frames, every column as it was
    one, two, three = (ids[name] for name in ("DSC_0001.NEF", "DSC_0002.NEF", "DSC_0003.NEF"))
    call = before[_photos(ids, 1, 2, 3)]
    assert (call["best_image_id"], catalog.loads(call["ranking"]), catalog.loads(call["reject_ids"])) == (
        two,
        [two, three, one],
        [one],
    )
    assert (call["reason"], call["source"], call["run_id"]) == ("#2: eyes open; #1 blinks", "claude:cull@1", run_id)

    # So the sort, and the personal model through it, still have Claude's call (ADR 0025).
    piles.sort_folder(conn, folder_id)
    features = {int(i): catalog.loads(f) for i, f in conn.execute("SELECT image_id, features FROM suggestions")}
    assert [[features[i][name] for name in claude.FEATURES] for i in (one, two, three)] == [
        [0.0, 3.0, 1.0],
        [1.0, 1.0, 0.0],
        [0.0, 2.0, 0.0],
    ]


def test_grouping_a_folder_again_drops_claudes_calls_on_bursts_that_changed(tmp_path):
    """A call on other frames is stale: a burst that gained or lost a photo, or whose photo changed, loses its call."""
    cfg = _make_cfg(tmp_path)
    conn = catalog.connect(cfg.catalog_path)
    folder_id, ids = _seed_shoot(conn)
    run_grouping(conn, folder_id)
    run_id = _cull_run(conn, folder_id)
    for burst_id in _folder_bursts(conn, folder_id):
        bursts.record_burst_suggestion(conn, burst_id, best=1, reason="#1: sharper", run_id=run_id)
    calls = _claude_calls(conn)
    assert set(calls) == {_photos(ids, 1, 2, 3), _photos(ids, 4, 5), _photos(ids, 6, 7), _photos(ids, 8, 9)}

    ids["DSC_0010.NEF"] = _add_photo(conn, folder_id, "DSC_0010.NEF", "2026-11-20T10:00:10.8")
    conn.execute("UPDATE images SET state = 'trashed' WHERE id = ?", (ids["DSC_0007.NEF"],))  # as Done culling does
    called = conn.execute("SELECT MAX(created_at) FROM burst_suggestions").fetchone()[0]
    changed = (datetime.fromisoformat(called) + timedelta(seconds=1)).isoformat(timespec="seconds")
    conn.execute(  # the file changed after Claude's call, so the scan read it again
        "UPDATE images SET quick_hash = 'sha256:changed', scanned_at = ? WHERE id = ?", (changed, ids["DSC_0009.NEF"])
    )
    run_grouping(conn, folder_id)
    assert list(_folder_bursts(conn, folder_id).values()) == [
        _photos(ids, 1, 2, 3),  # unchanged
        _photos(ids, 4, 5, 10),  # a new photo joined
        _photos(ids, 6),  # a photo left for the trash
        _photos(ids, 8, 9),  # the same photos, one of them changed
    ]
    assert _claude_calls(conn) == {_photos(ids, 1, 2, 3): calls[_photos(ids, 1, 2, 3)]}


def test_bounded_edits_respect_locks_clamp_and_undo(tmp_path):
    cfg = _make_cfg(tmp_path)
    conn = catalog.connect(cfg.catalog_path)
    seed = _seed_folder_with_burst(conn, cfg)
    iid = seed["image_ids"][0]
    _seed_edit(conn, cfg, seed["folder_id"], iid)

    res = edits.apply_bounded_deltas(
        conn,
        iid,
        {
            "exposure": {"ev": 3.5},  # clamped to +1.0
            "white_balance": {"temperature_k": -2500},  # clamped to -1000 K / -40 mired
            "geometry": {"rotate_deg": 1.5},  # locked by human:review -> skipped!
            "color": {"vibrance": 5},
        },
        "Brighten face slightly and cool indoor cast",
        source="claude:edit@1",
    )
    assert res["changed"] is True
    assert "geometry.rotate_deg" in res["skipped_locked"]
    assert "exposure.ev" in res["clamped"]
    assert "white_balance.temperature_k" in res["clamped"]
    assert res["applied"]["exposure"]["ev"] == pytest.approx(1.3, abs=1e-3)
    assert res["applied"]["color"]["vibrance"] == 13

    v_after, recipe = review.load_recipe(conn, iid)
    assert v_after == 2
    assert recipe["params"]["geometry"]["rotate_deg"] == 0.0  # locked value untouched

    undone = edits.undo_recipe(conn, iid)
    assert undone["restored_from"] == 1
    assert undone["version"] == 3
    _, restored = review.load_recipe(conn, iid)
    assert restored["params"]["exposure"]["ev"] == pytest.approx(0.3, abs=1e-3)


def test_mcp_tools_end_to_end_and_opt_out(tmp_path):
    cfg = _make_cfg(tmp_path)
    conn = catalog.connect(cfg.catalog_path)
    seed = _seed_folder_with_burst(conn, cfg)
    iid = seed["image_ids"][0]
    _seed_edit(conn, cfg, seed["folder_id"], iid)
    conn.close()

    server, tools = create_mcp_server(ServerContext(cfg=cfg))
    assert server is not None
    # Scoped pass server builds cleanly for every pass kind.
    for kind in PASS_TOOLS:
        scoped, _ = create_mcp_server(ServerContext(cfg=cfg, pass_kind=kind, folder_id=seed["folder_id"]))
        assert scoped is not None

    folders = tools.list_folders()
    assert len(folders) == 1
    assert "path" not in folders[0]  # no host filesystem path leaked

    img_info = tools.get_image(iid)
    assert img_info["name"] == "DSC_0001.NEF"
    assert "geometry.rotate_deg" in img_info["locked"]

    prev = tools.get_preview(iid, kind="pair")
    assert len(prev) == 2 and prev[1]["kind"] == "pair"

    crop = tools.crop_zoom(iid, [0.2, 0.15, 0.25, 0.35], kind="after")
    assert len(crop) == 2 and crop[1]["pixels"][0] > 0

    scene_edit = tools.propose_edit({"color": {"vibrance": 4}}, "Warm up scene vibrancy", scene_id=seed["scene_id"])
    assert scene_edit["count"] == 3 and scene_edit["changed"] == 3

    looks = tools.propose_look_variations(
        iid,
        "soft warm film",
        [{"label": "warm fade", "contrast": -8, "warmth": 10, "saturation": -5, "lift": 0.85}],
        render_previews=False,
    )
    assert len(looks["variations"]) == 1
    assert looks["variations"][0]["look"]["warmth"] == 10.0

    # Per-folder opt-out blocks MCP access to that folder.
    conn = catalog.connect(cfg.catalog_path)
    conn.execute("UPDATE folders SET claude = 0 WHERE id = ?", (seed["folder_id"],))
    conn.close()
    with pytest.raises(AssistantError, match="turned off"):
        tools.list_bursts(seed["folder_id"])


def _write_fake_claude(path: Path, script_body: str) -> Path:
    # A /bin/sh wrapper avoids Linux shebang failures when the repo path contains spaces.
    py_path = path.with_suffix(".py")
    py_path.write_text(script_body.lstrip("\n"), encoding="utf-8")
    sh_path = path.with_suffix(".sh")
    sh_path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{py_path}" "$@"\n', encoding="utf-8")
    sh_path.chmod(sh_path.stat().st_mode | stat.S_IEXEC)
    return sh_path


def test_headless_cull_pass_caches_and_resumes_after_rate_limit(tmp_path):
    cfg = _make_cfg(tmp_path)
    conn = catalog.connect(cfg.catalog_path)
    seed = _seed_folder_with_burst(conn, cfg)
    # Add a second burst so chunk_size=1 tests chunking + pause/resume.
    now = catalog.now()
    b2 = int(
        conn.execute(
            "INSERT INTO groups (folder_id, kind, parent_id, position) VALUES (?, 'burst', ?, 2)",
            (seed["folder_id"], seed["scene_id"]),
        ).lastrowid
        or 0
    )
    for pos, (name, qhash) in enumerate(
        [("DSC_0004.NEF", "sha256:" + "4" * 64), ("DSC_0005.NEF", "sha256:" + "5" * 64)], start=1
    ):
        iid = int(
            conn.execute(
                "INSERT INTO images (folder_id, name, kind, size, mtime_ns, quick_hash, state, capture_time, "
                "width, height, scanned_at) VALUES (?, ?, 'raw', 1000, 1, ?, 'present', ?, 6000, 4000, ?)",
                (seed["folder_id"], name, qhash, f"2026-11-20T10:01:0{pos}.0", now),
            ).lastrowid
            or 0
        )
        conn.execute(
            "INSERT INTO group_members (group_id, image_id, position, rank) VALUES (?, ?, ?, ?)", (b2, iid, pos, pos)
        )
        conn.execute(
            "INSERT INTO analyses (image_id, kind, version, input_hash, result, created_at) "
            "VALUES (?, 'burst', 'burst@3', ?, ?, ?)",
            (iid, qhash, catalog.dumps({"burst_id": b2, "size": 2, "rank": pos, "position": pos}), now),
        )
        _write_jpeg(previews.screen_path(cfg, qhash), (120, 110, 100))

    # Fake `claude` CLI: on first invocation records burst 1 via rie.mcp's helpers; on second simulates a rate limit.
    state_file = tmp_path / "fake_calls.txt"
    fake_claude = _write_fake_claude(
        tmp_path / "fake_claude.py",
        f"""
import json, sys
from pathlib import Path
sys.stdin.read()
args = sys.argv[1:]
mcp_cfg = json.loads(Path(args[args.index('--mcp-config') + 1]).read_text())
mcp_args = mcp_cfg['mcpServers']['rie']['args']
cfg_path = Path(mcp_args[mcp_args.index('--config') + 1])
run_id = int(mcp_args[mcp_args.index('--run-id') + 1])
items = [int(x) for x in mcp_args[mcp_args.index('--items') + 1].split(',') if x]
count_path = Path({str(state_file)!r})
call_no = int(count_path.read_text()) + 1 if count_path.exists() else 1
count_path.write_text(str(call_no))
print(json.dumps({{"type": "system", "subtype": "init", "model": "claude-test"}}))
if call_no == 2:
    print(json.dumps({{"type": "rate_limit_event", "status": "rejected"}}))
    print(json.dumps({{"type": "result", "is_error": True, "result": "Rate limit reached (429)"}}))
    sys.exit(1)
from rie import config
from rie.mcp.server import RieTools, ServerContext
ctx = ServerContext(
    cfg=config.load(cfg_path), pass_kind='cull', run_id=run_id, prompt_version='cull@1', item_ids=tuple(items)
)
tools = RieTools(ctx)
for bid in items:
    tools.suggest_frames(bid, best=2, reason='#2 is sharpest and eyes are open', ranking=[2, 1], rejects=[1])
    block = {{"type": "tool_use", "name": "mcp__rie__suggest_frames", "input": {{"burst_id": bid}}}}
    print(json.dumps({{"type": "assistant", "message": {{"content": [block]}}}}))
res = {{
    "type": "result", "is_error": False, "num_turns": 2, "total_cost_usd": 0.04,
    "usage": {{"input_tokens": 1000, "output_tokens": 100}},
}}
print(json.dumps(res))
""",
    )

    first = cull_pass.run_cull_pass(conn, cfg, seed["folder_id"], chunk_size=1, claude_cli=str(fake_claude))
    assert first.state == "paused"
    assert first.items_done == 1
    assert first.items_total == 2
    assert first.chunks_done == 1
    assert first.model == "claude-test"
    assert len(first.rate_limits) == 1

    # Resuming hits the cache for burst 1 and only sends burst 2 to Claude!
    resumed = cull_pass.run_cull_pass(conn, cfg, seed["folder_id"], chunk_size=1, claude_cli=str(fake_claude))
    assert resumed.state == "done"
    assert resumed.cached_hits == 1
    assert resumed.items_done == 2
    assert resumed.chunks_done == 1
    assert resumed.cost_usd == pytest.approx(0.04)

    # A third run hits cache for both bursts without spawning Claude at all.
    cached = cull_pass.run_cull_pass(conn, cfg, seed["folder_id"], chunk_size=1, claude_cli="nonexistent-binary")
    assert cached.state == "done"
    assert cached.cached_hits == 2
    assert cached.chunks_total == 0


def test_taste_pass_skips_without_disagreements_and_drafts_proposals(tmp_path):
    cfg = _make_cfg(tmp_path)
    conn = catalog.connect(cfg.catalog_path)
    seed = _seed_folder_with_burst(conn, cfg)

    # No disagreements yet -> skips calling Claude.
    empty = taste_pass.run_taste_pass(conn, cfg, seed["folder_id"], claude_cli="nonexistent-binary")
    assert empty.state == "done"
    assert empty.items_total == 0

    # Record a Claude pick on frame 2, while the owner keeps frame 3 -> disagreement!
    bursts.record_burst_suggestion(conn, seed["burst_id"], best=2, reason="#2 eyes open")
    conn.execute(
        "INSERT INTO decisions (image_id, decision, decided_by, reason, updated_at) "
        "VALUES (?, 'keep', 'owner', 'expression', ?)",
        (seed["image_ids"][2], catalog.now()),
    )

    fake_claude = _write_fake_claude(
        tmp_path / "fake_taste.py",
        """
import json, sys
from pathlib import Path
sys.stdin.read()
args = sys.argv[1:]
mcp_cfg = json.loads(Path(args[args.index('--mcp-config') + 1]).read_text())
mcp_args = mcp_cfg['mcpServers']['rie']['args']
cfg_path = Path(mcp_args[mcp_args.index('--config') + 1])
folder_id = int(mcp_args[mcp_args.index('--folder') + 1])
run_id = int(mcp_args[mcp_args.index('--run-id') + 1])
from rie import config
from rie.mcp.server import RieTools, ServerContext
ctx = ServerContext(
    cfg=config.load(cfg_path), pass_kind='taste', folder_id=folder_id, run_id=run_id, prompt_version='taste@1'
)
tools = RieTools(ctx)
assert len(tools.list_disagreements()) >= 1
tools.propose_taste_note('Prefer authentic mid-laugh expressions over posed frames', examples=['DSC_0003.NEF'])
res = {'type': 'result', 'is_error': False, 'total_cost_usd': 0.02, 'usage': {'input_tokens': 500, 'output_tokens': 80}}
print(json.dumps(res))
""",
    )
    summary = taste_pass.run_taste_pass(conn, cfg, seed["folder_id"], claude_cli=str(fake_claude))
    assert summary.state == "done"
    assert summary.extra["proposed"] == 1
    assert len(taste.list_proposals(conn, status="pending")) == 1


def test_headless_edit_pass_renders_qa_caches_and_tracks_ab(tmp_path):
    from rie.assistant import edit_pass

    cfg = _make_cfg(tmp_path)
    conn = catalog.connect(cfg.catalog_path)
    seed = _seed_folder_with_burst(conn, cfg)
    iid0, iid1 = seed["image_ids"][0], seed["image_ids"][1]
    _seed_edit(conn, cfg, seed["folder_id"], iid0)
    _seed_edit(conn, cfg, seed["folder_id"], iid1)

    rerendered: list[int] = []

    def fake_render(c, _cfg, image_id: int) -> Path:
        rerendered.append(image_id)
        out = cfg.paths.cache / "renders" / "cache" / "cc" / f"claude_{image_id}.jpg"
        _write_jpeg(out, (135, 130, 125), (640, 480))
        c.execute("UPDATE edits SET after = ?, updated_at = ? WHERE image_id = ?", (str(out), catalog.now(), image_id))
        return out

    fake_claude = _write_fake_claude(
        tmp_path / "fake_edit.py",
        f"""
import json, sys
from pathlib import Path
sys.stdin.read()
args = sys.argv[1:]
mcp_cfg = json.loads(Path(args[args.index('--mcp-config') + 1]).read_text())
mcp_args = mcp_cfg['mcpServers']['rie']['args']
cfg_path = Path(mcp_args[mcp_args.index('--config') + 1])
run_id = int(mcp_args[mcp_args.index('--run-id') + 1])
items = [int(x) for x in mcp_args[mcp_args.index('--items') + 1].split(',') if x]
from rie import config
from rie.mcp.server import RieTools, ServerContext
ctx = ServerContext(
    cfg=config.load(cfg_path), pass_kind='edit', run_id=run_id, prompt_version='edit@1', item_ids=tuple(items)
)
tools = RieTools(ctx)
for pid in items:
    if pid == {iid0}:
        tools.propose_edit({{'exposure': {{'ev': 0.2}}}}, 'Lift slightly dark face', image_ids=[pid])
res = {{
    'type': 'result', 'is_error': False, 'total_cost_usd': 0.03,
    'usage': {{'input_tokens': 1200, 'output_tokens': 150}},
}}
print(json.dumps(res))
""",
    )

    summary = edit_pass.run_edit_pass(
        conn,
        cfg,
        seed["folder_id"],
        chunk_size=2,
        claude_cli=str(fake_claude),
        rerender_fn=fake_render,
    )
    assert summary.state == "done"
    assert summary.items_done == 2
    assert summary.extra["adjusted"] == 1
    assert rerendered == [iid0]
    # Second run skips both via cache/proposal check without invoking Claude.
    second = edit_pass.run_edit_pass(
        conn,
        cfg,
        seed["folder_id"],
        chunk_size=2,
        claude_cli="nonexistent-binary",
        rerender_fn=fake_render,
    )
    assert second.state == "done"
    assert second.cached_hits == 2
    assert second.chunks_total == 0

    ab = edit_pass.ab_summary(conn, seed["folder_id"])
    assert ab["edited"] == 2
    assert ab["claude_adjusted"] == 1
    assert ab["local_only"] == 1


def test_look_pass_caches_variations(tmp_path):
    from rie.assistant import look_pass

    cfg = _make_cfg(tmp_path)
    assert cfg.paths.photos is not None
    conn = catalog.connect(cfg.catalog_path)
    seed = _seed_folder_with_burst(conn, cfg)
    iid = seed["image_ids"][0]
    _seed_edit(conn, cfg, seed["folder_id"], iid)
    (cfg.paths.photos / "shoot-1").mkdir(parents=True, exist_ok=True)
    # Create a fake rendered cache file so _variations_still_cached returns True.
    fake_key = "a" * 64
    _write_jpeg(cfg.paths.cache / "renders" / "cache" / "aa" / f"{fake_key}.jpg", (150, 140, 130))

    fake_claude = _write_fake_claude(
        tmp_path / "fake_look.py",
        f"""
import json, sys
from pathlib import Path
sys.stdin.read()
args = sys.argv[1:]
mcp_cfg = json.loads(Path(args[args.index('--mcp-config') + 1]).read_text())
mcp_args = mcp_cfg['mcpServers']['rie']['args']
cfg_path = Path(mcp_args[mcp_args.index('--config') + 1])
run_id = int(mcp_args[mcp_args.index('--run-id') + 1])
cache_key = mcp_args[mcp_args.index('--cache-key') + 1]
from rie import catalog, config
from rie.assistant import bursts
from rie.agents.looks import NEUTRAL
cfg = config.load(cfg_path)
c = catalog.connect(cfg.catalog_path)
payload = {{
    'image_id': {iid},
    'description': 'warm baby fade',
    'variations': [{{'label': 'warm fade', 'look': NEUTRAL.to_json(), 'key': {fake_key!r}}}],
}}
bursts.cache_put(c, 'look', cache_key, 'look@1', payload, run_id=run_id)
c.close()
res = {{
    'type': 'result', 'is_error': False, 'total_cost_usd': 0.02,
    'usage': {{'input_tokens': 400, 'output_tokens': 60}},
}}
print(json.dumps(res))
""",
    )

    first = look_pass.propose_looks_from_description(conn, cfg, iid, "warm baby fade", claude_cli=str(fake_claude))
    assert first["cached"] is False
    assert first["variations"][0]["label"] == "warm fade"

    second = look_pass.propose_looks_from_description(conn, cfg, iid, "warm baby fade", claude_cli="nonexistent-binary")
    assert second["cached"] is True
    assert second["variations"][0]["key"] == fake_key


def test_phase3_api_routes_and_cli_status(tmp_path, monkeypatch, capsys):
    from fastapi.testclient import TestClient

    from rie import cli
    from rie.api.app import create_app

    cfg = _make_cfg(tmp_path)
    conn = catalog.connect(cfg.catalog_path)
    seed = _seed_folder_with_burst(conn, cfg)
    iid = seed["image_ids"][0]
    _seed_edit(conn, cfg, seed["folder_id"], iid)
    bursts.record_burst_suggestion(conn, seed["burst_id"], best=2, reason="#2 eyes open", rejects=[1])
    edits.apply_bounded_deltas(conn, iid, {"exposure": {"ev": 0.25}}, "Brighten face", source="claude:interactive")
    prop = taste.propose_note(conn, "Keep natural window light warmth", examples=["DSC_0001.NEF"])
    conn.close()

    # Stub rerender for the undo route so the test stays self-contained without RawTherapee.
    def stub_rerender(c, _cfg, image_id: int) -> Path:
        p = cfg.paths.cache / "renders" / "cache" / "dd" / f"undo_{image_id}.jpg"
        _write_jpeg(p, (120, 120, 120))
        c.execute("UPDATE edits SET after = ?, updated_at = ? WHERE image_id = ?", (str(p), catalog.now(), image_id))
        return p

    monkeypatch.setattr(review, "rerender", stub_rerender)

    client = TestClient(create_app(cfg, start_jobs=False))

    status = client.get("/api/status").json()
    assert status["claude"]["enabled"] is True
    assert status["pending_taste_proposals"] == 1

    photos = client.get(f"/api/folders/{seed['folder_id']}/photos").json()
    assert photos[1]["burst"]["claude"]["is_best"] is True
    assert photos[0]["burst"]["claude"]["reject"] is True
    sort_conn = catalog.connect(cfg.catalog_path)
    piles.sort_folder(sort_conn, seed["folder_id"])  # as after `rie claude cull`
    sort_conn.close()
    assert client.get(f"/api/folders/{seed['folder_id']}/photos").json()[1]["reason"] == "Claude: #2 eyes open"

    ed = client.get(f"/api/folders/{seed['folder_id']}/edits").json()
    assert ed["edits"][0]["can_undo"] is True
    assert any(p["agent"] == "claude:interactive" for p in ed["edits"][0]["proposals"])

    undone = client.post(f"/api/photos/{iid}/undo", json={}).json()
    assert undone["version"] == 3
    assert undone["params"]["exposure"]["ev"] == pytest.approx(0.3, abs=1e-3)

    t_data = client.get("/api/taste").json()
    assert len(t_data["proposals"]) == 1
    appended = client.post("/api/taste/note", json={"text": "Prefer 35mm candid smiles", "section": "Culling"}).json()
    assert "Prefer 35mm candid smiles" in appended["notes"]

    decided = client.post(f"/api/taste/proposals/{prop['id']}", json={"action": "approve"}).json()
    assert decided["proposal"]["status"] == "approved"
    assert "Keep natural window light warmth" in decided["notes"]

    toggled = client.patch(f"/api/folders/{seed['folder_id']}/claude", json={"enabled": False}).json()
    assert toggled["claude"] is False
    blocked = client.post(f"/api/folders/{seed['folder_id']}/claude/cull", json={})
    assert blocked.status_code == 409
    # Switched off, the folder is sorted again without Claude's calls, and the culling view no longer shows them.
    photos = client.get(f"/api/folders/{seed['folder_id']}/photos").json()
    assert all(p["burst"]["claude"] is None for p in photos)
    assert not any(p["reason"].startswith("Claude") for p in photos)
    client.patch(f"/api/folders/{seed['folder_id']}/claude", json={"enabled": True})
    assert client.get(f"/api/folders/{seed['folder_id']}/photos").json()[1]["reason"] == "Claude: #2 eyes open"

    # CLI `rie claude status` works cleanly against a config file.
    cfg_toml = tmp_path / "test-config.toml"
    cfg_toml.write_text(
        f'[paths]\ncache = "{cfg.paths.cache}"\ndata = "{cfg.paths.data}"\n',
        encoding="utf-8",
    )
    assert cli.main(["--config", str(cfg_toml), "claude", "status"]) == 0
    assert "taste notes:" in capsys.readouterr().out
