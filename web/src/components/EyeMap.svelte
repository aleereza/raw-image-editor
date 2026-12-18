<script lang="ts">
  import type { Eye } from "../lib/api";
  import { eyeColour } from "../lib/focus";

  let { image, eyes, offset = null }: {
    image: HTMLImageElement;
    eyes: Eye[];
    offset?: { x: number; y: number } | null;
  } = $props();

  let width = $state(0);
  let height = $state(0);
  $effect(() => {
    const observer = new ResizeObserver(([{ contentRect }]) => {
      width = contentRect.width;
      height = contentRect.height;
    });
    observer.observe(image);
    return () => observer.disconnect();
  });

  // At comparison size the space between two eyes can be narrower than a label. Try above and below
  // the eye, moving out by a row if another label or an eye is already there.
  const markers = $derived.by(() => {
    const squares = eyes.map((eye) => ({
      x: eye.x * width, y: eye.y * height, half: Math.max(3, eye.side * width / 2), score: eye.score,
    }));
    const labels: { x: number; y: number }[] = [];
    return squares.map((square) => {
      const { x, y, half } = square;
      const labelX = Math.max(13, Math.min(width - 13, x));
      const candidates = [0, 18, 36].flatMap((row) => [y - half - 10 - row, y + half + 10 + row]);
      const labelY = candidates.find((cy) =>
        cy >= 8 && cy <= height - 8 &&
        !labels.some((l) => Math.abs(labelX - l.x) < 27 && Math.abs(cy - l.y) < 17) &&
        !squares.some((s) => Math.abs(labelX - s.x) < 13 + s.half && Math.abs(cy - s.y) < 9 + s.half)
      ) ?? Math.min(height - 8, Math.max(8, candidates[0]));
      labels.push({ x: labelX, y: labelY });
      return { ...square, labelX, labelY };
    });
  });
</script>

<div
  class="eye-map"
  class:zoomed={offset !== null}
  style:width="{width}px"
  style:height="{height}px"
  style:transform={offset ? `translate(${offset.x}px, ${offset.y}px)` : undefined}
>
  {#each markers as m}
    <span style:color={eyeColour(m.score)}>
      <span class="square" style:left="{m.x}px" style:top="{m.y}px" style:width="{2 * m.half}px"></span>
      <span class="score" style:left="{m.labelX}px" style:top="{m.labelY}px">{m.score ?? "—"}</span>
    </span>
  {/each}
</div>

<style>
  .eye-map { position: absolute; overflow: hidden; pointer-events: none; user-select: none; }
  .zoomed { top: 0; left: 0; }
  .square, .score { position: absolute; transform: translate(-50%, -50%); }
  .square { aspect-ratio: 1; border: 1.5px solid; box-shadow: 0 0 0 1px #0009, inset 0 0 0 1px #0006; }
  .score {
    background: #09090bf2; border-radius: 3px; font-size: 12px; line-height: 16px; padding: 0 3px;
    font-variant-numeric: tabular-nums; font-weight: 700;
  }
</style>
