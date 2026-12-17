"""Done culling moves the rejects to the trash, and Restore rejects brings them back (features/done-culling.md).

Preconditions: a run whose synthetic shoot is not opened yet: `rie_verify.py up --run NAME`. The journey opens it
through the UI, rejects one photo the app keeps, moves the rejects to the run's trash, then restores them.
Run: scripts/harness.py run journeys/done_culling.py --run NAME
"""

import re

SHOOT = "synthetic-shoot"
TRASH = ("xdg-data", "Trash", "files")  # the run's trash: XDG_DATA_HOME is the run's, on the photos' filesystem


def journey(s):
    s.folders_page()
    if not s.check(not s.api("/api/folders"), "precondition: no folder is opened yet (a fresh `rie_verify.py up`)"):
        return
    folder = s.open_shoot(SHOOT)
    s.wait_idle()
    s.culling(folder)
    before = s.files("photos", SHOOT)
    s.check(len(before) == 12 and not s.files(*TRASH), "12 photos in the shoot folder, nothing in the trash")

    # The owner rejects a photo the app keeps (F), and says why (1 = blur).
    photos = {p["name"]: p for p in s.api(f"/api/folders/{folder}/photos", save="photos-before")}
    s.page.locator(f'[data-photo="{photos["DSC_0001.JPG"]["id"]}"]').click()
    s.page.keyboard.press("f")
    question = s.page.get_by_role("group", name="Why you went against the app")
    question.wait_for()
    s.page.keyboard.press("1")
    question.wait_for(state="hidden")
    s.shot("rejected-dsc-0001")

    # Done culling counts what will move; the app's own rejects go along with the owner's.
    s.page.get_by_role("button", name="Done culling").click()
    dialog = s.page.get_by_role("dialog", name="Done culling")
    move = dialog.get_by_role("button", name=re.compile(r"^Move \d+ to the trash$"))
    move.wait_for()
    count = int(move.inner_text().split()[1])
    rejects = sorted(n for n, p in photos.items() if p["pile"] == "auto_reject" or n == "DSC_0001.JPG")
    s.check(count == len(rejects), f"the dialog moves {count} rejects: the app's and DSC_0001.JPG ({rejects})")
    s.shot("done-dialog", dialog)
    move.click()
    dialog.get_by_text("to the drive's trash.").wait_for()
    s.shot("done-result", dialog)

    # Second views: the files on disk, the catalog's answer, and the folders page.
    left, trashed = s.files("photos", SHOOT), s.files(*TRASH)
    s.check(left == sorted(set(before) - set(rejects)), f"the shoot folder keeps the {len(left)} other photos")
    s.check(trashed == rejects, f"the run's trash holds exactly the rejects ({trashed})")
    s.check(len(s.files("xdg-data", "Trash", "info")) == count, "each trashed file has a .trashinfo")
    state = {p["name"]: p["state"] for p in s.api(f"/api/folders/{folder}/photos", save="photos-after-done")}
    s.check(all(state[n] == "trashed" for n in rejects), "the catalog marks the rejects trashed")
    dialog.get_by_role("button", name="Close").click()

    s.folders_page()
    row = s.page.get_by_role("row").filter(has=s.page.get_by_role("button", name=SHOOT, exact=True))
    cells = row.get_by_role("cell").all_inner_texts()
    s.check(cells[5] == str(count), f"In the trash shows {count} ({cells})")
    today = s.local_date()  # the catalog stores UTC; the owner reads the date where they are
    s.check(cells[3] == today, f"Culled shows today's local date ({cells[3]}; today is {today})")
    s.shot("folders-after-done", row)

    # Restore rejects asks first (a browser confirm), then moves every reject back.
    s.confirm_next()
    row.get_by_role("button", name="Restore rejects").click()
    s.page.get_by_text(f"restored {count} files").wait_for()
    s.shot("restored")
    s.check(s.files("photos", SHOOT) == before, "every photo is back in the shoot folder")
    s.check(not s.files(*TRASH), "the run's trash is empty again")
    s.api(f"/api/folders/{folder}/photos", save="photos-after-restore")

    # The Taste page's Agreement by folder shows the same date.
    s.goto("/taste.html")
    s.page.get_by_role("heading", name="Agreement by folder").wait_for()
    taste_row = s.page.get_by_role("row").filter(has=s.page.get_by_role("link", name=SHOOT, exact=True))
    taste_cells = taste_row.get_by_role("cell").all_inner_texts()
    s.check(taste_cells[1] == today, f"the Taste page's Culled shows it too ({taste_cells[1]})")
    s.shot("taste-agreement", taste_row)
