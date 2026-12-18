"""Eye focus on the culling page (features/eye-focus.md): the score under each tile, the squares and per-eye scores
that E and the Eye focus button draw in the loupe and in burst compare, the cutoff that makes a soft-eyed photo a
technical reject and ranks it last in its burst, and the guide's section.

Preconditions: a run whose eye shoot is opened and analysed: `rie_verify.py up --run NAME --seed eyes --open`. The
shoot holds sample NEFs and blurred copies of their embedded JPEGs, so it has eyes on both sides of the cutoff. The
journey decides nothing, so it can run again on the same run.
Run: scripts/harness.py run journeys/eye_focus.py --run NAME
"""

import re

SHOOT = "eye-shoot"


def journey(s):
    opened = [f["id"] for f in s.api("/api/folders") if f["name"] == SHOOT]
    if not s.check(len(opened) == 1, f"precondition: {SHOOT} is opened (`up --seed eyes --open`)"):
        return
    folder = opened[0]
    cutoff = s.api("/api/status", save="status")["eye_reject_below"]
    photos = {p["name"]: p for p in s.api(f"/api/folders/{folder}/photos", save="photos")}
    score = {name: p["focus"]["eye_score"] for name, p in photos.items()}
    s.note(f"cutoff {cutoff}; sharpest eye per photo: {score}")
    soft = {name for name, v in score.items() if v is not None and v < cutoff}
    sharp = {name for name, v in score.items() if v is not None and v >= cutoff}
    both = f"at or above {cutoff}: {sorted(sharp)}; below: {sorted(soft)}"
    if not s.check(bool(soft and sharp), f"precondition: measured eyes on both sides of the cutoff ({both})"):
        return

    # The server's record: a photo scores its sharpest measured eye, and below the cutoff it is a technical reject.
    for name, p in photos.items():
        measured = [e["score"] for e in p["focus"]["eye_scores"] or [] if e["score"] is not None]
        s.check(score[name] == (max(measured) if measured else None), f"{name} scores its sharpest eye ({score[name]})")
        said = f"{p['pile']}, {p['kind']}: {p['reason']}"
        if name in soft:
            why = f"{score[name]}/100, below {cutoff}"
            ok = p["pile"] == "auto_reject" and p["kind"] == "technical" and why in (p["reason"] or "")
            s.check(ok, f"{name} is rejected by the app for its eyes ({said})")
        else:
            s.check(f"below {cutoff}" not in (p["reason"] or ""), f"{name} is not rejected for its eyes ({said})")

    # Frames below the cutoff rank behind every other frame of their burst.
    bursts: dict[int, list[str]] = {}
    for name, p in photos.items():
        bursts.setdefault(p["burst"]["id"], []).append(name)
    mixed = [names for names in bursts.values() if set(names) & soft and set(names) & sharp]
    if not s.check(bool(mixed), "precondition: a burst holds frames on both sides of the cutoff"):
        return
    for names in bursts.values():
        if set(names) & soft and set(names) - soft:
            last = max(photos[n]["burst"]["rank"] for n in names if n not in soft)
            first = min(photos[n]["burst"]["rank"] for n in names if n in soft)
            s.check(last < first, f"in the burst {sorted(names)}, the soft-eyed frames rank last")

    # Under every tile: the score of the photo it shows, or a dash for a photo without a measured eye.
    s.culling(folder)
    by_id = {p["id"]: name for name, p in photos.items()}
    shown = [by_id[int(i)] for i in s.page.locator("[data-photo]").evaluate_all("els => els.map(e => e.dataset.photo)")]
    for name in shown:
        text = " ".join(s.page.locator(f'[data-photo="{photos[name]["id"]}"] .eye-score').inner_text().split())
        want = "—" if score[name] is None else str(score[name])
        s.check(text == f"Eyes in focus {want}", f"the tile of {name} reads Eyes in focus {want} ({text})")
    s.shot("grid-eye-scores")

    # E on a tile opens that photo in the loupe with a square and a score on each eye.
    target = next((name for name in shown if name in sharp), None)
    if not s.check(target is not None, f"precondition: a tile shows a photo with eyes at or above {cutoff}"):
        return
    eyes = photos[target]["focus"]["eye_scores"]
    s.page.locator(f'[data-photo="{photos[target]["id"]}"]').click()
    s.page.keyboard.press("e")
    actions = s.page.get_by_role("complementary", name="Actions")
    eye_button = actions.get_by_role("button", name=re.compile(r"^Eye focus"))
    focus_map = actions.get_by_role("button", name=re.compile(r"^Focus map"))
    squares = s.page.locator(".eye-map .square")
    s.until(lambda: eye_button.get_attribute("aria-pressed") == "true", "E turns Eye focus on")
    s.check(s.page.locator("[data-tile]").count() == 0, "and leaves the grid for the loupe")
    s.check(s.current_name() == target, f"which shows {target} ({s.current_name()})")
    s.until(lambda: squares.count() == len(eyes), f"a square on each of the {len(eyes)} eyes of {target}")
    labels = sorted(s.page.locator(".eye-map .score").all_inner_texts())
    want = sorted("—" if e["score"] is None else str(e["score"]) for e in eyes)
    s.check(labels == want, f"each square carries its eye's stored score ({labels})")
    s.shot("loupe-eye-focus")

    # M swaps the squares for the focus map; the Eye focus button swaps them back; E turns them off.
    s.page.keyboard.press("m")
    s.until(lambda: focus_map.get_attribute("aria-pressed") == "true", "M switches to the focus map")
    s.check(eye_button.get_attribute("aria-pressed") == "false" and squares.count() == 0, "and clears the squares")
    eye_button.click()
    s.until(lambda: squares.count() == len(eyes), "the Eye focus button brings the squares back")
    s.check(focus_map.get_attribute("aria-pressed") == "false", "in place of the focus map")
    s.page.keyboard.press("e")
    s.until(lambda: eye_button.get_attribute("aria-pressed") == "false", "E turns Eye focus off")
    s.check(squares.count() == 0, "and the squares go")
    s.page.keyboard.press("Escape")
    s.page.locator("[data-tile]").first.wait_for()

    # Burst compare: a score under every frame, squares on every frame's eyes, the best frame above the cutoff.
    burst = mixed[0]
    s.page.locator(", ".join(f'[data-photo="{photos[n]["id"]}"]' for n in burst)).first.click()
    s.page.keyboard.press("c")
    frames = s.page.locator(".compare .frame")
    frames.first.wait_for()
    order = frames.locator(".shot img").evaluate_all("els => els.map(e => e.alt)")
    s.check(sorted(order) == sorted(burst), f"burst compare shows the burst's frames ({order})")
    for i, name in enumerate(order):
        text = " ".join(frames.nth(i).locator(".eye-score").inner_text().split())
        want = "—" if score[name] is None else str(score[name])
        s.check(text == f"Eyes in focus {want}", f"frame {name} reads Eyes in focus {want} ({text})")
    best = frames.filter(has=s.page.locator(".badge", has_text="★ best")).locator(".shot img").get_attribute("alt")
    s.check(best not in soft, f"the burst's best frame, {best}, is not below the cutoff")
    s.page.keyboard.press("e")
    total = sum(len(photos[n]["focus"]["eye_scores"] or []) for n in order)
    s.until(lambda: squares.count() == total, f"E draws a square on each of the {total} eyes in the frames")
    s.shot("compare-eye-focus")

    # A click selects the softest frame; the footer gives the app's reject and its reason.
    low = min((n for n in order if n in soft), key=lambda n: score[n])
    frames.filter(has=s.page.locator(f'img[alt="{low}"]')).click()
    s.until(lambda: s.current_name() == low, f"a click selects {low}")
    footer = s.page.locator("footer")
    verdict, suggestion = (" ".join(footer.locator(f).inner_text().split()) for f in (".verdict", ".suggestion"))
    s.check("rejected by the app" in verdict, f"the footer says {low} is rejected by the app ({verdict})")
    why = f"{score[low]}/100, below {cutoff}"
    s.check("technical" in suggestion and why in suggestion, f"for its eyes ({suggestion})")
    s.shot("compare-soft-frame")
    s.page.keyboard.press("e")
    s.page.keyboard.press("Escape")
    s.page.locator("[data-tile]").first.wait_for()

    # ? opens the guide, whose Eyes in focus section names the cutoff.
    s.page.keyboard.press("?")
    guide = s.page.get_by_role("dialog", name="Guide and keys")
    guide.wait_for()
    section = guide.get_by_role("heading", name=re.compile(r"^Eyes in focus"))
    s.check(section.count() == 1, "the guide has a section Eyes in focus")
    s.check(f"scores below {cutoff}" in guide.inner_text(), f"which names the cutoff of {cutoff}")
    s.shot("guide-eye-focus", guide)
    s.page.keyboard.press("Escape")
    guide.wait_for(state="hidden")
