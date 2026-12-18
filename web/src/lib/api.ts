// Types and calls for the Raw Image Editor server's API (`uv run rie serve`). Everything is JSON except the images.

export type Pile = "your_call" | "auto_reject" | "auto_keep";
export type Decision = "keep" | "reject" | null;

export interface Eye {
  face: number;
  x: number;
  y: number;
  side: number; // fraction of the upright photo's width
  score: number | null;
}

export interface Photo {
  id: number;
  name: string;
  jpeg: string | null;
  time: string | null;
  state: "present" | "trashed" | "missing";
  w: number | null;
  h: number | null;
  v: string;
  pile: Pile | null;
  suggestion: "keep" | "reject" | null;
  kind: string | null;
  reason: string | null;
  p: number | null;
  decision: Decision;
  owner_reason: string | null;
  scene: number | null;
  burst: {
    id: number | null;
    size: number;
    rank: number;
    position: number;
    best: number | null;
    issues: string[];
    claude?: { best: number | null; is_best: boolean; reject: boolean; reason: string; source: string } | null;
  };
  focus: {
    verdict: string | null;
    blur: number | null;
    subject: string | null;
    reason: string | null;
    eye_score: number | null;
    eye_scores: Eye[] | null;
  };
  faces: number;
  closed: number;
  away: number;
  smile: number | null;
  clip: number | null;
  lens: string | null;
  settings: string;
  unmodeled: number;
  edits: boolean;
}

export interface Folder {
  id: number;
  name: string;
  path: string;
  on_drive: boolean;
  available: boolean;
  photos: number;
  trashed: number;
  in_trash: number;
  opened_at: string;
  analyzed_at: string | null;
  culled_at: string | null;
  claude?: boolean;
}

export interface FolderDetail {
  id: number;
  name: string;
  path: string;
  available: boolean;
  culled_at: string | null;
  piles: Record<Pile, number>;
  decided: number;
  metrics: {
    photos: number;
    automatic: number;
    changed: number;
    share_automatic: number;
    change_rate: number;
    minutes: number;
    agreement: Record<string, { agreed: number; total: number }>;
  } | null;
  trust: Record<string, "suggest" | "automatic">;
  proposals: { kind: string; agreement: number; photos: number; folders: number }[];
  model: { id: number; agreement: number; baseline: number; n_train: number } | null;
  claude?: boolean;
  claude_runs?: Record<string, { id: number; state: string; items_done: number; items_total: number; error: string | null }>;
}

export interface Status {
  drive: { state: string; detail: string; configured: boolean };
  space: { trash_files: number; trash_bytes: number; free_bytes: number; total_bytes: number; low: boolean; text: string } | null;
  trash_autoempty: string[];
  face_models: boolean;
  eye_reject_below: number;
  photos_root: string | null;
  claude?: { enabled: boolean; model: string };
  pending_taste_proposals?: number;
  learning_ready?: number;
}

export interface Face {
  idx: number;
  box: [number, number, number, number];
  eyes: [number, number][];
  blink: number | null;
  smile: number | null;
  yaw: number | null;
  sharpness: number | null;
  cut_off: boolean;
  track: number | null;
}

export interface Analysis {
  heat: { rows: number; cols: number; blur: (number | null)[] } | null;
  faces: Face[];
  focus: {
    verdict?: string;
    subject?: string;
    subject_blur?: number | null;
    background_blur?: number | null;
    subject_boxes?: [number, number, number, number][];
    af_box?: [number, number, number, number] | null;
    reason?: string;
  };
  burst: Record<string, unknown> & { person_tracks?: number[] };
  look: Record<string, unknown>;
  recipe: { params: Record<string, Record<string, unknown>> } | null;
  unmodeled: string[];
}

export interface Browse {
  path: string;
  parent: string | null;
  folders: { name: string; path: string; folder_id: number | null }[];
}

export interface Job {
  id: number;
  kind: string;
  path: string;
  state: "queued" | "running" | "done" | "failed";
  step: string;
  done: number;
  total: number;
  message: string;
  folder_id: number | null;
}

type Waiting = Pick<Status, "pending_taste_proposals" | "learning_ready"> | null | undefined;

