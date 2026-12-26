const motifs = ["silk", "sunburst", "weave", "facets", "frames", "pixels", "spark", "tide", "orbit"] as const;
export type Motif = typeof motifs[number];

// Key by the bundled mark so desktop and CLI variants with the same artwork
// keep their identity even if the user renames or reorders the agent.
const byLogo = new Map<string, Motif>([
  ["continue", "silk"], ["claude", "sunburst"], ["openai", "weave"],
  ["cursor", "facets"], ["opencode", "frames"], ["pi", "pixels"],
  ["gemini", "spark"], ["deepseek-harness", "tide"], ["factory-droid", "orbit"],
  ["copilot", "orbit"], ["cortex-code", "spark"], ["docker-agent", "pixels"],
  ["cline", "frames"], ["antigravity", "tide"], ["qwen-code", "weave"],
  ["jetbrains", "facets"], ["codebuddy-code", "tide"], ["qoder", "orbit"],
]);

export function cardArtwork(logo: string) {
  let hash = 0;
  for (const char of logo) hash = (Math.imul(hash, 31) + char.charCodeAt(0)) >>> 0;
  const motif = byLogo.get(logo) ?? motifs[hash % motifs.length];
  const tilt = logo === "continue" ? 0 : ((hash >>> 4) % 29) - 14;
  return { motif, tilt };
}

// These app icons have a gradient tile, shadow, or a decorative border that
// cannot be separated reliably by a single color sampled at the perimeter.
const lightMarks = new Set(["freehand", "lmstudio", "qwenwork", "qwenwork-cn", "freebuff", "openhands", "kiro"]);
const darkMarks = new Set(["capy", "hermes", "minimax-code", "kilo-code"]);
const fullMarks = new Set(["amazon-q", "codebuddy-code", "workbuddy", "openclaw", "goose", "qwen-code"]);

// Sample inside the rim, away from rounded corners. Transparent marks use
// their own alpha. For an app tile, isolate ink that differs from its ground.
export function markMask(pixels: Uint8ClampedArray, size: number, logo = "") {
  const colors = new Map<number, number>();
  let occupied = 0;
  for (let i = 0; i < pixels.length; i += 4) if (pixels[i+3] > 128) occupied++;
  const padded = occupied <= size * size * .69;
  const radius = padded ? .34 : .424;
  if (occupied > size * size * .49) {
    for (let i = 0; i < 64; i++) {
      const x = Math.floor(size * (.5 + radius * Math.cos(i*Math.PI/32)));
      const y = Math.floor(size * (.5 + radius * Math.sin(i*Math.PI/32)));
      const p = (y * size + x) * 4;
      if (pixels[p+3] < 160) continue;
      const bin = (pixels[p] >> 4) * 256 + (pixels[p+1] >> 4) * 16 + (pixels[p+2] >> 4);
      colors.set(bin, (colors.get(bin) ?? 0) + 1);
    }
  }
  const [bin, votes] = [...colors].sort((a, b) => b[1] - a[1])[0] ?? [0, 0];
  const r = (bin >> 8)*16 + 8, g = ((bin >> 4)&15)*16 + 8, b = (bin&15)*16 + 8;
  let separateTile = votes >= (padded ? 48 : 22);
  if (padded && separateTile) {
    // A solid mark on transparency can also fill the sampling ring. Only
    // discard it when there is a distinct, opaque symbol inside the ring.
    let symbol = 0;
    for (let i = 0; i < pixels.length; i += 4) {
      if (pixels[i+3] > 180 && Math.max(Math.abs(pixels[i]-r), Math.abs(pixels[i+1]-g), Math.abs(pixels[i+2]-b)) > 80) symbol++;
    }
    separateTile = symbol > occupied * .045;
  }
  const light = lightMarks.has(logo);
  const dark = darkMarks.has(logo);
  if (fullMarks.has(logo)) separateTile = false;
  const alpha = new Uint8ClampedArray(size * size);
  let left = size, right = -1, top = size, bottom = -1, count = 0;
  for (let i = 0; i < alpha.length; i++) {
    const p = i * 4;
    const contrast = Math.max(Math.abs(pixels[p]-r), Math.abs(pixels[p+1]-g), Math.abs(pixels[p+2]-b));
    const x = i % size, y = Math.floor(i / size);
    let ink = separateTile ? (contrast - 24) / 64 : 1;
    const lo = Math.min(pixels[p], pixels[p+1], pixels[p+2]);
    const hi = Math.max(pixels[p], pixels[p+1], pixels[p+2]);
    if (light) {
      ink = logo === "qwenwork" ? Math.min((lo - 109) / 43, (pixels[p+1] - 182) / 23) : (lo - 155) / 61;
      if (logo === "freebuff" && (x < size*.13 || x > size*.87 || y < size*.13 || y > size*.87)) ink = 0;
    } else if (dark) {
      ink = (150 - hi) / 90;
      if (logo === "kilo-code" && (x < size*.15 || x > size*.85 || y < size*.15 || y > size*.85)) ink = 0;
    } else if (logo === "qoderwake") {
      ink = (hi - lo - 42) / 72;
    } else if (logo === "kimi-code") {
      ink = y > size*.72 ? 0 : (hi - 170) / 70;
    }
    alpha[i] = pixels[p+3] * Math.max(0, Math.min(1, ink));
    if (alpha[i] < 128) continue;
    left = Math.min(left, x);
    right = Math.max(right, x);
    top = Math.min(top, y);
    bottom = Math.max(bottom, y);
    count++;
  }
  if (count < alpha.length*.008 || count > alpha.length*.86) return null;
  return { alpha, bounds: { x: left, y: top, width: right-left+1, height: bottom-top+1 } };
}

