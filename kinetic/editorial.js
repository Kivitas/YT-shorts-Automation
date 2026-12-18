import { title } from "./copy.js";

function lines(ctx, text, limit) {
  const result = [];
  let line = "";
  for (const word of text.split(/\s+/)) {
    if (line && ctx.measureText(line + " " + word).width > limit) {
      result.push(line);
      line = "";
    }
    line += (line ? " " : "") + word;
  }
  if (line) result.push(line);
  return result;
}

function drawText(ctx, text, x, y, width, size, maxLines) {
  for (let fontSize = size; fontSize >= size * 0.46; fontSize -= 2) {
    ctx.font = `700 ${fontSize}px Arial, sans-serif`;
    const wrapped = lines(ctx, text, width);
    if (wrapped.length <= maxLines || fontSize - 2 < size * 0.46) {
      wrapped.slice(0, maxLines).forEach((line, i) => ctx.fillText(line, x, y + i * fontSize * 1.15, width));
      return;
    }
  }
}

export function render(ctx, t, env) {
  const { width, height } = ctx.canvas;
  const { segments } = env.timeline;
  const progress = Math.min(1, Math.max(0, t / env.duration));
  const portrait = height > width;
  const scale = Math.min(width, height) / 1080;
  const pad = width * (portrait ? 0.10 : 0.085);
  const panelWidth = portrait ? width * 0.75 : width * 0.62;
  const gradient = ctx.createLinearGradient(0, 0, width, height);
  gradient.addColorStop(0, "#11251e");
  gradient.addColorStop(1, "#1b352b");
  ctx.fillStyle = gradient;
  ctx.fillRect(0, 0, width, height);

  // Motion follows the segment transition and the narration progress.
  const next = segments.findIndex(segment => segment.start > t);
  const index = next < 0 ? segments.length - 1 : Math.max(0, next - 1);
  const segment = segments[index];
  const lift = Math.min(1, Math.max(0, (t - segment.start) / 0.35));
  const reveal = 1 - (1 - lift) ** 3;
  const centerX = width * (portrait ? 0.69 : 0.80);
  const centerY = height * (portrait ? 0.35 : 0.48);
  ctx.strokeStyle = "#a6dbac";
  ctx.lineWidth = Math.max(1, 2 * scale);
  for (let i = 0; i < 5; i++) {
    ctx.globalAlpha = (0.16 - i * 0.023) * (0.6 + reveal * 0.4);
    ctx.beginPath();
    ctx.arc(centerX, centerY, (72 + i * 42 + progress * 20) * scale, -Math.PI / 2, 2 * Math.PI * (0.55 + progress));
    ctx.stroke();
  }

  ctx.globalAlpha = 1;
  ctx.fillStyle = "#a6dbac";
  ctx.fillRect(pad, height * 0.20, Math.max(3, 74 * scale), 5 * scale);
  ctx.fillStyle = "#fff5df";
  drawText(ctx, title, pad, height * 0.26, panelWidth, 77 * scale, 3);

  ctx.save();
  ctx.globalAlpha = reveal;
  ctx.translate(0, (1 - reveal) * 18 * scale);
  ctx.fillStyle = "#e5ebd7";
  const words = segment.text.trim().split(/\s+/);
  const excerpt = words.length > 13 ? words.slice(0, 13).join(" ") + "…" : segment.text;
  drawText(ctx, excerpt, pad, height * 0.54, panelWidth, 57 * scale, 4);
  ctx.restore();

  const barY = height * (portrait ? 0.74 : 0.91);
  ctx.fillStyle = "#486858";
  ctx.fillRect(pad, barY, panelWidth, 3 * scale);
  ctx.fillStyle = "#a6dbac";
  ctx.fillRect(pad, barY, panelWidth * progress, 3 * scale);
}
