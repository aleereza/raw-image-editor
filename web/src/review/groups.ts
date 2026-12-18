// The recipe's seven parameter groups as the review page's tabs (ADR 0023): what a tab says about a photo's edit (its
// values, who set them, the agent's verdict, Claude's changes and why the photo needs a look) and which of the owner's
// actions it offers. Nothing here changes a recipe; every change goes through the review API.
import type { Edit, HistoryGroup, Proposal } from "./api";

export type Group = "white_balance" | "exposure" | "tone" | "color" | "geometry" | "lens" | "detail";
export type Nudge = "warmth" | "ev" | "rotate";

export interface Tab {
  id: Group;
  label: string;
  key: string; // the digit that opens it
  agent: string | null; // the agent that proposes the group's values (review.AGENT_GROUP)
  nudge: Nudge | null;
  resettable: boolean; // review.reset knows the group's values as shot
  scene: boolean; // review.change accepts the group, so it can be given to the scene
  note: string; // what the nudge row says on a tab without nudges
}

export const TABS: Tab[] = [
  {
    id: "white_balance", label: "White balance", key: "1", agent: "wb",
    nudge: "warmth", resettable: true, scene: true, note: "",
  },
  {
    id: "exposure", label: "Exposure", key: "2", agent: "exposure",
    nudge: "ev", resettable: true, scene: true, note: "",
  },
  {
    id: "tone", label: "Tone", key: "3", agent: null,
    nudge: null, resettable: false, scene: true, note: "The look sets the tone: G opens the look lab.",
  },
  {
    id: "color", label: "Colour", key: "4", agent: "color",
    nudge: null, resettable: true, scene: true, note: "No nudges for colour yet.",
  },
  {
    id: "geometry", label: "Straighten", key: "5", agent: "geometry",
    nudge: "rotate", resettable: true, scene: true, note: "",
  },
  {
    id: "lens", label: "Lens", key: "6", agent: null,
    nudge: null, resettable: false, scene: false, note: "No per-photo lens settings yet.",
  },
  {
    id: "detail", label: "Noise", key: "7", agent: "baseline",
    nudge: null, resettable: false, scene: true, note: "No nudges for noise yet.",
  },
];

/** What the edit panel's buttons do; the review page's keys call the same functions. */
export interface PanelActions {
  tab: (g: Group) => void;
  nudge: (kind: Nudge, steps: number) => void;
  accept: () => void;
  reset: () => void;
  lock: () => void;
  scene: () => void;
  zoom: () => void;
  lab: () => void;
  rawtherapee: () => void;
  undo: () => void;
  restore: (version: number) => void; // go back to a version of the history
  seen: () => void;
  reject: () => void;
}

const AGENT_GROUP: Record<string, Group> = Object.fromEntries(
  TABS.flatMap((t) => (t.agent ? [[t.agent, t.id]] : [])),
);

export const tabOf = (g: Group): Tab => TABS.find((t) => t.id === g) ?? TABS[0];
export const isGroup = (value: unknown): value is Group => TABS.some((t) => t.id === value);
export const isClaude = (p: Proposal): boolean => p.agent.startsWith("claude:");

/** The local agent's proposal for a group, from the latest edit run. */
export function agentProposal(e: Edit, g: Group): Proposal | null {
  return e.proposals.find((p) => !isClaude(p) && AGENT_GROUP[p.agent.split("@")[0]] === g) ?? null;
}

/** The groups a Claude proposal changed or tried to change (one proposal can touch several). */
export function claudeGroups(p: Proposal): Group[] {
  const keys = new Set([...Object.keys(p.deltas ?? {}), ...Object.keys(p.applied), ...Object.keys(p.params)]);
  return TABS.map((t) => t.id).filter((g) => keys.has(g));
}

export function claudeProposals(e: Edit, g: Group): Proposal[] {
  return e.proposals.filter((p) => isClaude(p) && claudeGroups(p).includes(g));
}

/** The agent's full values for a group when they differ from the recipe's (what `A` applies), else null. */
export function suggested(e: Edit, g: Group): Record<string, unknown> | null {
  const p = agentProposal(e, g);
  const proposed = p && p.band !== "abstained" ? p.params[g] : undefined;
  if (!proposed || !Object.keys(proposed).length) return null;
  const current = e.params[g] ?? {};
  const differs = Object.entries(proposed).some(([k, v]) =>
    typeof v === "number" ? Math.abs(v - Number(current[k] ?? 0)) > 1e-4 : current[k] !== v,
  );
  return differs ? proposed : null;
}

export const keysOf = (e: Edit, g: Group): string[] => Object.keys(e.params[g] ?? {});

export function lockState(e: Edit, g: Group): "all" | "some" | "none" {
  const keys = keysOf(e, g);
  const locked = keys.filter((k) => e.provenance[`${g}.${k}`]?.locked).length;
  return keys.length && locked === keys.length ? "all" : locked ? "some" : "none";
}

