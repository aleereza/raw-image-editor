"""Learning in the background, and asking only when a change is ready (ADR 0028)."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rie import catalog, cli, config, learning
from rie import edit as edit_mod
from rie.agents.context import Face, ImageContext
from rie.agents.looks import NEUTRAL
from rie.agents.proposal import Proposal
from rie.api.app import create_app
from rie.cull import piles


@pytest.fixture
def conn(tmp_path):
    cfg = config.parse({"paths": {"data": str(tmp_path / "data"), "cache": str(tmp_path / "cache")}})
    connection = catalog.connect(cfg.catalog_path)
    yield connection
    connection.close()


def culled(conn, folder_id, culled_at, outcomes):
    """A culled folder whose outcomes are (kind, suggestion, final, count) groups of made-up photos."""
    conn.execute(
        "INSERT INTO folders (id, path, name, opened_at, culled_at) VALUES (?, ?, ?, 'now', ?)",
        (folder_id, f"/path/to/shoot-{folder_id}", f"shoot-{folder_id}", culled_at),
    )
    n = 0
    for kind, suggestion, final, count in outcomes:
        for _ in range(count):
            n += 1
            image_id = folder_id * 1000 + n
            conn.execute(
                "INSERT INTO images (id, folder_id, name, kind, size, mtime_ns, quick_hash, scanned_at) "
                "VALUES (?, ?, ?, 'raw', 1, 0, 'q', 'now')",
                (image_id, folder_id, f"DSC_{n:04d}.NEF"),
            )
            conn.execute(
                "INSERT INTO cull_outcomes (folder_id, image_id, final, decided_by, suggestion, kind, at) "
                "VALUES (?, ?, ?, 'owner', ?, ?, 'now')",
                (folder_id, image_id, final, suggestion, kind),
            )


def test_migration_0004_creates_the_learned_table(conn):
    assert catalog.schema_version(conn) == 4
    columns = {r[1] for r in conn.execute("PRAGMA table_info(learned)")}
    assert {"learner", "key", "state", "title", "action", "evidence", "change", "seen", "decided_at"} <= columns


def test_nothing_is_ready_before_enough_folders_agree(conn):
    culled(conn, 1, "2026-11-20T10:00:00+00:00", [("eyes", "reject", "reject", 12)])
    assert learning.run(conn) == []
    progress = learning.overview(conn)["learning"]
    assert any("closed eyes: your final call matched the app's suggestion on 12 of 12 photos" in p for p in progress)
    assert any("composition: no culled photo of this kind yet" in p for p in progress)


def test_a_kind_that_agrees_is_ready_and_accepting_switches_the_trust_dial(conn):
    culled(conn, 1, "2026-11-20T10:00:00+00:00", [("eyes", "reject", "reject", 24), ("eyes", "reject", "keep", 1)])
    conn.execute("INSERT INTO folders (id, path, name, opened_at) VALUES (9, '/path/to/open', 'open', 'now')")
    waiting = learning.run(conn)
    assert [(i["learner"], i["key"], i["action"]) for i in waiting] == [
        ("trust", "eyes", "Decide closed eyes automatically")
    ]
    assert "24 of 25 photos (96%) over the last culled folder" in waiting[0]["title"]
    assert waiting[0]["evidence"] == {"agreement": 0.96, "agreed": 24, "photos": 25, "folders": 1}
    assert learning.run(conn) == waiting  # running again files nothing new
    assert learning.ready_count(conn) == 1

    item = learning.decide(conn, waiting[0]["id"], "accept")
    assert item["state"] == "accepted" and item["decided_at"]
    assert piles.trust_modes(conn)["eyes"] == "automatic"
    assert learning.run(conn) == [] and learning.ready_count(conn) == 0
    assert [i["state"] for i in learning.overview(conn)["decided"]] == ["accepted"]
    with pytest.raises(learning.LearningError):
        learning.decide(conn, item["id"], "accept")
    with pytest.raises(learning.UnknownItem):
        learning.decide(conn, 99, "accept")


def test_not_now_waits_until_another_folder_is_culled(conn):
    culled(conn, 1, "2026-11-20T10:00:00+00:00", [("duplicates", "reject", "reject", 30)])
    piles.set_trust(conn, "duplicates", "suggest")
    (item,) = learning.run(conn)
    assert learning.decide(conn, item["id"], "later")["state"] == "later"
    assert learning.run(conn) == []  # nothing new seen since the answer

    culled(conn, 2, "2026-11-27T10:00:00+00:00", [("duplicates", "reject", "reject", 5)])
    (again,) = learning.run(conn)
    assert again["key"] == "duplicates" and again["id"] != item["id"]
    assert "35 of 35 photos" in again["title"] and "2 culled folders" in again["title"]


def test_never_is_not_asked_again_until_the_owner_asks(conn):
    culled(conn, 1, "2026-11-20T10:00:00+00:00", [("expression", "reject", "reject", 20)])
    (item,) = learning.run(conn)
    assert learning.decide(conn, item["id"], "never")["state"] == "never"
    culled(conn, 2, "2026-11-27T10:00:00+00:00", [("expression", "reject", "reject", 20)])
    assert learning.run(conn) == []
    assert learning.decide(conn, item["id"], "again")["state"] == "ready"
    assert [i["id"] for i in learning.ready(conn)] == [item["id"]]


def test_an_item_that_no_longer_holds_is_withdrawn_and_comes_back_when_it_holds_again(conn):
    culled(conn, 1, "2026-11-20T10:00:00+00:00", [("composition", "reject", "reject", 20)])
    (item,) = learning.run(conn)
    culled(conn, 2, "2026-11-27T10:00:00+00:00", [("composition", "reject", "keep", 5)])
    assert learning.run(conn) == []
    assert conn.execute("SELECT state FROM learned WHERE id = ?", (item["id"],)).fetchone()[0] == "withdrawn"
    piles.set_trust(conn, "composition", "automatic")  # switched by hand: nothing to propose
    assert learning.run(conn) == []
    piles.set_trust(conn, "composition", "suggest")
    culled(conn, 3, "2026-11-29T10:00:00+00:00", [("composition", "reject", "reject", 100)])
    (back,) = learning.run(conn)
    assert back["id"] == item["id"] and back["state"] == "ready"


def test_the_api_lists_and_answers_ready_items_and_done_culling_runs_the_learners(tmp_path):
    cfg = config.parse({"paths": {"data": str(tmp_path / "data"), "cache": str(tmp_path / "cache")}})
    client = TestClient(create_app(cfg, start_jobs=False))
    conn = catalog.connect(cfg.catalog_path)
    assert client.get("/api/status").json()["learning_ready"] == 0
    culled(conn, 1, "2026-11-20T10:00:00+00:00", [("eyes", "reject", "reject", 25)])
    conn.execute("INSERT INTO folders (id, path, name, opened_at) VALUES (2, ?, 'open', 'now')", (str(tmp_path),))
    # Done culling on an empty folder: nothing moves, but the learners look at the catalog afterwards.
    done = client.post("/api/folders/2/done").json()
    assert done["learning"] == {"ready": 1}
    assert client.get("/api/status").json()["learning_ready"] == 1
    overview = client.get("/api/learning").json()
    (item,) = overview["ready"]
    assert item["key"] == "eyes" and client.get("/api/taste").json()["learning"]["ready"] == [item]

    assert client.post(f"/api/learning/{item['id']}", json={"decision": "maybe"}).status_code == 422
    assert client.post("/api/learning/99", json={"decision": "accept"}).status_code == 404
    answer = client.post(f"/api/learning/{item['id']}", json={"decision": "accept"}).json()
    assert answer["item"]["state"] == "accepted" and answer["ready"] == []
    assert client.get("/api/trust").json()["modes"]["eyes"] == "automatic"
    assert client.post(f"/api/learning/{item['id']}", json={"decision": "accept"}).status_code == 409
    conn.close()


def test_switching_a_kind_by_hand_withdraws_its_item(tmp_path):
    cfg = config.parse({"paths": {"data": str(tmp_path / "data"), "cache": str(tmp_path / "cache")}})
    conn = catalog.connect(cfg.catalog_path)
    culled(conn, 1, "2026-11-20T10:00:00+00:00", [("eyes", "reject", "reject", 25)])
    client = TestClient(create_app(cfg, start_jobs=False))  # the server's start files the item
    assert client.get("/api/status").json()["learning_ready"] == 1
    assert client.post("/api/trust", json={"kind": "eyes", "mode": "automatic"}).status_code == 200
    assert client.get("/api/status").json()["learning_ready"] == 0
    conn.close()


def test_rie_learn_lists_what_is_ready_and_what_is_still_learning(tmp_path, capsys):
    data = tmp_path / "data"
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(f'[paths]\ndata = "{data}"\ncache = "{tmp_path / "cache"}"\n')
    conn = catalog.connect(data / "catalog.db")
    culled(conn, 1, "2026-11-20T10:00:00+00:00", [("eyes", "reject", "reject", 25), ("composition", "keep", "keep", 3)])
    conn.close()
    assert cli.main(["--config", str(cfg_file), "learn"]) == 0
    out = capsys.readouterr().out
    assert "Ready for you" in out and "Decide closed eyes automatically?" in out
    assert "Still learning:" in out and "composition: your final call matched" in out


# --- edit adjustments per kind of scene (ADR 0029) -----------------------------------------------------------------

LOW_LIGHT = {"exposure_time": 1 / 60, "iso": 1600, "fnumber": 1.8, "flash_fired": False}  # about EV 3.6
DAYLIGHT = {"exposure_time": 1 / 500, "iso": 100, "fnumber": 8.0, "flash_fired": False}  # about EV 15
FLASH = {**LOW_LIGHT, "flash_fired": True}
A_FACE = Face(box=(0.3, 0.3, 0.2, 0.2), score=0.9, confirmed=True, cut_off=False)


def recipe(ev, temperature=5000, *, ev_source="agent:exposure@2", bias=None, wb_source="agent:wb@3"):
    ev_prov: dict[str, object] = (
        {"source": ev_source} if bias is None else {"source": learning.EDIT_SOURCE, "bias": bias}
    )
    if ev_source.startswith("human"):
        ev_prov["locked"] = True
    return {
        "params": {"exposure": {"ev": ev}, "white_balance": {"temperature_k": temperature, "tint": 1.0}},
        "provenance": {"exposure.ev": ev_prov, "white_balance.temperature_k": {"source": wb_source}},
    }


def exported(conn, folder_id, image_id, meta, *, people=True, start=None, final=None):
    """A photo the edit run gave `start` and the owner exported with `final` (the same recipe when untouched)."""
    if conn.execute("SELECT 1 FROM folders WHERE id = ?", (folder_id,)).fetchone() is None:
        conn.execute(
            "INSERT INTO folders (id, path, name, opened_at) VALUES (?, ?, ?, 'now')",
            (folder_id, f"/path/to/shoot-{folder_id}", f"shoot-{folder_id}"),
        )
    conn.execute(
        "INSERT INTO images (id, folder_id, name, kind, size, mtime_ns, quick_hash, scanned_at, meta) "
        "VALUES (?, ?, ?, 'raw', 1, 0, 'q', 'now', ?)",
        (image_id, folder_id, f"DSC_{image_id:04d}.NEF", json.dumps(meta)),
    )
    if people:
        conn.execute(
            "INSERT INTO faces (image_id, idx, box, landmarks, score, source, blink_l, blink_r, smile, sharpness) "
            "VALUES (?, 0, '[0.3, 0.3, 0.2, 0.2]', '{}', 0.9, 'whole', 0.1, 0.1, 0.5, 0.3)",
            (image_id,),
        )
    start = start or recipe(0.2)
    versions = [(start, "edit-run:1")] + ([(final, "human:review")] if final else [])
    for version, (r, source) in enumerate(versions, start=1):
        conn.execute(
            "INSERT INTO recipe_history (image_id, version, recipe, source, at) VALUES (?, ?, ?, ?, 'now')",
            (image_id, version, json.dumps(r), source),
        )
    conn.execute(
        "INSERT INTO exports (image_id, name, recipe_version, recipe_sha256, sha256, size, exported_at) "
        "VALUES (?, ?, ?, 'r', 's', 1, 'now')",
        (image_id, f"jpg/DSC_{image_id:04d}.jpg", len(versions)),
    )


def brightened(conn, folder_id, first, n, untouched=0, meta=LOW_LIGHT, *, by=0.3, start_ev=0.2, bias=None):
    """`n` photos the owner made brighter by `by` EV, then `untouched` ones they exported as the app had them."""
    start = recipe(start_ev, bias=bias)
    for i in range(n):
        exported(
            conn,
            folder_id,
            first + i,
            meta,
            start=start,
            final=recipe(round(start_ev + by, 2), ev_source="human:review"),
        )
    for i in range(untouched):
        exported(conn, folder_id, first + n + i, meta, start=start)


def test_kinds_of_scene_come_from_the_flash_the_light_and_the_faces():
    def ctx(meta, faces=()):
        return ImageContext(name="DSC_0001.NEF", path=Path("/path/to/shoot/DSC_0001.NEF"), meta=meta, faces=list(faces))

    assert learning.kind_of(ctx(LOW_LIGHT, [A_FACE])) == ("low-light-people", "low-light photos of people")
    assert learning.kind_of(ctx(DAYLIGHT)) == ("daylight-no-people", "daylight photos without people")
    assert learning.kind_of(ctx(FLASH, [A_FACE])) == ("flash-people", "flash photos of people")
    assert learning.kind_of(ctx({"iso": 100})) is None  # no shutter or aperture: no kind


def test_what_the_owner_moved_counts_any_adjustment_already_applied():
    exposure, warmth = learning.EXPOSURE, learning.WARMTH
    assert learning.preference(exposure, recipe(0.2), recipe(0.5, ev_source="human:review")) == (
        pytest.approx(0.3),
        True,
    )
    assert learning.preference(exposure, recipe(0.2), recipe(0.2)) == (0.0, False)
    # The edit run added 0.3 EV the owner accepted earlier: the owner still wants 0.3 EV more than the agents.
    assert learning.preference(exposure, recipe(0.5, bias=0.3), recipe(0.5, bias=0.3)) == (0.3, False)
    warmer = learning.preference(warmth, recipe(0.2), recipe(0.2, 5500, wb_source="human:review"))
    assert warmer == (pytest.approx(1e6 / 5000 - 1e6 / 5500), True)  # warmer is above zero, in mired


def test_an_adjustment_is_offered_once_most_exported_photos_of_a_kind_went_the_same_way(conn):
    brightened(conn, 1, 100, 6, untouched=1)
    for i in range(5):
        exported(conn, 1, 200 + i, DAYLIGHT, start=recipe(0.0))  # daylight photos the owner left alone
    assert learning.run(conn) == []  # one folder is not enough
    progress = learning.overview(conn)["learning"]
    assert (
        "Edits, low-light photos of people: 7 exported from 1 folder; by hand you made 6 brighter and 0 darker; "
        "0 warmer and 0 cooler." in progress
    )

    brightened(conn, 2, 300, 5, untouched=1)
    (item,) = learning.run(conn)
    assert item["key"] == "low-light-people:exposure.ev"
    assert item["action"] == "Brighten low-light photos of people by 0.3 EV in future edits"
    assert item["title"] == (
        "You made 11 of 13 exported low-light photos of people brighter than the app had them, over 2 folders, "
        "by 0.3 EV in the middle."
    )
    assert item["change"] == {"kind": "low-light-people", "param": "exposure.ev", "value": 0.3}


def test_an_adjustment_needs_most_photos_of_its_kind_to_lean_its_way(conn):
    brightened(conn, 1, 100, 4, untouched=3)
    brightened(conn, 2, 200, 4, untouched=3)
    assert learning.run(conn) == []  # 8 of 14 brighter: the middle is at 0.3 EV, but only 57 % lean that way


def test_an_accepted_adjustment_applies_in_future_edits_until_turned_off(conn):
    brightened(conn, 1, 100, 6, untouched=1)
    brightened(conn, 2, 300, 5, untouched=1)
    (item,) = learning.run(conn)
    learning.decide(conn, item["id"], "accept")
    in_use = learning.adjustments(conn)
    assert in_use["low-light-people:exposure.ev"]["value"] == 0.3
    assert [i["action"] for i in learning.overview(conn)["in_use"]] == [item["action"]]

    def composed(meta, faces, locked=None):
        ctx = ImageContext(name="DSC_0001.NEF", path=Path("/path/to/shoot/DSC_0001.NEF"), meta=meta, faces=faces)
        if locked:
            ctx.locked, ctx.locked_provenance = locked, {"exposure.ev": {"source": "human:review", "locked": True}}
        photo = edit_mod.PhotoEdit(ctx)
        photo.proposals["exposure"] = Proposal(
            "exposure@2", {"exposure": {"ev": 0.2}}, 0.95, "brighter", {"exposure": {"ev": 0.0}}
        )
        photo.proposals["white_balance"] = Proposal(
            "wb@3",
            {"white_balance": {"temperature_k": 5000, "tint": 1.0}},
            0.95,
            "neutral",
            {"white_balance": {"as_shot": True}},
        )
        edit_mod.compose(photo, NEUTRAL, in_use)
        return photo

    photo = composed(LOW_LIGHT, [A_FACE])
    assert photo.params["exposure"]["ev"] == 0.5 and photo.params["white_balance"]["temperature_k"] == 5000
    assert photo.provenance["exposure.ev"]["source"] == learning.EDIT_SOURCE
    assert photo.provenance["exposure.ev"]["bias"] == 0.3
    assert composed(DAYLIGHT, [A_FACE]).params["exposure"]["ev"] == 0.2  # another kind of scene
    assert composed(LOW_LIGHT, []).params["exposure"]["ev"] == 0.2
    assert composed(LOW_LIGHT, [A_FACE], locked={"exposure": {"ev": 1.0}}).params["exposure"]["ev"] == 1.0

    # Photos edited with the adjustment and exported as they were keep it: nothing new to ask.
    for i in range(6):
        exported(conn, 3, 500 + i, LOW_LIGHT, start=recipe(0.5, bias=0.3))
    assert learning.run(conn) == []

    # The owner keeps going further: a larger value replaces the one in use once accepted.
    brightened(conn, 4, 600, 20, start_ev=0.5, bias=0.3)
    (bigger,) = learning.run(conn)
    assert bigger["change"]["value"] == 0.6 and "The adjustment in use is 0.3 EV brighter." in bigger["title"]
    learning.decide(conn, bigger["id"], "accept")
    assert learning.adjustments(conn)["low-light-people:exposure.ev"]["value"] == 0.6
    states = dict(conn.execute("SELECT id, state FROM learned").fetchall())
    assert states == {item["id"]: "withdrawn", bigger["id"]: "accepted"}

    assert learning.decide(conn, bigger["id"], "off")["state"] == "later"
    assert learning.adjustments(conn) == {}
    assert learning.run(conn) == []  # it waits for more exported photos, as after Not now


def test_a_trust_dial_item_is_switched_back_on_the_dial_not_turned_off(conn):
    culled(conn, 1, "2026-11-20T10:00:00+00:00", [("eyes", "reject", "reject", 25)])
    (item,) = learning.run(conn)
    learning.decide(conn, item["id"], "accept")
    with pytest.raises(learning.LearningError, match="trust dial"):
        learning.decide(conn, item["id"], "off")
