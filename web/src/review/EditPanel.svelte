<script lang="ts">
  // The review page's side panel (ADR 0023): why the photo needs a look, a tab for each of the recipe's seven groups
  // with its values, who set them, the agent's verdict and Claude's changes, and the actions. The buttons stay in the
  // same places on every tab; one that does nothing there is disabled.
  import type { Edit } from "./api";
  import {
    BAND,
    TABS,
    agentProposal,
    claudeChange,
    claudeProposals,
    curvePath,
    factsOf,
    isoLine,
    keysOf,
    lensLines,
    lockState,
    markOf,
    reasonText,
    reasonsOf,
    setBy,
    suggested,
    tabOf,
    valueLines,
    type Group,
    type Nudge,
    type PanelActions,
  } from "./groups";

  let {
    edit,
    tab,
    scene,
    busy,
    zoom,
    message,
    act,
    onhide,
  }: {
    edit: Edit;
    tab: Group;
    scene: number | undefined;
    busy: boolean;
    zoom: boolean;
    message: string;
    act: PanelActions;
    onhide: () => void;
  } = $props();

  const CURVE_SIZE = 72;

  const t = $derived(tabOf(tab));
  const values = $derived(edit.params[tab] ?? {});
  const lines = $derived(valueLines(tab, values));
  const hasValues = $derived(keysOf(edit, tab).length > 0);
  const locks = $derived(lockState(edit, tab));
  const sources = $derived(setBy(edit, tab));
  const agent = $derived(agentProposal(edit, tab));
  const claude = $derived(claudeProposals(edit, tab));
  const suggestion = $derived(suggested(edit, tab));
  const reasons = $derived(reasonsOf(edit));
  const facts = $derived(factsOf(edit));
  const lens = $derived(lensLines(facts));
  const iso = $derived(isoLine(facts));
  const curve = $derived(
    tab === "tone" && Array.isArray(values.curve) ? curvePath(values.curve as [number, number][], CURVE_SIZE) : "",
  );
  const sceneDisabled = $derived(!t.scene || edit.scene === null || (!hasValues && !t.resettable));
  const meta = $derived(
    [scene !== undefined ? `scene ${scene}` : "", `look ${edit.look}`, `recipe v${edit.version}`]
      .filter(Boolean)
      .join(" · "),
  );
  // What `A` would do here: the agent's full value where routing held it back, or the agent's own value again where
  // the recipe has changed since (by Claude, a scene copy or the owner).
  const suggestionText = $derived.by(() => {
    if (!suggestion || !agent) return "";
    const value = valueLines(tab, suggestion).join(" · ");
    if (agent.band === "apply") return `The agent set ${value}; it has changed since.`;
    if (agent.band === "locked") return `The agent would set ${value}.`;
    return `The agent suggests ${value}.`;
  });
  const byLine = $derived(
    `set by ${sources.join(" · ")}${locks === "all" ? " · 🔒 locked" : locks === "some" ? " · partly locked" : ""}`,
  );

  // A clicked button hands the focus back, so the keys keep working and Enter does not press it again.
  function run(action: () => void) {
    return (event: MouseEvent) => {
      (event.currentTarget as HTMLElement).blur();
      action();
    };
  }

  function nudge(kind: Nudge, steps: number, shifted: number) {
    return (event: MouseEvent) => {
      (event.currentTarget as HTMLElement).blur();
      act.nudge(kind, event.shiftKey ? shifted : steps);
    };
  }
</script>

