import json
import math
from pathlib import Path

import numpy as np
import pytest

from rie import catalog, config
from rie.analysis import focus, sharpness
from rie.cull import actions, claude, piles, rules
from rie.cull import model as model_mod
from tests import guard

SHARP = {"verdict": "sharp", "subject_blur": 0.3, "background_blur": 0.8, "reason": "the eyes are sharp"}
SOFT = {"verdict": "soft", "subject_blur": 2.4, "background_blur": 2.0, "reason": "the face is soft"}
LOOK = {"luma": 0.4, "clip_high": 0.0, "clip_low": 0.0}
MISSED = {
    "verdict": "missed",
    "subject": "eyes",
    "subject_blur": 2.2,
    "background_blur": 0.4,
    "reason": "focus missed: the background is sharper than the eyes",
}


def test_rules_in_order():
    single = {"size": 1, "rank": 1, "gap": 0.0}
    assert rules.suggest({}, SOFT, single, LOOK, [], {}).kind == "technical"
    assert rules.suggest({}, SOFT, single, LOOK, [], {}).decision == "reject"
    assert rules.suggest({}, SHARP, single, {"luma": 0.01, "clip_low": 0.95}, [], {}).reason == "almost black frame"
    keep = rules.suggest({}, SHARP, single, LOOK, [], {})
    assert (keep.decision, keep.kind, keep.reject_probability) == ("keep", "technical", 0.1)
    rated = rules.suggest({}, SOFT, single, LOOK, [], {"rating": 3})  # the app ignores ratings (ADR 0010)
    assert (rated.decision, rated.kind) == ("reject", "technical") and "rating" not in rated.features

    burst = {"size": 3, "rank": 2, "gap": 0.2, "position": 1, "issues": ["70% as sharp as the sharpest frame"]}
    frames = {10: (2, 1), 11: (1, 2), 12: (3, 3)}
    twin = rules.suggest({}, SHARP, {**burst, "duplicate_of": [11]}, LOOK, [], {}, frames)
    assert (twin.kind, twin.reason) == (
        "duplicates",
        "almost the same as #2, which is better; this one: 70% as sharp as the sharpest frame",
    )
    eyes = rules.suggest(
        {}, SHARP, {**burst, "closed_eyes": 1, "reason": "#2 is better: 1 of 3 blinking"}, LOOK, [], {}
    )
    assert (eyes.decision, eyes.kind) == ("reject", "eyes")
    moment = rules.suggest({}, SHARP, {**burst, "reason": "#2 is better"}, LOOK, [], {})
    assert (moment.decision, moment.kind) == ("reject", "expression")
    best = rules.suggest({}, SHARP, {**burst, "rank": 1, "gap": 0.0, "reason": "best: #2 of 3"}, LOOK, [], {})
    assert (best.decision, best.kind) == ("keep", "expression")


@pytest.mark.parametrize("verdict", ["soft", "missed", "motion", "shake"])
@pytest.mark.parametrize("size", [1, 3])
def test_borderline_focus_warns_instead_of_suggesting_a_keep(verdict, size):
    result = {"verdict": verdict, "subject_blur": 1.2, "background_blur": 0.5, "reason": "focus warning"}
    s = rules.suggest({}, result, {"size": size, "rank": 1}, LOOK, [], {})
    assert (s.decision, s.kind, s.reason) == ("reject", "technical", result["reason"])
    assert piles.pile_for(s.decision, s.kind, s.reject_probability, {"technical": "automatic"}) == "your_call"


def test_borderline_focus_preserves_other_rejects_and_unknown_focus_is_not_blur():
    borderline = {**SOFT, "subject_blur": 1.2}
    twin = {"size": 2, "rank": 2, "gap": 0.2, "duplicate_of": [1]}
    assert rules.suggest({}, borderline, twin, LOOK, [], {}, {1: (1, 1)}).kind == "duplicates"
    assert rules.suggest({}, borderline, {"size": 1, "closed_eyes": 1}, LOOK, [], {}).kind == "eyes"
    for result in ({}, {"verdict": "unknown", "subject_blur": None}):
        s = rules.suggest({}, result, {}, LOOK, [], {})
        assert s.decision == "keep" and s.reject_probability > piles.AUTO_KEEP


def test_dark_frames():
    single = {"size": 1, "rank": 1, "gap": 0.0}
    failed_flash = {**LOOK, "lum_p50": 0.024, "lum_p99": 0.24}  # a flash frame that came out about 4 EV under
    very = rules.suggest({}, SHARP, single, failed_flash, [], {})
    assert (very.decision, very.kind, very.reason) == ("reject", "technical", "very dark: about 4 EV under")
    assert piles.pile_for(very.decision, very.kind, very.reject_probability, {"technical": "automatic"}) == (
        "auto_reject"
    )
    assert rules.suggest({}, SOFT, single, failed_flash, [], {}).reason.startswith("very dark")  # before focus
    dim_look = {**LOOK, "lum_p50": 0.068, "lum_p99": 0.315}
    dim = rules.suggest({}, SHARP, single, dim_look, [], {})
    assert (dim.decision, dim.kind, dim.reason) == ("reject", "technical", "dark: about 3 EV under")
    assert piles.pile_for(dim.decision, dim.kind, dim.reject_probability, {"technical": "automatic"}) == "your_call"
    assert rules.suggest({}, SOFT, single, dim_look, [], {}).reason == "the face is soft"  # focus comes first
    lamp = rules.suggest({}, SHARP, single, {**LOOK, "lum_p50": 0.05, "lum_p99": 0.9}, [], {})
    assert lamp.decision == "keep"  # a dark room with a bright lamp in it is not a failed exposure
    burst = {"size": 3, "rank": 2, "gap": 0.2, "position": 1, "reason": "#2 is better: very dark"}
    assert rules.suggest({}, SHARP, burst, failed_flash, [], {}).kind == "technical"  # not expression
    assert rules.suggest({}, SHARP, single, LOOK, [], {}).decision == "keep"  # look@1 measures: as before
    assert {"lum_p01", "lum_p50", "lum_p99"} <= set(very.features) <= set(model_mod.FEATURES)