/** The owner set some of the group's values: in the review, or in RawTherapee before (an imported sidecar). */
export const ownerSet = (e: Edit, g: Group): boolean =>
  keysOf(e, g).some((k) => (e.provenance[`${g}.${k}`]?.source ?? "").startsWith("human"));

// The edit run writes "<group, with spaces>: <reason>" for the four routed agents (rie.edit.compose), and "QA: …" for
// the checks on the edited render.
const REASON_PREFIXES: [string, Group][] = [
  ["white balance: ", "white_balance"],
  ["exposure: ", "exposure"],
  ["color: ", "color"],
  ["geometry: ", "geometry"],
];

export interface Reason {
  group: Group | null; // null: about the whole photo (QA, an error)
  text: string;
  full: string;
}

/** Why the photo needs a look, each reason with the tab it belongs to. */
export function reasonsOf(e: Edit): Reason[] {
  return e.reasons.map((full) => {
    for (const [prefix, group] of REASON_PREFIXES) {
      if (full.startsWith(prefix)) return { group, text: full.slice(prefix.length), full };
    }
    return { group: null, text: full, full };
  });
}

export interface Mark {
  kind: "yours" | "locked" | "unsure" | "halfway" | "flag";
  title: string;
}

/** The mark on a tab: the owner's or locked (blue), left as shot (red), applied halfway or flagged (amber). */
export function markOf(e: Edit, g: Group): Mark | null {
  if (ownerSet(e, g)) return { kind: "yours", title: "you set it: the agents keep it" };
  if (lockState(e, g) === "all") return { kind: "locked", title: "locked: the agents keep it" };
  const flagged = reasonsOf(e).filter((r) => r.group === g);
  if (!flagged.length) return null;
  const band = agentProposal(e, g)?.band;
  if (band === "as_shot") return { kind: "unsure", title: "left as shot: the agent was unsure" };
  if (band === "conservative") return { kind: "halfway", title: "applied halfway: the agent was unsure" };
  return { kind: "flag", title: flagged.map((r) => r.text).join("\n") };
}

export const BAND: Record<Proposal["band"], string> = {
  apply: "applied",
  conservative: "applied halfway",
  as_shot: "left as shot",
  abstained: "abstained",
  locked: "not applied: locked",
};

/** The agent's reason without the routing's prefix, which the band badge already says. */
export const reasonText = (why: string): string => why.replace(/^(applied halfway|left as shot) \(\d+ % sure\): /, "");

type Provenance = Edit["provenance"][string];

export function sourceLabel(prov: Provenance | undefined): string {
  const source = prov?.source ?? "";
  if (source === "human:review" || source === "human") return prov?.action ? `you (${prov.action})` : "you";
  if (source === "human:rawtherapee") return "your RawTherapee sidecar";
  const kind = source.split(":")[0];
  const rest = source.slice(kind.length + 1);
  if (kind === "agent") return `agent ${rest}`;
  if (kind === "look") return `look ${rest}`;
  if (kind === "qa") return "QA's adjustment";
  if (kind === "claude") return "Claude";
  if (kind === "learned") return "learned from your edits";
  return source || "unknown";
}

/** Who set the group's values, each source once. */
export const setBy = (e: Edit, g: Group): string[] => [
  ...new Set(keysOf(e, g).map((k) => sourceLabel(e.provenance[`${g}.${k}`]))),
];