// Smooth over about one source pixel, then tighten the edge again. A sliding
// window keeps both passes linear even on tiny, heavily upscaled icons.
export function smoothMask(alpha: Uint8ClampedArray, size: number, radius: number) {
  const horizontal = new Uint8ClampedArray(alpha.length);
  const result = new Uint8ClampedArray(alpha.length);
  const span = radius*2 + 1;
  for (let i = 0; i < size; i++) {
    const row = i*size;
    let sum = radius*alpha[row];
    for (let x = -radius; x < size; x++) {
      sum += alpha[row + Math.min(size-1, x+radius)];
      if (x < 0) continue;
      horizontal[row+x] = sum/span;
      sum -= alpha[row + Math.max(0, x-radius)];
    }
  }
  for (let x = 0; x < size; x++) {
    let sum = radius*horizontal[x];
    for (let y = -radius; y < size; y++) {
      sum += horizontal[x + Math.min(size-1, y+radius)*size];
      if (y < 0) continue;
      result[y*size+x] = (sum/span - 128) * 3.4 + 128;
      sum -= horizontal[x + Math.max(0, y-radius)*size];
    }
  }
  return result;
}

// Edge length relative to the logo's bounding box. Letterforms and intricate
// knots need fewer echoes than a broad, single-piece silhouette.
export function contourStyle(perimeter: number, width: number, height: number) {
  const density = perimeter / (2 * (width + height));
  const detail = Math.max(0, Math.min(1, (density - 1.35) / 2.25));
  return {
    rim: .73 - detail*.29,
    echo: .42 - detail*.31,
    outer: .2 * (1-detail) ** 2,
    face: .16 - detail*.045,
  };
}

export function artworkPan(offset: number) {
  return offset === 0 ? 0 : -14 * Math.sin(Math.max(-1, Math.min(1, offset)) * Math.PI / 2);
}

// Gemini's bundled SVG has one sharp clipping path over several large blurred
// color fields. Only its mask is geometry; scaling the composite loses the tips.
export function geminiContour(svg: string) {
  const mask = svg.match(/<mask\b[^>]*>([\s\S]*?)<\/mask>/)?.[1];
  return mask?.match(/<path\b[^>]*\sd="([^"]+)"/)?.[1];
}

// Trace changes in all three color channels inside the silhouette. A white
// letter on a solid tile, or two adjacent colors of the same luminance, have
// no alpha boundary. Exclude the exterior to avoid double-stroking its rim.
export function innerEdges(pixels: Uint8ClampedArray, alpha: Uint8ClampedArray, size: number) {
  const edges = new Uint8ClampedArray(alpha.length);
  for (let y = 1; y < size-1; y++) for (let x = 1; x < size-1; x++) {
    const i = y*size + x;
    if (Math.min(alpha[i], alpha[i-1], alpha[i+1], alpha[i-size], alpha[i+size]) < 224) continue;
    const p = i*4, step = size*4;
    if (Math.min(pixels[p-1], pixels[p+7], pixels[p-step+3], pixels[p+step+3]) < 140) continue;
    let change = 0;
    for (let ch = p; ch < p+3; ch++) {
      const dx = Math.abs(pixels[ch-4] - pixels[ch+4]);
      const dy = Math.abs(pixels[ch-step] - pixels[ch+step]);
      change = Math.max(change, dx, dy);
    }
    edges[i] = (change - 8) * 1.8;
  }
  return edges;
}
