<script lang="ts">
  import { urls, type Analysis, type Face, type Photo } from "../lib/api";
  import { analysisFor, burstOf, markOf, markText, ui } from "../lib/state.svelte";
  import { eyeColour } from "../lib/focus";
  import FocusMap from "./FocusMap.svelte";
  import EyeMap from "./EyeMap.svelte";
  import EyeScore from "./EyeScore.svelte";
  import Mark from "./Mark.svelte";

  let { photo, onselect, onopen }: { photo: Photo; onselect: (id: number) => void; onopen: (p: Photo) => void } = $props();

  const frames = $derived(burstOf(photo, ui.photos));
  let analyses = $state.raw<Record<number, Analysis>>({});
  let shots = $state<Record<number, HTMLImageElement>>({});
  let compare: HTMLDivElement;

  // Keep long bursts in one row. Follow keyboard selection horizontally without losing the person being checked.
  $effect(() => {
    const frame = shots[photo.id]?.closest("button");
    if (!frame) return;
    const left = frame.offsetLeft;
    const right = left + frame.offsetWidth;
    if (left < compare.scrollLeft) compare.scrollLeft = left;
    else if (right > compare.scrollLeft + compare.clientWidth) compare.scrollLeft = right - compare.clientWidth;
  });

  // A double-click opens a frame in the loupe only when both clicks land in compare, so a stray click arriving right
  // after opening compare from the grid cannot open or select whichever frame happens to be under the pointer.
  let armed: number | null = null;
  function click(event: MouseEvent, frame: Photo) {
    if (event.detail > 1 && armed !== frame.id) return;
    armed = frame.id;
    onselect(frame.id);
  }

  $effect(() => {
    let stale = false;
    for (const frame of frames) {
      analysisFor(frame).then((a) => {
        if (!stale && analyses[frame.id] !== a) analyses = { ...analyses, [frame.id]: a };
      });
    }
    return () => { stale = true; };
  });

  // One row per face track the landmarker read, one column per frame. The people the burst's ranking counts come
  // first; faces seen in only one frame, or small in the background, fold away under "Other faces" (ADR 0014). A
  // folder grouped before ADR 0014 lists no people, and then every track gets a row, as before.
  const faceTracks = $derived.by(() => {
    const ids = new Set<number>();
    for (const frame of frames) for (const face of analyses[frame.id]?.faces ?? []) if (face.track !== null && face.blink !== null) ids.add(face.track);
    return [...ids].sort((a, b) => a - b);
  });
  const personTracks = $derived.by(() => {
    const listed = frames.map((frame) => analyses[frame.id]?.burst.person_tracks).find((tracks) => Array.isArray(tracks));
    return listed ? faceTracks.filter((track) => listed.includes(track)) : faceTracks;
  });
  const otherTracks = $derived(faceTracks.filter((track) => !personTracks.includes(track)));

  function faceOf(frame: Photo, track: number): Face | undefined {
    return analyses[frame.id]?.faces.find((f) => f.track === track);
  }

  function eyes(face: Face): { text: string; cls: string } {
    if (face.blink === null) return { text: "?", cls: "" };
    return face.blink >= 0.5 ? { text: "eyes closed?", cls: "warn" } : { text: "eyes open", cls: "keep" };
  }

  // The cached crop is 1.5 times the face. Zoom to fill 90% of the square, easing off where the photo
  // edge leaves too little padding to trim safely.
  function faceZoom(frame: Photo, face: Face): number {
    if (face.cut_off) return 1;
    if (!frame.w || !frame.h) return 1.35;
    const [x, y, w, h] = face.box;
    const side = 1.5 * Math.max(w * frame.w, h * frame.h);
    const margin = Math.min(x * frame.w, (1 - x - w) * frame.w, y * frame.h, (1 - y - h) * frame.h);
    return side / Math.max(side / 1.35, side - 2 * margin);
  }

  const claudeSummary = $derived(frames.find((f) => f.burst.claude)?.burst.claude ?? null);
</script>