<aside class="panel" aria-label="Edits">
  <div class="head">
    <div class="name">
      <strong title={edit.name}>{edit.name}</strong>
      <button class="hide" onclick={onhide} title="Hide this panel; the Panel button in the top bar brings it back">
        Hide
      </button>
    </div>
    <div class="meta">{meta}</div>
    {#if reasons.length}
      <ul class="reasons" aria-label="Why it needs a look">
        {#each reasons as r, i (i)}
          <li>
            {#if r.group}
              {@const group = r.group}
              <button class="reason" class:here={group === tab} onclick={run(() => act.tab(group))} title={r.full}>
                <b>{tabOf(group).label}:</b> {r.text}
              </button>
            {:else}
              <span class="reason" title={r.full}>{r.text}</span>
            {/if}
          </li>
        {/each}
      </ul>
    {/if}
  </div>

  <div class="tabs" role="tablist" aria-label="Parameter groups">
    {#each TABS as item (item.id)}
      {@const mark = markOf(edit, item.id)}
      {@const byClaude = claudeProposals(edit, item.id).length > 0}
      <button
        role="tab"
        aria-selected={item.id === tab}
        class="tab"
        class:active={item.id === tab}
        class:wide={item.id === "white_balance"}
        title={[`${item.label} (${item.key})`, mark?.title, byClaude ? "changed by Claude" : ""]
          .filter(Boolean)
          .join("\n")}
        onclick={run(() => act.tab(item.id))}
      >
        {item.label}
        {#if mark || byClaude}
          <span class="marks">
            {#if byClaude}<span class="claude-mark">C</span>{/if}
            {#if mark}<span class="dot {mark.kind}"></span>{/if}
          </span>
        {/if}
      </button>
    {/each}
  </div>

  <div class="detail" role="tabpanel" aria-label={t.label}>
    {#if tab === "lens" && !lines.length}
      {#if lens.length}
        <div class="value">{lens[0]}</div>
        {#each lens.slice(1) as line (line)}<div class="more">{line}</div>{/each}
      {:else}
        <div class="value">no lens facts</div>
        <p class="note">Edit the folder again to record the lens the noise agent found.</p>
      {/if}
      <p class="note">
        No per-photo lens settings: the base profile{edit.base_profile ? ` ${edit.base_profile}` : ""} applies
        lensfun's corrections for the lens.
      </p>
    {:else}
      <div class="values">
        <div class="lines">
          {#each lines as line, i (i)}<div class:value={i === 0} class:more={i > 0}>{line}</div>{/each}
          {#if tab === "lens"}
            {#each lens as line (line)}<div class="more">{line}</div>{/each}
          {/if}
          {#if tab === "detail" && iso}<div class="more">{iso}</div>{/if}
        </div>
        {#if curve}
          <svg class="curve" viewBox="0 0 {CURVE_SIZE} {CURVE_SIZE}" aria-label="Tone curve">
            <line x1="0" y1={CURVE_SIZE} x2={CURVE_SIZE} y2="0" class="diagonal" />
            <path d={curve} />
          </svg>
        {/if}
      </div>
    {/if}

    {#if hasValues}
      <div class="by">{byLine}</div>
    {:else if tab !== "lens"}
      <div class="by">nothing set for this photo: the base profile's defaults</div>
    {/if}

    {#if agent}
      <div class="verdict">
        <span class="band band-{agent.band}">{BAND[agent.band]} · {Math.round(agent.confidence * 100)} %</span>
        <span class="muted">{agent.agent}</span>
      </div>
      <p class="why">{reasonText(agent.why)}</p>
      {#each agent.flags as flag, i (i)}<p class="flag">⚠ {flag}</p>{/each}
    {:else if tab === "tone"}
      <p class="note">No agent sets the tone: it comes from the look, and Claude's polish may change the contrast.</p>
    {:else if t.agent}
      <p class="note">The last edit run left no proposal for this group.</p>
    {/if}

    {#if suggestionText}
      <p class="suggest">{suggestionText} <kbd>A</kbd> applies it and locks it.</p>
    {/if}

    {#each claude as p (p.id ?? p.agent)}
      {@const change = claudeChange(p, tab)}
      <div class="claude">
        <div>
          <b>Claude</b>
          {change.asked ? `${change.asked} → ` : ""}{change.result} · {Math.round(p.confidence * 100)} %
        </div>
        <p class="why">{p.why}</p>
        {#each p.flags as flag, i (i)}<p class="flag">{flag}</p>{/each}
      </div>
    {/each}
  </div>

  <div class="controls">
    <div class="nudges">
      {#if t.nudge === "warmth"}
        <button onclick={nudge("warmth", -1, -5)} title="Cooler (,; < or Shift+click: 5×)"><kbd>,</kbd> cooler</button>
        <button onclick={nudge("warmth", 1, 5)} title="Warmer (.; > or Shift+click: 5×)"><kbd>.</kbd> warmer</button>
      {:else if t.nudge === "ev"}
        <button onclick={nudge("ev", -1, -3)} title="Darker ([; Shift+click: −0.45 EV)"><kbd>[</kbd> darker</button>
        <button onclick={nudge("ev", 1, 3)} title="Brighter (]; Shift+click: +0.45 EV)"><kbd>]</kbd> brighter</button>
      {:else if t.nudge === "rotate"}
        <button class="turn" onclick={nudge("rotate", -5, -5)} title="Turn 0.5° clockwise">↻ 0.5°</button>
        <button class="turn" onclick={nudge("rotate", -1, -5)} title={"Turn 0.1° clockwise ({; Shift+click: 0.5°)"}>
          <kbd>{"{"}</kbd> ↻
        </button>
        <button class="turn" onclick={nudge("rotate", 1, 5)} title={"Turn 0.1° counter-clockwise (}; Shift+click: 0.5°)"}>
          <kbd>{"}"}</kbd> ↺
        </button>
        <button class="turn" onclick={nudge("rotate", 5, 5)} title="Turn 0.5° counter-clockwise">↺ 0.5°</button>
      {:else}
        <p class="note">{t.note}</p>
      {/if}
    </div>
    <div class="grid">
      <button
        onclick={run(act.accept)}
        disabled={!suggestion}
        title={suggestion ? "Apply the agent's full suggested value and lock it" : "No suggestion left to apply here"}
      >
        <span>Apply suggestion</span><kbd>A</kbd>
      </button>
      <button
        onclick={run(act.reset)}
        disabled={!t.resettable}
        title={t.resettable ? `${t.label} back to as shot, locked` : `${t.label} has no as-shot values to go back to`}
      >
        <span>Reset to as shot</span><kbd>R</kbd>
      </button>
      <button
        onclick={run(act.lock)}
        disabled={!hasValues}
        title={hasValues ? "Locked values stay when the agents run again" : "Nothing set to lock"}
      >
        <span>{locks === "all" ? "Unlock" : "Lock"}</span><kbd>L</kbd>
      </button>
      <button
        onclick={run(act.scene)}
        disabled={sceneDisabled}
        title={sceneDisabled ? "Nothing to give to the scene here" : `Give this photo's ${t.label.toLowerCase()} to its scene`}
      >
        <span>Apply to scene</span><kbd>S</kbd>
      </button>
    </div>
  </div>

  <div class="controls">
    <div class="grid">
      <button onclick={run(act.zoom)}><span>{zoom ? "Fit photo" : "Zoom in"}</span><kbd>Z</kbd></button>
      <button onclick={run(act.lab)}><span>Look lab</span><kbd>G</kbd></button>
      <button onclick={run(act.rawtherapee)} title="Write the managed sidecar and open the raw file in RawTherapee">
        <span>RawTherapee</span><kbd>E</kbd>
      </button>
      <button onclick={run(act.undo)} disabled={busy || !edit.can_undo} title="Restore the previous recipe version">
        <span>Undo</span><kbd>Ctrl+Z</kbd>
      </button>
    </div>
    <button class="primary seen" onclick={run(act.seen)}>
      <span>{edit.reviewed ? "Not seen yet" : "Seen, next"}</span><kbd>Space</kbd>
    </button>
    {#if message}<p class="message">{message}</p>{/if}
  </div>
</aside>

<style>
  .panel {
    min-height: 0; display: flex; flex-direction: column; overflow: hidden; border-left: 1px solid var(--line);
    background: var(--panel);
  }
  .head { flex: none; padding: 8px 10px 6px; display: flex; flex-direction: column; gap: 2px; }
  .name { display: flex; align-items: center; gap: 8px; }
  .name strong { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .hide { padding: 2px 8px; font-size: 12px; }
  .meta { color: var(--muted); font-size: 12px; }
  .reasons { list-style: none; margin: 4px 0 0; padding: 0; display: flex; flex-direction: column; gap: 1px; max-height: 92px; overflow-y: auto; }
  .reason {
    display: block; width: 100%; padding: 2px 6px; border: 1px solid transparent; border-radius: 4px; background: none;
    color: var(--warn); font-size: 12px; text-align: left; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  button.reason:hover, button.reason.here { border-color: transparent; background: rgba(227, 179, 65, 0.12); }
  .reason b { font-weight: 600; }
  .tabs {
    flex: none; display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 4px; padding: 6px 10px 8px;
    border-bottom: 1px solid var(--line);
  }
  .tab { position: relative; padding: 5px 2px; font-size: 12px; background: var(--bg); white-space: nowrap; overflow: hidden; }
  .tab.wide { grid-column: span 2; }
  .tab.active { border-color: var(--accent); background: #24324a; font-weight: 600; }
  .marks { position: absolute; top: 2px; right: 3px; display: flex; gap: 2px; align-items: center; }
  .dot { width: 7px; height: 7px; border-radius: 50%; }
  .dot.yours, .dot.locked { background: var(--accent); }
  .dot.unsure { background: var(--reject); }
  .dot.halfway, .dot.flag { background: var(--warn); }
  .claude-mark { font-size: 9px; font-weight: 700; line-height: 1; color: var(--accent); }
  .detail { flex: 1 1 auto; min-height: 0; overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 6px; }
  .values { display: flex; gap: 10px; align-items: flex-start; }
  .lines { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .value { font-size: 16px; font-weight: 600; }
  .more { font-size: 13px; }
  .curve { flex: none; width: 72px; height: 72px; border: 1px solid var(--line); border-radius: 4px; background: var(--bg); }
  .curve path { fill: none; stroke: var(--text); stroke-width: 1.5; }
  .curve .diagonal { stroke: var(--line); stroke-width: 1; }
  .by { color: var(--muted); font-size: 12px; }
  .verdict { display: flex; align-items: center; gap: 8px; font-size: 12px; margin-top: 4px; }
  .band { padding: 1px 6px; border-radius: 4px; border: 1px solid var(--line); border-left-width: 4px; background: var(--bg); font-weight: 600; }
  .band-apply { border-left-color: var(--keep); }
  .band-conservative { border-left-color: var(--warn); }
  .band-as_shot { border-left-color: var(--reject); }
  .band-locked { border-left-color: var(--accent); }
  .band-abstained { border-left-color: var(--muted); }
  .why, .note, .flag, .suggest, .message { margin: 0; font-size: 12px; line-height: 1.4; }
  .why, .note, .message { color: var(--muted); }
  .flag { color: var(--warn); }
  .suggest { padding: 5px 7px; border: 1px solid var(--accent); border-radius: 6px; }
  .claude {
    padding: 5px 8px; border: 1px solid var(--line); border-left: 4px solid var(--accent); border-radius: 6px;
    background: rgba(106, 162, 255, 0.08); font-size: 13px; display: flex; flex-direction: column; gap: 2px;
  }
  .controls { flex: none; padding: 8px 10px; border-top: 1px solid var(--line); display: flex; flex-direction: column; gap: 6px; }
  .nudges { display: flex; gap: 6px; min-height: 31px; }
  .nudges button { flex: 1; background: var(--bg); }
  .nudges .turn { padding: 5px 4px; font-size: 12px; }
  .nudges .note { align-self: center; }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 5px; }
  .grid button, .seen {
    display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 5px 8px; font-size: 13px;
    text-align: left; white-space: nowrap;
  }
  .grid button { background: var(--bg); }
  .seen kbd { background: transparent; color: inherit; border-color: rgba(0, 0, 0, 0.35); }
  /* Under the photo on a narrow screen: the whole panel scrolls, so the tab's text is not squeezed. */
  @media (max-width: 900px) {
    .panel { overflow-y: auto; }
    .detail { flex: none; overflow: visible; }
  }
</style>