def test_a_missed_focus_far_from_a_sharp_af_point_is_the_owners_call():
    single = {"size": 1, "rank": 1, "gap": 0.0}
    modes = {"technical": "automatic"}
    clear = rules.suggest({}, MISSED, single, LOOK, [], {})  # analysed before the sort measured the AF point
    assert (clear.decision, clear.reason) == ("reject", MISSED["reason"])
    assert piles.pile_for(clear.decision, clear.kind, clear.reject_probability, modes) == "auto_reject"
    far = rules.suggest({}, {**MISSED, "af_blur": 0.3, "af_gap": 7.5}, single, LOOK, [], {})
    assert (far.decision, far.kind, far.reason) == (
        "reject",
        "technical",
        "the AF point is sharp, but the eyes away from it are soft",
    )
    assert piles.pile_for(far.decision, far.kind, far.reject_probability, modes) == "your_call"
    assert (far.features["af_blur"], far.features["af_gap"]) == (0.3, 7.5)
    assert {"af_blur", "af_gap"} <= set(far.features) <= set(model_mod.FEATURES)
    beside = rules.suggest({}, {**MISSED, "af_blur": 0.3, "af_gap": 0.9}, single, LOOK, [], {})
    assert beside.reason == MISSED["reason"]  # the AF point beside the face: the camera aimed at the person
    soft_af = rules.suggest({}, {**MISSED, "af_blur": 1.6, "af_gap": 7.5}, single, LOOK, [], {})
    assert soft_af.reason == MISSED["reason"]  # the camera's own point is soft too


def test_piles_follow_the_trust_dial():
    modes = {"technical": "automatic", "duplicates": "automatic", "eyes": "suggest"}
    assert piles.pile_for("reject", "technical", 0.925, modes) == "auto_reject"
    assert piles.pile_for("reject", "technical", 0.7, modes) == "your_call"  # not sure enough
    assert piles.pile_for("reject", "eyes", 0.99, modes) == "your_call"  # eyes are on suggest
    assert piles.pile_for("keep", "technical", 0.1, modes) == "auto_keep"


@pytest.mark.parametrize("burst", [{}, {"size": 2, "rank": 1}, {"size": 2, "rank": 2, "closed_eyes": 1}])
def test_low_eye_score_is_a_technical_reject_even_on_a_sharp_frame(burst):
    for score in (0, focus.EYE_REJECT_BELOW - 1):
        s = rules.suggest({}, {**SHARP, "version": focus.VERSION, "eye_score": score}, burst, LOOK, [], {})
        assert (s.decision, s.kind) == ("reject", "technical")
        assert f"{score}/100" in s.reason and str(focus.EYE_REJECT_BELOW) in s.reason
        assert piles.pile_for(s.decision, s.kind, s.reject_probability, {"technical": "automatic"}) == "auto_reject"
    for score in (None, focus.EYE_REJECT_BELOW, 100):
        s = rules.suggest({}, {**SHARP, "version": focus.VERSION, "eye_score": score}, burst, LOOK, [], {})
        assert s.reason == rules.suggest({}, SHARP, burst, LOOK, [], {}).reason
    earlier = rules.suggest({}, {**SHARP, "version": "focus@2", "eye_score": 0}, burst, LOOK, [], {})
    assert earlier.reason == rules.suggest({}, SHARP, burst, LOOK, [], {}).reason


