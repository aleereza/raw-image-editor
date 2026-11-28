"""Non-destructive stdio MCP server built on the official MCP Python SDK 2.x (plan §5, ADR 0006).

Runs as `rie mcp` for interactive Claude Code sessions ("ask anything"), or scoped to a single headless pass with
`--pass cull|edit|taste|look`, `--folder ID`, `--run-id ID`, and `--items ID,ID,...`.

No tool can delete, move, rename, or write into photo folders. Every edit respects the owner's locks, is bounded per
pass, and creates a new version in `recipe_history` (one-key undo).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from typing import Any

from mcp.server.mcpserver import Image, MCPServer

from .. import catalog, locations, looklab, review
from ..agents.looks import NEUTRAL, Look
from ..assistant import AssistantError, bursts, edits, sheets, taste, visuals
from ..config import Config
from ..engine.recipe import DEFAULT_BASE_PROFILE, SCHEMA
from ..engine.recipe import parse as parse_recipe
from ..render import cached_render
from ..scan.folder import folder_path

SERVER_INSTRUCTIONS = (
    "Raw Image Editor assistant tools. Nothing here can delete, move, rename, or modify original photo files. "
    "Burst sheets number frames from #1 in shooting order; culling picks are suggestions only. Edit proposals apply "
    "bounded deltas, never override locked parameters, and create a new undoable recipe version."
)

# Tool subsets allowed for each headless pass (paired with `--allowedTools` on `claude -p`).
PASS_TOOLS: dict[str, tuple[str, ...]] = {
    "cull": ("list_bursts", "get_group_sheet", "suggest_frames", "get_taste_notes"),
    "edit": ("list_photos", "get_image", "get_preview", "crop_zoom", "propose_edit", "get_taste_notes"),
    "taste": ("list_disagreements", "get_taste_notes", "propose_taste_note"),
    "look": ("get_image", "get_preview", "get_taste_notes", "propose_look_variations"),
}


@dataclass(frozen=True)
class ServerContext:
    cfg: Config
    pass_kind: str | None = None  # None: interactive (all tools)
    folder_id: int | None = None
    run_id: int | None = None
    prompt_version: str = "interactive"
    item_ids: tuple[int, ...] = ()  # burst ids (cull) or image ids (edit / look)
    cache_key: str = ""  # optional cache key for look pass


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _look_from_candidate(candidate: dict[str, Any], index: int) -> tuple[str, Look]:
    label = str(candidate.get("label") or f"variation {index}").strip()[:60]
    mode = str(candidate.get("curve_mode") or "perceptual").strip().lower()
    if mode not in ("perceptual", "film", "standard"):
        mode = "perceptual"
    lift = _clamp(float(candidate.get("lift", 1.0)), 0.2, 1.8)
    contrast = round(_clamp(float(candidate.get("contrast", 0)), -40.0, 40.0))
    warmth = round(_clamp(float(candidate.get("warmth", 0.0)), -40.0, 40.0), 1)
    saturation = round(_clamp(float(candidate.get("saturation", 0)), -40.0, 40.0))
    vibrance = round(_clamp(float(candidate.get("vibrance", 0)), -30.0, 30.0))
    description = str(candidate.get("description") or "").strip()[:200]
    base = looklab.with_lift(NEUTRAL, lift)
    look = replace(
        base,
        name="draft",
        version=1,
        curve_mode=mode,
        contrast=contrast,
        warmth=warmth,
        saturation=saturation,
        vibrance=vibrance,
        description=description,
    )
    return label, look


class RieTools:
    """Testable, stateful-by-catalog implementation of every MCP tool."""

    def __init__(self, ctx: ServerContext) -> None:
        self.ctx = ctx

    def _connect(self) -> sqlite3.Connection:
        return catalog.connect(self.ctx.cfg.catalog_path)

    def _ensure_claude_allowed(self, conn: sqlite3.Connection, folder_id: int) -> None:
        row = conn.execute("SELECT claude FROM folders WHERE id = ?", (folder_id,)).fetchone()
        if row is None:
            raise AssistantError(f"no folder {folder_id}")
        if not int(row["claude"]):
            raise AssistantError(f"Claude is turned off for folder {folder_id}")

    def list_folders(self) -> list[dict[str, Any]]:
        """List opened shoot folders with photo, burst, and edit counts (no filesystem paths)."""
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT f.id, f.name, f.opened_at, f.analyzed_at, f.culled_at, f.claude, "
                "(SELECT COUNT(*) FROM images i WHERE i.folder_id = f.id AND i.state = 'present') AS photos, "
                "(SELECT COUNT(*) FROM groups g WHERE g.folder_id = f.id AND g.kind = 'burst' "
                " AND (SELECT COUNT(*) FROM group_members m JOIN images i ON i.id = m.image_id "
                "      WHERE m.group_id = g.id AND i.state = 'present') >= 2) AS bursts, "
                "(SELECT COUNT(*) FROM edits e JOIN images i ON i.id = e.image_id "
                " WHERE i.folder_id = f.id AND i.state = 'present') AS edited "
                "FROM folders f ORDER BY f.opened_at DESC"
            ).fetchall()
            return [
                {
                    "id": int(r["id"]),
                    "name": str(r["name"]),
                    "photos": int(r["photos"]),
                    "bursts": int(r["bursts"]),
                    "edited": int(r["edited"]),
                    "analyzed": r["analyzed_at"] is not None,
                    "culled": r["culled_at"] is not None,
                    "claude_enabled": bool(r["claude"]),
                }
                for r in rows
            ]
        finally:
            conn.close()

    def list_photos(
        self,
        folder_id: int | None = None,
        only_edited: bool = False,
        only_review: bool = False,
    ) -> list[dict[str, Any]]:
        """List present photos of a folder with scene, burst, edit status, and basic camera settings."""
        target_folder = folder_id if folder_id is not None else self.ctx.folder_id
        if target_folder is None:
            raise AssistantError("folder_id is required; call list_folders first")
        conn = self._connect()
        try:
            self._ensure_claude_allowed(conn, target_folder)
            rows = conn.execute(
                "SELECT i.id, i.name, i.capture_time, e.look, e.review, e.reviewed_at, e.reasons, "
                "(SELECT g.id FROM groups g JOIN group_members m ON m.group_id = g.id "
                " WHERE g.kind = 'scene' AND m.image_id = i.id) AS scene_id, "
                "(SELECT g.id FROM groups g JOIN group_members m ON m.group_id = g.id "
                " WHERE g.kind = 'burst' AND m.image_id = i.id) AS burst_id "
                "FROM images i LEFT JOIN edits e ON e.image_id = i.id "
                "WHERE i.folder_id = ? AND i.state = 'present' ORDER BY i.capture_time, i.shutter_count, i.name",
                (target_folder,),
            ).fetchall()
            allowed_ids = set(self.ctx.item_ids) if (self.ctx.pass_kind == "edit" and self.ctx.item_ids) else None
            out = []
            for r in rows:
                img_id = int(r["id"])
                if allowed_ids is not None and img_id not in allowed_ids:
                    continue
                is_edited = r["look"] is not None
                if only_edited and not is_edited:
                    continue
                if only_review and not (bool(r["review"]) and r["reviewed_at"] is None):
                    continue
                out.append(
                    {
                        "id": img_id,
                        "name": str(r["name"]),
                        "scene_id": r["scene_id"],
                        "burst_id": r["burst_id"],
                        "edited": is_edited,
                        "needs_review": bool(r["review"]) and r["reviewed_at"] is None,
                        "reasons": catalog.loads(r["reasons"], []),
                    }
                )
            return out
        finally:
            conn.close()

    def list_bursts(self, folder_id: int | None = None) -> list[dict[str, Any]]:
        """List bursts of two or more frames in a folder (scoped to the current chunk during a culling pass)."""
        target_folder = folder_id if folder_id is not None else self.ctx.folder_id
        if target_folder is None:
            raise AssistantError("folder_id is required; call list_folders first")
        conn = self._connect()
        try:
            self._ensure_claude_allowed(conn, target_folder)
            items = sheets.folder_bursts(conn, target_folder)
            if self.ctx.pass_kind == "cull" and self.ctx.item_ids:
                wanted = set(self.ctx.item_ids)
                items = [b for b in items if b["burst_id"] in wanted]
            return items
        finally:
            conn.close()

    def get_group_sheet(self, burst_id: int) -> Image:
        """Return the numbered JPEG burst sheet (`#1..#N`, frames + face crops) for a burst."""
        conn = self._connect()
        try:
            row = conn.execute("SELECT folder_id FROM groups WHERE id = ? AND kind = 'burst'", (burst_id,)).fetchone()
            if row is None:
                raise AssistantError(f"no burst {burst_id}")
            self._ensure_claude_allowed(conn, int(row["folder_id"]))
            built = sheets.build_burst_sheet(conn, self.ctx.cfg, burst_id)
            return Image(data=built.data, format="jpeg")
        finally:
            conn.close()

    def suggest_frames(
        self,
        burst_id: int,
        best: int,
        reason: str,
        ranking: list[int] | None = None,
        rejects: list[int] | None = None,
    ) -> dict[str, Any]:
        """Record Claude's suggested best frame (1-based as numbered on the sheet), ranking, rejects, and reason."""
        conn = self._connect()
        try:
            row = conn.execute("SELECT folder_id FROM groups WHERE id = ? AND kind = 'burst'", (burst_id,)).fetchone()
            if row is None:
                raise AssistantError(f"no burst {burst_id}")
            self._ensure_claude_allowed(conn, int(row["folder_id"]))
            source = f"claude:{self.ctx.prompt_version}" if self.ctx.pass_kind == "cull" else "claude:interactive"
            return bursts.record_burst_suggestion(
                conn,
                burst_id,
                best,
                reason,
                ranking=ranking,
                rejects=rejects,
                source=source,
                prompt_version=self.ctx.prompt_version if self.ctx.pass_kind == "cull" else "cull@1",
                taste_text=taste.read_notes(self.ctx.cfg),
                run_id=self.ctx.run_id,
            )
        finally:
            conn.close()

    def get_image(self, image_id: int) -> dict[str, Any]:
        """Return metadata, local focus/face analysis, current recipe, locks, QA checks, and agent proposals."""
        conn = self._connect()
        try:
            row = conn.execute("SELECT folder_id FROM images WHERE id = ?", (image_id,)).fetchone()
            if row is None:
                raise AssistantError(f"no photo {image_id}")
            self._ensure_claude_allowed(conn, int(row["folder_id"]))
            return visuals.image_summary(conn, image_id)
        finally:
            conn.close()

    def get_preview(self, image_id: int, kind: str = "pair", size: int = visuals.PREVIEW_EDGE) -> list[Any]:
        """Return a JPEG preview (`pair`, `before`, `after`, or `embedded`) plus luminance and clipping stats."""
        conn = self._connect()
        try:
            row = conn.execute("SELECT folder_id FROM images WHERE id = ?", (image_id,)).fetchone()
            if row is None:
                raise AssistantError(f"no photo {image_id}")
            self._ensure_claude_allowed(conn, int(row["folder_id"]))
            data, stats = visuals.get_preview(conn, self.ctx.cfg, image_id, kind=kind, size=size)
            return [Image(data=data, format="jpeg"), stats]
        finally:
            conn.close()

    def crop_zoom(self, image_id: int, bbox: list[float], kind: str = "after") -> list[Any]:
        """Return a 100% crop for normalized `[x, y, w, h]` (e.g. a face box from `get_image`) to check eyes/skin."""
        conn = self._connect()
        try:
            row = conn.execute("SELECT folder_id FROM images WHERE id = ?", (image_id,)).fetchone()
            if row is None:
                raise AssistantError(f"no photo {image_id}")
            self._ensure_claude_allowed(conn, int(row["folder_id"]))
            data, info = visuals.crop_zoom(conn, self.ctx.cfg, image_id, bbox, kind=kind)
            return [Image(data=data, format="jpeg"), info]
        finally:
            conn.close()

    def propose_edit(
        self,
        deltas: dict[str, dict[str, float | int]],
        reason: str,
        image_ids: list[int] | None = None,
        scene_id: int | None = None,
        confidence: float = 0.8,
    ) -> dict[str, Any]:
        """Apply bounded parameter deltas to one or more photos (or an entire scene), respecting locked parameters."""
        if not image_ids and scene_id is None:
            raise AssistantError("give image_ids or scene_id")
        conn = self._connect()
        try:
            targets: list[int] = list(image_ids or [])
            if scene_id is not None:
                s_row = conn.execute(
                    "SELECT folder_id FROM groups WHERE id = ? AND kind = 'scene'", (scene_id,)
                ).fetchone()
                if s_row is None:
                    raise AssistantError(f"no scene {scene_id}")
                self._ensure_claude_allowed(conn, int(s_row["folder_id"]))
                scene_photos = [
                    int(r[0])
                    for r in conn.execute(
                        "SELECT m.image_id FROM group_members m JOIN images i ON i.id = m.image_id "
                        "WHERE m.group_id = ? AND i.state = 'present' ORDER BY m.position, i.id",
                        (scene_id,),
                    )
                ]
                for pid in scene_photos:
                    if pid not in targets:
                        targets.append(pid)
            if not targets:
                raise AssistantError("no present photos matched image_ids / scene_id")
            for pid in targets:
                row = conn.execute("SELECT folder_id FROM images WHERE id = ?", (pid,)).fetchone()
                if row is None:
                    raise AssistantError(f"no photo {pid}")
                self._ensure_claude_allowed(conn, int(row["folder_id"]))
            source = f"claude:{self.ctx.prompt_version}" if self.ctx.pass_kind == "edit" else "claude:interactive"
            results = [
                edits.apply_bounded_deltas(conn, pid, deltas, reason, source=source, confidence=confidence)
                for pid in targets
            ]
            return {"count": len(results), "changed": sum(r["changed"] for r in results), "results": results}
        finally:
            conn.close()

    def render(self, image_ids: list[int]) -> dict[str, Any]:
        """Re-render the edited preview(s) for `image_ids` via RawTherapee so Review and `get_preview` show them."""
        if not image_ids:
            raise AssistantError("image_ids must be non-empty")
        conn = self._connect()
        try:
            rendered: list[dict[str, Any]] = []
            errors: list[str] = []
            for pid in image_ids:
                row = conn.execute("SELECT folder_id, name, quick_hash FROM images WHERE id = ?", (pid,)).fetchone()
                if row is None:
                    errors.append(f"no photo {pid}")
                    continue
                self._ensure_claude_allowed(conn, int(row["folder_id"]))
                try:
                    edit_exists = conn.execute("SELECT 1 FROM edits WHERE image_id = ?", (pid,)).fetchone()
                    if edit_exists is None:
                        # Create an edits row so interactive edits on unedited photos become visible in Review.
                        raw = folder_path(conn, int(row["folder_id"]), self.ctx.cfg) / row["name"]
                        before = cached_render(
                            raw,
                            parse_recipe({"schema": SCHEMA, "params": {}}),
                            self.ctx.cfg,
                            image_key=row["quick_hash"],
                            size=self.ctx.cfg.render.preview_size,
                            preview=True,
                        )
                        _v, recipe = review.load_recipe(conn, pid)
                        recipe.setdefault("schema", SCHEMA)
                        recipe.setdefault(
                            "engine",
                            {"name": "rawtherapee", "version": "5.13", "base_profile": DEFAULT_BASE_PROFILE},
                        )
                        after = cached_render(
                            raw,
                            parse_recipe(recipe),
                            self.ctx.cfg,
                            image_key=row["quick_hash"],
                            size=self.ctx.cfg.render.preview_size,
                            preview=True,
                        )
                        with catalog.transaction(conn):
                            conn.execute(
                                "INSERT INTO edits (image_id, run_id, look, review, reasons, qa, before, after, "
                                "reviewed_at, updated_at) VALUES (?, NULL, ?, 1, '[]', '[]', ?, ?, NULL, ?)",
                                (pid, NEUTRAL.id, str(before.output), str(after.output), catalog.now()),
                            )
                        out_path = after.output
                    else:
                        out_path = review.rerender(conn, self.ctx.cfg, pid)
                    rendered.append({"image_id": pid, "preview_key": out_path.stem})
                except (AssistantError, review.ReviewError, locations.DriveUnavailable, OSError, RuntimeError) as exc:
                    errors.append(f"photo {pid}: {exc}")
            return {"rendered": rendered, "errors": errors}
        finally:
            conn.close()

    def get_taste_notes(self) -> dict[str, Any]:
        """Return the owner's current `<data>/taste.md` notes and any pending taste-note proposals."""
        conn = self._connect()
        try:
            return {
                "notes": taste.read_notes(self.ctx.cfg),
                "pending_proposals": taste.list_proposals(conn, status="pending"),
            }
        finally:
            conn.close()

    def propose_taste_note(
        self,
        text: str,
        examples: list[str] | None = None,
        folder_id: int | None = None,
    ) -> dict[str, Any]:
        """Propose a short taste-note addition for the owner to approve or edit before it enters `taste.md`."""
        conn = self._connect()
        try:
            target_folder = folder_id if folder_id is not None else self.ctx.folder_id
            return taste.propose_note(conn, text, examples=examples, folder_id=target_folder, run_id=self.ctx.run_id)
        finally:
            conn.close()

    def list_disagreements(self, folder_id: int | None = None) -> list[dict[str, Any]]:
        """List bursts and photos where the owner disagreed with Claude or the app, for taste drafting."""
        target_folder = folder_id if folder_id is not None else self.ctx.folder_id
        if target_folder is None:
            raise AssistantError("folder_id is required")
        conn = self._connect()
        try:
            self._ensure_claude_allowed(conn, target_folder)
            out: list[dict[str, Any]] = []
            # Burst disagreements: Claude picked best_image_id, but the owner kept a different frame or rejected it.
            rows = conn.execute(
                "SELECT bs.burst_id, bs.best_image_id, bs.reason, bi.name AS claude_pick "
                "FROM burst_suggestions bs JOIN images bi ON bi.id = bs.best_image_id "
                "WHERE bs.folder_id = ? ORDER BY bs.burst_id",
                (target_folder,),
            ).fetchall()
            for r in rows:
                frames = conn.execute(
                    "SELECT i.id, i.name, m.position, COALESCE(o.final, d.decision) AS final, d.reason AS owner_reason "
                    "FROM group_members m JOIN images i ON i.id = m.image_id "
                    "LEFT JOIN cull_outcomes o ON o.image_id = i.id AND o.folder_id = ? "
                    "LEFT JOIN decisions d ON d.image_id = i.id "
                    "WHERE m.group_id = ? ORDER BY m.position, i.id",
                    (target_folder, r["burst_id"]),
                ).fetchall()
                owner_keeps = [f for f in frames if f["final"] == "keep"]
                claude_kept = any(int(f["id"]) == int(r["best_image_id"]) for f in owner_keeps)
                if owner_keeps and not claude_kept:
                    out.append(
                        {
                            "kind": "burst_pick",
                            "burst_id": int(r["burst_id"]),
                            "claude_pick": str(r["claude_pick"]),
                            "claude_reason": str(r["reason"]),
                            "owner_kept": [str(f["name"]) for f in owner_keeps],
                            "owner_reasons": [f["owner_reason"] for f in frames if f["owner_reason"]],
                        }
                    )
            # Single/frame overrides where the owner gave a quick reason.
            overruled = conn.execute(
                "SELECT i.name, d.decision, d.reason AS owner_reason, s.decision AS suggestion, s.kind, s.reason "
                "FROM decisions d JOIN images i ON i.id = d.image_id LEFT JOIN suggestions s ON s.image_id = i.id "
                "WHERE i.folder_id = ? AND d.decided_by = 'owner' AND s.decision IS NOT NULL "
                "AND d.decision IS NOT NULL AND d.decision != s.decision ORDER BY i.name LIMIT 30",
                (target_folder,),
            ).fetchall()
            for r in overruled:
                out.append(
                    {
                        "kind": "override",
                        "photo": str(r["name"]),
                        "owner_decision": str(r["decision"]),
                        "owner_reason": r["owner_reason"],
                        "app_suggestion": str(r["suggestion"]),
                        "app_kind": r["kind"],
                        "app_reason": r["reason"],
                    }
                )
            return out
        finally:
            conn.close()

    def propose_look_variations(
        self,
        image_id: int,
        description: str,
        candidates: list[dict[str, Any]],
        render_previews: bool = True,
    ) -> dict[str, Any]:
        """Turn 1-6 look candidates for a description into validated (and optionally rendered) look lab tiles."""
        if not candidates or len(candidates) > 6:
            raise AssistantError("candidates must contain 1 to 6 look definitions")
        conn = self._connect()
        try:
            row = conn.execute("SELECT folder_id FROM images WHERE id = ?", (image_id,)).fetchone()
            if row is None:
                raise AssistantError(f"no photo {image_id}")
            self._ensure_claude_allowed(conn, int(row["folder_id"]))
            parsed = [_look_from_candidate(c, i + 1) for i, c in enumerate(candidates)]
            rendered: list[dict[str, Any]]
            if render_previews:
                rendered = [
                    {k: v for k, v in item.items() if k != "path"}
                    for item in looklab.render_custom_variations(conn, self.ctx.cfg, image_id, parsed)
                ]
            else:
                rendered = [{"label": label, "look": look.to_json(), "key": ""} for label, look in parsed]
            payload = {"image_id": image_id, "description": description.strip(), "variations": rendered}
            if self.ctx.cache_key:
                bursts.cache_put(
                    conn,
                    "look",
                    self.ctx.cache_key,
                    self.ctx.prompt_version,
                    payload,
                    run_id=self.ctx.run_id,
                )
            return payload
        finally:
            conn.close()


