<script lang="ts">
  // Dedicated Taste page (/taste.html, plan §6.6): what the app learned and is ready to change once the owner agrees
  // (ADR 0028), edit taste.md, quick "tell the app" notes, approve/edit/dismiss Claude's taste proposals, manage
  // trust-dial switches & personal model versions, and inspect agreement + Claude runs.
  import { onMount } from "svelte";
  import { localDate } from "../lib/dates";
  import { subscribeJobs, type JobEvent } from "../lib/events";
  import { tasteApi, type LearnedDecision, type LearnedItem, type TasteData, type TasteProposal } from "./api";

  const KINDS = ["technical", "duplicates", "eyes", "expression", "composition"] as const;
  const ANSWERS: Record<string, string> = { accepted: "accepted", later: "not now", never: "never" };

  let data = $state<TasteData | null>(null);
  let loading = $state(true);
  let notesDraft = $state("");
  let quickNote = $state("");
  let quickSection = $state("Culling");
  let edits = $state<Record<number, string>>({});
  let busy = $state(false);
  let jobs = $state<JobEvent[]>([]);
  let message = $state("");
  let error = $state("");

  const dirty = $derived(data !== null && notesDraft !== data.notes);
  const pending = $derived((data?.proposals ?? []).filter((p) => p.status === "pending"));
  const decided = $derived((data?.proposals ?? []).filter((p) => p.status !== "pending").slice(0, 12));
  const activeJob = $derived(jobs.find((j) => j.state === "running" || j.state === "queued") ?? null);

  async function load() {
    loading = true;
    try {
      const fresh = await tasteApi.get();
      data = fresh;
      notesDraft = fresh.notes;
      const map: Record<number, string> = {};
      for (const p of fresh.proposals) map[p.id] = p.text;
      edits = map;
      error = "";
    } catch (e) {
      error = (e as Error).message;
    } finally {
      loading = false;
    }
  }

  async function run<T>(fn: () => Promise<T>, ok: (r: T) => void) {
    busy = true;
    error = "";
    try {
      const r = await fn();
      ok(r);
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }

  function addQuickNote(event: SubmitEvent) {
    event.preventDefault();
    if (!quickNote.trim()) return;
    const text = quickNote.trim();
    run(
      () => tasteApi.appendNote(text, quickSection || undefined),
      (res) => {
        if (data) data.notes = res.notes;
        notesDraft = res.notes;
        quickNote = "";
        message = "Added to taste.md.";
      },
    );
  }

  function saveNotes() {
    run(
      () => tasteApi.saveNotes(notesDraft),
      (res) => {
        if (data) data.notes = res.notes;
        notesDraft = res.notes;
        message = "Saved taste.md.";
      },
    );
  }

  function decide(p: TasteProposal, action: "approve" | "dismiss") {
    const edited = edits[p.id] ?? p.text;
    run(
      () => tasteApi.decideProposal(p.id, action, action === "approve" ? edited : undefined),
      async () => {
        message = action === "approve" ? "Approved and added to taste.md." : "Proposal dismissed.";
        await load();
      },
    );
  }

  function answer(item: LearnedItem, decision: LearnedDecision) {
    run(
      () => tasteApi.decideLearned(item.id, decision),
      async (res) => {
        message = {
          accept: `Done: ${item.action.charAt(0).toLowerCase()}${item.action.slice(1)}.`,
          later: "Not now: the app asks again once it has learned more.",
          never: "The app won't ask about this again.",
          off: "Turned off: future edits leave it out, and the app asks again once it has learned more.",
          again: res.item.state === "ready" ? "It's waiting for your answer again." : "That no longer holds, so there is nothing to ask.",
        }[decision];
        await load();
      },
    );
  }

  function toggleTrust(kind: string, current: string) {
    const next = current === "automatic" ? "suggest" : "automatic";
    run(
      () => tasteApi.setTrust(kind, next),
      async () => {
        message = `${kind} is now on ${next}.`;
        await load();
      },
    );
  }

  function activateModel(id: number) {
    run(
      () => tasteApi.activateModel(id),
      async () => {
        message = `Activated personal model #${id}.`;
        await load();
      },
    );
  }

  function draftForFolder(folderId: number, name: string) {
    run(
      () => tasteApi.draftTaste(folderId),
      () => {
        message = `Drafting taste proposals from ${name} in the background…`;
      },
    );
  }

  function usageNote(r: { error: string | null; rate_limits: Record<string, unknown>[] }): string {
    if (r.error) return r.error;
    const windows = (key: "five_hour" | "seven_day") =>
      r.rate_limits
        .map((ev) => {
          const info = ev.rate_limit_info as Record<string, unknown> | undefined;
          const uw = info?.unifiedWindows as Record<string, { utilization?: number }> | undefined;
          const u = uw?.[key]?.utilization;
          return typeof u === "number" ? Math.round(u * 100) : null;
        })
        .filter((v): v is number => v !== null);
    const h5 = windows("five_hour");
    const d7 = windows("seven_day");
    const parts: string[] = [];
    if (h5.length) parts.push(`5h: ${h5[0]}% → ${h5[h5.length - 1]}%`);
    if (d7.length) parts.push(`7d: ${d7[0]}% → ${d7[d7.length - 1]}%`);
    if (parts.length) return parts.join(" · ");
    return r.rate_limits.length ? `${r.rate_limits.length} rate-limit event(s)` : "";
  }

  onMount(() => {
    load();
    let hadActive = false;
    const stopEvents = subscribeJobs({
      onJobs: (list) => {
        jobs = list;
        const active = list.some((j) => j.kind === "claude_taste" && (j.state === "running" || j.state === "queued"));
        if (hadActive && !active) {
          const last = list.filter((j) => j.kind === "claude_taste").at(-1);
          if (last) message = last.message;
          load();
        }
        hadActive = active;
      },
    });
    return () => stopEvents();
  });
</script>

<div class="page">
  <header>
    <a class="home" href="/" title="Back to folders">Raw Image Editor</a>
    <span class="sep">›</span>
    <h1>Taste &amp; Claude</h1>
    <span class="grow"></span>
    {#if activeJob}
      <span class="job">{activeJob.kind}: {activeJob.step || "queued"} {activeJob.total ? `${activeJob.done}/${activeJob.total}` : ""}</span>
    {/if}
    <a class="nav-link" href="/">Folders</a>
    {#if data}
      <span class="muted">Claude: {data.claude.enabled ? (data.claude.model || "default model") : "off in config"}</span>
    {/if}
  </header>

  {#if loading || busy}
    <div class="loading-bar" role="progressbar" aria-label="Loading"></div>
  {:else if activeJob}
    <div class="loading-bar" class:determinate={activeJob.total > 0} role="progressbar" aria-label="Background job">
      {#if activeJob.total > 0}
        <div class="fill" style:width={`${Math.min(100, Math.round((activeJob.done / activeJob.total) * 100))}%`}></div>
      {/if}
    </div>
  {/if}

  {#if error}<div class="error">{error}</div>{/if}
  {#if message}<div class="banner">{message}</div>{/if}

  {#if !data && loading}
    <p class="loading-state muted">Loading taste notes, trust dial, and folder history…</p>
  {:else if data}
    <main>
      <section class="card" class:waiting={data.learning.ready.length > 0}>
        <h2>Ready for you ({data.learning.ready.length})</h2>
        <p class="muted">The app learns from your culling and your edits as you go. When it has learned enough to change something, it asks here, and nothing changes until you say so.</p>
        {#if data.learning.ready.length}
          <ul class="learned">
            {#each data.learning.ready as item (item.id)}
              <li>
                <span>{item.title}</span>
                <div class="row">
                  <button class="primary" disabled={busy} onclick={() => answer(item, "accept")}>{item.action}</button>
                  <button disabled={busy} onclick={() => answer(item, "later")} title="Ask again once the app has learned more">Not now</button>
                  <button disabled={busy} onclick={() => answer(item, "never")} title="Don't ask about this again">Never</button>
                </div>
              </li>
            {/each}
          </ul>
        {:else}
          <p>Nothing to decide right now.</p>
        {/if}
        {#if data.learning.in_use.length}
          <h3>In use in your edits</h3>
          <ul class="learned">
            {#each data.learning.in_use as item (item.id)}
              <li>
                <div class="row">
                  <span class="grow">{item.action}</span>
                  <button disabled={busy} onclick={() => answer(item, "off")} title="Future edits leave this out">Turn off</button>
                </div>
              </li>
            {/each}
          </ul>
        {/if}
        {#if data.learning.learning.length}
          <details class="history">
            <summary class="muted">Still learning ({data.learning.learning.length})</summary>
            <ul>
              {#each data.learning.learning as text (text)}
                <li class="muted">{text}</li>
              {/each}
            </ul>
          </details>
        {/if}
        {#if data.learning.decided.length}
          <details class="history">
            <summary class="muted">Your answers ({data.learning.decided.length})</summary>
            <ul>
              {#each data.learning.decided as item (item.id)}
                <li class="muted">
                  <span class="badge">{ANSWERS[item.state] ?? item.state}</span> {item.title}
                  {#if item.state === "later" || item.state === "never"}
                    <button class="small" disabled={busy} onclick={() => answer(item, "again")}>Ask me now</button>
                  {/if}
                </li>
              {/each}
            </ul>
          </details>
        {/if}
      </section>

      <section class="card">
        <h2>Tell the app</h2>
        <p class="muted">Add a plain-language preference directly to <code>{data.path}</code>. Claude reads these notes in culling and editing passes.</p>
        <form class="quick" onsubmit={addQuickNote}>
          <select bind:value={quickSection} aria-label="Section">
            <option value="Culling">Culling</option>
            <option value="Editing">Editing</option>
            <option value="">General</option>
          </select>
          <input type="text" bind:value={quickNote} placeholder="e.g. Keep candid laughs even when eyes are half-closed" />
          <button class="primary" disabled={busy || !quickNote.trim()}>Add note</button>
        </form>
      </section>

      <section class="card">
        <h2>Pending Claude proposals ({pending.length})</h2>
        {#if pending.length}
          <ul class="proposals">
            {#each pending as p (p.id)}
              <li>
                <input type="text" bind:value={edits[p.id]} aria-label="Edit proposal text" />
                {#if p.examples.length}
                  <div class="muted examples">Examples: {p.examples.join(", ")}</div>
                {/if}
                <div class="row">
                  <button class="primary" disabled={busy} onclick={() => decide(p, "approve")}>Approve into taste.md</button>
                  <button disabled={busy} onclick={() => decide(p, "dismiss")}>Dismiss</button>
                </div>
              </li>
            {/each}
          </ul>
        {:else}
          <p class="muted">No pending proposals. Click "Draft taste notes" on a culled folder below to review disagreements with Claude.</p>
        {/if}
        {#if decided.length}
          <details class="history">
            <summary class="muted">Recent decisions ({decided.length})</summary>
            <ul>
              {#each decided as p (p.id)}
                <li class="muted"><span class="badge">{p.status}</span> {p.text}</li>
              {/each}
            </ul>
          </details>
        {/if}
      </section>

      <section class="card">
        <div class="head-row">
          <h2>Taste notes (<code>{data.path}</code>)</h2>
          <button class="primary" disabled={busy || !dirty} onclick={saveNotes}>
            {dirty ? "Save changes" : "Saved"}
          </button>
        </div>
        <textarea bind:value={notesDraft} rows="10" placeholder="# Taste notes&#10;&#10;## Culling&#10;- ...&#10;&#10;## Editing&#10;- ..."></textarea>
      </section>

      <section class="card">
        <h2>Trust dial &amp; personal culling model</h2>
        <p class="muted">A kind of decision that agrees with you well enough shows under Ready for you; you can also switch any kind here.</p>
        <div class="trust-grid">
          {#each KINDS as kind (kind)}
            {@const mode = data.trust.modes[kind] ?? "suggest"}
            <div class="trust-item">
              <div>
                <strong>{kind}</strong>
                <div class="muted">{mode === "automatic" ? "Auto-reject / Auto-keep enabled" : "Suggestions only (Your call)"}</div>
              </div>
              <button class:on={mode === "automatic"} disabled={busy} onclick={() => toggleTrust(kind, mode)}>
                {mode}
              </button>
            </div>
          {/each}
        </div>
        {#if data.trust.models.length}
          <h3>Personal model versions</h3>
          <table>
            <thead><tr><th>Version</th><th>Trained</th><th>Photos</th><th>Agreement</th><th>Baseline</th><th>Status</th><th></th></tr></thead>
            <tbody>
              {#each data.trust.models as m (m.id)}
                <tr>
                  <td>#{m.id}</td>
                  <td>{localDate(m.created_at)}</td>
                  <td>{m.n_train}</td>
                  <td>{m.agreement !== null ? `${Math.round(m.agreement * 100)}%` : "—"}</td>
                  <td>{m.baseline !== null ? `${Math.round(m.baseline * 100)}%` : "—"}</td>
                  <td>{#if m.active}<span class="badge keep">active</span>{:else}<span class="muted">saved</span>{/if}</td>
                  <td>{#if !m.active}<button disabled={busy} onclick={() => activateModel(m.id)}>Rollback / activate</button>{/if}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        {/if}
      </section>

      <section class="card">
        <h2>Agreement by folder</h2>
        <table>
          <thead><tr><th>Folder</th><th>Culled</th><th>Automatic</th><th>Owner changed</th><th>Time</th><th>Edit overrides (Claude vs local)</th><th></th></tr></thead>
          <tbody>
            {#each data.folders as f (f.id)}
              <tr>
                <td><a href={`/#folder=${f.id}`}>{f.name}</a></td>
                <td>{f.culled_at ? localDate(f.culled_at) : "open"}</td>
                <td>{f.metrics ? `${Math.round(f.metrics.share_automatic * 100)}%` : "—"}</td>
                <td>{f.metrics ? `${Math.round(f.metrics.change_rate * 100)}%` : "—"}</td>
                <td>{f.metrics ? `${f.metrics.minutes} min` : "—"}</td>
                <td>
                  {#if f.ab.edited}
                    Claude: {f.ab.override_rate_claude !== null ? `${Math.round(f.ab.override_rate_claude * 100)}% (${f.ab.claude_adjusted})` : "—"} ·
                    Local: {f.ab.override_rate_local !== null ? `${Math.round(f.ab.override_rate_local * 100)}% (${f.ab.local_only})` : "—"}
                  {:else}
                    —
                  {/if}
                </td>
                <td>
                  <button
                    disabled={busy || !data.claude.enabled || !f.claude}
                    onclick={() => draftForFolder(f.id, f.name)}
                    title="Ask Claude to draft taste.md proposals from disagreements in this folder"
                  >Draft taste notes</button>
                </td>
              </tr>
            {:else}
              <tr><td colspan="7" class="muted">No opened folders yet.</td></tr>
            {/each}
          </tbody>
        </table>
      </section>

      <section class="card">
        <h2>Recent Claude runs</h2>
        <table>
          <thead><tr><th>Run</th><th>Pass</th><th>State</th><th>Items</th><th>Cached</th><th>Model</th><th>API-equiv cost</th><th>Notes</th></tr></thead>
          <tbody>
            {#each data.runs as r (r.id)}
              <tr>
                <td>#{r.id}</td>
                <td>{r.kind} <span class="muted">{r.prompt_version}</span></td>
                <td><span class="badge state-{r.state}">{r.state}</span></td>
                <td>{r.items_done}/{r.items_total}</td>
                <td>{r.cached_hits}</td>
                <td>{r.model ?? "—"}</td>
                <td>{r.cost_usd ? `$${r.cost_usd.toFixed(3)}` : "—"}</td>
                <td class="muted">{usageNote(r)}</td>
              </tr>
            {:else}
              <tr><td colspan="8" class="muted">No Claude passes run yet.</td></tr>
            {/each}
          </tbody>
        </table>
      </section>
    </main>
  {/if}
</div>

<style>
  .page { height: 100%; display: flex; flex-direction: column; overflow: hidden; }
  header { flex: none; display: flex; align-items: center; gap: 10px; padding: 8px 14px; border-bottom: 1px solid var(--line); background: var(--panel); }
  header h1 { font-size: 16px; margin: 0; }
  .home { color: var(--text); text-decoration: none; font-weight: 700; }
  .nav-link { color: var(--accent); text-decoration: none; font-size: 13px; }
  .sep { color: var(--muted); }
  .grow { flex: 1; }
  .error { flex: none; padding: 8px 14px; color: var(--reject); border-bottom: 1px solid var(--line); }
  .banner { flex: none; padding: 8px 14px; color: var(--keep); border-bottom: 1px solid var(--line); background: var(--panel); }
  .job { color: var(--warn); font-size: 12px; }
  .loading-state { padding: 40px 20px; text-align: center; }
  main { flex: 1; overflow: auto; padding: 16px 20px; display: flex; flex-direction: column; gap: 16px; max-width: 1120px; width: 100%; margin: 0 auto; }
  .card { background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 14px 16px; display: flex; flex-direction: column; gap: 10px; }
  h2 { font-size: 15px; margin: 0; }
  h3 { font-size: 13px; margin: 8px 0 0; color: var(--muted); }
  .head-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
  .quick { display: flex; gap: 8px; flex-wrap: wrap; }
  .quick input { flex: 1; min-width: 240px; }
  textarea { width: 100%; font: 13px/1.5 ui-monospace, monospace; background: var(--bg); color: var(--text); border: 1px solid var(--line); border-radius: 6px; padding: 10px; resize: vertical; }
  .proposals { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; }
  .proposals li { display: flex; flex-direction: column; gap: 6px; padding: 10px; border: 1px solid var(--line); border-radius: 6px; background: var(--bg); }
  .proposals input { width: 100%; }
  .examples { font-size: 12px; }
  .row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .history ul { margin: 6px 0 0; padding-left: 18px; }
  .card.waiting { border-color: var(--accent); }
  .learned { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; }
  .learned li { display: flex; flex-direction: column; gap: 8px; padding: 10px; border: 1px solid var(--line); border-radius: 6px; background: var(--bg); }
  .history li { margin: 4px 0; }
  button.small { font-size: 12px; padding: 1px 8px; margin-left: 6px; }
  .trust-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 8px; }
  .trust-item { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 8px 10px; border: 1px solid var(--line); border-radius: 6px; background: var(--bg); }
  button.on { border-color: var(--keep); color: var(--keep); }
  table { border-collapse: collapse; width: 100%; font-size: 13px; }
  th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--line); }
  th { color: var(--muted); font-weight: 500; }
  .badge.keep, .badge.state-done { background: var(--keep); color: #04170b; }
  .badge.state-paused { background: var(--warn); color: #201800; }
  .badge.state-failed { background: var(--reject); color: #1d0505; }
</style>
