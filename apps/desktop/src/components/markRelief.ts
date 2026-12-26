import { markMask, smoothMask, contourStyle, innerEdges } from "./cardArtwork";

// Keep a small set of finished surfaces, never recompute a contour per frame.
const cache = new Map<string, HTMLCanvasElement | null>();
export const reliefSize = 640;

function surface(size: number) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  return canvas.getContext("2d");
}

function render(image: HTMLImageElement, logo: string) {
  const size = 384;
  const source = surface(size);
  const output = surface(reliefSize);
  if (!source || !output) return null;
  source.drawImage(image, 0, 0, size, size);
  const frame = source.getImageData(0, 0, size, size);
  const mark = markMask(frame.data, size, logo);
  if (!mark) return null;
  const { bounds } = mark;
  const resolution = Math.min(image.naturalWidth, image.naturalHeight);
  const alpha = resolution < 160
    ? smoothMask(mark.alpha, size, Math.min(7, Math.ceil(size * .64 / resolution)))
    : mark.alpha;

  // Keep the original aspect ratio when the file is rectangular or padded.
  const ratio = image.naturalWidth / image.naturalHeight;
  const detail = innerEdges(frame.data, alpha, size);
  const detailed = detail.reduce((total, edge) => total + edge, 0) > 255 * (bounds.width + bounds.height) * .28;
  const tones = detailed ? new Uint8ClampedArray(alpha.length) : null;
  output.canvas.dataset.detailed = String(detailed);
  const scale = (detailed ? 390 : 472) / Math.max(bounds.width * ratio, bounds.height);
  const w = bounds.width * ratio * scale, h = bounds.height * scale;
  const center = reliefSize / 2;
  const stamp = (factor: number, opacity: number) => {
    output.globalAlpha = opacity;
    output.drawImage(source.canvas, bounds.x, bounds.y, bounds.width, bounds.height,
      center - w*factor/2, center - h*factor/2, w*factor, h*factor);
  };

  // A translucent face and a bright beveled edge, cut from the same mask.
  // The two outer impressions use just the edge, leaving gaps transparent.
  let perimeter = 0;
  for (let i = 0; i < alpha.length; i++) {
    const x = i % size;
    const a = alpha[i];
    const l = x ? alpha[i-1] : 0, r = x < size-1 ? alpha[i+1] : 0;
    const t = alpha[i-size] ?? 0, b = alpha[i+size] ?? 0;
    const rim = Math.max(l, r, t, b, a) - Math.min(l, r, t, b, a);
    perimeter += Math.abs(a - l) + Math.abs(a - t);
    if (x === size - 1) perimeter += a;
    if (i >= alpha.length - size) perimeter += a;
    const p = i * 4;
    if (tones) tones[i] = .24 * frame.data[p] + .60 * frame.data[p+1] + .16 * frame.data[p+2];
    frame.data[p] = frame.data[p+1] = frame.data[p+2] = 255;
    frame.data[p+3] = rim;
  }
  source.putImageData(frame, 0, 0);
  const style = contourStyle(perimeter / 255, bounds.width, bounds.height);
  if (style.outer > .02) stamp(1.28, style.outer);
  stamp(1.135, style.echo);
  for (let i = 0; i < alpha.length; i++) {
    const light = Math.cos(((i % size) + Math.floor(i/size)*.66) * .024);
    const shine = (1 + light) * .5;
    const edge = frame.data[i*4+3] * style.rim * (.57 + shine*.56);
    const shade = tones ? .32 * (tones[i] / 255 - .34) : 0;
    const face = Math.max(.04, style.face * (.47 + shine*shine*1.18) + shade);
    frame.data[i*4+3] = edge + alpha[i] * face + detail[i] * .8;
  }
  source.putImageData(frame, 0, 0);
  output.shadowColor = "rgba(0,0,0,.36)";
  output.shadowBlur = 18;
  output.shadowOffsetY = 9;
  stamp(1, 1);
  return output.canvas;
}

export function markRelief(image: HTMLImageElement, logo: string) {
  const key = image.currentSrc || image.src;
  if (cache.has(key)) return cache.get(key);
  let result = null;
  try {
    result = render(image, logo);
  } catch {
    // An undecodable or unreadable icon should never block switching agents.
  }
  if (cache.size >= 10) cache.delete(cache.keys().next().value!);
  cache.set(key, result);
  return result;
}
