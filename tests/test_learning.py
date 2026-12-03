"""Learning in the background, and asking only when a change is ready (ADR 0028)."""

import pytest
from fastapi.testclient import TestClient

from rie import catalog, cli, config, learning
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