def create_mcp_server(ctx: ServerContext) -> tuple[MCPServer, RieTools]:
    """Construct the official SDK `MCPServer` with either the full toolset or one pass's scoped subset."""
    server = MCPServer("rie", instructions=SERVER_INSTRUCTIONS)
    tools = RieTools(ctx)
    allowed = set(PASS_TOOLS[ctx.pass_kind]) if ctx.pass_kind in PASS_TOOLS else None

    def register(name: str, fn: Any) -> None:
        if allowed is None or name in allowed:
            server.tool(name=name)(fn)

    register("list_folders", tools.list_folders)
    register("list_photos", tools.list_photos)
    register("list_bursts", tools.list_bursts)
    register("get_group_sheet", tools.get_group_sheet)
    register("suggest_frames", tools.suggest_frames)
    register("get_image", tools.get_image)
    register("get_preview", tools.get_preview)
    register("crop_zoom", tools.crop_zoom)
    register("propose_edit", tools.propose_edit)
    register("render", tools.render)
    register("get_taste_notes", tools.get_taste_notes)
    register("propose_taste_note", tools.propose_taste_note)
    register("list_disagreements", tools.list_disagreements)
    register("propose_look_variations", tools.propose_look_variations)
    return server, tools


def run_stdio(ctx: ServerContext) -> None:
    """Run the MCP server over stdio until EOF."""
    server, _tools = create_mcp_server(ctx)
    server.run("stdio")