# --- a folder in the catalog ---------------------------------------------------------------------------------------


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A folder of six photos with analysis results: a soft single, a sharp single, and a burst of three plus a
    RAW+JPEG single. Files are small stand-ins; the trash lives inside tmp_path."""
    cfg = config.parse({"paths": {"data": str(tmp_path / "data"), "cache": str(tmp_path / "cache")}})
    conn = catalog.connect(cfg.catalog_path)
    top = tmp_path / "drive"
    shoot = top / "Photos" / "shoot"
    shoot.mkdir(parents=True)
    monkeypatch.setattr(actions, "topdir_for", lambda conn, cfg, folder_id, folder: top)
    conn.execute("INSERT INTO folders (id, path, name, opened_at) VALUES (1, ?, 'shoot', 'now')", (str(shoot),))
    photos = [
        ("DSC_0001.NEF", None, SOFT, {"size": 1, "rank": 1, "gap": 0.0}),
        ("DSC_0002.NEF", "DSC_0002.JPG", SHARP, {"size": 1, "rank": 1, "gap": 0.0}),
        ("DSC_0003.NEF", None, SHARP, {"size": 3, "rank": 2, "gap": 0.3, "position": 1, "duplicate_of": [4]}),
        ("DSC_0004.NEF", None, SHARP, {"size": 3, "rank": 1, "gap": 0.0, "position": 2, "duplicate_of": [3]}),
        ("DSC_0005.NEF", None, SHARP, {"size": 3, "rank": 3, "gap": 0.1, "position": 3, "closed_eyes": 1}),
        ("DSC_0006.NEF", None, SHARP, {"size": 1, "rank": 1, "gap": 0.0}),
    ]
    conn.execute("INSERT INTO groups (id, folder_id, kind, position) VALUES (1, 1, 'burst', 0)")
    for i, (name, jpeg, focus_result, burst) in enumerate(photos, start=1):
        (shoot / name).write_bytes(b"raw" * i)
        if jpeg:
            (shoot / jpeg).write_bytes(b"jpeg")
        conn.execute(
            "INSERT INTO images (id, folder_id, name, kind, jpeg_name, size, mtime_ns, quick_hash, capture_time, "
            "scanned_at) VALUES (?, 1, ?, 'raw', ?, ?, 0, ?, ?, 'now')",
            (i, name, jpeg, 3 * i, f"q1:{i}", f"2026-05-01T10:00:0{i}"),
        )
        burst = {**burst, "burst_id": 1 if burst["size"] > 1 else None}
        for kind, result in (("focus", focus_result), ("burst", burst), ("look", LOOK)):
            conn.execute(
                "INSERT INTO analyses (image_id, kind, version, input_hash, result, created_at) "
                "VALUES (?, ?, 'v', ?, ?, 'now')",
                (i, kind, f"q1:{i}", json.dumps(result)),
            )
        if burst["size"] > 1:
            conn.execute(
                "INSERT INTO group_members (group_id, image_id, position, rank) VALUES (1, ?, ?, ?)",
                (i, burst["position"] - 1, burst["rank"]),
            )
    (shoot / "DSC_0001.NEF.pp3").write_text("[General]\nRank=0\n")
    piles.sort_folder(conn, 1)
    return cfg, conn, shoot, top


def pile_of(conn, image_id):
    return conn.execute("SELECT pile, decision, kind FROM suggestions WHERE image_id = ?", (image_id,)).fetchone()


def test_soft_frame_with_no_sharp_detail_in_the_stored_map(folder):
    _cfg, conn, _shoot, _top = folder
    # The face and eyes have no measurable detail, and there is no usable AF point.
    result = {
        "verdict": "soft",
        "subject": "frame",
        "subject_blur": 1.554,
        "face_blur": [None],
        "af_box": None,
        "reason": "the sharpest detail is soft",
    }
    conn.execute("UPDATE analyses SET result = ? WHERE image_id = 2 AND kind = 'focus'", (json.dumps(result),))
    actions.set_decision(conn, 2, "keep")

    def sort_with(blur):
        stored = {"rows": blur.shape[0], "cols": blur.shape[1], "blur": sharpness.encode_map(blur)}
        conn.execute(
            "INSERT OR REPLACE INTO analyses (image_id, kind, version, input_hash, result, created_at) "
            "VALUES (2, 'sharpness', 'v', 'q1:2', ?, 'now')",
            (json.dumps(stored),),
        )
        piles.sort_folder(conn, 1)
        return tuple(pile_of(conn, 2))

    review = ("your_call", "reject", "technical")
    piles.sort_folder(conn, 1)
    assert tuple(pile_of(conn, 2)) == review  # no stored map
    blur = np.full((30, 40), np.nan)
    assert sort_with(blur) == review
    blur.flat[:19] = 1.554
    assert sort_with(blur) == review  # too little evidence
    blur.flat[19] = 1.554
    assert sort_with(blur) == ("auto_reject", "reject", "technical")
    blur.flat[:136] = 1.554
    assert sort_with(blur) == ("auto_reject", "reject", "technical")
    reason = conn.execute("SELECT reason FROM suggestions WHERE image_id = 2").fetchone()[0]
    assert reason == "no sharp detail in any of 136 measured regions"
    assert actions.final_calls(conn, 1)[1].final == "keep"  # an explicit decision always wins
    piles.set_trust(conn, "technical", "suggest")
    assert sort_with(blur) == review
    piles.set_trust(conn, "technical", "automatic")
    blur[0, 0] = focus.SHARP  # even a small sharp patch may be intentional
    assert sort_with(blur) == review


def test_sorting_measures_the_af_point_on_the_stored_blur_map(tmp_path):
    """The sort measures the AF point from the blur map the analysis stored, so no photo is read again (ADR 0019)."""
    conn = catalog.connect(tmp_path / "catalog.db")
    conn.execute("INSERT INTO folders (id, path, name, opened_at) VALUES (1, '/shoot', 'shoot', 'now')")
    blur = np.full((30, 40), 2.0)
    blur[9:30, 12:29] = 0.3  # an object under the centre AF point, and the floor in front of it
    stored = {"version": "sharpness@1", "rows": 30, "cols": 40, "blur": sharpness.encode_map(blur), "noise": 1e-5}
    af = focus.af_box("C6", 1)
    far, beside = [0.1, 0.1, 0.05, 0.075], [0.44, 0.25, 0.12, 0.16]  # a small face far behind; one above the point
    for i, box in ((1, far), (2, beside), (3, far)):
        conn.execute(
            "INSERT INTO images (id, folder_id, name, kind, size, mtime_ns, quick_hash, capture_time, scanned_at) "
            "VALUES (?, 1, ?, 'raw', 1, 0, ?, ?, 'now')",
            (i, f"DSC_000{i}.NEF", f"q:{i}", f"2026-05-01T10:00:0{i}"),
        )
        conn.execute(
            "INSERT INTO faces (image_id, idx, box, score, source) VALUES (?, 0, ?, 0.9, 'whole')", (i, json.dumps(box))
        )
        results = {
            "focus": {**MISSED, "af_box": af, "subject_boxes": [box]},
            "burst": {"size": 1, "rank": 1, "gap": 0.0},
            "look": LOOK,
            **({"sharpness": stored} if i < 3 else {}),  # the third was analysed without a stored map
        }
        for kind, result in results.items():
            conn.execute(
                "INSERT INTO analyses (image_id, kind, version, input_hash, result, created_at) "
                "VALUES (?, ?, 'v', ?, ?, 'now')",
                (i, kind, f"q:{i}", json.dumps(result)),
            )
    piles.sort_folder(conn, 1)
    assert tuple(pile_of(conn, 1)) == ("your_call", "reject", "technical")
    assert tuple(pile_of(conn, 2)) == ("auto_reject", "reject", "technical")
    assert tuple(pile_of(conn, 3)) == ("auto_reject", "reject", "technical")
    reason, features = conn.execute("SELECT reason, features FROM suggestions WHERE image_id = 1").fetchone()
    assert reason == "the AF point is sharp, but the eyes away from it are soft"
    assert json.loads(features)["af_blur"] == pytest.approx(0.3)


def test_sort_folder_puts_photos_in_piles(folder):
    _cfg, conn, _shoot, _top = folder
    assert tuple(pile_of(conn, 1)) == ("auto_reject", "reject", "technical")
    assert tuple(pile_of(conn, 2)) == ("auto_keep", "keep", "technical")
    assert tuple(pile_of(conn, 3)) == ("auto_reject", "reject", "duplicates")
    assert tuple(pile_of(conn, 4)) == ("your_call", "keep", "expression")
    assert tuple(pile_of(conn, 5)) == ("your_call", "reject", "eyes")


def test_decisions_are_logged_with_the_app_suggestion(folder):
    _cfg, conn, _shoot, _top = folder
    actions.set_decision(conn, 1, "keep", reason="blur")
    row = conn.execute("SELECT action, pile, suggestion, kind, reason FROM decision_log").fetchone()
    assert tuple(row) == ("keep", "auto_reject", "reject", "technical", "blur")
    with pytest.raises(actions.CullError):
        actions.set_decision(conn, 1, "keep", reason="because")
    actions.set_reason(conn, 1, "exposure")  # too dark or too bright (ADR 0018)
    assert conn.execute("SELECT reason FROM decisions WHERE image_id = 1").fetchone()[0] == "exposure"


def decisions_of(conn):
    return dict(conn.execute("SELECT image_id, decision FROM decisions").fetchall())


def test_picking_a_frame_rejects_the_open_frames_of_its_burst_and_adds_a_keep(folder):
    _cfg, conn, _shoot, _top = folder
    assert actions.pick(conn, 5) == [5, 4]  # frame 3 is the app's own reject (auto-reject) and stays the app's
    assert decisions_of(conn) == {5: "keep", 4: "reject"}
    assert actions.pick(conn, 4) == [4]  # picking another frame adds a keep
    assert decisions_of(conn) == {4: "keep", 5: "keep"}
    actions.set_decision(conn, 5, "reject")  # moving the keep: the owner rejects the old one
    actions.set_decision(conn, 3, "keep")  # the owner rescues the app's reject
    assert actions.pick(conn, 4) == [4]  # the owner's keeps and rejects stay as they are
    assert decisions_of(conn) == {3: "keep", 4: "keep", 5: "reject"}
    actions.set_decision(conn, 3, None)  # the app's own reject again
    actions.set_decision(conn, 5, None)  # open again
    assert actions.pick(conn, 4) == [4, 5]  # only the open frame becomes a reject
    assert decisions_of(conn) == {3: None, 4: "keep", 5: "reject"}
    assert actions.pick(conn, 2) == [2]  # a single photo is a burst of one
    log = conn.execute("SELECT image_id, action, value FROM decision_log WHERE action = 'pick'").fetchall()
    assert [tuple(r) for r in log] == [(i, "pick", "reject_open") for i in (5, 4, 4, 4, 2)]


def test_rejecting_or_clearing_a_whole_burst(folder):
    _cfg, conn, _shoot, _top = folder
    actions.set_decision(conn, 4, "keep")
    assert actions.decide_burst(conn, 5, "reject") == [4, 5]  # frame 3 stays the app's reject
    assert decisions_of(conn) == {4: "reject", 5: "reject"}
    log = conn.execute("SELECT image_id, action, value, pile FROM decision_log WHERE action = 'burst'").fetchall()
    assert [tuple(r) for r in log] == [(4, "burst", "reject", "your_call"), (5, "burst", "reject", "your_call")]
    assert actions.decide_burst(conn, 4, "reject") == []  # nothing left to change
    assert actions.decide_burst(conn, 3, None) == [4, 5]  # clears every frame the owner decided
    assert decisions_of(conn) == {4: None, 5: None}
    assert actions.decide_burst(conn, 3, None) == []
    assert actions.decide_burst(conn, 2, "reject") == [2]  # a single photo is a burst of one
    assert actions.decide_burst(conn, 1, "reject") == []  # the app already rejects it on its own
    with pytest.raises(actions.CullError, match="only be rejected or cleared"):
        actions.decide_burst(conn, 4, "keep")
    with pytest.raises(actions.CullError, match="no photo"):
        actions.decide_burst(conn, 99, "reject")


def test_after_picks_the_apps_own_rejects_count_as_decided_automatically(folder):
    cfg, conn, _shoot, _top = folder
    assert actions.done_preview(conn, cfg, 1).open_bursts == 1  # frames 4 and 5 are open, nothing is kept
    actions.pick(conn, 5)
    actions.pick(conn, 4)  # a second keep
    actions.set_decision(conn, 5, "reject")  # moves the keep from 5 to 4
    preview = actions.done_preview(conn, cfg, 1)
    assert (preview.rejects, preview.undecided, preview.open_bursts) == (3, 0, 0)
    actions.done_culling(conn, cfg, 1, train=False)
    outcomes = {
        r["image_id"]: (r["final"], r["decided_by"], r["picked"]) for r in conn.execute("SELECT * FROM cull_outcomes")
    }
    assert outcomes[3] == ("reject", "accepted", 0)
    assert outcomes[4] == ("keep", "owner", 1)
    assert outcomes[5] == ("reject", "owner", 0)  # picked first, then rejected
    m = actions.metrics(conn, 1)
    assert (m.automatic, m.changed) == (4, 0)  # photos 1, 2, 3 and 6 as the app sorted them


def test_done_culling_trashes_rejects_with_their_files_and_restores_them(folder):
    cfg, conn, shoot, top = folder
    actions.set_decision(conn, 6, "reject")  # the owner rejects a photo from auto-keep
    actions.set_decision(conn, 3, "keep")  # and rescues one from auto-reject
    preview = actions.done_preview(conn, cfg, 1)
    assert (preview.rejects, preview.undecided, preview.auto, preview.open_bursts) == (2, 2, 2, 0)  # 3 is kept
    assert preview.files == 3  # DSC_0001.NEF, its sidecar, DSC_0006.NEF
    with guard.watch(shoot, top) as seen:
        result = actions.done_culling(conn, cfg, 1, train=False)
    assert seen.violations() == []
    assert (result.trashed, result.files, result.kept) == (2, 3, 4)
    assert sorted(p.name for p in shoot.iterdir()) == [
        "DSC_0002.JPG",
        "DSC_0002.NEF",
        "DSC_0003.NEF",
        "DSC_0004.NEF",
        "DSC_0005.NEF",
    ]
    trash = top / f".Trash-{__import__('os').getuid()}"
    assert sorted(p.name for p in (trash / "files").iterdir()) == ["DSC_0001.NEF", "DSC_0001.NEF.pp3", "DSC_0006.NEF"]
    states = dict(conn.execute("SELECT name, state FROM images").fetchall())
    assert states["DSC_0001.NEF"] == "trashed" and states["DSC_0006.NEF"] == "trashed"
    outcomes = {r["image_id"]: (r["final"], r["decided_by"]) for r in conn.execute("SELECT * FROM cull_outcomes")}
    assert outcomes == {
        1: ("reject", "accepted"),
        2: ("keep", "accepted"),
        3: ("keep", "owner"),
        4: ("keep", "default"),
        5: ("keep", "default"),
        6: ("reject", "owner"),
    }
    m = actions.metrics(conn, 1)
    assert (m.photos, m.automatic, m.changed) == (6, 2, 2)  # one rescued, one rejected from auto-keep

    with guard.watch(shoot, top) as seen:
        assert actions.restore(conn, cfg, image_id=6) == 1
        assert actions.restore(conn, cfg, folder_id=1) == 2
    assert seen.violations() == []
    assert (shoot / "DSC_0001.NEF.pp3").read_text() == "[General]\nRank=0\n"
    assert not any((trash / "files").iterdir()) and not any((trash / "info").iterdir())
    assert conn.execute("SELECT decision FROM decisions WHERE image_id = 1").fetchone()[0] == "keep"
    with pytest.raises(actions.CullError, match="nothing"):
        actions.restore(conn, cfg, folder_id=1)


def test_trust_proposals_need_agreement_over_recent_folders(folder):
    _cfg, conn, _shoot, _top = folder
    conn.execute("UPDATE folders SET culled_at = 'now' WHERE id = 1")
    for i in range(25):
        conn.execute(
            "INSERT INTO cull_outcomes (folder_id, image_id, final, decided_by, suggestion, kind, at) "
            "VALUES (1, 1, ?, 'owner', 'reject', 'eyes', 'now')",
            ("reject" if i < 24 else "keep",),
        )
    proposals = actions.trust_proposals(conn)
    assert [p["kind"] for p in proposals] == ["eyes"] and proposals[0]["agreement"] == pytest.approx(0.96)
    piles.set_trust(conn, "eyes", "automatic")
    assert actions.trust_proposals(conn) == []


# --- the personal model ------------------------------------------------------------------------------------------


def add_outcomes(conn, folder_id, n, culled_at, *, noise=0):
    conn.execute(
        "INSERT OR IGNORE INTO folders (id, path, name, opened_at, culled_at) VALUES (?, ?, 'f', 'now', ?)",
        (folder_id, f"/f{folder_id}", culled_at),
    )
    conn.execute("UPDATE folders SET culled_at = ? WHERE id = ?", (culled_at, folder_id))
    for i in range(n):
        conn.execute(
            "INSERT INTO images (id, folder_id, name, kind, size, mtime_ns, quick_hash, scanned_at) "
            "VALUES (?, ?, ?, 'raw', 1, 0, 'q', 'now')",
            (folder_id * 1000 + i, folder_id, f"DSC_{i:04d}.NEF"),
        )
        blurry = i % 3 == 0
        final = "reject" if blurry != (i < noise) else "keep"
        features = {"subject_blur": 2.5 if blurry else 0.4, "faces": 1.0, "verdict_sharp": float(not blurry)}
        conn.execute(
            "INSERT INTO cull_outcomes (folder_id, image_id, final, decided_by, suggestion, kind, features, "
            "burst_id, at) VALUES (?, ?, ?, 'owner', 'keep', 'technical', ?, ?, 'now')",
            (folder_id, folder_id * 1000 + i, final, json.dumps(features), folder_id * 1000 + i),
        )


def test_the_model_waits_for_enough_decisions(tmp_path):
    cfg = config.parse({"paths": {"data": str(tmp_path)}})
    conn = catalog.connect(cfg.catalog_path)
    add_outcomes(conn, 1, 20, "2026-01-01")
    result = model_mod.train(conn, cfg)
    assert not result.promoted and "needs" in result.note


def test_the_model_learns_and_activates_when_it_agrees_better(tmp_path):
    cfg = config.parse({"paths": {"data": str(tmp_path)}})
    conn = catalog.connect(cfg.catalog_path)
    add_outcomes(conn, 1, 90, "2026-01-01")
    result = model_mod.train(conn, cfg)
    assert result.promoted and result.agreement is not None and result.baseline is not None
    assert result.agreement > result.baseline  # the suggestions said "keep" for everything
    name, clf = model_mod.active_model(conn) or ("", None)
    assert name == f"model:{result.model_id}"
    p_soft, p_sharp = model_mod.predict(clf, [{"subject_blur": 2.5, "faces": 1.0}, {"subject_blur": 0.4, "faces": 1.0}])
    assert p_soft > 0.8 > 0.2 > p_sharp
    first = result.model_id
    add_outcomes(conn, 2, 90, "2026-02-01")
    second = model_mod.train(conn, cfg)
    assert second.previous is not None and second.promoted
    assert first is not None
    model_mod.rollback(conn, first)
    assert model_mod.active_model(conn)[0] == f"model:{first}"  # type: ignore[index]
    assert Path(conn.execute("SELECT path FROM cull_models WHERE id = ?", (first,)).fetchone()[0]).is_file()


@pytest.mark.parametrize(
    "older",
    [
        [*model_mod.FEATURES[:25], "rating", *model_mod.FEATURES[25:]],  # before ADR 0010: the rating too
        [name for name in model_mod.FEATURES if name not in claude.FEATURES],  # before ADR 0025: no Claude calls
    ],
    ids=["rating", "without-claude"],
)
def test_a_model_trained_on_older_features_is_set_aside(tmp_path, older):
    cfg = config.parse({"paths": {"data": str(tmp_path)}})
    conn = catalog.connect(cfg.catalog_path)
    add_outcomes(conn, 1, 90, "2026-01-01")
    result = model_mod.train(conn, cfg)
    assert result.promoted and result.model_id is not None
    info = json.loads(conn.execute("SELECT info FROM cull_models WHERE id = ?", (result.model_id,)).fetchone()[0])
    info["features"] = older
    conn.execute("UPDATE cull_models SET info = ? WHERE id = ?", (json.dumps(info), result.model_id))
    assert model_mod.active_model(conn) is None  # the rules sort until the next Done culling
    with pytest.raises(model_mod.OutdatedModel):
        model_mod.rollback(conn, result.model_id)
    add_outcomes(conn, 2, 90, "2026-02-01")
    retrained = model_mod.train(conn, cfg)
    assert retrained.promoted and retrained.previous is None  # the outdated version isn't compared
    assert model_mod.active_model(conn)[0] == f"model:{retrained.model_id}"  # type: ignore[index]


# --- Claude's burst calls (ADR 0025) -------------------------------------------------------------------------------

CALL = claude.BurstCall(best=5, ranking=(5, 4, 3), rejects=frozenset({3}), reason="#3: eyes open")


def call_on(conn, burst_id, best, ranking, rejects, reason=CALL.reason, folder_id=1):
    """Store Claude's call on a burst, as `rie claude cull` does."""
    conn.execute(
        "INSERT INTO burst_suggestions (burst_id, folder_id, best_image_id, ranking, reject_ids, reason, source, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?, 'claude:cull@1', 'now')",
        (burst_id, folder_id, best, json.dumps(ranking), json.dumps(rejects), reason),
    )


