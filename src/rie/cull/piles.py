"""Sort a folder into the three piles (plan §4.4): auto-reject, auto-keep and your call.

The rules give each photo a suggestion, a kind and a reason. When a personal model is active, its probability that
the owner rejects the photo replaces the rules' confidence; where model and rules point different ways, the photo
is the owner's call. A photo goes to an automatic pile only when its kind is set to automatic on the trust dial and
the probability is at least 0.8 (reject) or at most 0.2 (keep). Claude's call on a burst counts once (ADR 0025): in
the model's probability when the active model weighs it, else as ADR 0022's re-sort (`with_claude`).
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field

from .. import catalog
from ..analysis import focus, sharpness
from . import KINDS, claude, rules
from . import model as model_mod

AUTO_REJECT = 0.8
AUTO_KEEP = 0.2


@dataclass
class SortStats:
    photos: int = 0
    piles: dict[str, int] = field(default_factory=lambda: {"your_call": 0, "auto_reject": 0, "auto_keep": 0})
    model: str = rules.MODEL
    seconds: float = 0.0


def trust_modes(conn: sqlite3.Connection) -> dict[str, str]:
    return {r["kind"]: r["mode"] for r in conn.execute("SELECT kind, mode FROM trust")}


def set_trust(conn: sqlite3.Connection, kind: str, mode: str) -> None:
    if kind not in KINDS or mode not in ("suggest", "automatic"):
        raise ValueError(f"unknown kind or mode: {kind} {mode}")
    conn.execute("UPDATE trust SET mode = ?, changed_at = ? WHERE kind = ?", (mode, catalog.now(), kind))


def pile_for(decision: str, kind: str, probability: float, modes: dict[str, str]) -> str:
    if modes.get(kind) != "automatic":
        return "your_call"
    if decision == "reject" and probability >= AUTO_REJECT:
        return "auto_reject"
    if decision == "keep" and probability <= AUTO_KEEP:
        return "auto_keep"
    return "your_call"


def with_claude(
    call: claude.BurstCall,
    image_id: int,
    best_position: int,
    decision: str,
    kind: str,
    reason: str,
    pile: str,
    *,
    weighed: bool,
) -> tuple[str, str, str, str]:
    """A photo's decision, kind, reason and pile once Claude's call on its burst is taken into account.

    Claude's call counts once (ADR 0025). When the active model weighs it (`weighed`), the probability already holds
    it, so it changes no decision or kind: the reason adds Claude's view, and where Claude's call points the other
    way from the app's, the photo is the owner's call. Otherwise it applies as ADR 0022 has it: Claude's pick becomes
    a keep, and the frames it would reject or the app would keep become rejects, all for the owner to decide, except
    that a frame the app already rejects on its own keeps its pile. Either way a hard technical auto-reject stays as
    it is. `best_position` is where Claude's pick is in the burst.
    """
    if pile == "auto_reject" and kind == "technical":
        return decision, kind, reason, pile
    if weighed:
        reason = "; ".join(part for part in (reason, call.view(image_id, best_position)) if part)
        return decision, kind, reason, pile if decision == call.says(image_id) else "your_call"
    if image_id == call.best:
        return "keep", "expression", f"Claude: {call.reason}", "your_call"
    if image_id in call.rejects:
        reason = f"Claude would reject (#{best_position} is better): {call.reason}"
        return "reject", "expression", reason, pile if pile == "auto_reject" else "your_call"
    if decision == "keep":
        return "reject", "expression", f"Claude prefers #{best_position}: {call.reason}", "your_call"
    return decision, kind, reason, pile


def folder_inputs(conn: sqlite3.Connection, folder_id: int) -> list[dict]:
    """Everything the rules look at, per photo of the folder."""
    images = conn.execute(
        "SELECT i.id, i.name, i.meta FROM images i "
        "WHERE i.folder_id = ? AND i.state = 'present' ORDER BY i.capture_time, i.shutter_count, i.name",
        (folder_id,),
    ).fetchall()
    ids = [r["id"] for r in images]
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    analyses: dict[tuple[int, str], dict] = {}
    for r in conn.execute(
        f"SELECT image_id, kind, result FROM analyses "
        f"WHERE image_id IN ({marks}) AND kind IN ('focus', 'burst', 'look', 'sharpness')",
        ids,
    ):
        analyses[(r["image_id"], r["kind"])] = catalog.loads(r["result"], {})
    faces: dict[int, list[dict]] = {i: [] for i in ids}
    for r in conn.execute(f"SELECT image_id, box, cut_off FROM faces WHERE image_id IN ({marks})", ids):
        faces[r["image_id"]].append({"box": catalog.loads(r["box"]), "cut_off": bool(r["cut_off"])})
    trash_flags = {
        r["image_id"]
        for r in conn.execute(
            f"SELECT image_id FROM sidecars WHERE in_trash = 1 AND image_id IN ({marks})",
            ids,
        )
    }
    out = []
    for r in images:
        i = r["id"]
        focus_result = analyses.get((i, "focus"), {})
        stored = analyses.get((i, "sharpness"), {})
        af = focus_result.get("af_box")
        check_frame = focus_result.get("verdict") in rules.BLUR_VERDICTS
        if stored.get("blur") and (af or check_frame):
            # The frame check also works without a named AF point. Decode the stored map once (ADRs 0019 and 0032).
            blur = sharpness.decode_map(stored["blur"], stored["rows"], stored["cols"])
            if af:
                focus_result.update(focus.af_measures(blur, af, [f["box"] for f in faces[i]]))
            if check_frame:
                focus_result["soft_frame_reason"] = focus.soft_frame_reason(blur)
        out.append(
            {
                "image_id": i,
                "meta": catalog.loads(r["meta"], {}),
                "focus": focus_result,
                "burst": analyses.get((i, "burst"), {}),
                "look": analyses.get((i, "look"), {}),
                "faces": faces[i],
                "extra": {"rt_trash": i in trash_flags},
            }
        )
    return out


def sort_folder(conn: sqlite3.Connection, folder_id: int) -> SortStats:
    """Replace the folder's suggestions and piles."""
    start = time.perf_counter()
    stats = SortStats()
    inputs = folder_inputs(conn, folder_id)
    frames_by_burst: dict[int, dict[int, tuple[int, int]]] = {}
    for item in inputs:
        b = item["burst"]
        if b.get("burst_id") is not None:
            frames_by_burst.setdefault(b["burst_id"], {})[item["image_id"]] = (b.get("rank", 1), b.get("position", 1))
    calls = claude.folder_calls(conn, folder_id)
    burst_calls = [
        calls.get(int(item["burst"]["burst_id"])) if item["burst"].get("burst_id") is not None else None
        for item in inputs
    ]
    suggestions = [
        rules.suggest(
            item["meta"],
            item["focus"],
            item["burst"],
            item["look"],
            item["faces"],
            item["extra"],
            frames_by_burst.get(item["burst"].get("burst_id"), {}),
        )
        for item in inputs
    ]
    for item, s, call in zip(inputs, suggestions, burst_calls, strict=True):
        # Stored with the suggestion, so Done culling trains on the values the model sees here (ADR 0025).
        s.features.update(claude.features(call, item["image_id"]))
    probabilities = [s.reject_probability for s in suggestions]
    active = model_mod.active_model(conn)
    weighed = False
    if active is not None:
        stats.model, clf = active
        probabilities = model_mod.predict(clf, [s.features for s in suggestions])
        weighed = model_mod.weighs_claude(conn)
    modes = trust_modes(conn)
    now = catalog.now()
    with catalog.transaction(conn):
        conn.execute(
            "DELETE FROM suggestions WHERE image_id IN (SELECT id FROM images WHERE folder_id = ?)", (folder_id,)
        )
        for item, s, p, call in zip(inputs, suggestions, probabilities, burst_calls, strict=True):
            decision, kind, reason = s.decision, s.kind, s.reason
            source = stats.model
            if focus.soft_eyes(focus.measured_eye_score(item["focus"])):
                # The owner's eye cutoff takes priority over model predictions and burst picks (ADR 0033).
                # Technical trust still controls automation, and an explicit keep wins at Done culling.
                source, p, call = rules.MODEL, s.reject_probability, None
                pile = pile_for(decision, kind, p, modes)
            elif active is not None and (p >= 0.5) != (decision == "reject"):
                # The model disagrees with the rules: the owner decides, told what each thinks.
                decision = "reject" if p >= 0.5 else "keep"
                reason = f"your model would {decision} this ({p:.0%} reject); the checks say {s.decision}: {s.reason}"
                pile = "your_call"
            else:
                pile = pile_for(decision, kind, p, modes)
            if call is not None:
                frames = frames_by_burst.get(int(item["burst"]["burst_id"]), {})
                decision, kind, reason, pile = with_claude(
                    call,
                    item["image_id"],
                    frames.get(call.best, (1, 1))[1],
                    decision,
                    kind,
                    reason,
                    pile,
                    weighed=weighed,
                )
            stats.piles[pile] += 1
            stats.photos += 1
            conn.execute(
                "INSERT INTO suggestions (image_id, pile, decision, kind, probability, reason, model, features, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item["image_id"],
                    pile,
                    decision,
                    kind,
                    round(p, 4),
                    reason,
                    source,
                    catalog.dumps({k: (None if v != v else v) for k, v in s.features.items()}),
                    now,
                ),
            )
    stats.seconds = time.perf_counter() - start
    return stats


def sort_open_folders(conn: sqlite3.Connection) -> int:
    """Sort every folder not culled yet again, after the trust dial or the active model changed; returns how many."""
    ids = [r[0] for r in conn.execute("SELECT id FROM folders WHERE culled_at IS NULL").fetchall()]
    for folder_id in ids:
        sort_folder(conn, folder_id)
    return len(ids)
