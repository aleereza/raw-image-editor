<script lang="ts">
  // The review page (plan §2 step 6, §6 Review): everything kept is edited; this shows the exceptions first, with
  // before/after, and beside the photo a panel with a tab for each of the recipe's seven groups (ADR 0023): its
  // values, the agent's reason and confidence, Claude's changes, and the owner's nudges, resets, locks and apply to
  // scene; then the look lab, open in RawTherapee and export.
  import { onMount, untrack } from "svelte";
  import { api as appApi, tasteTitle, waiting, type Status } from "../lib/api";
  import { subscribeJobs } from "../lib/events";
  import { reviewApi, reviewUrls, type Edit, type FolderEdits, type Job } from "./api";
  import EditPanel from "./EditPanel.svelte";
  import { TABS, isGroup, keysOf, suggested, tabOf, valueLines, type Group, type PanelActions } from "./groups";
  import LookLab from "./LookLab.svelte";
  import ReviewHelp from "./ReviewHelp.svelte";
  import { remember, stored } from "./storage";

  // The browser remembers the open tab and whether the panel shows.
  const TAB_KEY = "raw-image-editor.review-tab";
  const PANEL_KEY = "raw-image-editor.review-panel";

  let folderId = $state<number | null>(null);
  // For the Taste link's badge: what the app learned and Claude's proposals, waiting for the owner (ADR 0028).
  let status = $state<Status | null>(null);
  const loadStatus = () => appApi.status().then((s) => (status = s)).catch(() => undefined);
  let data = $state<FolderEdits | null>(null);
  let filter = $state<"review" | "claude" | "all">("review");
  let currentId = $state<number | null>(null);
  let showBefore = $state(false);
  // The open tab stays when another photo is selected, so A, R, L and S always act on the group in view.
  let tab = $state<Group>(((saved) => (isGroup(saved) ? saved : "white_balance"))(stored(TAB_KEY)));
  let panel = $state(stored(PANEL_KEY) !== "hidden");
  let message = $state("");
  // With the panel hidden, a new message shows on the photo for a few seconds instead.
  let notice = $state("");
  let noticeTimer: ReturnType<typeof setTimeout> | undefined;
  $effect(() => {
    const text = message;
    if (!text || untrack(() => panel)) return;
    notice = text;
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => (notice = ""), 4000);
  });
  let error = $state("");
  let lab = $state(false);
  let help = $state(false);
  let jobs = $state<Job[]>([]);
  let pending = $state({ ev: 0, warmth: 0, contrast: 0, rotate: 0 });
  let busy = $state(false);
  let rejecting = $state(false);
  let rejectMessage = $state("");
  let viewEl: HTMLDivElement | undefined = $state();
  let photoEl: HTMLImageElement | undefined = $state();
  let viewW = $state(0);
  let viewH = $state(0);
  let imgNatural = $state({ id: -1, w: 0, h: 0 });
  let zoom = $state(false);
  let offset = $state({ x: 0, y: 0 });
  let dragging = $state(false);
  let zoomFocus = $state<[number, number] | null>(null);

  const needing = (e: Edit) => e.review && !e.reviewed;
  const claudeEdited = (e: Edit) => e.proposals.some((p) => p.agent.startsWith("claude:") && p.band === "apply");
  const shown = $derived(
    data
      ? data.edits.filter(
          (e) =>
            filter === "all" ||
            (filter === "claude" ? claudeEdited(e) : needing(e)) ||
            e.id === currentId,
        )
      : [],
  );
  const current = $derived(data?.edits.find((e) => e.id === currentId) ?? null);
  const needCount = $derived(data ? data.edits.filter(needing).length : 0);
  const claudeCount = $derived(data ? data.edits.filter(claudeEdited).length : 0);
  const activeJob = $derived(
    jobs.find((j) => j.folder_id === folderId && (j.state === "running" || j.state === "queued")) ?? null,
  );
  const sceneNumbers = $derived.by(() => {
    const order = new Map<number, number>();
    for (const e of data?.edits ?? []) if (e.scene !== null && !order.has(e.scene)) order.set(e.scene, order.size + 1);
    return order;
  });
  const warmMatrix = $derived(
    `${1 + 0.03 * pending.warmth} 0 0 0 0  0 1 0 0 0  0 0 ${1 - 0.03 * pending.warmth} 0 0  0 0 0 1 0`,
  );
  const zoomedSize = $derived.by(() => {
    if (!zoom || currentId === null || imgNatural.id !== currentId || !imgNatural.w || !imgNatural.h) return null;
    const fitScale = viewW && viewH ? Math.min(viewW / imgNatural.w, viewH / imgNatural.h, 1) : 1;
    const scale = Math.max(1, fitScale * 2);
    return { w: imgNatural.w * scale, h: imgNatural.h * scale };
  });
  const photoStyle = $derived.by(() => {
    const parts: string[] = [];
    if (!showBefore) {
      parts.push(
        `filter: brightness(${Math.pow(2, (0.15 * pending.ev) / 2.2).toFixed(3)}) ` +
          `contrast(${Math.max(0.2, 1 + 0.05 * pending.contrast).toFixed(3)}) url(#warmth)`,
      );
    }
    const transforms: string[] = [];
    if (zoomedSize) {
      parts.push(`width: ${zoomedSize.w}px`, `height: ${zoomedSize.h}px`);
      transforms.push(`translate(${offset.x}px, ${offset.y}px)`);
    }
    if (!showBefore && pending.rotate) {
      transforms.push(`rotate(${(-0.1 * pending.rotate).toFixed(2)}deg)`);
    }
    if (transforms.length) parts.push(`transform: ${transforms.join(" ")}`);
    return parts.join("; ");
  });

  function clampOffset(x: number, y: number): { x: number; y: number } {
    if (!zoomedSize) return { x, y };
    const along = (value: number, size: number, view: number) =>
      size <= view ? (view - size) / 2 : Math.min(0, Math.max(view - size, value));
    return { x: along(x, zoomedSize.w, viewW), y: along(y, zoomedSize.h, viewH) };
  }

  function onPhotoLoad() {
    if (photoEl && photoEl.naturalWidth > 0 && currentId !== null) {
      imgNatural = { id: currentId, w: photoEl.naturalWidth, h: photoEl.naturalHeight };
    }
  }

  function toggleZoom(focus: [number, number] = [0.5, 0.5]) {
    if (!current) return;
    zoom = !zoom;
    zoomFocus = zoom ? focus : null;
  }

  function onDoubleClick(event: MouseEvent) {
    if (!current || !photoEl || (event.target as HTMLElement).closest("button")) return;
    if (zoom) {
      zoom = false;
      zoomFocus = null;
      return;
    }
    const rect = photoEl.getBoundingClientRect();
    const u = rect.width ? Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width)) : 0.5;
    const v = rect.height ? Math.min(1, Math.max(0, (event.clientY - rect.top) / rect.height)) : 0.5;
    toggleZoom([u, v]);
  }

  // Drag or scroll (mouse wheel / two-finger touchpad) to pan while zoomed, clamped to the photo's edges.
  let drag: { x: number; y: number; ox: number; oy: number } | null = null;
  function onPointerDown(event: PointerEvent) {
    if (!zoomedSize || event.button !== 0 || (event.target as HTMLElement).closest("button")) return;
    drag = { x: event.clientX, y: event.clientY, ox: offset.x, oy: offset.y };
    dragging = true;
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
  }
  function onPointerMove(event: PointerEvent) {
    if (!drag) return;
    offset = clampOffset(drag.ox + event.clientX - drag.x, drag.oy + event.clientY - drag.y);
  }
  function onPointerUp() {
    drag = null;
    dragging = false;
  }

  $effect(() => {
    const id = currentId;
    void showBefore;
    if (id !== null && photoEl?.complete && photoEl.naturalWidth > 0) {
      imgNatural = { id, w: photoEl.naturalWidth, h: photoEl.naturalHeight };
    }
  });

  $effect(() => {
    const size = zoomedSize;
    const w = viewW;
    const h = viewH;
    const focus = zoomFocus;
    if (!size || !w || !h) return;
    if (focus) {
      const [u, v] = focus;
      offset = clampOffset(w / 2 - u * size.w, h / 2 - v * size.h);
      zoomFocus = null;
    } else {
      const cur = untrack(() => offset);
      const next = clampOffset(cur.x, cur.y);
      if (next.x !== cur.x || next.y !== cur.y) offset = next;
    }
  });

  $effect(() => {
    const el = viewEl;
    if (!el) return;
    const onWheel = (event: WheelEvent) => {
      if (!zoomedSize || event.ctrlKey) return;
      event.preventDefault();
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? el.clientHeight : 1;
      offset = clampOffset(offset.x - event.deltaX * unit, offset.y - event.deltaY * unit);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  });

  function readHash() {
    folderId = Number(new URLSearchParams(location.hash.slice(1)).get("folder")) || null;
  }

  async function load() {
    const id = folderId;
    if (id === null) return;
    try {
      const edits = await reviewApi.edits(id);
      if (folderId !== id) return;
      data = edits;
      document.title = `Review · ${data.folder.name} · Raw Image Editor`;
      if (!data.edits.some((e) => e.id === currentId)) {
        currentId = (data.edits.find(needing) ?? data.edits[0] ?? null)?.id ?? null;
      }
      if (filter === "review" && !data.edits.some(needing)) filter = "all";
      error = "";
    } catch (e) {
      error = (e as Error).message;
    }
  }

  function replace(e: Edit) {
    if (!data) return;
    const i = data.edits.findIndex((x) => x.id === e.id);
    if (i >= 0) data.edits[i] = e;
  }

  function setTab(g: Group) {
    tab = g;
    remember(TAB_KEY, g);
  }

  function setPanel(visible: boolean) {
    panel = visible;
    remember(PANEL_KEY, visible ? "shown" : "hidden");
  }

  function move(delta: number) {
    if (!shown.length) return;
    const i = shown.findIndex((e) => e.id === currentId);
    const next = shown[Math.min(Math.max((i < 0 ? 0 : i) + delta, 0), shown.length - 1)];
    select(next.id);
  }

  function select(id: number | null) {
    if (id === currentId) return;
    flushNow();
    currentId = id;
    showBefore = false;
    if (zoom) zoomFocus = [0.5, 0.5];
  }

  function nextNeeding() {
    if (!data) return;
    const list = data.edits;
    const i = list.findIndex((e) => e.id === currentId);
    for (let k = 1; k <= list.length; k++) {
      const e = list[(i + k) % list.length];
      if (needing(e)) return select(e.id);
    }
    message = "Nothing else needs a look.";
  }

  let timer: ReturnType<typeof setTimeout> | undefined;
  let pendingFor: number | null = null;
  // The nudges on their way to the server, one after another (the server renders before it answers); every action
  // waits for them, so it never overtakes a nudge made before it.
  let sending: Promise<void> = Promise.resolve();

  function nudge(kind: "ev" | "warmth" | "contrast" | "rotate", steps: number) {
    if (!current) return;
    if (pendingFor !== null && pendingFor !== current.id) flushNow();
    pendingFor = current.id;
    pending[kind] += steps;
    setTab(
      kind === "ev" ? "exposure" : kind === "warmth" ? "white_balance" : kind === "contrast" ? "tone" : "geometry",
    );
    clearTimeout(timer);
    timer = setTimeout(flushNow, 450);
  }

  /** Sends the waiting nudge, if any; resolves once every nudge sent so far has been answered. */
  function flushNow(): Promise<void> {
    clearTimeout(timer);
    const id = pendingFor;
    const steps = { ...pending };
    pending = { ev: 0, warmth: 0, contrast: 0, rotate: 0 };
    pendingFor = null;
    if (id !== null && (steps.ev || steps.warmth || steps.contrast || steps.rotate)) {
      sending = sending.then(() => send(id, steps));
    }
    return sending;
  }

  async function send(id: number, steps: Record<"ev" | "warmth" | "contrast" | "rotate", number>) {
    busy = true;
    try {
      for (const kind of ["ev", "warmth", "contrast", "rotate"] as const) {
        if (steps[kind]) replace(await reviewApi.nudge(id, kind, steps[kind]));
      }
      message = "Re-rendered.";
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }

  // Every action first sends a waiting nudge and waits for the nudges on their way, so it acts on the recipe the photo
  // shows: an undo undoes the nudge, and a scene, a sidecar or an export gets the nudged values.
  async function run<T>(what: () => Promise<T>, done?: (r: T) => void) {
    await flushNow();
    busy = true;
    error = "";
    try {
      const result = await what();
      done?.(result);
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }

  function acceptProposal() {
    const e = current;
    if (!e) return;
    const g = tab;
    const target = suggested(e, g);
    if (!target) {
      const other = TABS.find((t) => suggested(e, t.id) !== null);
      message = other
        ? `Nothing to apply for ${tabOf(g).label}; ${other.label} has a suggestion (${other.key}).`
        : "Nothing suggested to apply.";
      return;
    }
    run(() => reviewApi.accept(e.id, g), (updated) => {
      replace(updated);
      message = `${tabOf(g).label} set to ${valueLines(g, target).join(" · ")}, locked.`;
    });
  }

  function reset() {
    const e = current;
    const t = tabOf(tab);
    if (!e) return;
    if (!t.resettable) return void (message = `${t.label} has no as-shot values to go back to.`);
    run(() => reviewApi.reset(e.id, t.id), (updated) => {
      replace(updated);
      message = `${t.label} back to as shot, locked.`;
    });
  }

  async function toggleLock() {
    const e = current;
    const t = tabOf(tab);
    if (!e) return;
    const keys = keysOf(e, t.id);
    if (!keys.length) return void (message = `Nothing set for ${t.label} to lock.`);
    const lock = !keys.every((k) => e.provenance[`${t.id}.${k}`]?.locked);
    await run(async () => {
      let last = e;
      for (const k of keys) last = await reviewApi.lock(e.id, `${t.id}.${k}`, lock);
      return last;
    }, (updated) => {
      replace(updated);
      message = `${t.label} ${lock ? "locked: the agents keep it" : "unlocked"}.`;
    });
  }

  function applyScene() {
    const e = current;
    const t = tabOf(tab);
    if (!e) return;
    if (e.scene === null) return void (message = "This photo is in no scene.");
    if (!t.scene || (!keysOf(e, t.id).length && !t.resettable)) {
      return void (message = `Nothing in ${t.label} to give to the scene.`);
    }
    run(() => reviewApi.scene(e.id, [t.id]), (r) => {
      replace(r.photo);
      message = r.changed.length
        ? `${t.label} given to ${r.changed.length} more photos of the scene; rendering.`
        : "The scene already matches.";
    });
  }

  function markReviewed() {
    if (!current) return;
    const id = current.id;
    run(() => reviewApi.reviewed(id, !current!.reviewed), (e) => {
      replace(e);
      if (e.reviewed) nextNeeding();
    });
  }

  async function rejectCurrent() {
    const photo = current;
    const folder = folderId;
    if (!photo || busy || rejecting || activeJob) return;
    if (!window.confirm(`Reject ${photo.name} and move it and any paired camera JPEG and sidecars to the drive's trash?`)) return;

    rejecting = true;
    rejectMessage = "";
    try {
      await flushNow();
      error = "";
      await reviewApi.reject(photo.id);
      if (!data || folderId !== folder) return;
      const index = shown.findIndex((e) => e.id === photo.id);
      const neighbor = shown[index + 1] ?? shown[index - 1];
      data.edits = data.edits.filter((e) => e.id !== photo.id);
      if (!neighbor) filter = "all";
      const next = neighbor ?? data.edits[0];
      select(next?.id ?? null);
      rejectMessage = `${photo.name} moved to the drive's trash. Restore rejects from the folders page.`;
      await load();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      rejecting = false;
    }
  }

  function startEdit(all: boolean) {
    if (folderId === null) return;
    run(() => reviewApi.edit(folderId!, all), () => (message = "Editing in the background…"));
  }

  function startClaudeEdit() {
    if (folderId === null) return;
    run(() => reviewApi.claudeEdit(folderId!, false), () => (message = "Running Claude editing pass in the background…"));
  }

  // A nudge just made is sent first, so that it is the change undone (and a first nudge can be undone at all).
  async function undoLast() {
    await flushNow();
    const e = current;
    if (!e || !e.can_undo) return void (message = "Nothing earlier to undo.");
    run(() => reviewApi.undo(e.id), (updated) => {
      replace(updated);
      message = `Restored earlier recipe (now v${updated.version}).`;
    });
  }

  // Going back to a version of the history (ADR 0024) stores that recipe again as a new version, so nothing is lost.
  // A nudge just made is sent first, so that it does not land on the restored recipe.
  async function restoreVersion(version: number) {
    await flushNow();
    const e = current;
    if (!e) return;
    run(() => reviewApi.undo(e.id, version), (updated) => {
      replace(updated);
      message =
        updated.version === e.version
          ? `The recipe is already the same as v${version}.`
          : `Back to v${version}'s recipe (now v${updated.version}).`;
    });
  }

  function startExport() {
    if (folderId === null) return;
    run(() => reviewApi.exportFolder(folderId!), () => (message = "Exporting full-size JPEGs into jpg/…"));
  }

  function openRawTherapee() {
    if (!current) return;
    run(() => reviewApi.rawtherapee(current!.id), (r) => (message = `Opened ${r.opened} in RawTherapee.`));
  }

  function onKey(event: KeyboardEvent) {
    if (rejecting) return;
    if (lab) {
      if (event.key === "Escape") lab = false;
      return;
    }
    if (event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement) return;
    if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === "z") {
      event.preventDefault();
      undoLast();
      return;
    }
    const keys: Record<string, () => void> = {
      ArrowRight: () => move(1),
      ArrowLeft: () => move(-1),
      ArrowDown: () => move(1),
      ArrowUp: () => move(-1),
      n: nextNeeding,
      "\\": () => (showBefore = !showBefore),
      "[": () => nudge("ev", -1),
      "]": () => nudge("ev", 1),
      "-": () => nudge("contrast", -1),
      "=": () => nudge("contrast", 1),
      _: () => nudge("contrast", -3),
      "+": () => nudge("contrast", 3),
      ",": () => nudge("warmth", -1),
      ".": () => nudge("warmth", 1),
      "<": () => nudge("warmth", -5),
      ">": () => nudge("warmth", 5),
      "{": () => nudge("rotate", -1),
      "}": () => nudge("rotate", 1),
      a: acceptProposal,
      A: acceptProposal,
      r: reset,
      l: toggleLock,
      s: applyScene,
      e: openRawTherapee,
      g: () => (lab = !!current),
      z: () => toggleZoom(),
      Z: () => toggleZoom(),
      " ": markReviewed,
      Tab: () => (filter = filter === "review" ? "all" : "review"),
      "?": () => (help = !help),
      ...Object.fromEntries(TABS.map((t) => [t.key, () => setTab(t.id)])),
      Escape: () => {
        if (help) help = false;
        else if (zoom) {
          zoom = false;
          zoomFocus = null;
        }
      },
    };
    const action = keys[event.key];
    if (action && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      action();
    }
  }

  const act: PanelActions = {
    tab: setTab,
    nudge,
    accept: acceptProposal,
    reset,
    lock: () => void toggleLock(),
    scene: applyScene,
    zoom: () => toggleZoom(),
    lab: () => (lab = !!current),
    rawtherapee: openRawTherapee,
    undo: () => void undoLast(),
    restore: (version) => void restoreVersion(version),
    seen: markReviewed,
    reject: () => void rejectCurrent(),
  };

  onMount(() => {
    readHash();
    load();
    loadStatus();
    window.addEventListener("hashchange", () => {
      readHash();
      currentId = null;
      rejectMessage = "";
      load();
    });
    let wasActive = false;
    const stopEvents = subscribeJobs({
      onJobs: (list) => {
        jobs = list as Job[];
        const active = jobs.some((j) => j.folder_id === folderId && (j.state === "running" || j.state === "queued"));
        if (wasActive && !active) {
          const last = jobs.filter((j) => j.folder_id === folderId).at(-1);
          if (last) message = last.message;
          load();
          loadStatus(); // an export lets the app learn from the folder's final edits
        }
        wasActive = active;
      },
    });
    return () => stopEvents();
  });
</script>

<svelte:window onkeydown={onKey} />

<svg width="0" height="0" style="position: absolute" aria-hidden="true">
  <filter id="warmth"><feColorMatrix type="matrix" values={warmMatrix} /></filter>
</svg>

<div class="page">
  <header>
    <a class="home" href="/" title="Back to the folders">Raw Image Editor</a>
    <span class="sep">›</span>
    <h1>Review</h1>
    {#if data}
      <span class="folder">{data.folder.name}</span>
      <button class:on={filter === "review"} onclick={() => (filter = "review")} disabled={rejecting}>Needs a look {needCount}</button>
      {#if claudeCount > 0}
        <button
          class:on={filter === "claude"}
          disabled={rejecting}
          onclick={() => {
            filter = "claude";
            const first = data?.edits.find(claudeEdited);
            if (first && (!current || !claudeEdited(current))) select(first.id);
          }}
          title="Photos adjusted by Claude"
        >Claude {claudeCount}</button>
      {/if}
      <button class:on={filter === "all"} onclick={() => (filter = "all")} disabled={rejecting}>All {data.edits.length}</button>
      <span class="grow"></span>
      {#if data.no_override_share !== null}
        <span class="muted" title="Edited photos you have not changed (the Phase 2 exit metric)">
          untouched {Math.round(data.no_override_share * 100)} %
        </span>
      {/if}
      <button onclick={() => startEdit(false)} disabled={busy || rejecting || !!activeJob} title="Run the edit agents on the kept photos again; your changes stay">
        Edit again
      </button>
      <button
        onclick={startClaudeEdit}
        disabled={busy || rejecting || !!activeJob || !data.edits.length || !(data.claude_enabled ?? true) || !(data.folder.claude ?? true)}
        title="Ask Claude to inspect before/after renders and refine edits within bounds (manual trigger)"
      >
        {data.claude_runs?.edit?.state === "paused" ? "Resume Claude polish" : "Claude polish"}
      </button>
      <button class="primary" onclick={startExport} disabled={busy || rejecting || !!activeJob || !data.edits.length} title="Write full-size JPEGs into jpg/">
        Export {data.exports.count ? `(${data.exports.count} done)` : ""}
      </button>
      <a class="nav-link" href="/taste.html" title={tasteTitle(status)}>
        Taste{#if waiting(status)} <span class="badge warn">{waiting(status)}</span>{/if}
      </a>
      {#if !panel}<button onclick={() => setPanel(true)} title="Show the edit panel">Panel</button>{/if}
      <button onclick={() => (help = !help)} title="Guide and keys (?)">?</button>
    {/if}
  </header>

  {#if activeJob}
    <div class="job">{activeJob.kind}: {activeJob.step || "queued"} {activeJob.total ? `${activeJob.done}/${activeJob.total}` : ""}</div>
    <div class="loading-bar" class:determinate={activeJob.total > 0} role="progressbar" aria-label="Background job">
      {#if activeJob.total > 0}
        <div class="fill" style:width={`${Math.min(100, Math.round((activeJob.done / activeJob.total) * 100))}%`}></div>
      {/if}
    </div>
  {/if}
  {#if error}<div class="error" role="alert">{error}</div>{/if}
  {#if rejectMessage}<div class="feedback" role="status">{rejectMessage}</div>{/if}

  {#if folderId === null}
    <p class="empty">Open a folder from the <a href="/">folders page</a> and choose Review.</p>
  {:else if data && !data.edits.length}
    <div class="empty">
      {#if rejectMessage}
        <p>No photos left to review.</p>
      {:else}
        <p>No edits in this folder yet.</p>
        <button class="primary" onclick={() => startEdit(false)} disabled={busy || rejecting || !!activeJob}>Edit the kept photos</button>
        <button onclick={() => startEdit(true)} disabled={busy || rejecting || !!activeJob}>Edit every photo</button>
      {/if}
    </div>
  {:else if data}
    <div class="body" class:no-panel={!panel || !current}>
      <nav class="strip">
        {#each shown as e (e.id)}
          <button class="tile" class:current={e.id === currentId} onclick={() => select(e.id)} disabled={rejecting} title={e.reasons.join("\n")}>
            <img src={reviewUrls.thumb(e)} alt={e.name} loading="lazy" />
            <span class="name">{e.name}</span>
            <span class="tile-badges">
              {#if claudeEdited(e)}<span class="badge claude">Claude</span>{/if}
              {#if needing(e)}<span class="badge warn">needs a look</span>{:else if e.reviewed}<span class="badge keep">seen</span>{/if}
            </span>
          </button>
        {:else}
          <p class="muted">Nothing needs a look. <button class="link" onclick={() => (filter = "all")}>Show all</button></p>
        {/each}
      </nav>

      {#if current}
        <main>
          <div
            class="view"
            class:zoom={!!zoomedSize}
            class:dragging
            bind:this={viewEl}
            bind:clientWidth={viewW}
            bind:clientHeight={viewH}
            onpointerdown={onPointerDown}
            onpointermove={onPointerMove}
            onpointerup={onPointerUp}
            onpointercancel={onPointerUp}
            ondblclick={onDoubleClick}
            role="presentation"
          >
            {#if showBefore ? current.has_before : current.has_after}
              <img
                class="photo"
                class:zoomed={!!zoomedSize}
                bind:this={photoEl}
                onload={onPhotoLoad}
                draggable={false}
                src={reviewUrls.preview(current, showBefore ? "before" : "after")}
                alt={current.name}
                style={photoStyle}
              />
            {:else}
              <p class="muted">No preview yet.</p>
            {/if}
            <button class="label" onclick={() => (showBefore = !showBefore)} title="Before / after">
              {showBefore ? "as shot" : "edited"}{busy ? " · rendering…" : ""} <kbd>\</kbd>
            </button>
            {#if zoomedSize}
              <div class="legend">zoomed · drag or scroll to move around · <kbd>Z</kbd> fit</div>
            {/if}
            {#if notice && !panel}<div class="notice" role="status">{notice}</div>{/if}
          </div>
        </main>

        {#if panel}
          <EditPanel
            edit={current}
            {tab}
            scene={current.scene !== null ? sceneNumbers.get(current.scene) : undefined}
            busy={busy || rejecting}
            rejectDisabled={!!activeJob}
            {zoom}
            {message}
            {act}
            onhide={() => setPanel(false)}
          />
        {/if}
      {/if}
    </div>
  {/if}

  {#if help}
    <ReviewHelp onclose={() => (help = false)} />
  {/if}

  {#if lab && current && data}
    <LookLab
      photo={current}
      looks={data.looks}
      claudeAllowed={(data.claude_enabled ?? true) && (data.folder.claude ?? true)}
      onclose={() => (lab = false)}
      onchanged={(text) => {
        message = text;
        lab = false;
        load();
      }}
    />
  {/if}
</div>

<style>
  .page { height: 100%; display: flex; flex-direction: column; overflow: hidden; }
  header { flex: none; display: flex; align-items: center; gap: 8px; padding: 8px 12px; border-bottom: 1px solid var(--line); flex-wrap: wrap; }
  header h1 { font-size: 16px; margin: 0; }
  .home { color: var(--text); text-decoration: none; font-weight: 600; }
  .nav-link { color: var(--accent); text-decoration: none; font-size: 13px; }
  .sep { color: var(--muted); }
  .folder { color: var(--muted); margin-right: 8px; }
  .grow { flex: 1; }
  button.on { border-color: var(--accent); background: rgba(106, 162, 255, 0.15); }
  .job { flex: none; padding: 4px 12px; background: var(--panel); color: var(--muted); }
  .error { flex: none; padding: 6px 12px; color: var(--reject); }
  .feedback { flex: none; padding: 6px 12px; color: var(--muted); }
  .empty { padding: 40px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
  .body { flex: 1; min-height: 0; display: grid; grid-template-columns: 180px minmax(0, 1fr) 320px; grid-template-rows: minmax(0, 1fr); overflow: hidden; }
  .body.no-panel { grid-template-columns: 180px minmax(0, 1fr); }
  .strip { min-height: 0; overflow-y: auto; border-right: 1px solid var(--line); padding: 6px; display: flex; flex-direction: column; gap: 6px; }
  .tile { display: flex; flex-direction: column; gap: 3px; padding: 4px; text-align: left; }
  .tile img { width: 100%; height: auto; border-radius: 3px; }
  .tile.current { border-color: var(--accent); }
  .tile .name { font-size: 12px; }
  main { min-width: 0; min-height: 0; overflow: hidden; display: flex; flex-direction: column; }
  .view { flex: 1 1 0%; min-height: 0; position: relative; display: flex; align-items: center; justify-content: center; overflow: hidden; background: #000; }
  .view.zoom { display: block; cursor: grab; }
  .view.zoom.dragging { cursor: grabbing; }
  .photo { max-width: 100%; max-height: 100%; width: auto; height: auto; min-width: 0; min-height: 0; object-fit: contain; display: block; user-select: none; }
  .photo.zoomed { position: absolute; left: 0; top: 0; max-width: none; max-height: none; }
  .label { position: absolute; left: 10px; top: 8px; z-index: 2; background: rgba(0, 0, 0, 0.6); padding: 2px 8px; border-radius: 4px; }
  .notice { position: absolute; top: 8px; right: 10px; z-index: 2; max-width: 60%; background: #000b; padding: 4px 8px; border-radius: 4px; font-size: 12px; }
  .legend { position: absolute; bottom: 10px; left: 10px; z-index: 2; background: #000b; padding: 4px 8px; border-radius: 4px; font-size: 12px; display: flex; gap: 4px; align-items: center; }
  .badge.warn { background: var(--warn); color: #201800; }
  .badge.keep { background: var(--keep); color: #04170b; }
  .badge.claude { background: var(--accent); color: #061326; font-weight: 600; }
  .tile-badges { display: flex; gap: 4px; flex-wrap: wrap; }
  button.link { background: none; border: none; color: var(--accent); padding: 0; }
  @media (max-width: 900px) {
    .body, .body.no-panel { grid-template-columns: 1fr; grid-template-rows: auto minmax(0, 1fr) auto; }
    .body > :global(.panel) { max-height: 45vh; border-left: none; border-top: 1px solid var(--line); }
    .strip { flex-direction: row; overflow-x: auto; max-height: 140px; }
    .tile { width: 120px; }
  }
</style>
