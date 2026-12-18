"""Edit the kept photos, look at them on the review page, brighten one and undo it, nudge and reset its contrast on
the Tone tab, export full-size JPEGs, then reject a photo from the edit panel and restore it from the folders page
(features/review-edits.md).

Preconditions: a run with real raw files, opened and analysed, and rawtherapee-cli installed:
`rie_verify.py up --run NAME --seed samples --count 4 --open`. Rendering takes a minute or two.
Run: scripts/harness.py run journeys/review_edits.py --run NAME
"""

import re

SHOOT = "sample-shoot"
TRASH = ("xdg-data", "Trash", "files")


def journey(s):
    s.folders_page()
    row = s.page.get_by_role("row").filter(has=s.page.get_by_role("button", name=SHOOT, exact=True))
    row.get_by_role("link", name="Review edits").click()
    s.heading("Review").wait_for()
    folder = int(s.page.evaluate("new URLSearchParams(location.hash.slice(1)).get('folder')"))
    s.page.get_by_text("No edits in this folder yet.").wait_for()
    s.shot("review-empty")

    s.page.get_by_role("button", name="Edit the kept photos").first.click()
    s.page.get_by_role("progressbar", name="Background job").wait_for()
    s.wait_idle(timeout=900)
    every = s.page.get_by_role("button", name=re.compile(r"^All \d+$"))
    every.wait_for(timeout=30_000)
    edits = s.api(f"/api/folders/{folder}/edits", save="edits")["edits"]
    s.check(len(edits) >= 1, f"the agents edited {len(edits)} kept photos")
    s.check(every.inner_text() == f"All {len(edits)}", f"the filter counts them ({every.inner_text()})")
    every.click()
    s.shot("review-edited")

    # Before and after: the label under the photo flips between "edited" and "as shot" with the backslash key.
    label = s.page.get_by_role("button", name=re.compile(r"^(edited|as shot)"))
    s.check(label.inner_text().startswith("edited"), "the photo shows the edit")
    s.page.keyboard.press("\\")
    s.check(label.inner_text().startswith("as shot"), "the backslash key shows it as shot")
    s.shot("as-shot")
    s.page.keyboard.press("\\")

    tabs = s.page.get_by_role("tablist", name="Parameter groups").get_by_role("tab")
    s.check(tabs.count() >= 3, f"the edit panel has a tab per recipe group ({tabs.all_inner_texts()})")
    tabs.nth(1).click()
    panel = s.page.get_by_role("complementary", name="Edits")
    s.shot("panel-tab", panel)

    # ] brightens the photo shown by 0.15 EV in a new recipe version; Ctrl+Z takes the change back.
    name = panel.locator("strong").first.inner_text()

    def stored():
        return next(e for e in s.api(f"/api/folders/{folder}/edits")["edits"] if e["name"] == name)

    first = stored()
    ev = first["params"].get("exposure", {}).get("ev", 0.0)
    s.page.keyboard.press("]")
    s.until(lambda: stored()["version"] == first["version"] + 1, f"] stored a new recipe version of {name}", 60)
    s.check(abs(stored()["params"]["exposure"]["ev"] - (ev + 0.15)) < 1e-6, f"exposure went from {ev:+.2f} EV up 0.15")
    s.shot("brighter", panel)
    s.page.keyboard.press("Control+z")
    s.until(lambda: abs(stored()["params"]["exposure"]["ev"] - ev) < 1e-6, f"Ctrl+Z set exposure back to {ev:+.2f}", 60)

    # 3 opens Tone: the tone agent's contrast and why, with contrast nudges. = adds 5 in a new version, and R sets
    # contrast back to 0 while keeping the look's curve.
    s.page.keyboard.press("3")
    tone = s.page.get_by_role("tablist", name="Parameter groups").get_by_role("tab", name=re.compile(r"^Tone"))
    s.until(lambda: tone.get_attribute("aria-selected") == "true", "3 opens the Tone tab")
    before = stored()
    proposal = next((p for p in before["proposals"] if p["agent"].startswith("tone@")), None)
    if s.check(proposal is not None, f"the edit run has a tone proposal for {name}"):
        s.check(proposal["agent"] in panel.locator(".verdict").inner_text(), f"the Tone tab names {proposal['agent']}")
        why = panel.locator(".why").first.inner_text()
        s.check(bool(why) and proposal["why"].endswith(why), f"and gives its reason ({why})")
    s.check(panel.get_by_role("button", name=re.compile(r"more contrast")).count() == 1, "the tab has contrast nudges")
    s.shot("tone-tab", panel)
    contrast, curve = before["params"]["tone"]["contrast"], before["params"]["tone"]["curve"]
    s.page.keyboard.press("=")
    s.until(lambda: stored()["version"] == before["version"] + 1, "= stored a new recipe version", 60)
    nudged = stored()
    s.check(nudged["params"]["tone"]["contrast"] == contrast + 5, f"contrast went from {contrast:+d} up 5")
    s.check(nudged["provenance"]["tone.contrast"]["locked"] is True, "the owner's contrast is locked")
    s.page.keyboard.press("r")
    s.until(lambda: stored()["version"] == before["version"] + 2, "R stored another version", 60)
    reset = stored()["params"]["tone"]
    s.check(reset["contrast"] == 0, f"R set contrast to 0 ({reset['contrast']})")
    s.check(reset["curve"] == curve, "and kept the look's curve")
    s.shot("tone-reset", panel)

    # Export writes full-size JPEGs into the shoot's jpg/ folder.
    s.page.get_by_role("button", name=re.compile(r"^Export")).click()
    s.page.get_by_role("progressbar", name="Background job").wait_for()
    s.wait_idle(timeout=900)
    exported = s.files("photos", SHOOT, "jpg")
    s.check(len(exported) == len(edits), f"jpg/ holds one JPEG per edited photo ({exported})")
    s.check(all(s.run_path("photos", SHOOT, "jpg", n).stat().st_size > 100_000 for n in exported), "full-size files")
    s.page.get_by_role("button", name=re.compile(r"^Export \(\d+ done\)")).wait_for()
    s.shot("exported")

    # Reject sits beside Hide in the edit panel and asks first; dismissed, nothing moves.
    reject = panel.get_by_role("button", name="Reject", exact=True)
    s.check(panel.get_by_role("button", name="Hide", exact=True).count() == 1, "the edit panel has Hide")
    s.check(reject.count() == 1 and reject.is_enabled(), "and Reject beside it")
    s.check(s.page.get_by_role("button", name=re.compile(r"^Reject photo")).count() == 0, "the top bar has no Reject")
    s.shot("reject-beside-hide", panel)
    victim = panel.locator("strong").first.inner_text()
    files = s.files("photos", SHOOT)
    s.check(f"{victim}.pp3" in files, f"the edit wrote {victim}.pp3 next to it")
    asked = s.confirm_next(accept=False)
    reject.click()
    s.until(lambda: bool(asked), "Reject asks for confirmation")
    s.check(any(victim in q for q in asked), f"naming {victim} ({asked})")
    s.check(s.files("photos", SHOOT) == files and not s.files(*TRASH), "dismissed, nothing moves")

    # Accepted, the photo and its sidecar go to the run's trash, and the review page lists it no more.
    s.confirm_next()
    reject.click()
    s.page.get_by_role("status").filter(has_text=f"{victim} moved to the drive's trash").wait_for(timeout=30_000)
    trashed = s.files(*TRASH)
    s.check(trashed == sorted([victim, f"{victim}.pp3"]), f"the run's trash holds {victim} and its sidecar ({trashed})")
    s.check(s.files("photos", SHOOT) == sorted(set(files) - set(trashed)), "the shoot folder keeps everything else")
    s.check(s.files("photos", SHOOT, "jpg") == exported, "and every exported JPEG stays in jpg/")
    left = [e["name"] for e in s.api(f"/api/folders/{folder}/edits", save="edits-after-reject")["edits"]]
    s.check(victim not in left and len(left) == len(edits) - 1, f"the review page lists {victim} no more ({left})")
    photo = next(p for p in s.api(f"/api/folders/{folder}/photos") if p["name"] == victim)
    recorded = (photo["decision"], photo["state"])
    s.check(recorded == ("reject", "trashed"), f"the catalog records the owner's reject {recorded}")
    s.shot("rejected")

    # Restore rejects on the folders page brings it back.
    s.folders_page()
    s.confirm_next()
    row.get_by_role("button", name="Restore rejects").click()
    s.page.get_by_text("restored 2 files").wait_for()
    s.check(s.files("photos", SHOOT) == files and not s.files(*TRASH), f"Restore rejects brought {victim} back")
    s.shot("restored", row)
