"""Open a shoot folder from the folders page (features/open-folder.md).

Preconditions: a run whose synthetic shoot is not opened yet: `rie_verify.py up --run NAME` (without --open).
Run: scripts/harness.py run journeys/open_folder.py --run NAME
"""

from collections import Counter


def journey(s):
    s.folders_page()
    if not s.check(not s.api("/api/folders"), "precondition: no folder is opened yet (a fresh `rie_verify.py up`)"):
        return
    s.check(s.page.get_by_role("cell", name="None yet: open one above.").count() == 1, "no folder is opened yet")
    s.shot("folders-before")

    folder = s.open_shoot("synthetic-shoot")  # presses Open beside the shoot in the folder browser
    s.note(f"the culling page shows folder {folder} once the scan has sorted it; previews and analysis go on")
    s.shot("culling-after-scan")
    s.wait_idle()
    s.culling(folder)  # load again: the calls now use focus and bursts
    s.shot("culling-analysed")

    photos = s.api(f"/api/folders/{folder}/photos", save="photos")
    s.check(len(photos) == 12, f"the folder has the 12 made-up photos ({len(photos)})")
    s.check(len({p["scene"] for p in photos}) == 2, "the photos fall into two scenes")
    tiles = s.page.locator("[data-tile]")
    s.check(tiles.count() == 7, f"bursts show as one tile each: 7 tiles for 12 photos ({tiles.count()})")
    dark = next(p for p in photos if p["name"] == "DSC_0006.JPG")
    s.check(dark["pile"] == "auto_reject", f"the very dark frame is rejected by the app ({dark['reason']})")
    s.note(f"piles: {dict(Counter(p['pile'] for p in photos))}")

    s.folders_page()
    row = s.page.get_by_role("row").filter(has=s.page.get_by_role("button", name="synthetic-shoot", exact=True))
    cells = row.get_by_role("cell").all_inner_texts()
    s.check(cells[1:3] == ["12", "yes"], f"Opened folders lists the shoot with 12 photos, analysed ({cells})")
    s.check(s.page.get_by_text("opened before").count() == 1, "the folder browser marks the shoot as opened before")
    s.shot("folders-after", row)
