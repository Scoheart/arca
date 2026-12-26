/** All coordinates are in CSS pixels, measured in the available workspace. */
export function deckGeometry(width: number, height: number, progress: number) {
  const span = Math.min(1180, width);
  const cardW = Math.min(396, Math.max(316, span * .345), height * .72);
  const cardH = Math.round(cardW * .60);
  const sideW = cardW * .71;
  const barW = Math.min(356, cardW - 28);
  const spread = (span - sideW) / 2 - 41;
  const reach = span * .20;
  const drop = Math.min(136, height * .18);
  const closedY = height * .47;
  // Balance the entire silhouette, including lower node labels, as it opens.
  const openY = (height - drop - 94) / 2 - 4;
  const centerY = closedY + (openY - closedY) * progress;
  const sideLabelW = Math.min((cardW * .38 - 14) / .765, (spread - cardW * .55 - 40) / .71);
  return { cardW, cardH, sideW, sideLabelW, barW, spread, reach, drop, centerY, anchor: centerY + cardH / 2 };
}

export function nearestIndex(position: number, index: number, count: number) {
  return index + Math.round((position - index) / count) * count;
}

// Unwrapped indices are stable React keys. A card keeps its element through a
// handoff, even when the selection wraps from the last Agent to the first.
export function movingSlots(ids: string[], position: number) {
  const count = Math.min(5, ids.length);
  const first = Math.floor(position) - Math.floor((count - 1) / 2);
  const fraction = position - Math.floor(position);
  return Array.from({ length: count + (fraction && count > 1 ? 1 : 0) }, (_, i) => {
    const index = first + i;
    const id = ids[((index % ids.length) + ids.length) % ids.length];
    const opacity = count === 1 ? 1 : i === 0 ? 1 - fraction : i === count ? fraction : 1;
    return { id, index, offset: index - position, opacity };
  });
}

export function cardPose({ cardW, spread }: ReturnType<typeof deckGeometry>, offset: number, direction: number) {
  const d = Math.abs(offset);
  const sign = Math.sign(offset);
  const inner = cardW * .55;
  const outer = Math.min(1, Math.max(0, d - 1));
  const edge = Math.max(0, d - 2);
  const transition = Math.min(1, d);
  // Clear the leading edge of the old card before changing paint order.
  const x = inner * (1 - (1 - transition) ** 3.25) + outer * (spread - inner) + edge * 36;
  const lift = Math.sin(Math.PI * transition) * (sign === direction ? -30 : 10);
  const scale = 1 - .235 * transition - .055 * outer - .09 * edge;
  return {
    x: sign * x, y: transition * 7 + outer * 3 + lift + edge * 12,
    angle: offset * 5.8, scale, depth: Math.round(300 - d * 100),
    emphasis: Math.max(0, 1 - d),
  };
}

export function motionSample(position: number, velocity: number, target: number, frequency: number, seconds: number) {
  const delta = position - target;
  const slope = velocity + frequency * delta;
  const decay = Math.exp(-frequency * seconds);
  const distance = (delta + slope * seconds) * decay;
  return { position: target + distance, velocity: slope * decay - frequency * distance };
}

export function isRestingCard(index: number, target: number, position: number) {
  return index === target && Math.abs(index - position) < .035;
}

export function cardAction(selected: boolean, resting: boolean) {
  return !selected ? "select" : resting ? "toggle" : "wait";
}

export function cardCaption(surface: string, version?: string | null) {
  const raw = version?.trim() ?? "";
  const value = /^\d/.test(raw) ? "v" + raw : raw;
  return [surface, value].filter(Boolean).join(" · ");
}

/** Percentages measured up from the face's bottom edge. */
export function cardTextPosition(emphasis: number, progress: number, hasCaption: boolean) {
  const caption = 26 - progress * 7;
  const primary = caption + (hasCaption ? 10 : 1);
  return { title: 11 + emphasis * (primary - 11), caption };
}

/** Additional nodes grow out of the trailing end of the three-part control.
 * Fractional indices let the wires track their nodes when capabilities change. */
export function assetPosition(g: ReturnType<typeof deckGeometry>, index: number, count: number, progress: number) {
  const step = Math.min(g.reach, 236 - 22 * (count - 3), (5 * g.reach - 32) / count);
  const offset = index - (count - 1) / 2;
  const collapsed = (Math.min(index, 2) - 1) * (g.barW / 3);
  const spread = progress ** 1.5;
  const x = collapsed * (1 - spread) + offset * step * spread;
  const arch = 18 * (1 - (2 * offset / (count - 1)) ** 2);
  const y = 2 * (1 - progress) + (g.drop + arch) * progress;
  return { x, y, labelWidth: Math.max(0, Math.min(196, step - 12)) };
}
