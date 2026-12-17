"""Tell the app a preference on the Taste page, and switch a kind of decision on the trust dial (features/taste.md).

Preconditions: any run that is up. The note is written to the run's own <data>/taste.md.
Run: scripts/harness.py run journeys/taste_note.py --run NAME
"""

NOTE = "Keep frames where the subject laughs, even when slightly soft"


def journey(s):
    s.goto("/taste.html")
    s.heading("Taste & Claude").wait_for()
    s.page.get_by_role("heading", name="Tell the app").wait_for()
    s.shot("taste")

    s.page.get_by_role("combobox", name="Section").select_option("Culling")
    s.page.get_by_placeholder("e.g. Keep candid laughs").fill(NOTE)
    s.page.get_by_role("button", name="Add note").click()
    s.page.get_by_text("Added to taste.md.").wait_for()
    notes = s.run_path("data", "taste.md").read_text()
    s.check(f"- {NOTE}" in notes, "the note is in the run's taste.md")
    s.check(notes.index("## Culling") < notes.index(NOTE), "under ## Culling")
    s.check(NOTE in s.page.locator("textarea").input_value(), "the Taste notes editor shows it")
    s.shot("note-added")

    # The trust dial: each kind of decision is either suggested (your call) or automatic.
    was = s.api("/api/trust", save="trust-before")["modes"].get("technical", "suggest")
    now = "suggest" if was == "automatic" else "automatic"
    dial = s.page.locator(".trust-item").filter(has=s.page.get_by_text("technical", exact=True))
    dial.get_by_role("button", name=was, exact=True).click()
    s.page.get_by_text(f"technical is now on {now}.").wait_for()
    after = s.api("/api/trust", save="trust-after")["modes"]
    s.check(after.get("technical") == now, f"technical went from {was} to {now}")
    s.check(dial.get_by_role("button", name=now, exact=True).count() == 1, "the dial shows the new mode")
    s.shot("trust-switched", dial)