export const signed = (v: number, digits = 0): string =>
  (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(digits);
const num = (v: unknown): number => Number(v ?? 0);
const CURVE_MODES: Record<string, string> = { perceptual: "perceptual", film: "film-like", standard: "standard" };
const DEMOSAIC: Record<string, string> = { amaze: "AMaZE", rcd: "RCD" };

/** A group's values in words, most important first. */
export function valueLines(g: Group, p: Record<string, unknown>): string[] {
  switch (g) {
    case "white_balance":
      return p.as_shot || !p.temperature_k
        ? ["as shot"]
        : [`${Math.round(num(p.temperature_k))} K · tint ${num(p.tint).toFixed(2)}`];
    case "exposure": {
      const out = [`${signed(num(p.ev), 2)} EV`];
      if (p.highlight_compression) out.push(`highlights ${p.highlight_compression}`);
      if (p.highlight_threshold) out.push(`highlight threshold ${p.highlight_threshold}`);
      if (p.shadows) out.push(`shadows ${p.shadows}`);
      return out;
    }
    case "tone": {
      const out = [`contrast ${signed(num(p.contrast))}`];
      const points = Array.isArray(p.curve) ? p.curve.length : 0;
      if (points) out.push(`${CURVE_MODES[String(p.curve_mode ?? "perceptual")] ?? p.curve_mode} curve, ${points} points`);
      if (p.match_camera) out.push("matched to the camera's JPEG");
      return out;
    }
    case "color": {
      const out = [`vibrance ${signed(num(p.vibrance))}`];
      if (p.saturation) out.push(`saturation ${signed(num(p.saturation))}`);
      if (p.protect_skin) out.push("skin tones protected");
      return out;
    }
    case "geometry": {
      const turn = num(p.rotate_deg);
      const out = [turn ? `${signed(turn, 2)}° ${turn > 0 ? "↺" : "↻"}` : "level"];
      const crop = p.crop as { w?: number; h?: number } | undefined;
      if (crop?.w && crop.h) out.push(`cropped to ${crop.w} × ${crop.h}`);
      return out;
    }
    case "lens": {
      const out: string[] = [];
      if (p.profile) out.push(p.profile === "none" ? "no lens profile" : "lensfun profile, found automatically");
      const kinds = [["distortion", "distortion"], ["vignetting", "vignetting"], ["ca", "chromatic aberration"]] as const;
      for (const [k, word] of kinds) {
        if (p[k] !== undefined) out.push(`${word} ${p[k] ? "corrected" : "not corrected"}`);
      }
      return out;
    }
    case "detail": {
      const out = [
        p.nr_luma || p.nr_chroma
          ? `noise reduction: luma ${num(p.nr_luma)} · chroma ${p.nr_chroma ?? 0}`
          : "no noise reduction",
      ];
      if (p.capture_sharpening !== undefined) out.push(`capture sharpening ${p.capture_sharpening ? "on" : "off"}`);
      if (p.demosaic) out.push(`${DEMOSAIC[String(p.demosaic)] ?? p.demosaic} demosaicing`);
      return out;
    }
  }
}

// --- the recipe's history (ADR 0024) ---

const KEY_WORDS: Record<string, string> = {
  as_shot: "as shot",
  temperature_k: "temperature",
  ev: "EV",
  highlight_compression: "highlights",
  highlight_threshold: "highlight threshold",
  protect_skin: "skin protection",
  curve_mode: "curve mode",
  match_camera: "camera match",
  rotate_deg: "turn",
  profile: "lens profile",
  ca: "chromatic aberration",
  demosaic: "demosaicing",
  nr_luma: "luma noise reduction",
  nr_chroma: "chroma noise reduction",
};
export const keyWord = (name: string): string => KEY_WORDS[name] ?? name.replace(/_/g, " ");

export const groupLabel = (g: string): string => (isGroup(g) ? tabOf(g).label : g.replace(/_/g, " "));

/** A version's groups in the order of the tabs. */
export function inTabOrder(groups: HistoryGroup[]): HistoryGroup[] {
  const at = (g: string) => (isGroup(g) ? TABS.findIndex((t) => t.id === g) : TABS.length);
  return [...groups].sort((a, b) => at(a.group) - at(b.group));
}

/**
 * What a version changed in a group, in words: the lines `valueLines` gives before and after, without the ones that
 * stayed. When the version only added or only dropped lines, both sides show whole, so that nothing reads as replaced.
 * A change no line shows (a curve's points, a turn of 0° set where none was) is named after the values as they are.
 * The first version says its values.
 */
export function changeText(c: HistoryGroup): string {
  if (!c.values.length) return "";
  const verb = c.values.every((v) => v.old === null) ? "set" : c.values.every((v) => v.new === null) ? "removed" : "changed";
  const named = `${c.values.map((v) => keyWord(v.name)).join(", ")} ${verb}`;
  if (!isGroup(c.group)) return named;
  const after = valueLines(c.group, c.new);
  if (c.old === null) return after.join(" · ") || named;
  const before = valueLines(c.group, c.old);
  const gone = before.filter((line) => !after.includes(line));
  const added = after.filter((line) => !before.includes(line));
  if (!gone.length && !added.length) return after.length ? `${after.join(" · ")} (${named})` : named;
  if (!gone.length || !added.length) return `${before.join(" · ") || "none"} → ${after.join(" · ") || "none"}`;
  return `${gone.join(" · ")} → ${added.join(" · ")}`;
}

/** The locks a version changed in a group: the whole group, or the values named. */
export function lockText(c: HistoryGroup): string {
  const all = Object.keys(c.new).length;
  const say = (names: string[], word: string) =>
    !names.length ? "" : names.length === all ? word : `${word} ${names.map(keyWord).join(", ")}`;
  return [say(c.locked, "🔒 locked"), say(c.unlocked, "unlocked")].filter(Boolean).join(" · ");
}

/** A group's line in a version: what changed and what it locked, and "(QA)" when QA's adjustment made the change. */
export function changeLine(c: HistoryGroup): string {
  const qa = c.values.some((v) => v.source?.startsWith("qa:")) ? " (QA)" : "";
  return [changeText(c), lockText(c)].filter(Boolean).join(" · ") + qa;
}

/** When a version was made, in the browser's time zone: the time today, else the date and the time. */
export function whenText(at: string, now: Date = new Date()): string {
  const d = new Date(at);
  if (Number.isNaN(d.getTime())) return at;
  const time = d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return time;
  const year = d.getFullYear() === now.getFullYear() ? {} : { year: "numeric" as const };
  return `${d.toLocaleDateString(undefined, { day: "numeric", month: "short", ...year })}, ${time}`;
}

/** Claude's change to one group: the deltas it asked for, and the values they gave. */
export function claudeChange(p: Proposal, g: Group): { asked: string; result: string } {
  const asked: string[] = [];
  for (const [k, v] of Object.entries(p.deltas?.[g] ?? {})) {
    if (typeof v !== "number") continue;
    if (k === "ev") asked.push(`${signed(v, 2)} EV`);
    else if (k === "temperature_k") asked.push(`${signed(v)} K`);
    else if (k === "tint") asked.push(`tint ${signed(v, 2)}`);
    else if (k === "rotate_deg") asked.push(`${signed(v, 2)}°`);
    else asked.push(`${k.replace(/_/g, " ")} ${signed(v)}`);
  }
  const applied = p.applied[g];
  return {
    asked: asked.join(", "),
    result: applied && Object.keys(applied).length ? valueLines(g, applied).join(" · ") : "nothing changed",
  };
}

export type Facts = NonNullable<Proposal["facts"]>;

/** The noise agent's measurements (ISO, the lens it found), from the latest edit run. */
export const factsOf = (e: Edit): Facts => agentProposal(e, "detail")?.facts ?? {};

export function isoLine(f: Facts): string | null {
  if (!f.iso) return null;
  const iso = Math.round(f.iso);
  const effective = f.effective_iso ? Math.round(f.effective_iso) : iso;
  return effective !== iso ? `ISO ${iso}, effective ${effective} after the exposure push` : `ISO ${iso}`;
}

const LENSFUN: Record<string, string> = {
  distortion: "distortion",
  tca: "lateral chromatic aberration",
  vignetting: "vignetting",
};

export function lensLines(f: Facts): string[] {
  if (!("lens" in f) && !f.lensfun) return [];
  const kinds = (f.lensfun ?? []).map((k) => LENSFUN[k] ?? k);
  return [
    f.lens || "lens not named in the metadata",
    kinds.length ? `lensfun has data for ${kinds.join(", ")}` : f.lens ? "lensfun has no data for this lens" : "",
  ].filter(Boolean);
}

/** An SVG path of a tone curve through its points (a natural cubic spline, as RawTherapee and rie.agents.looks use). */
export function curvePath(points: [number, number][], size: number): string {
  const n = points.length;
  if (n < 2) return "";
  const x = points.map((p) => p[0]);
  const y = points.map((p) => p[1]);
  const h = x.slice(1).map((v, i) => v - x[i]);
  const m = new Array<number>(n).fill(0); // second derivatives; zero at both ends
  if (n > 2) {
    const diag: number[] = [];
    const rhs: number[] = [];
    for (let i = 1; i < n - 1; i++) {
      diag.push(2 * (h[i - 1] + h[i]));
      rhs.push(6 * ((y[i + 1] - y[i]) / h[i] - (y[i] - y[i - 1]) / h[i - 1]));
    }
    for (let i = 1; i < diag.length; i++) {
      const w = h[i] / diag[i - 1];
      diag[i] -= w * h[i];
      rhs[i] -= w * rhs[i - 1];
    }
    for (let i = diag.length - 1; i >= 0; i--) {
      m[i + 1] = (rhs[i] - (i + 1 < diag.length ? h[i + 1] * m[i + 2] : 0)) / diag[i];
    }
  }
  const at = (t: number): number => {
    let i = 0;
    while (i < n - 2 && t > x[i + 1]) i++;
    const a = x[i + 1] - t;
    const b = t - x[i];
    const hi = h[i];
    const v =
      (m[i] * a ** 3 + m[i + 1] * b ** 3) / (6 * hi) +
      (y[i] - (m[i] * hi * hi) / 6) * (a / hi) +
      (y[i + 1] - (m[i + 1] * hi * hi) / 6) * (b / hi);
    return Math.min(1, Math.max(0, v));
  };
  const steps = 48;
  const coords: string[] = [];
  for (let s = 0; s <= steps; s++) {
    const t = x[0] + ((x[n - 1] - x[0]) * s) / steps;
    coords.push(`${(t * size).toFixed(1)},${((1 - at(t)) * size).toFixed(1)}`);
  }
  return `M${coords.join(" L")}`;
}
