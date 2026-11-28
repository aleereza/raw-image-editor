// Shared live job-event stream across all open pages and tabs (Folders/Culling, Review, Taste).
//
// HTTP/1.1 browsers allow only 6 concurrent connections per origin. Opening a separate EventSource in every tab (or
// leaving one open when navigating between pages) quickly exhausts all 6 slots and stalls page switches and API calls.
//
// This module:
// 1. Closes the EventSource immediately on `pagehide` and `beforeunload` (and re-attaches on `pageshow` from bfcache).
// 2. Elects a single leader tab with `navigator.locks` and relays snapshots to every other tab over `BroadcastChannel`,
//    so even many open tabs hold at most one `/api/events` connection.

export interface JobEvent {
  id: number;
  kind: string;
  path?: string;
  state: string;
  step: string;
  done: number;
  total: number;
  message: string;
  folder_id: number | null;
}

export interface JobStreamCallbacks {
  onJobs: (jobs: JobEvent[]) => void;
  onReachable?: (ok: boolean) => void;
}

const CHANNEL = "rie-job-events";
const LOCK = "rie-job-events-leader";

export function subscribeJobs(cb: JobStreamCallbacks): () => void {
  let stopped = false;
  let source: EventSource | null = null;
  let releaseLock: (() => void) | null = null;
  let lastJobs: JobEvent[] | null = null;
  const channel = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel(CHANNEL) : null;

  function emit(jobs: JobEvent[]) {
    if (stopped) return;
    lastJobs = jobs;
    cb.onJobs(jobs);
  }

  function closeStream() {
    if (source) {
      source.close();
      source = null;
    }
    if (releaseLock) {
      const done = releaseLock;
      releaseLock = null;
      done();
    }
  }

  function openStream() {
    if (stopped || source) return;
    const es = new EventSource("/api/events");
    source = es;
    es.onopen = () => {
      cb.onReachable?.(true);
      channel?.postMessage({ type: "reachable", ok: true });
    };
    es.onerror = () => {
      cb.onReachable?.(false);
      channel?.postMessage({ type: "reachable", ok: false });
    };
    es.onmessage = (event) => {
      try {
        const jobs = (JSON.parse(event.data).jobs ?? []) as JobEvent[];
        emit(jobs);
        channel?.postMessage({ type: "jobs", jobs });
      } catch {
        /* ignore malformed frame */
      }
    };
  }

  function start() {
    if (stopped) return;
    if (channel && typeof navigator !== "undefined" && navigator.locks) {
      channel.postMessage({ type: "hello" });
      navigator.locks
        .request(LOCK, () => {
          if (stopped) return;
          openStream();
          return new Promise<void>((resolve) => {
            releaseLock = resolve;
          });
        })
        .catch(() => {
          if (!stopped) openStream();
        });
    } else {
      openStream();
    }
  }

  if (channel) {
    channel.onmessage = (event) => {
      if (stopped) return;
      const msg = event.data as { type?: string; jobs?: JobEvent[]; ok?: boolean };
      if (msg.type === "jobs" && Array.isArray(msg.jobs)) emit(msg.jobs);
      else if (msg.type === "reachable" && typeof msg.ok === "boolean") cb.onReachable?.(msg.ok);
      else if (msg.type === "hello" && source && lastJobs !== null) {
        channel.postMessage({ type: "jobs", jobs: lastJobs });
      }
    };
  }

  const onHide = () => closeStream();
  const onShow = (event: PageTransitionEvent) => {
    if (event.persisted && !stopped) start();
  };
  window.addEventListener("pagehide", onHide);
  window.addEventListener("beforeunload", onHide);
  window.addEventListener("pageshow", onShow);

  start();

  return () => {
    stopped = true;
    window.removeEventListener("pagehide", onHide);
    window.removeEventListener("beforeunload", onHide);
    window.removeEventListener("pageshow", onShow);
    closeStream();
    channel?.close();
  };
}
