"""Fixed, versioned prompts for Claude Code headless passes (plan §5, ADR 0006)."""

from __future__ import annotations

CULL_VERSION = "cull@1"
EDIT_VERSION = "edit@1"
TASTE_VERSION = "taste@1"
LOOK_VERSION = "look@1"


def cull_prompt() -> str:
    return (
        "You are helping a photographer cull bursts of family and kids photos using the `rie` MCP tools.\n"
        "1. Call `get_taste_notes` once to read the photographer's preferences (if any).\n"
        "2. Call `list_bursts` to see the bursts assigned to this chunk (along with local focus/blink summaries).\n"
        "3. For each burst, call `get_group_sheet(burst_id)` to inspect numbered frames (#1..#N) and face crops.\n"
        "4. For each burst, call `suggest_frames(burst_id, best, reason, ranking, rejects)`:\n"
        "   - `best`: 1-based number of the strongest frame (open eyes, sharp subject, good moment, nobody blocked).\n"
        "   - `ranking`: all frame numbers ordered best to worst.\n"
        "   - `rejects`: frame numbers you would clearly reject (blinks, blur, blocked faces, worse duplicates).\n"
        "   - `reason`: one short sentence (<120 chars) naming frame numbers "
        "(e.g. '#3: eyes open; #1 blinking').\n"
        "5. Suggestions are advisory only. Once every burst has a suggestion, reply with one word: done."
    )


def edit_prompt() -> str:
    return (
        "You are refining automated technical edits for a photographer who prefers a natural, accurate look.\n"
        "1. Call `get_taste_notes` once to read the photographer's editing preferences (if any).\n"
        "2. Call `list_photos` to see the edited photos assigned to this chunk.\n"
        "3. For each photo:\n"
        "   - Call `get_image(image_id)` to check settings, faces, agent proposals, QA flags, and locks.\n"
        "   - Call `get_preview(image_id, kind='pair')` to compare BEFORE vs AFTER with clipping stats.\n"
        "   - If skin tones, eyes, or highlights look uncertain, call `crop_zoom(image_id, bbox, kind='after')`.\n"
        "   - If the automated edit already looks natural and well-balanced, make NO change.\n"
        "   - Only if a clear improvement is needed, call `propose_edit` with deltas, reason, and `[image_id]`.\n"
        "     Allowed deltas: exposure (`ev`, `highlight_compression`, `shadows`), "
        "white_balance (`temperature_k`, `tint`),\n"
        "     color (`vibrance`, `saturation`), tone (`contrast`), geometry (`rotate_deg`).\n"
        "     Never override locked parameters; deltas are bounded per pass. Give a concise one-line reason.\n"
        "4. Respect warm ambience (candlelight, golden hour) unless skin tones are severely cast.\n"
        "5. When every photo in `list_photos` has been reviewed, reply with one word: done."
    )


def taste_prompt() -> str:
    return (
        "You are updating a photographer's concise taste notes from culling disagreements.\n"
        "1. Call `get_taste_notes` to read the existing notes and pending proposals.\n"
        "2. Call `list_disagreements` to see where the photographer's choices differed from Claude or the app.\n"
        "3. Identify clear, recurring preferences (not one-off anomalies) that are not already covered in the notes.\n"
        "4. For each clear pattern (0 to 3 proposals maximum), call `propose_taste_note(text, examples)` with a\n"
        "   short rule (e.g. 'Keep candid laughs even with squinted eyes') and example photo names.\n"
        "   Do not propose duplicates of existing notes or pending proposals.\n"
        "5. When finished, reply with one word: done."
    )


def look_prompt(image_id: int, description: str) -> str:
    return (
        f"You are designing 4 distinct RawTherapee look variations for photo {image_id} matching this description:\n"
        f'"{description}"\n'
        "1. Call `get_taste_notes`, `get_image(image_id)`, and `get_preview(image_id, kind='after')`.\n"
        "2. Call `propose_look_variations(image_id, description, candidates)` with 4 distinct candidate looks\n"
        "   that explore the description. Each candidate object accepts:\n"
        "   - `label`: short 2-4 word label (e.g. 'soft warm fade', 'crisp golden')\n"
        "   - `contrast`: integer -40..40 (0 is neutral)\n"
        "   - `warmth`: float -40..40 mired shift (positive is warmer, negative is cooler)\n"
        "   - `saturation`: integer -40..40\n"
        "   - `vibrance`: integer -30..30\n"
        "   - `lift`: float 0.2..1.8 (1.0 is neutral curve; <1 flatter/softer, >1 punchier/brighter)\n"
        "   - `curve_mode`: 'perceptual', 'film', or 'standard'\n"
        "   - `description`: one short phrase explaining the variation\n"
        "3. Reply with one word: done."
    )
