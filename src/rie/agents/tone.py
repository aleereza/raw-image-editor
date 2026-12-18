"""Tone and contrast agent v1 (ADR 0038): photo-based contrast on top of the look's curve.

It predicts the edited render's luminance from the as-shot render, the photo's resolved exposure (EV, highlight
compression and shadow lift) and the look's tone curve, then sets `tone.contrast` (RawTherapee's `[Exposure]
Contrast`) based on five measurable signals:

- **Tonal spread:** the middle 80 % (`p90 - p10`) and outer 96 % (`p98 - p02`) of sRGB luminance. Flat frames (hazy
  daylight, shade, soft bounce flash) have room for contrast; wide high-contrast frames stay at zero.
- **Shadow headroom:** the 2nd percentile (`p02`) and near-black share (`< 0.002` linear), so darks are not crushed.
- **Highlight headroom:** `p90`, `p98`, near-clipped pixels and active highlight compression or shadow lift, so bright
  regions do not blow out and backlit shadow lifts are not undone.
- **Faces:** within-face tonal spread (`p90 - p10` of L*), bright highlights (`p95` of L*) and median lightness inside
  trusted faces' inner boxes (`0.25..0.75`), keeping skin highlights clean and harshly lit faces from getting harder.
- **Noise:** effective ISO (`ISO * 2^max(ev, 0)`), matching the baseline agent so heavy pushes do not amplify shadow
  grain.

Every threshold is provisional and refined from real shoots (ADR 0027).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from . import colorspace as cs
from .context import Face, ImageContext
from .looks import NEUTRAL, Look
from .proposal import Proposal

VERSION = "tone@1"
WORK_EDGE = 320  # long edge of the luminance probe kept across harmonization
TARGET_SPREAD = 0.64  # target p90 - p10 sRGB luminance spread; provisional
TARGET_FULL = 0.84  # target p98 - p02 sRGB luminance spread; provisional
DEMAND_GAIN = 80.0  # contrast units per unit of weighted spread deficit
MAX_CONTRAST = 24  # ceiling for automatic contrast on top of neutral@1
SAME_CONTRAST = 3  # smaller adjustments stay at 0
SHADOW_LEVEL = 0.002  # linear luminance below which pixels count as crushed (matches qa.SHADOW_LEVEL)
CLIP_LEVEL = 0.98  # linear peak channel at or above which pixels count as near-clipped
SHADOW_FLOOR_LOW, SHADOW_FLOOR_HIGH = 0.03, 0.10
SHADOW_CRUSH_SAFE, SHADOW_CRUSH_MAX = 0.01, 0.05
HI_P90_SAFE, HI_P90_MAX = 0.72, 0.92
HI_P98_SAFE, HI_P98_MAX = 0.84, 0.99
HI_CLIP_SAFE, HI_CLIP_MAX = 0.02, 0.08
FACE_SPREAD_SOFT = 36.0  # within-face L* p90-p10 above which contrast tapers
FACE_PEAK_SAFE, FACE_PEAK_MAX = 0.90, 0.985  # within-face 97th-percentile peak channel (matches qa.FACE_CLIP)
FACE_DARK_SAFE = 42.0  # within-face median L* below which contrast tapers
CLEAN_ISO = 1000.0  # effective ISO up to which noise does not limit contrast (matches baseline.NOISE_TABLE)


def _clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def _wmedian(values: list[float], weights: list[float]) -> float:
    order = np.argsort(values)
    v, w = np.array(values)[order], np.array(weights)[order]
    cumulative = np.cumsum(w)
    return float(v[int(np.searchsorted(cumulative, cumulative[-1] / 2))])


@dataclass(frozen=True)
class Probe:
    """Compact linear luminance and peak maps extracted from the as-shot render for contrast analysis."""

    y: np.ndarray  # linear sRGB luminance (h, w), float32
    peak: np.ndarray  # max linear sRGB channel (h, w), float32

    @classmethod
    def from_before(cls, before: np.ndarray) -> Probe:
        h, w = before.shape[:2]
        scale = WORK_EDGE / max(h, w)
        small = (
            cv2.resize(before, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
            if scale < 1
            else before
        )
        return cls(
            y=cs.luminance(small).astype(np.float32, copy=False),
            peak=small.max(axis=2).astype(np.float32, copy=False),
        )


def _face_metrics(y_after: np.ndarray, peak_after: np.ndarray, faces: list[Face]) -> tuple[float, float, float] | None:
    """Weighted median spread (p90-p10 L*), max 97th-percentile peak channel, and weighted median L* in faces."""
    h, w = y_after.shape
    spreads, peaks, medians, weights = [], [], [], []
    for face in faces:
        x, yy, bw, bh = face.box
        r0, r1 = int((yy + bh * 0.25) * h), math.ceil((yy + bh * 0.75) * h)
        c0, c1 = int((x + bw * 0.25) * w), math.ceil((x + bw * 0.75) * w)
        patch = y_after[max(r0, 0) : min(r1, h), max(c0, 0) : min(c1, w)]
        peak_patch = peak_after[max(r0, 0) : min(r1, h), max(c0, 0) : min(c1, w)]
        if patch.size < 16:
            continue
        lstar = cs.lightness(patch)
        q10, q50, q90 = (float(v) for v in np.quantile(lstar, [0.10, 0.50, 0.90]))
        spreads.append(q90 - q10)
        peaks.append(float(np.quantile(peak_patch, 0.97)))
        medians.append(q50)
        weights.append(face.weight)
    if not weights or sum(weights) < 0.5:
        return None
    return _wmedian(spreads, weights), float(max(peaks)), _wmedian(medians, weights)


def propose(
    ctx: ImageContext,
    look: Look = NEUTRAL,
    *,
    ev: float = 0.0,
    shadows: int = 0,
    highlight_compression: int = 0,
    probe: Probe | None = None,
) -> Proposal:
    """Propose `tone.contrast` from the predicted post-exposure, post-curve luminance and scene guardrails."""
    as_shot = {"tone": {"contrast": 0}}
    if probe is None:
        assert ctx.before is not None, "tone needs either a probe or ctx.before"
        probe = Probe.from_before(ctx.before)
    if probe.y.size < 64:
        return Proposal(VERSION, as_shot, 0.0, "too little to measure", as_shot=as_shot, abstain=True)

    gain = 2.0**ev
    y_pushed = np.minimum(probe.y * gain, 1.0)
    peak_pushed = np.minimum(probe.peak * gain, 1.0)
    y = look.tone(cs.encode_srgb(y_pushed))
    peak_after = look.tone(cs.encode_srgb(peak_pushed))
    y_after = cs.decode_srgb(y)

    p02, p10, p50, p90, p98 = (float(v) for v in np.quantile(y, [0.02, 0.10, 0.50, 0.90, 0.98]))
    mid_spread = p90 - p10
    full_spread = p98 - p02
    if p98 < 0.05 or full_spread < 0.01:
        return Proposal(
            VERSION,
            as_shot,
            0.0,
            "frame too dark or uniform to adjust contrast",
            as_shot=as_shot,
            evidence={"p02": round(p02, 3), "p98": round(p98, 3)},
            abstain=True,
        )

    crushed = float(np.mean(y_after < SHADOW_LEVEL))
    clipped = float(np.mean(peak_pushed >= CLIP_LEVEL))

    # 1. Flatness demand from midtone (80 %) and full (96 %) tonal spread.
    mid_deficit = max(0.0, TARGET_SPREAD - mid_spread)
    full_deficit = max(0.0, TARGET_FULL - full_spread)
    flatness = 0.65 * mid_deficit + 0.35 * full_deficit
    demand = min(float(MAX_CONTRAST), flatness * DEMAND_GAIN)

    # 2. Shadow headroom.
    shadow_p02 = _clamp((p02 - SHADOW_FLOOR_LOW) / (SHADOW_FLOOR_HIGH - SHADOW_FLOOR_LOW), 0.0, 1.0)
    shadow_crush = _clamp((SHADOW_CRUSH_MAX - crushed) / (SHADOW_CRUSH_MAX - SHADOW_CRUSH_SAFE), 0.0, 1.0)
    shadow_room = min(shadow_p02, shadow_crush)

    # 3. Highlight headroom and backlit / low-key guards.
    hi_p90 = _clamp((HI_P90_MAX - p90) / (HI_P90_MAX - HI_P90_SAFE), 0.0, 1.0)
    hi_p98 = _clamp((HI_P98_MAX - p98) / (HI_P98_MAX - HI_P98_SAFE), 0.35, 1.0)
    hi_clip = _clamp((HI_CLIP_MAX - clipped) / (HI_CLIP_MAX - HI_CLIP_SAFE), 0.0, 1.0)
    hc_factor = 1.0 - 0.25 * min(1.0, max(0, highlight_compression) / 100.0)
    highlight_room = min(hi_p90, hi_p98) * hi_clip * hc_factor
    shadows_factor = max(0.30, 1.0 - shadows / 40.0) if shadows > 0 else 1.0
    low_key = _clamp((p50 - 0.15) / (0.28 - 0.15), 0.45, 1.0) if p90 < 0.55 else 1.0

    # 4. Face lighting and skin highlight / shadow protection.
    face_stats = _face_metrics(y_after, peak_after, ctx.trusted_faces)
    face_factor = 1.0
    face_reason: str | None = None
    if face_stats is not None:
        face_spread, face_peak, face_median = face_stats
        spd_f = _clamp(1.0 - max(0.0, face_spread - FACE_SPREAD_SOFT) / 36.0, 0.45, 1.0)
        bright_f = _clamp((FACE_PEAK_MAX - face_peak) / (FACE_PEAK_MAX - FACE_PEAK_SAFE), 0.0, 1.0)
        dark_f = _clamp(1.0 - max(0.0, FACE_DARK_SAFE - face_median) / 22.0, 0.45, 1.0)
        face_factor = min(spd_f, bright_f, dark_f)
        if face_factor < 0.85:
            if bright_f == face_factor:
                face_reason = f"bright face highlights ({face_peak:.2f})"
            elif dark_f == face_factor:
                face_reason = f"dark faces (L* {face_median:.0f})"
            else:
                face_reason = f"high face contrast (spread {face_spread:.0f} L*)"

    # 5. Effective ISO noise taper (matches baseline@1's effective ISO).
    iso = float(ctx.meta.get("iso") or 100)
    effective_iso = iso * 2.0 ** max(ev, 0.0)
    noise_factor = 1.0 if effective_iso <= CLEAN_ISO else max(0.35, 1.0 - 0.22 * math.log2(effective_iso / CLEAN_ISO))

    room = min(shadow_room, highlight_room)
    guard = shadows_factor * low_key * face_factor * noise_factor
    headroom_cap = MAX_CONTRAST * room * guard
    raw = min(demand * (0.45 + 0.55 * room) * guard, headroom_cap)
    contrast = round(raw)
    if contrast < SAME_CONTRAST:
        contrast = 0

    confidence = 0.85
    if contrast >= 12 and (low_key < 0.75 or clipped > 0.04):
        confidence = 0.72

    evidence: dict[str, float | int | None] = {
        "p02": round(p02, 3),
        "p10": round(p10, 3),
        "p50": round(p50, 3),
        "p90": round(p90, 3),
        "p98": round(p98, 3),
        "mid_spread": round(mid_spread, 3),
        "full_spread": round(full_spread, 3),
        "crushed": round(crushed, 4),
        "clipped": round(clipped, 4),
        "shadow_room": round(shadow_room, 3),
        "highlight_room": round(highlight_room, 3),
        "face_factor": round(face_factor, 3),
        "effective_iso": round(effective_iso),
        "noise_factor": round(noise_factor, 3),
        "headroom_cap": round(headroom_cap, 1),
    }
    if face_stats is not None:
        evidence["face_spread"] = round(face_stats[0], 1)
        evidence["face_peak_p97"] = round(face_stats[1], 3)
        evidence["face_median"] = round(face_stats[2], 1)

    limits: list[str] = []
    if shadow_room < 0.7:
        limits.append("tight shadows")
    if highlight_room < 0.7:
        limits.append("tight highlights")
    if shadows > 0:
        limits.append("shadow lift active")
    if low_key < 0.85:
        limits.append("low-key frame")
    if face_reason:
        limits.append(face_reason)
    if noise_factor < 0.8:
        limits.append(f"noise at effective ISO {round(effective_iso)}")

    extra = f"; held back for {', '.join(limits)}" if limits else ""
    if contrast == 0:
        if demand < SAME_CONTRAST:
            rationale = f"contrast left as shot: tonal spread already wide ({mid_spread:.2f}){extra}"
        else:
            rationale = f"contrast left as shot: tonal spread {mid_spread:.2f}{extra}"
        return Proposal(VERSION, as_shot, confidence, rationale, as_shot=as_shot, evidence=evidence)

    descriptor = "narrow" if mid_spread < 0.42 else "moderate"
    rationale = f"contrast +{contrast}: {descriptor} tonal spread ({mid_spread:.2f}){extra}"
    return Proposal(
        VERSION, {"tone": {"contrast": contrast}}, confidence, rationale, as_shot=as_shot, evidence=evidence
    )
