"""Claude Code passes, burst sheets, visual tools, bounded edits, and taste notes (plan §5, ADR 0006)."""

from __future__ import annotations


class AssistantError(RuntimeError):
    """Raised when a Claude assistant operation, tool call, or headless run cannot proceed."""
