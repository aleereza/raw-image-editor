"""Headless Claude Code runner (`claude -p`) with stream-json parsing and rate-limit handling (ADR 0006).

Runs `claude -p` against `python -m rie.mcp` with:
- `--strict-mcp-config` and `--tools ""` so Claude only sees the scoped `rie` MCP tools,
- `cwd` in a temporary cache directory so repo instructions (`AGENTS.md`, `CLAUDE.md`) do not load,
- `--output-format stream-json --verbose --no-session-persistence`, never `--bare` (which ignores the subscription).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import Config
from ..mcp.server import PASS_TOOLS
from . import AssistantError

DEFAULT_TIMEOUT = 300.0
_RATE_LIMIT_HINTS = (
    "rate limit",
    "rate_limit",
    "usage limit",
    "overloaded",
    "429",
    "quota",
    "too many requests",
    "hit your limit",
)


@dataclass
class ChunkResult:
    ok: bool
    paused: bool = False
    model: str | None = None
    tool_calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    rate_limits: list[dict[str, Any]] = field(default_factory=list)
    cost_usd: float | None = None
    num_turns: int = 0
    wall_seconds: float = 0.0
    error: str | None = None


def _toml_str(value: str) -> str:
    return json.dumps(value)


def _dump_config_toml(cfg: Config) -> str:
    """Serialize the active `Config` to a minimal TOML file for the child `rie.mcp` process."""
    lines = ["[paths]"]
    if cfg.paths.photos is not None:
        lines.append(f"photos = {_toml_str(str(cfg.paths.photos))}")
    lines.append(f"cache = {_toml_str(str(cfg.paths.cache))}")
    lines.append(f"data = {_toml_str(str(cfg.paths.data))}")

    if cfg.drive.uuid is not None or cfg.drive.mountpoint is not None:
        lines.append("\n[drive]")
        if cfg.drive.uuid is not None:
            lines.append(f"uuid = {_toml_str(cfg.drive.uuid)}")
        if cfg.drive.mountpoint is not None:
            lines.append(f"mountpoint = {_toml_str(str(cfg.drive.mountpoint))}")

    lines.extend(
        [
            "\n[rawtherapee]",
            f"cli = {_toml_str(cfg.rawtherapee.cli)}",
            f"settings_dir = {_toml_str(str(cfg.rawtherapee_settings_dir))}",
            f"profiles_dir = {_toml_str(str(cfg.rawtherapee.profiles_dir))}",
            f"timeout = {cfg.rawtherapee.timeout}",
            "\n[render]",
            f"preview_size = {cfg.render.preview_size}",
            f"jpeg_quality = {cfg.render.jpeg_quality}",
            f"jpeg_subsampling = {cfg.render.jpeg_subsampling}",
            "\n[previews]",
            f"thumb_size = {cfg.previews.thumb_size}",
            f"screen_size = {cfg.previews.screen_size}",
            f"jpeg_quality = {cfg.previews.jpeg_quality}",
            f"workers = {cfg.previews.workers}",
            "\n[claude]",
            f"enabled = {'true' if cfg.claude.enabled else 'false'}",
            f"model = {_toml_str(cfg.claude.model)}",
        ]
    )
    return "\n".join(lines) + "\n"


def _looks_rate_limited(text: str, rate_limits: list[dict[str, Any]]) -> bool:
    low = text.lower()
    if any(hint in low for hint in _RATE_LIMIT_HINTS):
        return True
    for ev in rate_limits:
        status = str(ev.get("status") or ev.get("rate_limit_info", {}).get("status") or "").lower()
        if status in ("rejected", "limited", "rate_limited"):
            return True
    return False


def _merge_usage(acc: dict[str, int], incoming: dict[str, Any]) -> dict[str, int]:
    out = dict(acc)
    for key, val in incoming.items():
        if isinstance(val, int) and not isinstance(val, bool):
            out[key] = out.get(key, 0) + val
    return out


def merge_usage(acc: dict[str, int], incoming: dict[str, Any]) -> dict[str, int]:
    """Sum integer token counters across chunks."""
    return _merge_usage(acc, incoming)


def run_chunk(
    cfg: Config,
    *,
    pass_kind: str,
    prompt: str,
    prompt_version: str,
    folder_id: int | None = None,
    run_id: int | None = None,
    item_ids: list[int] | None = None,
    cache_key: str = "",
    on_tool: Callable[[str, dict[str, Any]], None] | None = None,
    claude_cli: str = "claude",
    timeout: float = DEFAULT_TIMEOUT,
) -> ChunkResult:
    """Execute one headless `claude -p` chunk against a scoped `rie.mcp` stdio server."""
    if pass_kind not in PASS_TOOLS:
        raise AssistantError(f"unknown pass kind {pass_kind!r}")
    if shutil.which(claude_cli) is None and not Path(claude_cli).is_file():
        raise AssistantError(f"Claude Code CLI not found ({claude_cli!r}); install or sign in with `claude auth login`")

    tmp_root = cfg.paths.cache / "tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()

    with tempfile.TemporaryDirectory(dir=tmp_root, prefix=f"claude-{pass_kind}-") as tmp:
        tmp_dir = Path(tmp)
        cfg_file = tmp_dir / "rie-config.toml"
        cfg_file.write_text(_dump_config_toml(cfg), encoding="utf-8")

        mcp_args = ["-m", "rie.mcp", "--config", str(cfg_file), "--pass", pass_kind, "--prompt-version", prompt_version]
        if folder_id is not None:
            mcp_args.extend(["--folder", str(folder_id)])
        if run_id is not None:
            mcp_args.extend(["--run-id", str(run_id)])
        if item_ids:
            mcp_args.extend(["--items", ",".join(str(i) for i in item_ids)])
        if cache_key:
            mcp_args.extend(["--cache-key", cache_key])

        mcp_config = tmp_dir / "mcp-config.json"
        mcp_config.write_text(
            json.dumps({"mcpServers": {"rie": {"command": sys.executable, "args": mcp_args}}}),
            encoding="utf-8",
        )

        allowed = ",".join(f"mcp__rie__{name}" for name in PASS_TOOLS[pass_kind])
        cmd = [
            claude_cli,
            "-p",
            "--mcp-config",
            str(mcp_config),
            "--strict-mcp-config",
            "--tools",
            "",
            "--allowedTools",
            allowed,
            "--permission-mode",
            "dontAsk",
            "--output-format",
            "stream-json",
            "--verbose",
            "--no-session-persistence",
        ]
        if cfg.claude.model:
            cmd.extend(["--model", cfg.claude.model])

        model: str | None = None
        tool_calls: list[tuple[str, dict[str, Any]]] = []
        rate_limits: list[dict[str, Any]] = []
        result_event: dict[str, Any] = {}
        raw_errors: list[str] = []

        try:
            with subprocess.Popen(
                cmd,
                cwd=tmp_dir,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            ) as proc:
                assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
                proc.stdin.write(prompt)
                proc.stdin.close()
                for line in proc.stdout:
                    text = line.strip()
                    if not text:
                        continue
                    try:
                        ev = json.loads(text)
                    except json.JSONDecodeError:
                        raw_errors.append(text[:200])
                        continue
                    if not isinstance(ev, dict):
                        continue
                    ev_type = str(ev.get("type") or "")
                    if ev.get("subtype") == "init" and ev.get("model"):
                        model = str(ev["model"])
                    if "rate_limit" in ev_type or "rate_limit_info" in ev:
                        rate_limits.append(ev)
                    if ev_type == "result":
                        result_event = ev
                    msg = ev.get("message")
                    if isinstance(msg, dict):
                        for block in msg.get("content") or []:
                            if isinstance(block, dict) and block.get("type") == "tool_use":
                                name = str(block.get("name") or "")
                                raw_input = block.get("input")
                                payload: dict[str, Any] = dict(raw_input) if isinstance(raw_input, dict) else {}
                                tool_calls.append((name, payload))
                                if on_tool is not None:
                                    on_tool(name, payload)
                stderr_text = proc.stderr.read().strip()
                returncode = proc.wait(timeout=max(1.0, timeout - (time.monotonic() - started)))
        except subprocess.TimeoutExpired:
            return ChunkResult(
                ok=False,
                paused=True,
                model=model,
                tool_calls=tool_calls,
                rate_limits=rate_limits,
                wall_seconds=round(time.monotonic() - started, 2),
                error=f"claude timed out after {timeout:.0f} s; run again to resume",
            )
        except OSError as exc:
            raise AssistantError(f"failed to start {claude_cli!r}: {exc}") from exc

    wall = round(time.monotonic() - started, 2)
    is_error = bool(result_event.get("is_error")) or returncode != 0
    error_detail = ""
    if is_error:
        parts = [
            str(result_event.get("result") or ""),
            stderr_text,
            *raw_errors[:3],
        ]
        error_detail = "; ".join(p.strip() for p in parts if p.strip()) or f"claude exited with status {returncode}"
    paused = is_error and _looks_rate_limited(error_detail, rate_limits)
    cost = result_event.get("total_cost_usd")
    raw_usage = result_event.get("usage")
    usage_dict: dict[str, Any] = dict(raw_usage) if isinstance(raw_usage, dict) else {}
    return ChunkResult(
        ok=not is_error,
        paused=paused,
        model=model,
        tool_calls=tool_calls,
        usage=usage_dict,
        rate_limits=rate_limits,
        cost_usd=float(cost) if isinstance(cost, int | float) else None,
        num_turns=int(result_event.get("num_turns") or 0),
        wall_seconds=wall,
        error=error_detail or None,
    )
