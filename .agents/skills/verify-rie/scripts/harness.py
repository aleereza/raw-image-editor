#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = ["playwright==1.64.0"]
# ///
"""Drive a verification run's web UI with Playwright (headless Chromium) and keep the evidence. See ../SKILL.md.

  harness.py smoke [--run NAME]                  the folders page of this run loads and lists its shoots
  harness.py run JOURNEY.py [--run NAME] [--headed] [--viewport 1600x1000] [--timezone Area/City]
                                                 call journey(s) from JOURNEY.py with a Session `s`

uv runs this in its own environment (Playwright only), never the project's. Each session writes
<evidence>/<HHMMSS>-<journey>/: numbered screenshots, each with an ARIA snapshot (.aria.txt), api-*.json,
events.jsonl (console messages, page errors, failed requests, HTTP errors), checks.md, notes.md and trace.zip
(`uvx playwright@1.64.0 show-trace trace.zip` replays it). The exit status is 1 when a check failed, the page threw
or the server answered 5xx.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

from playwright.sync_api import Browser, Error, Locator, Playwright, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rie_verify


def launch(pw: Playwright, headed: bool) -> Browser:
    """Playwright's own Chromium when installed, else the system's."""
    try:
        return pw.chromium.launch(headless=not headed)
    except Error as exc:
        if "Executable doesn't exist" not in str(exc):
            raise
    for name in ("chromium", "google-chrome-stable", "chromium-browser"):
        if path := shutil.which(name):
            return pw.chromium.launch(headless=not headed, executable_path=path)
    raise SystemExit("no Chromium: install one, or run `uvx playwright@1.64.0 install chromium-headless-shell`")


class Session:
    """One browser session on one run. `s.page` is the Playwright page; the helpers keep the evidence."""

    def __init__(
        self,
        run: dict[str, Any],
        journey: str,
        *,
        headed: bool = False,
        viewport: str = "1600x1000",
        timezone: str | None = None,
    ):
        self.run = run
        self.base = run["url"]
        self.dir = Path(run["evidence"]) / f"{datetime.now().strftime('%H%M%S')}-{journey}"
        self.headed = headed
        self.width, self.height = (int(v) for v in viewport.split("x"))
        self.timezone = timezone
        self.shots = 0
        self.failures: list[str] = []
        self.recording = True

    # -- lifecycle --------------------------------------------------------------------------------------------------

    def __enter__(self) -> Session:
        self.dir.mkdir(parents=True)
        self.events = open(self.dir / "events.jsonl", "a")
        self.pw = sync_playwright().start()
        self.browser = launch(self.pw, self.headed)
        self.context = self.browser.new_context(
            viewport={"width": self.width, "height": self.height}, timezone_id=self.timezone
        )
        self.context.tracing.start(screenshots=True, snapshots=True)
        self.page = self.context.new_page()
        self.page.set_default_timeout(15_000)
        self.page.on("console", lambda m: self._event("console", type=m.type, text=m.text))
        self.page.on("pageerror", self._page_error)
        self.page.on("requestfailed", self._request_failed)
        self.page.on("response", self._response)
        zone = self.page.evaluate("Intl.DateTimeFormat().resolvedOptions().timeZone")
        size = f"{self.width}x{self.height}"
        self.note(f"run {self.run['name']} at {self.base}; browser {self.browser.version}; {size}; time zone {zone}")
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, tb: Any) -> bool:
        if error is not None:
            first = (str(error).splitlines() or [""])[0]
            self.failures.append(f"the journey raised {type(error).__name__}{': ' + first if first else ''}")
            text = "".join(traceback.format_exception(error))
            self.note(f"journey raised:\n```\n{text}```")
            print(text, file=sys.stderr)
        # Each step on its own, so that one failing still leaves the rest of the evidence.
        for step in (
            lambda: self.shot("final"),
            lambda: setattr(self, "recording", False),  # closing aborts the event stream: not a failure
            lambda: self.context.tracing.stop(path=str(self.dir / "trace.zip")),
            self.context.close,
            self.browser.close,
            self.pw.stop,
            self.events.close,
        ):
            try:
                step()
            except Exception as exc:  # keep tearing down; the note says what was lost
                self.note(f"teardown step failed: {exc!r}")
        with open(self.dir / "checks.md", "a") as fh:
            fh.write(f"\n{'FAILED' if self.failures else 'PASSED'}: {len(self.failures)} failures\n")
            fh.writelines(f"- {f}\n" for f in self.failures)
        print(f"{'FAILED' if self.failures else 'PASSED'}  evidence: {self.dir}")
        for failure in self.failures:
            print(f"  - {failure}")
        return isinstance(error, Exception)  # recorded above; Ctrl+C still stops

    def _event(self, kind: str, **data: Any) -> None:
        if self.recording:
            self.events.write(json.dumps({"t": round(time.time(), 3), "kind": kind, **data}) + "\n")
            self.events.flush()

    def _page_error(self, error: Error) -> None:
        self._event("pageerror", text=str(error))
        self.failures.append(f"the page threw: {error}")

    def _request_failed(self, request: Any) -> None:
        if self.recording:
            self._event("requestfailed", url=request.url, error=request.failure)

    def _response(self, response: Any) -> None:
        if response.status >= 400:
            self._event("http", url=response.url, status=response.status)
        if response.status >= 500 and self.recording:
            self.failures.append(f"{response.status} from {response.url}")

    # -- evidence ---------------------------------------------------------------------------------------------------

    def note(self, text: str) -> None:
        """A line in notes.md: what was done or seen, in order."""
        with open(self.dir / "notes.md", "a") as fh:
            fh.write(f"- {datetime.now().strftime('%H:%M:%S')} {text}\n")

    def check(self, ok: bool, what: str) -> bool:
        """Record an expectation in checks.md; a false one fails the session (it does not stop it)."""
        with open(self.dir / "checks.md", "a") as fh:
            fh.write(f"- {'PASS' if ok else 'FAIL'} {what}\n")
        if not ok:
            self.failures.append(what)
        return ok

    def until(self, predicate: Any, what: str, timeout: float = 10.0) -> bool:
        """Poll `predicate()` until it holds or `timeout` seconds pass, then record it with `check`: for what the
        server stores after a click or a key, which lands a moment later."""
        deadline = time.monotonic() + timeout
        while not (ok := bool(predicate())) and time.monotonic() < deadline:
            time.sleep(0.2)
        return self.check(ok, what)

    def shot(self, name: str, locator: Locator | None = None) -> Path:
        """A numbered screenshot of the page and the ARIA snapshot of `locator` (default: the whole page)."""
        self.shots += 1
        stem = self.dir / f"{self.shots:02d}-{name}"
        self.page.screenshot(path=f"{stem}.png")
        Path(f"{stem}.aria.txt").write_text((locator or self.page.locator("body")).aria_snapshot())
        return Path(f"{stem}.png")

    def api(self, path: str, *, save: str | None = None) -> Any:
        """GET an API answer from this run (a second, read-only view of what the page shows); saved when named."""
        data = rie_verify.http(self.run, path)
        if save:
            (self.dir / f"api-{save}.json").write_text(json.dumps(data, indent=1))
        return data

    def run_path(self, *parts: str) -> Path:
        """A path in the run's folder: photos/<shoot>, xdg-data/Trash/files, data/taste.md, ..."""
        return rie_verify.run_dir(self.run["name"]).joinpath(*parts)

    def files(self, *parts: str) -> list[str]:
        """The file names in a folder of the run (none when it is missing): the on-disk view of an action."""
        folder = self.run_path(*parts)
        return sorted(p.name for p in folder.iterdir() if p.is_file()) if folder.is_dir() else []

    def confirm_next(self, accept: bool = True) -> list[str]:
        """Answer the next browser confirm() (Restore rejects and Reject in Review ask one): accept it, or dismiss it
        as Playwright otherwise does. The returned list receives the question, so a journey can check what it asked."""
        asked: list[str] = []

        def answer(dialog: Any) -> None:
            asked.append(dialog.message)
            self.note(f"{'accepted' if accept else 'dismissed'} the confirm: {dialog.message}")
            if accept:
                dialog.accept()
            else:
                dialog.dismiss()

        self.page.once("dialog", answer)
        return asked

    # -- the app ----------------------------------------------------------------------------------------------------

    def goto(self, path: str = "/") -> None:
        """Load a page of the run afresh. A change of the address's #fragment alone is not a page load, and the
        culling page reads that history step as Back, so such a change goes through about:blank."""
        target = self.base + path
        if self.page.url.split("#")[0] == target.split("#")[0]:
            self.page.goto("about:blank")
        self.page.goto(target)
        self.page.wait_for_load_state("domcontentloaded")

    def heading(self, name: str) -> Locator:
        return self.page.get_by_role("heading", level=1, name=name, exact=True)

    def folders_page(self) -> None:
        """The folders page, with the folder browser listing the run's photos folder."""
        self.goto("/")
        self.heading("Folders").wait_for()
        self.page.get_by_role("heading", name="Open a shoot folder").wait_for()

    def open_shoot(self, shoot: str) -> int:
        """Press Open beside `shoot` in the folder browser, as the owner does; return the folder id once the grid
        shows. The analysis goes on in the background: `wait_idle` waits for it."""
        row = self.page.locator("li").filter(has=self.page.get_by_role("button", name=shoot, exact=True))
        row.get_by_role("button", name="Open", exact=True).click()
        self.heading("Culling").wait_for(timeout=120_000)
        self.page.locator("[data-photo]").first.wait_for(timeout=60_000)
        return int(self.page.evaluate("new URLSearchParams(location.hash.slice(1)).get('folder')"))

    def culling(self, folder_id: int) -> None:
        """The culling page of an opened folder, by its address."""
        self.goto(f"/#folder={folder_id}")
        self.heading("Culling").wait_for()
        self.page.locator("[data-photo]").first.wait_for()

    def wait_idle(self, timeout: float = 600.0) -> None:
        """Wait until the run has no queued or running job (opening, analysis, edit, export), from its catalog."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with rie_verify.catalog(self.run) as conn:
                busy = conn.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued', 'running')").fetchone()[0]
            if not busy:
                return
            time.sleep(0.5)
        raise TimeoutError(f"jobs still running after {timeout:.0f} s")

    def local_date(self) -> str:
        """Today's date in the page's time zone (the system's, or --timezone), as YYYY-MM-DD."""
        return self.page.evaluate(
            "(() => { const d = new Date(), p = (n) => String(n).padStart(2, '0');"
            " return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`; })()"
        )

    def current_name(self) -> str:
        """The file name of the photo under the cursor, from the culling page's footer."""
        return self.page.locator("footer .name").inner_text().split(" + ")[0]


def smoke(s: Session) -> None:
    s.folders_page()
    s.check(s.page.title() == "Folders · Raw Image Editor", f"page title is {s.page.title()!r}")
    browser = s.page.get_by_role("list")  # the folder browser: one row per folder, an Open button and its name
    for shoot in s.run["shoots"]:
        s.check(browser.get_by_role("button", name=shoot, exact=True).count() == 1, f"the folder browser lists {shoot}")
    status = s.api("/api/status", save="status")
    s.check(status["photos_root"] == s.run["photos"], "the page talks to this run's server")
    s.shot("folders")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("smoke", "run"):
        p = sub.add_parser(name)
        if name == "run":
            p.add_argument("journey", type=Path, help="a .py file defining journey(s)")
        p.add_argument("--run")
        p.add_argument("--headed", action="store_true", help="show the browser window")
        p.add_argument("--viewport", default="1600x1000", help="WIDTHxHEIGHT, e.g. 1366x768 for a small screen")
        p.add_argument("--timezone", help="the page's time zone, e.g. Etc/GMT+12 (default: the system's)")
    args = parser.parse_args()
    run = rie_verify.pick_run(args.run)
    if not rie_verify.server_alive(run):
        raise SystemExit(f"run {run['name']} is not up; `rie_verify.py doctor --run {run['name']}` says why")
    if args.command == "smoke":
        steps, name = smoke, "smoke"
    else:
        spec = importlib.util.spec_from_file_location("journey", args.journey)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        steps, name = module.journey, args.journey.stem
    with Session(run, name, headed=args.headed, viewport=args.viewport, timezone=args.timezone) as s:
        steps(s)
    return 1 if s.failures else 0


if __name__ == "__main__":
    sys.exit(main())