def stored_features(conn, table="suggestions"):
    return {i: json.loads(f) for i, f in conn.execute(f"SELECT image_id, features FROM {table}")}


def test_eye_cutoff_wins_over_model_and_burst_pick_and_respects_trust_and_manual_keep(folder, monkeypatch):
    _cfg, conn, _shoot, _top = folder
    conn.execute(
        "UPDATE analyses SET result = ? WHERE image_id IN (2, 4) AND kind = 'focus'",
        (json.dumps({**SHARP, "version": focus.VERSION, "eye_score": 10}),),
    )
    call_on(conn, 1, 4, [4, 3, 5], [3, 5])
    monkeypatch.setattr(model_mod, "active_model", lambda _conn: ("model:1", object()))
    monkeypatch.setattr(model_mod, "predict", lambda _clf, rows: [0.01] * len(rows))
    piles.sort_folder(conn, 1)
    for i in (2, 4):
        assert tuple(pile_of(conn, i)) == ("auto_reject", "reject", "technical")
    assert tuple(conn.execute("SELECT model, probability FROM suggestions WHERE image_id = 4").fetchone()) == (
        rules.MODEL,
        0.925,
    )
    actions.set_decision(conn, 2, "keep")
    calls = {r.image_id: r.final for r in actions.final_calls(conn, 1)}
    assert calls[2] == "keep" and calls[4] == "reject"
    piles.set_trust(conn, "technical", "suggest")
    piles.sort_folder(conn, 1)
    assert tuple(pile_of(conn, 4)) == ("your_call", "reject", "technical")


