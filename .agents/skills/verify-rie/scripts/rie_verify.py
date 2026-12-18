#!/usr/bin/env python3
"""Start, check, seed, snapshot and stop disposable `rie serve` instances for verification.

Each run has its own folder under $RIE_VERIFY_HOME/runs (default ~/.cache/rie/verify/runs): a config without the
photo drive, its own catalog and cache, made-up shoot folders, a trash, and a web build of the checkout under test.
It listens on its own port (7390-7399), so it never touches the owner's server on port 7317, their catalog, the photo
drive or web/dist. Evidence goes to $RIE_VERIFY_HOME/evidence/<run>/ and survives `down`. See ../SKILL.md.

Usage (from any directory; standard library only):
  rie_verify.py up [--run NAME] [--seed synthetic|samples|eyes|none] [--count N] [--open] [--port N]
  rie_verify.py doctor [--run NAME]
  rie_verify.py seed --kind synthetic|samples|eyes [--count N] [--shoot NAME] [--run NAME]
  rie_verify.py open [--shoot NAME] [--run NAME]
  rie_verify.py evidence LABEL [--run NAME]
  rie_verify.py rie [--run NAME] -- ARGS     (the app's own CLI, with the run's config, catalog and trash)
  rie_verify.py rebuild [--run NAME]        (web changes) / restart [--run NAME] (Python changes)
  rie_verify.py down [--run NAME] [--keep-state]
  rie_verify.py list
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
SKILL = SCRIPTS.parent
CHECKOUT = SKILL.parents[2]  # .agents/skills/verify-rie -> the checkout this skill belongs to
HOME = Path(os.environ.get("RIE_VERIFY_HOME", "~/.cache/rie/verify")).expanduser()
RUNS = HOME / "runs"
EVIDENCE = HOME / "evidence"
SAMPLES = Path(os.environ.get("RIE_SAMPLES", "~/.cache/rie/samples")).expanduser()
OWNER_PORT = 7317  # the owner's always-on `rie serve` (systemd user service rie-serve): never ours
PORTS = range(7390, 7400)
SHOOTS = {"synthetic": "synthetic-shoot", "samples": "sample-shoot", "eyes": "eye-shoot"}


class VerifyError(RuntimeError):
    pass


# --- runs ------------------------------------------------------------------------------------------------------------


def run_dir(name: str) -> Path:
    path = RUNS / name
    if path.resolve().parent != RUNS.resolve() or not name or name.startswith("."):
        raise VerifyError(f"bad run name: {name!r}")
    return path


def load_run(name: str) -> dict[str, Any]:
    record = run_dir(name) / "run.json"
    if not record.is_file():
        raise VerifyError(f"no run {name!r} (no {record}); `rie_verify.py list` shows the runs")
    return json.loads(record.read_text())


def save_run(run: dict[str, Any]) -> None:
    path = run_dir(run["name"]) / "run.json"
    path.write_text(json.dumps(run, indent=2) + "\n")


def all_runs() -> list[dict[str, Any]]:
    if not RUNS.is_dir():
        return []
    runs = []
    for record in sorted(RUNS.glob("*/run.json")):
        try:
            runs.append(json.loads(record.read_text()))
        except (OSError, json.JSONDecodeError):
            continue
    return runs


def pick_run(name: str | None) -> dict[str, Any]:
    """The named run; else the only live one; else the only one there is."""
    if name:
        return load_run(name)
    runs = all_runs()
    live = [r for r in runs if server_alive(r)]
    if len(live) == 1:
        return live[0]
    if not live and len(runs) == 1:
        return runs[0]
    names = ", ".join(f"{r['name']} ({'up' if server_alive(r) else 'down'})" for r in runs) or "none"
    raise VerifyError(f"say which run with --run NAME; runs: {names}")


# --- processes and ports ---------------------------------------------------------------------------------------------


def proc_cmdline(pid: int) -> list[str]:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return []
    return [part.decode(errors="replace") for part in raw.split(b"\0") if part]


def proc_state(pid: int) -> str | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    return stat[stat.rindex(")") + 2 :].split()[0]


def proc_pgrp(pid: int) -> int | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    return int(stat[stat.rindex(")") + 2 :].split()[2])


def server_alive(run: dict[str, Any]) -> bool:
    """Whether the run's recorded process is alive and is this run's server (never trust a reused pid)."""
    pid = run.get("pid")
    if not pid or proc_state(pid) in (None, "Z", "X"):
        return False
    cmd = proc_cmdline(pid)
    return str(SCRIPTS / "serve_scratch.py") in cmd and run["config"] in cmd


def group_members(pgid: int) -> list[int]:
    members = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit() and proc_pgrp(int(entry.name)) == pgid and proc_state(int(entry.name)) != "Z":
            members.append(int(entry.name))
    return members


def listening_pids(port: int) -> set[int]:
    """Processes that hold a socket listening on `port` (read from /proc, no tools needed)."""
    inodes = set()
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = Path(table).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            fields = line.split()
            if fields[3] == "0A" and int(fields[1].rsplit(":", 1)[1], 16) == port:
                inodes.add(fields[9])
    owners = set()
    if not inodes:
        return owners
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            for fd in (entry / "fd").iterdir():
                link = os.readlink(fd)
                if link.startswith("socket:[") and link[8:-1] in inodes:
                    owners.add(int(entry.name))
                    break
        except OSError:
            continue
    return owners


def port_free(port: int) -> bool:
    """Whether the server could listen on `port`. Like uvicorn, it allows reuse of a port that only closed connections
    hold (TIME_WAIT after a run's `down`); a socket listening on the port still makes it taken."""
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def choose_port(wanted: int | None) -> int:
    if wanted == OWNER_PORT:
        raise VerifyError(
            f"port {OWNER_PORT} is the owner's server; verification runs use {PORTS.start}-{PORTS.stop - 1}"
        )
    if wanted is not None:
        if not port_free(wanted):
            raise VerifyError(f"port {wanted} is taken")
        return wanted
    taken = {r["port"] for r in all_runs() if server_alive(r)}
    for port in PORTS:
        if port not in taken and port_free(port):
            return port
    raise VerifyError(f"no free port in {PORTS.start}-{PORTS.stop - 1}; `rie_verify.py list` shows the runs")


# --- HTTP and the catalog --------------------------------------------------------------------------------------------


def http(run: dict[str, Any], path: str, body: dict[str, Any] | None = None, timeout: float = 10) -> Any:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        run["url"] + path, data=data, headers={"Content-Type": "application/json"} if data else {}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
        kind = response.headers.get("Content-Type", "")
    return json.loads(raw) if kind.startswith("application/json") else raw.decode(errors="replace")


@contextlib.contextmanager
def catalog(run: dict[str, Any]) -> Iterator[sqlite3.Connection]:
    """The run's catalog, read-only: evidence never changes what it records."""
    path = run_dir(run["name"]) / "data" / "catalog.db"
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def rows(conn: sqlite3.Connection, sql: str, *args: Any) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


# --- checkout, build and seed ----------------------------------------------------------------------------------------


def git(checkout: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True, check=False)
    return proc.stdout.strip()


def newest_mtime(paths: list[Path], suffixes: tuple[str, ...]) -> float:
    newest = 0.0
    for top in paths:
        if top.is_file():
            newest = max(newest, top.stat().st_mtime)
            continue
        for path in top.rglob("*"):
            if path.suffix in suffixes and "node_modules" not in path.parts and "__pycache__" not in path.parts:
                newest = max(newest, path.stat().st_mtime)
    return newest


def code_mtime(checkout: Path) -> float:
    return newest_mtime([checkout / "src" / "rie"], (".py", ".sql"))


def web_mtime(checkout: Path) -> float:
    web = checkout / "web"
    return newest_mtime(
        [web / "src", web / "public", *web.glob("*.html"), web / "vite.config.ts"],
        (".ts", ".svelte", ".css", ".svg", ".html"),
    )


def check_checkout(checkout: Path) -> None:
    needs = {
        "src/rie/cli.py": "the app's code",
        ".venv/bin/python": "the project's environment (`uv sync`)",
        "web/node_modules/vite/bin/vite.js": "the web toolchain (`npm install` in web/)",
    }
    for rel, what in needs.items():
        if not (checkout / rel).exists():
            raise VerifyError(f"{checkout / rel} is missing: {what}")
    for tool, what in (("exiftool", "reading photos when a folder opens"), ("node", "building the web UI")):
        if shutil.which(tool) is None:
            raise VerifyError(f"{tool} is not on PATH ({what}); local/README.md may say where it is installed")


def build_web(run: dict[str, Any]) -> None:
    """Build the checkout's web UI into the run's own folder; web/dist (which the owner's server serves) is left alone.

    The native config loader keeps Vite from writing a bundled config into web/node_modules, so a build writes nothing
    into the checkout.
    """
    checkout, folder = Path(run["checkout"]), run_dir(run["name"])
    out = folder / "web-dist"
    cmd = ["node", "node_modules/vite/bin/vite.js", "build", "--configLoader", "native", "--outDir", str(out)]
    cmd += ["--emptyOutDir", "--logLevel", "warn"]
    with open(folder / "build.log", "a") as log:
        log.write(f"\n# {datetime.now().isoformat(timespec='seconds')} {' '.join(cmd)}\n")
        log.flush()
        proc = subprocess.run(cmd, cwd=checkout / "web", stdout=log, stderr=subprocess.STDOUT, check=False)
    if proc.returncode != 0 or not (out / "index.html").is_file():
        raise VerifyError(f"the web build failed; see {folder / 'build.log'}")
    run["web_built"] = time.time()
    run["web_mtime"] = web_mtime(checkout)


def seed(run: dict[str, Any], kind: str, count: int | None, shoot: str | None) -> Path:
    folder = Path(run["photos"]) / (shoot or SHOOTS[kind])
    if folder.exists():
        raise VerifyError(f"{folder} exists already; pass --shoot with another name")
    python = Path(run["checkout"]) / ".venv" / "bin" / "python"
    if kind == "synthetic":
        cmd = [str(python), str(SCRIPTS / "make_shoot.py"), str(folder), "--count", str(count or 12)]
        subprocess.run(cmd, check=True)
    else:
        nefs = sorted(SAMPLES.glob("*.NEF"))[: count or (4 if kind == "eyes" else None)]
        if not nefs:
            raise VerifyError(f"no NEFs at the top of {SAMPLES}; set RIE_SAMPLES or seed --kind synthetic")
        folder.mkdir(parents=True)
        for nef in nefs:
            # A hard link costs no space and is a regular file (a scan skips symlinks); the samples are read-only and
            # the app never writes a raw file, so the link cannot change them. Another filesystem gets a copy.
            try:
                os.link(nef, folder / nef.name)
            except OSError:
                shutil.copy2(nef, folder / nef.name)
                (folder / nef.name).chmod(0o444)
        if kind == "eyes":  # beside each NEF, a blurred copy of its embedded JPEG: eyes below the cutoff
            subprocess.run([str(python), str(SCRIPTS / "soften.py"), str(folder), *map(str, nefs)], check=True)
    run.setdefault("shoots", []).append(folder.name)
    return folder


# --- the server ------------------------------------------------------------------------------------------------------


def run_env(run: dict[str, Any]) -> dict[str, str]:
    checkout, folder = Path(run["checkout"]), run_dir(run["name"])
    env = dict(os.environ)
    env.pop("VIRTUAL_ENV", None)
    env.update(
        PYTHONPATH=str(checkout / "src"),  # the checkout under test; the venv's editable install names the main one
        XDG_DATA_HOME=str(folder / "xdg-data"),  # trashed rejects go to this run's trash, not the owner's
        RIE_VERIFY_WEB_DIST=str(folder / "web-dist"),
        PYTHONUNBUFFERED="1",
    )
    return env


def start_server(run: dict[str, Any]) -> None:
    checkout, folder = Path(run["checkout"]), run_dir(run["name"])
    env = run_env(run)
    cmd = [str(checkout / ".venv" / "bin" / "python"), str(SCRIPTS / "serve_scratch.py")]
    cmd += ["--config", run["config"], "serve", "--port", str(run["port"])]
    with open(folder / "server.log", "ab") as log:
        log.write(f"\n# {datetime.now().isoformat(timespec='seconds')} start\n".encode())
        log.flush()
        proc = subprocess.Popen(
            cmd, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True,
        )  # fmt: skip
    run.update(
        pid=proc.pid, started=time.time(), code_mtime=code_mtime(checkout), head=git(checkout, "rev-parse", "HEAD")
    )
    save_run(run)


def log_since_start(run: dict[str, Any]) -> list[str]:
    """server.log since the server last started (start_server writes a `# <time> start` line first)."""
    try:
        lines = (run_dir(run["name"]) / "server.log").read_text(errors="replace").splitlines()
    except OSError:
        return ["(no server.log)"]
    starts = [i for i, line in enumerate(lines) if line.startswith("# ") and line.endswith(" start")]
    return lines[starts[-1] + 1 :] if starts else lines


def log_tail(run: dict[str, Any], lines: int = 25) -> str:
    return "\n".join(log_since_start(run)[-lines:])


def wait_ready(run: dict[str, Any], timeout: float) -> None:
    """Usable, not merely listening: the server says so, answers as this run, and serves this run's web build."""
    deadline = time.monotonic() + timeout
    index = (run_dir(run["name"]) / "web-dist" / "index.html").read_text()
    while time.monotonic() < deadline:
        if not server_alive(run):
            raise VerifyError(f"the server exited; last lines of server.log:\n{log_tail(run)}")
        if any(f"serving http://localhost:{run['port']}" in line for line in log_since_start(run)):
            try:
                status = http(run, "/api/status")
                if status.get("photos_root") != run["photos"]:
                    raise VerifyError(
                        f"port {run['port']} answers for another photos folder: {status.get('photos_root')}"
                    )
                if http(run, "/") == index:
                    return
            except (urllib.error.URLError, OSError):
                pass
        time.sleep(0.5)
    raise VerifyError(f"not ready after {timeout:.0f} s; last lines of server.log:\n{log_tail(run)}")


def stop_server(run: dict[str, Any]) -> str:
    pid = run.get("pid")
    if not server_alive(run):
        leftovers = [p for p in group_members(pid) if p != pid] if pid else []
        for member in leftovers:  # workers of a server that died, still in its process group
            os.kill(member, signal.SIGKILL)
        return f"not running{f'; killed {len(leftovers)} leftover workers' if leftovers else ''}"
    os.kill(pid, signal.SIGINT)  # uvicorn shuts down cleanly on Ctrl+C
    for sig, wait in ((None, 15.0), (signal.SIGTERM, 5.0), (signal.SIGKILL, 5.0)):
        if sig is not None:
            for member in group_members(pid):  # the server's own process group only (start_new_session)
                os.kill(member, sig)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if not group_members(pid):
                return f"stopped pid {pid}"
            time.sleep(0.2)
    raise VerifyError(f"pid {pid} and its group did not stop")


# --- commands --------------------------------------------------------------------------------------------------------


def cmd_up(args: argparse.Namespace) -> None:
    checkout = CHECKOUT
    check_checkout(checkout)
    name = args.run or datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = run_dir(name)
    if folder.exists():
        raise VerifyError(f"run {name} exists; `doctor --run {name}` checks it, `down --run {name}` removes it")
    port = choose_port(args.port)
    for sub in ("data", "cache", "photos", "xdg-data", "web-dist"):
        (folder / sub).mkdir(parents=True)
    evidence = EVIDENCE / name
    evidence.mkdir(parents=True, exist_ok=True)
    config = folder / "config.toml"
    config.write_text(
        "# Written by rie_verify.py for a disposable verification run. No [drive]: nothing here is the photo drive.\n"
        f'[paths]\nphotos = "{folder / "photos"}"\ncache = "{folder / "cache"}"\ndata = "{folder / "data"}"\n\n'
        "[previews]\nworkers = 2\n\n[analysis]\nworkers = 2\n\n"
        f'[server]\nhost = "127.0.0.1"\nport = {port}\n\n'
        "# Claude passes spend the owner's Claude usage: turn them on only for a Claude feature, with their OK.\n"
        "[claude]\nenabled = false\n"
    )
    run: dict[str, Any] = {
        "name": name,
        "port": port,
        "url": f"http://127.0.0.1:{port}",
        "checkout": str(checkout),
        "branch": git(checkout, "rev-parse", "--abbrev-ref", "HEAD"),
        "config": str(config),
        "photos": str(folder / "photos"),
        "evidence": str(evidence),
        "shoots": [],
    }
    save_run(run)
    print(f"run {name}: building the web UI of {checkout} ...", flush=True)
    build_web(run)
    if args.seed != "none":
        shoot = seed(run, args.seed, args.count, None)
        print(f"run {name}: seeded {shoot} ({sum(1 for _ in shoot.iterdir())} files)", flush=True)
    save_run(run)
    print(f"run {name}: starting the server on port {port} ...", flush=True)
    start_server(run)
    wait_ready(run, args.timeout)
    if args.open:
        if not run["shoots"]:
            raise VerifyError("--open needs a seeded shoot")
        open_shoot(run, run["shoots"][-1], args.timeout_open)
    print_summary(run)


def print_summary(run: dict[str, Any]) -> None:
    print(
        f"READY {run['url']}  run={run['name']}  pid={run['pid']}\n"
        f"  checkout: {run['checkout']} ({run['branch']} {run['head'][:9]})\n"
        f"  photos:   {run['photos']}  shoots: {', '.join(run['shoots']) or 'none'}\n"
        f"  evidence: {run['evidence']}\n"
        f"  next:     doctor --run {run['name']} · down --run {run['name']}"
    )


def open_shoot(run: dict[str, Any], shoot: str, timeout: float) -> dict[str, Any]:
    """Open a shoot through the API the folders page's Open button calls, and wait for the whole job."""
    path = str(Path(run["photos"]) / shoot)
    job = http(run, "/api/folders/open", {"path": path})
    print(f"run {run['name']}: opening {shoot} (job {job['id']}) ...", flush=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with catalog(run) as conn:
            row = conn.execute("SELECT state, message, folder_id FROM jobs WHERE id = ?", (job["id"],)).fetchone()
        if row is not None and row["state"] in ("done", "failed"):
            print(f"run {run['name']}: open {row['state']}: {row['message']} (folder id {row['folder_id']})")
            if row["state"] == "failed":
                raise VerifyError(f"opening {shoot} failed; see {run_dir(run['name']) / 'server.log'}")
            return dict(row)
        time.sleep(0.5)
    raise VerifyError(f"opening {shoot} took more than {timeout:.0f} s")


def cmd_open(args: argparse.Namespace) -> None:
    run = pick_run(args.run)
    shoot = args.shoot or (run["shoots"][-1] if run["shoots"] else None)
    if not shoot:
        raise VerifyError("no shoot to open; `seed` one first")
    open_shoot(run, shoot, args.timeout)


def cmd_seed(args: argparse.Namespace) -> None:
    run = pick_run(args.run)
    folder = seed(run, args.kind, args.count, args.shoot)
    save_run(run)
    files = sum(1 for _ in folder.iterdir())
    print(f"seeded {folder} ({files} files); open it in the UI, or with `open --shoot {folder.name}` as a precondition")


def cmd_doctor(args: argparse.Namespace) -> None:
    run = pick_run(args.run)
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> bool:
        checks.append((name, ok, detail))
        return ok

    folder = run_dir(run["name"])
    check("run record", True, f"{folder / 'run.json'}; port {run['port']}, pid {run.get('pid')}")
    alive = check("process", server_alive(run), f"pid {run.get('pid')} runs serve_scratch.py with this run's config")
    if alive:
        owners = listening_pids(run["port"])
        mine = run["pid"] in owners and all(proc_pgrp(p) == run["pid"] for p in owners)
        check("port", mine and run["port"] != OWNER_PORT, f"127.0.0.1:{run['port']} is held by {sorted(owners)}")
        loaded = next((ln for ln in log_since_start(run) if ln.startswith("rie-verify: rie from ")), "")
        expected = str(Path(run["checkout"]) / "src" / "rie")
        check("code", expected in loaded, loaded or "no `rie-verify: rie from` line in server.log")
        try:
            status = http(run, "/api/status")
            ok = status.get("photos_root") == run["photos"] and not status["drive"]["configured"]
            check(
                "api", ok, f"photos_root {status.get('photos_root')}; drive configured: {status['drive']['configured']}"
            )
            check("claude off", not status["claude"]["enabled"], "Claude passes are off for this run")
            index = (folder / "web-dist" / "index.html").read_text()
            check("web build", http(run, "/") == index, f"/ serves {folder / 'web-dist'}")
        except (urllib.error.URLError, OSError, KeyError, ValueError) as exc:
            check("api", False, f"{type(exc).__name__}: {exc}")
        with catalog(run) as conn:
            jobs = rows(conn, "SELECT id, kind, state, message FROM jobs ORDER BY id DESC LIMIT 3")
        busy = sum(j["state"] in ("queued", "running") for j in jobs)
        latest = (
            f"latest: job {jobs[0]['id']} {jobs[0]['kind']} {jobs[0]['state']}: {jobs[0]['message']}" if jobs else ""
        )
        check("jobs", not jobs or jobs[0]["state"] != "failed", f"{busy} queued or running; {latest or 'none yet'}")
    checkout = Path(run["checkout"])
    stale = []
    if code_mtime(checkout) > run.get("code_mtime", 0):
        stale.append("Python changed since the server started: `restart`")
    if web_mtime(checkout) > run.get("web_mtime", 0):
        stale.append("web/ changed since the build: `rebuild`, then reload the page")
    check("fresh", not stale, "; ".join(stale) or "the server runs the checkout's current code and web build")
    width = max(len(c[0]) for c in checks)
    for name, ok, detail in checks:
        print(f"{'ok  ' if ok else 'FAIL'} {name:<{width}}  {detail}")
    healthy = all(ok for _, ok, _ in checks)
    print(f"doctor: {'OK, worth driving' if healthy else 'NOT OK: fix or `down` and `up` again'} ({run['url']})")
    if not healthy:
        sys.exit(1)


def cmd_evidence(args: argparse.Namespace) -> None:
    """Record server-side state (API answers, catalog rows, files in the photos folder and the trash), read-only."""
    run = pick_run(args.run)
    out = Path(run["evidence"]) / f"{datetime.now().strftime('%H%M%S')}-{args.label}"
    out.mkdir(parents=True)
    state: dict[str, Any] = {
        "run": run["name"],
        "url": run["url"],
        "taken": datetime.now().isoformat(timespec="seconds"),
    }
    state["status"] = http(run, "/api/status")
    state["folders"] = http(run, "/api/folders")
    for f in state["folders"]:
        photos = http(run, f"/api/folders/{f['id']}/photos")
        (out / f"photos-{f['id']}.json").write_text(json.dumps(photos, indent=1))
        f["summary"] = http(run, f"/api/folders/{f['id']}")
    with catalog(run) as conn:
        state["images"] = rows(
            conn,
            "SELECT i.id, i.folder_id, i.name, i.state, d.decision, d.decided_by, d.reason, "
            "s.pile, s.decision AS app_call FROM images i "
            "LEFT JOIN decisions d ON d.image_id = i.id LEFT JOIN suggestions s ON s.image_id = i.id "
            "ORDER BY i.folder_id, i.name",
        )
        state["trash_entries"] = rows(conn, "SELECT * FROM trash_entries ORDER BY id")
        state["jobs"] = rows(conn, "SELECT id, kind, state, message, started_at, finished_at FROM jobs ORDER BY id")
    folder = run_dir(run["name"])
    state["files"] = {
        where: sorted(
            f"{p.relative_to(root)}  {p.stat().st_size} B"
            for p in root.rglob("*")
            if p.is_file() and not p.is_symlink()
        )
        for where, root in (("photos", folder / "photos"), ("trash", folder / "xdg-data" / "Trash"))
        if root.exists()
    }
    (out / "state.json").write_text(json.dumps(state, indent=1, default=str))
    shutil.copy2(folder / "server.log", out / "server.log")
    print(f"evidence: {out}")


FOLDER_COMMANDS = {"open", "restore", "edit", "export", "eval"}


def cmd_rie(args: argparse.Namespace) -> None:
    """Run the app's own CLI against the run (its config, catalog, trash and the checkout's code) and keep a record."""
    run = pick_run(args.run)
    argv = args.args[1:] if args.args[:1] == ["--"] else args.args
    if not argv:
        raise VerifyError(
            "give the rie command after --, for example: rie -- open <photos>/synthetic-shoot --no-claude"
        )
    if "--config" in argv:
        raise VerifyError("the run's config is passed for you; leave out --config")
    photos = Path(run["photos"]).resolve()
    command = argv[0] if argv[0] != "claude" else "claude"
    if command in FOLDER_COMMANDS | {"claude"}:
        # Folder commands only ever get this run's made-up shoots: never a shoot folder on the photo drive.
        folders = [
            a for a in argv[1:] if not a.startswith("-") and a not in ("cull", "edit", "taste", "look", "status")
        ]
        for folder in folders[:1] if command != "eval" else folders:
            # abspath, not resolve(): resolving would stat the path and could wake the photo drive's automount
            if photos not in Path(os.path.abspath(os.path.expanduser(folder))).parents:
                raise VerifyError(f"{folder} is not a shoot of this run; its shoots are in {photos}")
    python = Path(run["checkout"]) / ".venv" / "bin" / "python"
    cmd = [str(python), "-m", "rie.cli", "--config", run["config"], *argv]
    started = time.monotonic()
    proc = subprocess.run(cmd, env=run_env(run), capture_output=True, text=True, check=False)
    seconds = time.monotonic() - started
    out = Path(run["evidence"]) / f"{datetime.now().strftime('%H%M%S')}-cli-{argv[0]}.txt"
    out.write_text(
        f"$ rie {' '.join(argv)}\n# run {run['name']}, config {run['config']}\n"
        f"# exit {proc.returncode} after {seconds:.1f} s\n\n## stdout\n{proc.stdout}\n## stderr\n{proc.stderr}"
    )
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    print(f"[rie exited {proc.returncode}; record: {out}]")
    if proc.returncode:
        sys.exit(proc.returncode)


def cmd_rebuild(args: argparse.Namespace) -> None:
    run = pick_run(args.run)
    build_web(run)
    save_run(run)
    print(f"rebuilt {run_dir(run['name']) / 'web-dist'}; reload the page (index.html is revalidated on each load)")


def cmd_restart(args: argparse.Namespace) -> None:
    run = pick_run(args.run)
    print(stop_server(run))
    start_server(run)
    wait_ready(run, args.timeout)
    print_summary(run)


def cmd_down(args: argparse.Namespace) -> None:
    run = pick_run(args.run)
    print(f"run {run['name']}: {stop_server(run)}")
    folder = run_dir(run["name"])
    keep = Path(run["evidence"]) / "run"
    keep.mkdir(parents=True, exist_ok=True)
    for name in ("server.log", "build.log", "config.toml", "run.json"):
        if (folder / name).is_file():
            shutil.copy2(folder / name, keep / name)
    if args.keep_state:
        print(f"kept {folder}")
    else:
        # Only this run's own folder: its catalog, cache, made-up shoots (hard links or copies of the read-only
        # samples), its trash and web build. Never the photo drive, the samples or the evidence.
        assert folder.resolve().parent == RUNS.resolve()
        shutil.rmtree(folder)
        print(f"removed {folder}")
    files = sorted(p for p in Path(run["evidence"]).rglob("*") if p.is_file())
    print(f"evidence kept: {run['evidence']} ({len(files)} files)")


def cmd_list(_: argparse.Namespace) -> None:
    runs = all_runs()
    if not runs:
        print(f"no runs in {RUNS}")
    for r in runs:
        state = "up  " if server_alive(r) else "down"
        print(f"{state} {r['name']}  {r['url']}  pid {r.get('pid')}  {r['checkout']}  shoots: {', '.join(r['shoots'])}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rie_verify.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    up = sub.add_parser("up", help="build, seed and start a disposable instance")
    up.add_argument("--run", help="run name (default: a timestamp)")
    up.add_argument("--port", type=int, help=f"default: the first free one in {PORTS.start}-{PORTS.stop - 1}")
    up.add_argument("--seed", choices=("synthetic", "samples", "eyes", "none"), default="synthetic")
    up.add_argument("--count", type=int, help="photos to seed (synthetic: 12; samples: every top-level NEF; eyes: 4)")
    up.add_argument("--open", action="store_true", help="also open the seeded shoot and wait for its analysis")
    up.add_argument("--timeout", type=float, default=120.0, help="seconds to wait for the server")
    up.add_argument("--timeout-open", type=float, default=600.0, help="seconds to wait for --open")

    for name, helptext in (
        ("doctor", "is this instance worth driving? (read-only)"),
        ("rebuild", "rebuild the run's web UI after web/ changes"),
        ("restart", "restart the server after Python changes (keeps the catalog)"),
        ("down", "stop the server and remove the run's state; evidence stays"),
    ):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("--run")
        if name == "restart":
            p.add_argument("--timeout", type=float, default=120.0)
        if name == "down":
            p.add_argument("--keep-state", action="store_true", help="keep the run folder for inspection")

    sd = sub.add_parser("seed", help="add a made-up shoot folder to a run")
    sd.add_argument("--run")
    sd.add_argument("--kind", choices=("synthetic", "samples", "eyes"), required=True)
    sd.add_argument("--count", type=int)
    sd.add_argument("--shoot", help="folder name (default: synthetic-shoot, sample-shoot or eye-shoot)")

    op = sub.add_parser("open", help="open a seeded shoot through the API and wait (a precondition, not a proof)")
    op.add_argument("--run")
    op.add_argument("--shoot")
    op.add_argument("--timeout", type=float, default=600.0)

    ev = sub.add_parser("evidence", help="record the run's server-side state under a label")
    ev.add_argument("label")
    ev.add_argument("--run")

    ri = sub.add_parser("rie", help="run the app's CLI against the run: rie [--run NAME] -- ARGS")
    ri.add_argument("--run")
    ri.add_argument("args", nargs=argparse.REMAINDER)

    sub.add_parser("list", help="list runs")
    args = parser.parse_args(argv)
    commands = {
        "up": cmd_up,
        "doctor": cmd_doctor,
        "seed": cmd_seed,
        "open": cmd_open,
        "evidence": cmd_evidence,
        "rie": cmd_rie,
        "rebuild": cmd_rebuild,
        "restart": cmd_restart,
        "down": cmd_down,
        "list": cmd_list,
    }
    try:
        commands[args.command](args)
    except (VerifyError, subprocess.CalledProcessError, urllib.error.URLError) as exc:
        print(f"rie_verify: {exc}", file=sys.stderr)
        if args.command == "up" and args.run and (RUNS / args.run).exists():
            print(f"rie_verify: `down --run {args.run}` stops what started and removes the run", file=sys.stderr)
        elif args.command == "up":
            print("rie_verify: `list` shows the half-made run; `down --run NAME` removes it", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
