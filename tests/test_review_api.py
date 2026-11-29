"""Phase 2's review routes: edits, previews from the cache only, review actions, looks (no rendering needed)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from rie import catalog, config, review
from rie.api.app import create_app
from rie.assistant import edits as claude_edits
from rie.engine.recipe import SCHEMA


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = config.parse({"paths": {"data": str(tmp_path / "data"), "cache": str(tmp_path / "cache")}})
    conn = catalog.connect(cfg.catalog_path)
    shoot = tmp_path / "shoot"
    shoot.mkdir()
    folder = conn.execute(
        "INSERT INTO folders (drive_uuid, path, name, opened_at) VALUES ('', ?, 'shoot', ?)",
        (str(shoot), catalog.now()),
    ).lastrowid
    scene = conn.execute("INSERT INTO groups (folder_id, kind, position) VALUES (?, 'scene', 0)", (folder,)).lastrowid
    preview = cfg.paths.cache / "renders" / "cache" / "ab" / ("ab" * 32 + ".jpg")
    preview.parent.mkdir(parents=True)
    preview.write_bytes(b"\xff\xd8\xff\xd9")
    images = []
    for n in range(2):
        image = conn.execute(
            "INSERT INTO images (folder_id, name, kind, size, mtime_ns, quick_hash, scanned_at) "
            "VALUES (?, ?, 'raw', 1, 1, ?, ?)",
            (folder, f"DSC_000{n}.NEF", f"q{n}", catalog.now()),
        ).lastrowid
        burst = conn.execute(
            "INSERT INTO groups (folder_id, kind, parent_id, position) VALUES (?, 'burst', ?, ?)", (folder, scene, n)
        ).lastrowid
        conn.execute("INSERT INTO group_members (group_id, image_id, position) VALUES (?, ?, 0)", (burst, image))
        recipe = {
            "schema": SCHEMA,
            "params": {"exposure": {"ev": 0.4}},
            "provenance": {"exposure.ev": {"source": "agent:exposure@1"}},
        }
        review.save_recipe(conn, int(image or 0), recipe, "edit-run:1")
        conn.execute(
            "INSERT INTO edits (image_id, look, review, reasons, before, after, updated_at) "
            "VALUES (?, 'neutral@1', ?, '[\"exposure: applied halfway\"]', ?, ?, ?)",
            (image, int(n == 0), str(preview), str(tmp_path / "outside.jpg"), catalog.now()),
        )
        images.append(image)
    monkeypatch.setattr(review, "rerender", lambda conn, cfg, image_id: preview)
    return cfg, conn, TestClient(create_app(cfg, start_jobs=False)), folder, images


def test_the_folders_edits(env):
    _cfg, _conn, client, folder, images = env
    data = client.get(f"/api/folders/{folder}/edits").json()
    assert [e["id"] for e in data["edits"]] == images
    assert data["edits"][0]["review"] is True and data["edits"][0]["has_before"] is True
    assert data["edits"][0]["has_after"] is False  # the path is gone
    assert data["looks"][0]["id"] == "neutral@1"
    assert data["no_override_share"] == 1.0


def test_the_edits_carry_the_noise_agents_facts_and_the_base_profile(env):
    _cfg, conn, client, folder, images = env
    run_id = int(
        conn.execute(
            "INSERT INTO edit_runs (folder_id, look, started_at) VALUES (?, 'neutral@1', ?)", (folder, catalog.now())
        ).lastrowid
        or 0
    )
    conn.execute("UPDATE edits SET run_id = ? WHERE image_id = ?", (run_id, images[0]))
    lens = "Unknown (1F 54 68 68 24 24 14 00)"  # a lens exiftool does not name; the noise agent knows it
    evidence = f'{{"iso": 3200, "effective_iso": 4525, "lens": "{lens}", "lensfun": ["distortion"], "probe": [1, 2]}}'
    conn.execute(
        "INSERT INTO proposals (image_id, run_id, agent, params, as_shot, applied, confidence, band, rationale, "
        "evidence, created_at) VALUES (?, ?, 'baseline@1', ?, '{}', ?, 1.0, 'apply', 'ISO 3200', ?, ?)",
        (images[0], run_id, '{"detail": {"nr_luma": 20}}', '{"detail": {"nr_luma": 20}}', evidence, catalog.now()),
    )
    _version, recipe = review.load_recipe(conn, images[0])
    recipe["engine"] = {"name": "rawtherapee", "version": "5.13", "base_profile": "d7100-base@1"}
    review.save_recipe(conn, images[0], recipe, "edit-run:2")
    conn.commit()
    edits = client.get(f"/api/folders/{folder}/edits").json()["edits"]
    (baseline,) = edits[0]["proposals"]
    assert baseline["facts"] == {
        "iso": 3200,
        "effective_iso": 4525,
        "lens": "Tokina AT-X M100 100mm f/2.8 Pro D Macro AF",
        "lensfun": ["distortion"],
    }
    assert edits[0]["base_profile"] == "d7100-base@1"
    assert edits[1]["base_profile"] is None  # a recipe that names no engine


def test_previews_come_only_from_the_render_cache(env):
    _cfg, _conn, client, _folder, images = env
    assert client.get(f"/api/photos/{images[0]}/preview/before").status_code == 200
    assert client.get(f"/api/photos/{images[0]}/preview/after").status_code == 404
    assert client.get(f"/api/photos/{images[0]}/preview/sidecar").status_code == 404
    assert client.get("/api/looklab/..%2F..%2Fcatalog").status_code == 404


def test_review_actions(env):
    _cfg, _conn, client, folder, images = env
    nudged = client.post(f"/api/photos/{images[0]}/nudge", json={"kind": "ev", "steps": -2}).json()
    assert nudged["params"]["exposure"]["ev"] == pytest.approx(0.1)
    assert nudged["provenance"]["exposure.ev"]["locked"] is True
    assert client.post(f"/api/photos/{images[0]}/nudge", json={"kind": "hue", "steps": 1}).status_code == 400
    locked = client.post(f"/api/photos/{images[1]}/lock", json={"key": "exposure.ev", "locked": True}).json()
    assert locked["provenance"]["exposure.ev"]["locked"] is True
    seen = client.post(f"/api/photos/{images[0]}/reviewed", json={"reviewed": True}).json()
    assert seen["reviewed"] is True
    reset = client.post(f"/api/photos/{images[0]}/reset", json={"group": "exposure"}).json()
    assert reset["params"]["exposure"]["ev"] == 0.0
    assert client.get(f"/api/folders/{folder}/edits").json()["no_override_share"] == 0.5


def test_accept_proposal_route(env):
    _cfg, conn, client, _folder, images = env
    run_id = int(
        conn.execute(
            "INSERT INTO edit_runs (folder_id, look, started_at) VALUES (?, 'neutral@1', ?)", (env[3], catalog.now())
        ).lastrowid
        or 0
    )
    conn.execute("UPDATE edits SET run_id = ? WHERE image_id = ?", (run_id, images[0]))
    conn.execute(
        "INSERT INTO proposals (image_id, run_id, agent, params, as_shot, applied, confidence, band, rationale, "
        "created_at) VALUES (?, ?, 'geometry@4', ?, ?, '{}', 0.44, 'as_shot', 'level the lines', ?)",
        (images[0], run_id, '{"geometry": {"rotate_deg": -3.65}}', '{"geometry": {"rotate_deg": 0.0}}', catalog.now()),
    )
    conn.commit()
    accepted = client.post(f"/api/photos/{images[0]}/accept", json={"group": "geometry"}).json()
    assert accepted["params"]["geometry"]["rotate_deg"] == pytest.approx(-3.65)
    assert accepted["provenance"]["geometry.rotate_deg"]["locked"] is True
    assert client.post(f"/api/photos/{images[0]}/accept", json={"group": "color"}).status_code == 400


def test_looks_are_saved_in_versions(env):
    _cfg, _conn, client, _folder, images = env
    look = client.get(f"/api/folders/{env[3]}/edits").json()["looks"][0]
    first = client.post("/api/looks", json={"name": "Indoor family", "look": {**look, "contrast": 8}}).json()
    second = client.post("/api/looks", json={"name": "indoor-family", "look": {**look, "warmth": 5}}).json()
    assert (first["id"], second["id"]) == ("indoor-family@1", "indoor-family@2")
    assert client.post("/api/looks", json={"name": "neutral", "look": look}).status_code == 400
    used = client.post(f"/api/photos/{images[0]}/look", json={"look": "indoor-family@1", "scene": False}).json()
    assert used["photo"]["look"] == "indoor-family@1"
    assert used["photo"]["params"]["tone"]["contrast"] == 8


def test_the_history_says_who_made_each_version_and_what_it_changed(env):
    _cfg, _conn, client, _folder, images = env
    photo = images[0]
    client.post(f"/api/photos/{photo}/nudge", json={"kind": "ev", "steps": -2})  # v2: +0.4 → +0.1 EV, locked
    client.post(f"/api/photos/{photo}/lock", json={"key": "exposure.ev", "locked": False})  # v3
    client.post(f"/api/photos/{photo}/reset", json={"group": "exposure"})  # v4: as shot, locked
    data = client.get(f"/api/photos/{photo}/history").json()
    assert (data["image_id"], data["version"]) == (photo, 4)
    versions = data["versions"]
    assert [v["version"] for v in versions] == [4, 3, 2, 1]  # newest first
    assert [v["label"] for v in versions] == [
        "you: reset to as shot",
        "you: unlocked",
        "you: nudge",
        "the agents (edit run 1)",
    ]
    assert [v["kind"] for v in versions] == ["owner", "owner", "owner", "agents"]
    assert [v["current"] for v in versions] == [True, False, False, False]
    assert [v["source"] for v in versions] == ["human:review"] * 3 + ["edit-run:1"]
    assert all(v["at"] for v in versions) and [v["first"] for v in versions] == [False, False, False, True]

    (first,) = versions[3]["groups"]
    assert first == {
        "group": "exposure",
        "old": None,  # nothing before the first version
        "new": {"ev": 0.4},
        "values": [{"name": "ev", "old": None, "new": 0.4, "source": "agent:exposure@1"}],
        "locked": [],
        "unlocked": [],
    }
    (nudged,) = versions[2]["groups"]
    assert nudged["old"] == {"ev": 0.4} and nudged["new"]["ev"] == pytest.approx(0.1)
    assert [(v["name"], v["source"]) for v in nudged["values"]] == [("ev", "human:review")]
    assert nudged["locked"] == ["ev"]  # every change the owner makes is locked
    (unlocked,) = versions[1]["groups"]
    assert (unlocked["values"], unlocked["locked"], unlocked["unlocked"]) == ([], [], ["ev"])
    (reset,) = versions[0]["groups"]
    assert [(v["name"], v["old"], v["new"]) for v in reset["values"]] == [
        ("ev", pytest.approx(0.1), 0.0),
        ("highlight_compression", None, 0),
        ("shadows", None, 0),
    ]
    assert reset["locked"] == ["ev", "highlight_compression", "shadows"]
    assert client.get("/api/photos/999/history").status_code == 404


def test_going_back_to_a_version_restores_it_as_a_new_one(env):
    _cfg, _conn, client, _folder, images = env
    photo = images[0]
    client.post(f"/api/photos/{photo}/nudge", json={"kind": "ev", "steps": 1})  # v2: +0.55 EV, locked
    back = client.post(f"/api/photos/{photo}/undo", json={"version": 1}).json()
    assert back["version"] == 3 and back["params"]["exposure"]["ev"] == pytest.approx(0.4)
    versions = client.get(f"/api/photos/{photo}/history").json()["versions"]
    assert (versions[0]["label"], versions[0]["source"]) == ("you: back to v1", "human:undo@v1")
    (change,) = versions[0]["groups"]
    assert [(v["old"], v["new"]) for v in change["values"]] == [(pytest.approx(0.55), pytest.approx(0.4))]
    assert change["unlocked"] == ["ev"]  # v1's value was the agent's, not locked
    assert [v["same_as_current"] for v in versions] == [True, False, True]
    assert client.post(f"/api/photos/{photo}/undo", json={"version": 1}).json()["version"] == 3  # nothing to do


def test_the_history_names_claude_the_sidecar_looks_and_base_profiles(env):
    _cfg, conn, client, _folder, images = env
    photo = images[1]
    reason = "the face is a little bright"
    claude_edits.apply_bounded_deltas(conn, photo, {"exposure": {"ev": -0.2}}, reason, source="claude:edit@1")
    claude_edits.apply_bounded_deltas(conn, photo, {"color": {"vibrance": 5}}, "a touch more colour")
    look = client.get(f"/api/folders/{env[3]}/edits").json()["looks"][0]
    client.post("/api/looks", json={"name": "indoor family", "look": {**look, "contrast": 8}})
    client.post(f"/api/photos/{photo}/look", json={"look": "indoor-family@1", "scene": False})
    _version, recipe = review.load_recipe(conn, photo)
    recipe["params"]["geometry"] = {"rotate_deg": 1.5}
    recipe["provenance"]["geometry.rotate_deg"] = {"source": "human:rawtherapee", "locked": True}
    review.save_recipe(conn, photo, recipe, "rawtherapee-sidecar")
    recipe["engine"] = {"name": "rawtherapee", "version": "5.13", "base_profile": "d7100-base@2"}
    review.save_recipe(conn, photo, recipe, "base-profile-test")
    conn.commit()

    versions = client.get(f"/api/photos/{photo}/history").json()["versions"]
    assert [(v["version"], v["kind"], v["label"]) for v in versions] == [
        (6, "other", "base-profile-test"),
        (5, "sidecar", "your RawTherapee sidecar"),
        (4, "look", "you: look indoor-family@1"),
        (3, "claude", "Claude, asked in Claude Code"),
        (2, "claude", "Claude polish (edit@1)"),
        (1, "agents", "the agents (edit run 1)"),
    ]
    assert (versions[0]["groups"], versions[0]["base_profile"]) == ([], {"old": "d7100-base@1", "new": "d7100-base@2"})
    assert [v["base_profile"] for v in versions[1:]] == [None] * 5
    (turned,) = versions[1]["groups"]
    assert (turned["group"], turned["old"], turned["new"]) == ("geometry", {}, {"rotate_deg": 1.5})
    assert turned["locked"] == ["rotate_deg"]
    tone = next(g for g in versions[2]["groups"] if g["group"] == "tone")
    assert tone["new"]["contrast"] == 8 and "contrast" in tone["locked"]  # a look locks what it sets
    assert [v["why"] for v in versions] == [None, None, None, "a touch more colour", reason, None]
    (darker,) = versions[4]["groups"]
    assert [(v["name"], v["old"], v["new"]) for v in darker["values"]] == [("ev", 0.4, pytest.approx(0.2))]
