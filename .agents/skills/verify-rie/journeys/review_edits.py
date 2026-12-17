"""Edit the kept photos, look at them on the review page, brighten one and undo it, and export full-size JPEGs
(features/review-edits.md).

Preconditions: a run with real raw files, opened and analysed, and rawtherapee-cli installed:
`rie_verify.py up --run NAME --seed samples --count 4 --open`. Rendering takes a minute or two.
Run: scripts/harness.py run journeys/review_edits.py --run NAME
"""

import re

SHOOT = "sample-shoot"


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

    # Export writes full-size JPEGs into the shoot's jpg/ folder.
    s.page.get_by_role("button", name=re.compile(r"^Export")).click()
    s.page.get_by_role("progressbar", name="Background job").wait_for()
    s.wait_idle(timeout=900)
    exported = s.files("photos", SHOOT, "jpg")
    s.check(len(exported) == len(edits), f"jpg/ holds one JPEG per edited photo ({exported})")
    s.check(all(s.run_path("photos", SHOOT, "jpg", n).stat().st_size > 100_000 for n in exported), "full-size files")
    s.page.get_by_role("button", name=re.compile(r"^Export \(\d+ done\)")).wait_for()
    s.shot("exported")