<div class="compare" bind:this={compare} style:--cols={frames.length}>
  {#if claudeSummary}
    <div class="claude-banner">
      <span class="badge claude">★ Claude suggests #{claudeSummary.best}</span>
      <span>{claudeSummary.reason}</span>
      <span class="muted">(<kbd>A</kbd> accepts)</span>
    </div>
  {/if}
  <div class="frames">
    {#each frames as frame (frame.id)}
      {@const mark = markOf(frame)}
      <button
        class="frame"
        class:active={frame.id === photo.id}
        onclick={(event) => click(event, frame)}
        ondblclick={() => armed === frame.id && onopen(frame)}
      >
        <div class="shot">
          <img bind:this={shots[frame.id]} src={urls.screen(frame)} alt={frame.name} />
          {#if ui.overlay === "heat" && shots[frame.id] && analyses[frame.id]}
            <FocusMap image={shots[frame.id]} analysis={analyses[frame.id]} />
          {:else if ui.overlay === "eyes" && shots[frame.id] && frame.focus.eye_scores?.length}
            <EyeMap image={shots[frame.id]} eyes={frame.focus.eye_scores} />
          {/if}
          <span class="corner"><Mark {mark} size={20} /></span>
        </div>
        <EyeScore photo={frame} />
        <div class="label">
          <b>#{frame.burst.position}</b>
          <span class="said">{markText(mark)}</span>
          {#if frame.burst.claude?.is_best}<span class="badge claude" title={frame.burst.claude.reason}>★ Claude</span>{/if}
          {#if frame.burst.claude?.reject}<span class="badge warn" title={frame.burst.claude.reason}>Claude: reject</span>{/if}
          {#if frame.burst.rank === 1}<span class="badge" title="the local ranking's pick">★ best</span>{/if}
          {#if frame.focus.verdict}<span class="badge">{frame.focus.verdict}</span>{/if}
          {#if frame.closed}<span class="badge warn">{frame.closed} blinking</span>{/if}
        </div>
        {#if frame.burst.issues.length}<div class="issues muted">{frame.burst.issues.join(", ")}</div>{/if}
      </button>
    {/each}
  </div>
  {#snippet strip(track: number, who: string)}
    <div class="strip">
      <div class="who muted">{who}</div>
      {#each frames as frame (frame.id)}
        {@const face = faceOf(frame, track)}
        <div class="cell" class:active={frame.id === photo.id}>
          {#if face}
            {@const measured = frame.focus.eye_scores?.filter((eye) => eye.face === face.idx).sort((a, b) => a.x - b.x)}
            <div class="portrait">
              <img src={urls.face(frame.id, face.idx, frame.v)} alt="face, frame {frame.burst.position}" loading="lazy" style:scale={faceZoom(frame, face)} />
            </div>
            <div class="face-badges">
              <span class="badge {eyes(face).cls}">{eyes(face).text}</span>
              {#if face.smile !== null}<span class="badge">smile {Math.round(face.smile * 100)}%</span>{/if}
              {#if measured?.length}
                <span class="badge eye-pair" title="Eye focus from left to right, out of 100">
                  Focus
                  {#each measured as eye}
                    <b style:color={eyeColour(eye.score)}>{eye.score ?? "—"}</b>
                  {/each}
                </span>
              {:else if face.sharpness !== null}
                <span class="badge" title="blur at the eyes (lower is sharper)">blur {face.sharpness.toFixed(2)}</span>
              {/if}
            </div>
          {:else}
            <span class="muted">not found</span>
          {/if}
        </div>
      {/each}
    </div>
  {/snippet}
  {#if faceTracks.length}
    <div class="strips">
      {#each personTracks as track, row (track)}
        {@render strip(track, `person ${row + 1}`)}
      {/each}
      {#if otherTracks.length}
        <details class="others">
          <summary class="muted">Other faces ({otherTracks.length}): seen in one frame only, or small in the background</summary>
          {#each otherTracks as track (track)}
            {@render strip(track, "other face")}
          {/each}
        </details>
      {/if}
    </div>
  {/if}
  <p class="hint muted">
    <kbd>←</kbd><kbd>→</kbd> frame, then on past the burst · <kbd>↑</kbd><kbd>↓</kbd> photo or burst · <kbd>N</kbd> next to decide · <kbd>G</kbd> keep
    it and reject the open frames · <kbd>F</kbd> reject · <kbd>U</kbd> clear · <kbd>M</kbd> focus maps · <kbd>E</kbd> eye focus · <kbd>C</kbd> or double-click: this frame in the loupe · <kbd>Esc</kbd> back to the grid
  </p>
</div>

<style>
  .compare { position: relative; height: 100%; overflow: auto; padding: 8px; --gap: 8px; }
  .frames, .strips { min-width: calc(var(--cols) * (160px + var(--gap)) - var(--gap)); }
  .frames, .strip { display: grid; grid-template-columns: repeat(var(--cols), minmax(0, 1fr)); gap: var(--gap); }
  .strip { margin-top: 8px; row-gap: 4px; }
  .frame { display: flex; flex-direction: column; padding: 0; background: #000; border: 2px solid transparent; border-radius: 6px; overflow: hidden; text-align: left; }
  .frame.active, .cell.active { border-color: var(--accent); }
  .shot { position: relative; display: flex; align-items: center; justify-content: center; width: 100%; aspect-ratio: 3 / 2; min-height: 0; }
  .compare:has(.strips) .shot { max-height: 43vh; }
  .shot img { max-width: 100%; max-height: 100%; }
  .corner { position: absolute; top: 6px; left: 6px; display: flex; pointer-events: none; }
  .label { display: flex; gap: 4px; align-items: center; flex-wrap: wrap; padding: 4px 6px; }
  .said { color: var(--muted); font-size: 12px; margin-right: 2px; }
  .issues { padding: 0 6px 6px; font-size: 12px; }
  .who { grid-column: 1 / -1; font-size: 12px; position: sticky; left: 8px; justify-self: start; }
  .cell { border: 2px solid transparent; border-radius: 6px; background: #000; min-height: 120px; display: flex; flex-direction: column; align-items: center; overflow: hidden; }
  .cell > .muted { margin: auto; }
  .portrait { width: min(100%, clamp(220px, 30vh, 360px)); aspect-ratio: 1; overflow: hidden; }
  .portrait img { width: 100%; height: 100%; object-fit: contain; display: block; }
  .face-badges { padding: 4px; display: flex; justify-content: center; gap: 3px; flex-wrap: wrap; }
  .eye-pair { display: inline-flex; gap: 5px; font-variant-numeric: tabular-nums; }
  .others { margin-top: 10px; }
  .others summary { cursor: pointer; font-size: 12px; }
  .hint { margin-top: 10px; }
  .claude-banner { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 6px 10px; margin-bottom: 8px; border: 1px solid var(--accent); border-radius: 6px; background: var(--panel); font-size: 13px; }
  .badge.claude { background: var(--accent); color: #061326; font-weight: 600; }
</style>