/** What waits for the owner on the Taste page: what the app learned (ADR 0028) and Claude's taste-note proposals. */
export function waiting(status: Waiting): number {
  return (status?.learning_ready ?? 0) + (status?.pending_taste_proposals ?? 0);
}

export function tasteTitle(status: Waiting): string {
  const parts: string[] = [];
  const learned = status?.learning_ready ?? 0;
  const proposals = status?.pending_taste_proposals ?? 0;
  if (learned) parts.push(`${learned} learned ${learned === 1 ? "change waits" : "changes wait"} for your OK`);
  if (proposals) parts.push(`${proposals} taste-note ${proposals === 1 ? "proposal" : "proposals"} from Claude`);
  return parts.length ? `Taste: ${parts.join("; ")}` : "Taste: what the app learned, taste notes, the trust dial and agreement";
}

// Called with false when a request cannot reach the server at all, and with true when one gets through.
let reachable: (ok: boolean) => void = () => undefined;
export function onReachability(callback: (ok: boolean) => void): void {
  reachable = callback;
}

async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    reachable(false);
    throw new Error("cannot reach the Raw Image Editor server: is `uv run rie serve` still running?");
  }
  reachable(true);
  if (!response.ok) {
    let detail = response.statusText;
    try {
      detail = (await response.json()).detail ?? detail;
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export const api = {
  status: () => request<Status>("GET", "/api/status"),
  folders: () => request<Folder[]>("GET", "/api/folders"),
  folder: (id: number) => request<FolderDetail>("GET", `/api/folders/${id}`),
  photos: (id: number) => request<Photo[]>("GET", `/api/folders/${id}/photos`),
  open: (path: string) => request<Job>("POST", "/api/folders/open", { path }),
  browse: (path?: string) => request<Browse>("GET", `/api/browse${path ? `?path=${encodeURIComponent(path)}` : ""}`),
  analysis: (id: number) => request<Analysis>("GET", `/api/photos/${id}/analysis`),
  decide: (id: number, decision: Decision, reason?: string) =>
    request<{ ok: boolean }>("POST", `/api/photos/${id}/decision`, { decision, reason: reason ?? null }),
  reason: (id: number, reason: string) => request<{ ok: boolean }>("POST", `/api/photos/${id}/reason`, { reason }),
  pick: (id: number) => request<{ ok: boolean; changed: number[] }>("POST", `/api/photos/${id}/pick`),
  decideBurst: (id: number, decision: "reject" | null) =>
    request<{ ok: boolean; changed: number[] }>("POST", `/api/photos/${id}/burst-decision`, { decision }),
  donePreview: (id: number) =>
    request<{
      rejects: number;
      bytes: number;
      size: string;
      keeps: number;
      undecided: number;
      auto: number;
      files: number;
      open_bursts: number;
    }>("GET", `/api/folders/${id}/done`),
  done: (id: number) =>
    request<{
      trashed: number;
      files: number;
      size: string;
      kept: number;
      errors: string[];
      model: { promoted: boolean; note: string } | null;
      learning?: { ready: number };
    }>(
      "POST",
      `/api/folders/${id}/done`,
    ),
  restoreFolder: (id: number) => request<{ restored: number }>("POST", `/api/folders/${id}/restore`),
  setTrust: (kind: string, mode: string) => request<{ modes: Record<string, string> }>("POST", "/api/trust", { kind, mode }),
  setFolderClaude: (id: number, enabled: boolean) =>
    request<{ folder_id: number; claude: boolean }>("PATCH", `/api/folders/${id}/claude`, { enabled }),
  claudeCull: (id: number, force = false) =>
    request<Job>("POST", `/api/folders/${id}/claude/cull`, { force }),
};

export const urls = {
  thumb: (p: Photo) => `/api/photos/${p.id}/thumb?v=${p.v}`,
  screen: (p: Photo) => `/api/photos/${p.id}/screen?v=${p.v}`,
  full: (p: Photo) => `/api/photos/${p.id}/full?v=${p.v}`,
  face: (id: number, idx: number, v: string) => `/api/photos/${id}/face/${idx}?v=${v}`,
};