def test_claudes_features_come_from_its_call_on_the_burst():
    assert CALL.features(5) == {"claude_pick": 1.0, "claude_rank": 1.0, "claude_reject": 0.0}
    assert CALL.features(4) == {"claude_pick": 0.0, "claude_rank": 2.0, "claude_reject": 0.0}
    assert CALL.features(3) == {"claude_pick": 0.0, "claude_rank": 3.0, "claude_reject": 1.0}
    unranked = CALL.features(7)  # a frame Claude's ranking doesn't hold
    assert (unranked["claude_pick"], unranked["claude_reject"]) == (0.0, 0.0) and math.isnan(unranked["claude_rank"])
    assert all(math.isnan(v) for v in claude.features(None, 5).values())  # no call: missing, not "not picked"
    assert model_mod.FEATURES[-3:] == claude.FEATURES and len(model_mod.FEATURES) == 40


def test_claudes_call_counts_once():
    def sort(image_id, decision, kind, pile, weighed):
        return piles.with_claude(CALL, image_id, 3, decision, kind, "the checks", pile, weighed=weighed)

    # Without a model that weighs it, Claude's call applies as ADR 0022's re-sort, for the owner to decide.
    assert sort(5, "reject", "eyes", "your_call", False) == ("keep", "expression", "Claude: #3: eyes open", "your_call")
    assert sort(3, "reject", "duplicates", "auto_reject", False) == (
        "reject",
        "expression",
        "Claude would reject (#3 is better): #3: eyes open",
        "auto_reject",
    )
    assert sort(4, "keep", "expression", "auto_keep", False) == (
        "reject",
        "expression",
        "Claude prefers #3: #3: eyes open",
        "your_call",
    )
    assert sort(4, "reject", "duplicates", "auto_reject", False) == (
        "reject",
        "duplicates",
        "the checks",
        "auto_reject",
    )
    # A model that weighs it holds it in its probability: no decision or kind changes, the reason gives Claude's
    # view, and the owner decides where the two point different ways.
    assert sort(5, "reject", "eyes", "your_call", True) == (
        "reject",
        "eyes",
        "the checks; Claude picked it: #3: eyes open",
        "your_call",
    )
    assert sort(5, "keep", "expression", "auto_keep", True) == (
        "keep",
        "expression",
        "the checks; Claude picked it: #3: eyes open",
        "auto_keep",
    )
    assert sort(4, "keep", "expression", "auto_keep", True) == (
        "keep",
        "expression",
        "the checks; Claude prefers #3: #3: eyes open",
        "your_call",
    )
    assert sort(4, "reject", "duplicates", "auto_reject", True) == (
        "reject",
        "duplicates",
        "the checks; Claude prefers #3: #3: eyes open",
        "auto_reject",
    )
    assert sort(3, "keep", "expression", "your_call", True)[2:] == (
        "the checks; Claude would reject it (#3 is better): #3: eyes open",
        "your_call",
    )
    for weighed in (False, True):  # a hard technical auto-reject stays as it is
        assert sort(5, "reject", "technical", "auto_reject", weighed) == (
            "reject",
            "technical",
            "the checks",
            "auto_reject",
        )


