// Types and API calls for the Taste page (/taste.html, plan §6.6).

export interface TasteProposal {
  id: number;
  folder_id: number | null;
  run_id: number | null;
  text: string;
  examples: string[];
  status: "pending" | "approved" | "dismissed";
  created_at: string;
  decided_at: string | null;
}

export interface TrustProposal {
  kind: string;
  agreement: number;
  photos: number;
  folders: number;
}

export interface CullModel {
  id: number;
  created_at: string;
  n_train: number;
  agreement: number | null;
  baseline: number | null;
  active: number;
}

export interface FolderAgreement {
  id: number;
  name: string;
  culled_at: string | null;
  claude: boolean;
  metrics: {
    photos: number;
    automatic: number;
    changed: number;
    share_automatic: number;
    change_rate: number;
    minutes: number;
    agreement: Record<string, { agreed: number; total: number }>;
  } | null;
  ab: {
    edited: number;
    claude_adjusted: number;
    claude_overridden?: number;
    local_only?: number;
    local_overridden?: number;
    override_rate_claude: number | null;
    override_rate_local: number | null;
  };
}

export interface ClaudeRun {
  id: number;
  folder_id: number | null;
  kind: string;
  prompt_version: string;
  model: string | null;
  state: "running" | "paused" | "done" | "failed";
  chunks_done: number;
  chunks_total: number;
  items_done: number;
  items_total: number;
  cached_hits: number;
  usage: Record<string, number>;
  rate_limits: Record<string, unknown>[];
  cost_usd: number | null;
  error: string | null;
  started_at: string;
  finished_at: string | null;
}

/** Something the app learned in the background and is ready to change once the owner agrees (ADR 0028). */
export interface LearnedItem {
  id: number;
  learner: string;
  key: string;
  state: "ready" | "accepted" | "later" | "never" | "withdrawn";
  title: string;
  action: string;
  evidence: Record<string, unknown>;
  change: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  decided_at: string | null;
}

export interface Learning {
  ready: LearnedItem[];
  in_use: LearnedItem[]; // edit adjustments the owner accepted, applied in future edits (ADR 0029)
  learning: string[]; // how far each learner is on what it cannot suggest yet
  decided: LearnedItem[];
}

export type LearnedDecision = "accept" | "later" | "never" | "again" | "off";

export interface TasteData {
  notes: string;
  path: string;
  proposals: TasteProposal[];
  trust: {
    modes: Record<string, "suggest" | "automatic">;
    proposals: TrustProposal[];
    models: CullModel[];
  };
  folders: FolderAgreement[];
  runs: ClaudeRun[];
  claude: { enabled: boolean; model: string };
  learning: Learning;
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
    throw new Error("cannot reach the Raw Image Editor server: is `uv run rie serve` still running?");
  }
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

export const tasteApi = {
  get: () => request<TasteData>("GET", "/api/taste"),
  saveNotes: (text: string) => request<{ notes: string }>("PUT", "/api/taste/notes", { text }),
  appendNote: (text: string, section?: string) =>
    request<{ notes: string }>("POST", "/api/taste/note", { text, section: section || null }),
  decideProposal: (id: number, action: "approve" | "dismiss", text?: string, section?: string) =>
    request<{ proposal: TasteProposal; notes: string }>("POST", `/api/taste/proposals/${id}`, {
      action,
      text: text ?? null,
      section: section || null,
    }),
  setTrust: (kind: string, mode: "suggest" | "automatic") =>
    request<{ modes: Record<string, string> }>("POST", "/api/trust", { kind, mode }),
  activateModel: (id: number) => request<{ ok: boolean }>("POST", `/api/models/${id}/activate`),
  draftTaste: (folderId: number) => request<{ id: number }>("POST", `/api/folders/${folderId}/claude/taste`),
  decideLearned: (id: number, decision: LearnedDecision) =>
    request<Learning & { item: LearnedItem }>("POST", `/api/learning/${id}`, { decision }),
};
