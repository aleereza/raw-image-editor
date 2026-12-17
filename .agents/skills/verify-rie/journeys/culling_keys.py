"""Decide on the culling page with the keys (features/culling.md): filters, keep, reject with a reason, clear,
the loupe with its focus map, burst compare with the app's pick, and the guide.

Preconditions: a run whose synthetic shoot is opened and analysed: `rie_verify.py up --run NAME --open`, no
decisions made yet.
Run: scripts/harness.py run journeys/culling_keys.py --run NAME
"""

import re


def journey(s):
    opened = [f["id"] for f in s.api("/api/folders") if f["name"] == "synthetic-shoot"]
    if not s.check(len(opened) == 1, "precondition: the synthetic shoot is opened (`rie_verify.py open`)"):
        return
    folder = opened[0]
    s.culling(folder)
    photos = {p["name"]: p for p in s.api(f"/api/folders/{folder}/photos", save="photos-before")}

    def stored(name):  # the server's answer for one photo: a second view of what the page shows
        return next(p for p in s.api(f"/api/folders/{folder}/photos") if p["name"] == name)

    # Filters: a chip narrows the grid, Esc shows every photo again.
    filters = s.page.get_by_role("navigation", name="Filters")
    rejected = filters.get_by_role("button", name=re.compile(r"^Rejected by the app \d+"))
    rejected.click()
    s.check(rejected.get_attribute("aria-pressed") == "true", "Rejected by the app is on")
    names = sorted(s.page.locator("[data-photo] img[alt]").evaluate_all("els => els.map(e => e.alt)"))
    s.note(f"tiles under Rejected by the app: {names}")
    s.check("DSC_0006.JPG" in names, "the very dark frame is among the app's rejects")
    s.shot("filter-rejected-by-the-app")
    s.page.keyboard.press("Escape")
    s.check(rejected.get_attribute("aria-pressed") == "false", "Esc turns the filter off")

    # F on a photo the app keeps asks why; 2 answers "eyes".
    keeper = photos["DSC_0001.JPG"]
    s.check(keeper["pile"] == "auto_keep", "DSC_0001.JPG is kept by the app")
    s.page.locator(f'[data-photo="{keeper["id"]}"]').click()
    s.page.keyboard.press("f")
    question = s.page.get_by_role("group", name="Why you went against the app")
    question.wait_for()
    s.shot("reason-question")
    s.page.keyboard.press("2")
    question.wait_for(state="hidden")
    s.until(lambda: stored("DSC_0001.JPG")["decision"] == "reject", "F rejected DSC_0001.JPG")
    s.until(lambda: stored("DSC_0001.JPG")["owner_reason"] == "eyes", "key 2 stored the reason eyes")

    # Answering the question moved the cursor on; back on the photo, U clears the decision.
    s.check(s.current_name() != "DSC_0001.JPG", f"the cursor moved on after the answer ({s.current_name()})")
    s.page.locator(f'[data-photo="{keeper["id"]}"]').click()
    s.page.keyboard.press("u")
    s.until(lambda: stored("DSC_0001.JPG")["decision"] is None, "U cleared the decision")

    # G on a frame the app rejects asks why too; Skip keeps it without a reason.
    dark = photos["DSC_0006.JPG"]
    s.page.locator(f'[data-photo="{dark["id"]}"]').click()
    s.page.keyboard.press("g")
    question.wait_for()
    question.get_by_role("button", name="Skip").click()
    question.wait_for(state="hidden")
    s.until(lambda: stored("DSC_0006.JPG")["decision"] == "keep", "G kept the very dark frame against the app")
    s.api(f"/api/folders/{folder}/photos", save="photos-after")
    s.shot("after-keep")

    # Enter opens a single photo in the loupe, M toggles its focus map, Esc goes back to the grid.
    s.page.locator(f'[data-photo="{dark["id"]}"]').click()
    s.page.keyboard.press("Enter")
    s.page.wait_for_timeout(500)
    s.check(s.page.locator("[data-tile]").count() == 0, "Enter left the grid for the loupe")
    s.check(s.current_name() == "DSC_0006.JPG", f"the footer names the photo ({s.current_name()})")
    actions = s.page.get_by_role("complementary", name="Actions")
    focus_map = actions.get_by_role("button", name=re.compile(r"^Focus map"))
    s.page.keyboard.press("m")
    s.until(lambda: focus_map.get_attribute("aria-pressed") == "true", "M shows the focus map")
    s.shot("loupe-focus-map")
    s.page.keyboard.press("m")
    s.until(lambda: focus_map.get_attribute("aria-pressed") == "false", "M hides it again")
    s.page.keyboard.press("Escape")
    s.page.locator("[data-tile]").first.wait_for()

    # A burst is one tile: C opens burst compare with every frame, A accepts the app's pick.
    best = next(p for p in photos.values() if p["burst"]["size"] == 3 and p["burst"]["rank"] == 1)
    frames = [p["name"] for p in sorted(photos.values(), key=lambda p: p["burst"]["position"])]
    frames = [n for n in frames if photos[n]["burst"]["id"] == best["burst"]["id"]]
    s.page.locator(f'[data-photo="{best["id"]}"]').click()
    s.page.keyboard.press("c")
    shown = s.page.locator(".compare .frame .shot img")
    shown.first.wait_for()
    names = shown.evaluate_all("els => els.map(e => e.alt)")
    s.check(names == frames, f"burst compare shows the burst's frames in shooting order ({names})")
    s.shot("burst-compare")
    s.page.keyboard.press("a")
    picked = {n: "keep" if n == best["name"] else "reject" for n in frames}
    s.until(lambda: {n: stored(n)["decision"] for n in frames} == picked, f"A kept {best['name']}, rejected the rest")
    s.check(not question.is_visible(), "accepting the app's pick asks no question")
    s.shot("burst-picked")
    s.page.keyboard.press("Escape")
    s.page.locator("[data-tile]").first.wait_for()

    # ? opens the guide, Esc closes it.
    s.page.keyboard.press("?")
    guide = s.page.get_by_role("dialog", name="Guide and keys")
    guide.wait_for()
    s.check(guide.get_by_role("heading", name="Done culling", exact=True).count() == 1, "? opened the guide")
    s.shot("guide", guide)
    s.page.keyboard.press("Escape")
    guide.wait_for(state="hidden")
    s.check(not guide.is_visible(), "Esc closed it")