def test_the_sort_stores_claudes_features_and_done_culling_trains_on_the_same(folder):
    cfg, conn, _shoot, _top = folder
    call_on(conn, 1, best=5, ranking=[5, 4, 3], rejects=[3])
    piles.sort_folder(conn, 1)
    stored = stored_features(conn)
    assert [stored[5][name] for name in claude.FEATURES] == [1.0, 1.0, 0.0]
    assert [stored[4][name] for name in claude.FEATURES] == [0.0, 2.0, 0.0]
    assert [stored[3][name] for name in claude.FEATURES] == [0.0, 3.0, 1.0]
    assert all(stored[i][name] is None for i in (1, 2, 6) for name in claude.FEATURES)  # single shots
    # No model weighs Claude's call yet, so the sort applies it as ADR 0022 does.
    assert tuple(pile_of(conn, 5)) == ("your_call", "keep", "expression")
    assert tuple(pile_of(conn, 4)) == ("your_call", "reject", "expression")
    assert tuple(pile_of(conn, 3)) == ("auto_reject", "reject", "expression")
    actions.done_culling(conn, cfg, 1, train=False)
    assert stored_features(conn, "cull_outcomes") == stored


def test_a_folder_that_does_not_allow_claude_is_sorted_without_its_calls(folder):
    _cfg, conn, _shoot, _top = folder
    call_on(conn, 1, best=5, ranking=[5, 4, 3], rejects=[3])
    conn.execute("UPDATE folders SET claude = 0 WHERE id = 1")
    piles.sort_folder(conn, 1)
    stored = stored_features(conn)
    assert all(stored[i][name] is None for i in stored for name in claude.FEATURES)
    assert tuple(pile_of(conn, 4)) == ("your_call", "keep", "expression")  # as before Claude's pass
    assert tuple(pile_of(conn, 5)) == ("your_call", "reject", "eyes")


