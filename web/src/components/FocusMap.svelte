<script lang="ts">
  import type { Analysis } from "../lib/api";
  import { blurColour } from "../lib/focus";

  let { image, analysis }: { image: HTMLImageElement; analysis: Analysis } = $props();
  let canvas: HTMLCanvasElement;

  // Both views centre the fitted image. Follow its actual size, excluding any black bars around it.
  $effect(() => {
    const data = analysis;
    const observer = new ResizeObserver(([{ contentRect }]) => {
      draw(contentRect.width, contentRect.height, data);
    });
    observer.observe(image);
    return () => observer.disconnect();
  });

  function draw(width: number, height: number, analysis: Analysis) {
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    const heat = analysis.heat;
    if (heat) {
      // At comparison size a tile may be just a few pixels. Round shared edges once so translucent
      // tiles meet without drawing a darker line over their neighbours.
      const cw = canvas.width / heat.cols;
      const ch = canvas.height / heat.rows;
      for (let r = 0; r < heat.rows; r += 1) {
        const top = Math.round(r * ch);
        const bottom = Math.round((r + 1) * ch);
        for (let c = 0; c < heat.cols; c += 1) {
          const value = heat.blur[r * heat.cols + c];
          if (value === null) continue;
          const left = Math.round(c * cw);
          ctx.fillStyle = blurColour(value);
          ctx.fillRect(left, top, Math.round((c + 1) * cw) - left, bottom - top);
        }
      }
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.lineWidth = 1.5;
    for (const face of analysis.faces) {
      const [x, y, w, h] = face.box;
      ctx.strokeStyle = face.blink !== null && face.blink > 0.5 ? "#e3b341" : "#6aa2ff";
      ctx.strokeRect(x * width, y * height, w * width, h * height);
      for (const [ex, ey] of face.eyes) {
        ctx.beginPath();
        ctx.arc(ex * width, ey * height, 2.5, 0, Math.PI * 2);
        ctx.fillStyle = "#ff5cf0";
        ctx.fill();
      }
    }
    const af = analysis.focus.af_box;
    if (af) {
      ctx.setLineDash([5, 4]);
      ctx.strokeStyle = "#ffffff";
      ctx.strokeRect(af[0] * width, af[1] * height, af[2] * width, af[3] * height);
      ctx.setLineDash([]);
    }
  }
</script>

<canvas bind:this={canvas} aria-hidden="true"></canvas>

<style>
  canvas { position: absolute; pointer-events: none; }
</style>
