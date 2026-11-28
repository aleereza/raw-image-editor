"""Entry point for `python -m rie.mcp`, used by Claude Code headless passes and interactive MCP configs."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .. import config
from .server import PASS_TOOLS, ServerContext, run_stdio


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rie-mcp", description="Raw Image Editor stdio MCP server.")
    parser.add_argument("--config", type=Path, default=config.CONFIG_PATH, help="config TOML file")
    parser.add_argument("--pass", dest="pass_kind", choices=tuple(PASS_TOOLS), help="scope tools to one headless pass")
    parser.add_argument("--folder", type=int, help="folder id for a scoped headless pass")
    parser.add_argument("--run-id", type=int, help="claude_runs id for a scoped headless pass")
    parser.add_argument("--prompt-version", default="interactive", help="prompt version recorded with suggestions")
    parser.add_argument("--items", default="", help="comma-separated burst or image ids for this chunk")
    parser.add_argument("--cache-key", default="", help="optional cache key for look pass results")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = config.load(args.config)
    items = tuple(int(tok) for tok in args.items.split(",") if tok.strip())
    ctx = ServerContext(
        cfg=cfg,
        pass_kind=args.pass_kind,
        folder_id=args.folder,
        run_id=args.run_id,
        prompt_version=args.prompt_version,
        item_ids=items,
        cache_key=args.cache_key,
    )
    run_stdio(ctx)
    return 0


if __name__ == "__main__":
    sys.exit(main())