def frame(rank, size=3, *, blur=0.4, closed=0, call=None, image_id=0):
    """One photo's features as the sort computes them: the local measures, then Claude's call on its burst."""
    focus_result = {"verdict": "sharp" if blur < 1 else "soft", "subject_blur": blur, "background_blur": 0.8}
    burst = {"size": size, "rank": rank, "gap": 0.1 * (rank - 1), "closed_eyes": closed}
    return {**rules.features({}, focus_result, burst, LOOK, [], {}), **claude.features(call, image_id)}


def shoot(folder_id, bursts, singles, *, judged, owner):
    """A culled folder's photos as (image id, features, final call, burst id).

    Each burst has three frames, ranked 1-3 by the app. Where `judged`, Claude picks the frame ranked `b % 3 + 1` and
    would reject the frame after it; `owner(rank, pick, closed)` gives the owner's call on a burst frame (`pick` is
    None where Claude didn't judge the burst). In every fourth burst, that frame has closed eyes. Single shots are
    kept when sharp; one in three is blurred and rejected.
    """
    photos = []
    for b in range(bursts):
        ids = [folder_id * 1000 + 3 * b + j for j in range(3)]
        best = ids[b % 3]
        call = claude.BurstCall(best, (best, *(i for i in ids if i != best)), frozenset({ids[(b + 1) % 3]}), "")
        for rank, image_id in enumerate(ids, start=1):
            closed = int(b % 4 == 0 and image_id == best)
            features = frame(rank, closed=closed, call=call if judged else None, image_id=image_id)
            final = owner(rank, image_id == best if judged else None, closed)
            photos.append((image_id, features, final, folder_id * 1000 + 500 + b))
    for s in range(singles):
        image_id = folder_id * 1000 + 800 + s
        blurred = s % 3 == 0
        photos.append((image_id, frame(1, 1, blur=2.5 if blurred else 0.4), "reject" if blurred else "keep", None))
    return photos


