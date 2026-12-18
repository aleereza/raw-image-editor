<script lang="ts">
  import type { Photo } from "../lib/api";
  import { eyeColour } from "../lib/focus";
  import { ui } from "../lib/state.svelte";

  let { photo }: { photo: Photo } = $props();
  const score = $derived(photo.focus.eye_score);
  const pending = $derived(photo.focus.eye_scores == null && ui.jobs.some(
    (job) => job.kind === "open" && job.folder_id === ui.folderId && job.state === "running",
  ));
  const title = $derived(
    score != null ? "Sharpest measured iris border out of 100 · E shows each eye"
      : pending ? "Analysing eyes…"
      : photo.focus.eye_scores == null ? "Open the folder again to measure eye focus"
      : photo.focus.eye_scores.length ? "No clear iris-to-white border to measure" : "No eyes detected",
  );
</script>

<span class="eye-score" {title}>
  Eyes in focus <strong style:color={eyeColour(score)}>{score ?? (pending ? "…" : "—")}</strong>
</span>

<style>
  .eye-score {
    display: inline-flex; justify-content: center; align-items: baseline; gap: 6px;
    font-size: 12px; color: #c2c2cb; line-height: 22px; white-space: nowrap;
  }
  strong { font-size: 13px; font-variant-numeric: tabular-nums; }
</style>