def add_culled(conn, folder_id, culled_at, photos):
    conn.execute(
        "INSERT INTO folders (id, path, name, opened_at, culled_at) VALUES (?, ?, 'f', 'now', ?)",
        (folder_id, f"/f{folder_id}", culled_at),
    )
    for image_id, features, final, burst_id in photos:
        conn.execute(
            "INSERT INTO images (id, folder_id, name, kind, size, mtime_ns, quick_hash, scanned_at) "
            "VALUES (?, ?, ?, 'raw', 1, 0, 'q', 'now')",
            (image_id, folder_id, f"DSC_{image_id:05d}.NEF"),
        )
        conn.execute(
            "INSERT INTO cull_outcomes (folder_id, image_id, final, decided_by, suggestion, kind, features, "
            "burst_id, at) VALUES (?, ?, ?, 'owner', 'keep', 'expression', ?, ?, 'now')",
            (
                folder_id,
                image_id,
                final,
                catalog.dumps({k: (None if v != v else v) for k, v in features.items()}),
                burst_id,
            ),
        )


def trained(conn, cfg):
    result = model_mod.train(conn, cfg)
    assert result.model_id is not None
    path = conn.execute("SELECT path FROM cull_models WHERE id = ?", (result.model_id,)).fetchone()[0]
    return result, model_mod.load(path)


def agreement(clf, photos):
    p = np.array(model_mod.predict(clf, [features for _i, features, _final, _b in photos]))
    return float(np.mean((p >= 0.5) == np.array([final == "reject" for *_x, final, _b in photos])))


def test_the_model_learns_claudes_call_and_is_as_good_without_it(tmp_path):
    """On photos without Claude's call, a model trained with Claude's features agrees with the owner as well as one
    that never had them; on photos with Claude's call, it agrees better (ADR 0025)."""

    def rank_one(rank, pick, closed):
        return "keep" if rank == 1 else "reject"

    def claudes_pick(rank, pick, closed):
        return "keep" if pick else "reject"

    without_pass = shoot(2, 30, 30, judged=False, owner=rank_one)
    with_pass = shoot(3, 30, 30, judged=True, owner=claudes_pick)
    stripped = [(i, {**f, **claude.features(None, i)}, final, b) for i, f, final, b in with_pass]
    models = {}
    for name, second in (("with", with_pass), ("without", stripped)):
        cfg = config.parse({"paths": {"data": str(tmp_path / name)}})
        conn = catalog.connect(cfg.catalog_path)
        add_culled(conn, 2, "2026-01-01", without_pass)
        add_culled(conn, 3, "2026-02-01", second)
        models[name] = trained(conn, cfg)
        conn.close()
    (with_result, with_claude), (without_result, without_claude) = models["with"], models["without"]
    assert with_result.weighs_claude and "Claude" in with_result.note
    assert not without_result.weighs_claude  # no photo had Claude's call: the sort applies it as before

    unjudged = shoot(4, 20, 20, judged=False, owner=rank_one)  # a later folder where the pass did not run
    judged = shoot(5, 20, 20, judged=True, owner=claudes_pick)
    assert agreement(with_claude, unjudged) >= max(agreement(without_claude, unjudged), 0.95)
    assert agreement(with_claude, judged) >= max(agreement(without_claude, judged) + 0.2, 0.95)


def test_a_model_that_weighs_claudes_call_does_not_count_it_again(folder):
    cfg, conn, _shoot, _top = folder
    call_on(conn, 1, best=5, ranking=[5, 4, 3], rejects=[3])  # Claude picks the frame with closed eyes
    add_outcomes(conn, 2, 90, "2026-01-01")  # culled before any Claude pass
    first = model_mod.train(conn, cfg)
    assert first.promoted and not first.weighs_claude
    piles.sort_folder(conn, 1)
    assert tuple(pile_of(conn, 5)) == ("your_call", "keep", "expression")  # applied as ADR 0022 does
    reason = conn.execute("SELECT reason FROM suggestions WHERE image_id = 5").fetchone()[0]
    assert reason == "Claude: #3: eyes open"

    # The owner kept Claude's pick when its eyes were open, and rejected it when they were closed.
    def open_pick(rank, pick, closed):
        return "keep" if pick and not closed else "reject"

    add_culled(conn, 3, "2026-02-01", shoot(3, 40, 30, judged=True, owner=open_pick))
    second = model_mod.train(conn, cfg)
    assert second.promoted and second.weighs_claude and model_mod.weighs_claude(conn)
    piles.sort_folder(conn, 1)
    pile, decision, p, reason = conn.execute(
        "SELECT pile, decision, probability, reason FROM suggestions WHERE image_id = 5"
    ).fetchone()
    assert (pile, decision) == ("your_call", "reject")  # the model's call, not Claude's pick once more
    assert p >= 0.5 and reason == "eyes closed; Claude picked it: #3: eyes open"
    local_best = conn.execute("SELECT decision, reason FROM suggestions WHERE image_id = 4").fetchone()
    assert local_best[0] == "reject" and local_best[1].endswith("; Claude prefers #3: #3: eyes open")
