import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { cardAction, cardCaption, cardTextPosition, cardPose, deckGeometry, isRestingCard, motionSample, movingSlots, nearestIndex } from "./AgentDeckLayout.ts";
import { cardArtwork, markMask, smoothMask, contourStyle, artworkPan, geminiContour } from "./cardArtwork.ts";

const buildAgentDeckSlots = (ids: string[], selected: string) => movingSlots(ids, Math.max(0, ids.indexOf(selected)));

const expectSlots = (ids: string[], selected: string, expected: Array<[string, number]>) => {
  assert.deepEqual(
    buildAgentDeckSlots(ids, selected).map(({ id, offset }) => [id, offset]),
    expected,
  );
};

expectSlots(["a"], "a", [["a", 0]]);
expectSlots(["a", "b"], "a", [["a", 0], ["b", 1]]);
expectSlots(["a", "b", "c"], "a", [["c", -1], ["a", 0], ["b", 1]]);
expectSlots(["a", "b", "c", "d"], "a", [["d", -1], ["a", 0], ["b", 1], ["c", 2]]);
expectSlots(["a", "b", "c", "d", "e"], "a", [["d", -2], ["e", -1], ["a", 0], ["b", 1], ["c", 2]]);

const eight = buildAgentDeckSlots(["a", "b", "c", "d", "e", "f", "g", "h"], "a");
assert.deepEqual(eight.map(({ id, offset }) => [id, offset]), [
  ["g", -2], ["h", -1], ["a", 0], ["b", 1], ["c", 2],
]);
expectSlots(["a", "b", "c", "d"], "c", [["b", -1], ["c", 0], ["d", 1], ["a", 2]]);
assert.equal(movingSlots(["a","b","c"], -1).find(s => !s.offset)?.id, "c");
assert.equal(movingSlots(["a","b","c"], 1).find(s => !s.offset)?.id, "b");
assert.deepEqual(movingSlots([], 1), []);

for (const [w, h] of [[900, 496], [1200, 724], [1640, 965]]) {
  const closed = deckGeometry(w, h, 0);
  const open = deckGeometry(w, h, 1);
  assert.ok(open.centerY - open.cardH / 2 > 24, "fan clears toolbar");
  assert.ok(open.centerY < closed.centerY, "cards lift to make room for connections");
  assert.ok(closed.barW < closed.cardW && closed.barW >= 288);
  assert.ok(open.spread + open.sideW / 2 + open.cardH * .11 < w / 2, "tilted corners stay visible");
  assert.ok(open.anchor + open.drop + 18 + 78 < h - 12, "all node captions fit");
  assert.ok(open.reach > closed.barW / 2, "side nodes split away from dock");
  assert.ok(open.reach <= w / 3);
}

for (const [w, h] of [[900, 496], [1200, 724]]) {
  const shape = deckGeometry(w, h, 1);
  for (const offset of [-2, -1, 0, 1, 2]) {
    const pose = cardPose(shape, offset, 1);
    assert.ok(shape.cardW * pose.scale / (shape.cardH * pose.scale) > 1.62);
    assert.ok(Math.abs(pose.x) + (shape.cardW / 2 + shape.cardH * .11) * pose.scale < w / 2);
  }
  const left = cardPose(shape, -.5, 1);
  const right = cardPose(shape, .5, 1);
  assert.ok(right.x - left.x > shape.cardW * left.scale + 5, "cards clear before the front layer changes");
  assert.ok(left.y - right.y > 20, "the incoming card lifts, the old one recedes");
}
assert.equal(nearestIndex(4, 0, 5), 5);
assert.equal(nearestIndex(0, 4, 5), -1);
const ids = ["a","b","c","d","e","f"];
for (const step of [0, .125, .62, .9, 1]) {
  const slots = movingSlots(ids, step);
  const incoming = slots.find(slot => slot.id === "b")!;
  assert.equal(incoming.index, 1);
  assert.equal(incoming.offset, 1 - step);
}
assert.deepEqual(movingSlots(ids, 0).map(s => s.id), ["e", "f", "a", "b", "c"]);
assert.deepEqual(movingSlots(["a","b"], 1).map(s => s.id), ["b", "a"]);

// A drag that reverses in mid-air must not instantly flip the card's lift.
const halfway = motionSample(0, 0, 1, 16, .10);
const reversed = motionSample(halfway.position, halfway.velocity, 0, 16, 0);
assert.ok(Math.abs(halfway.position - reversed.position) < 1e-6);
assert.ok(Math.abs(halfway.velocity - reversed.velocity) < 1e-6);
assert.ok(Math.abs(motionSample(halfway.position, halfway.velocity, 0, 16, .8).position) < .001);


for (const offset of [1, 2]) {
  const g = deckGeometry(1200, 724, 1);
  const pose = cardPose(g, offset, 1);
  assert.ok(pose.scale * g.cardH < 185, "stacked side cards should expose a landscape face");
}

assert.equal(isRestingCard(1, 1, .64), false, "a second press in flight should not open details");
assert.equal(isRestingCard(1, 1, 1), true);
assert.equal(isRestingCard(2, 1, 1), false);

assert.equal(cardAction(false,false), "select");
assert.equal(cardAction(true,false), "wait");
assert.equal(cardAction(true,true), "toggle");

assert.equal(cardCaption("Desktop","1.4.0"),"Desktop · v1.4.0");
assert.equal(cardCaption("CLI","v2.1.3"),"CLI · v2.1.3");
assert.equal(cardCaption("",null),"");
assert.equal(cardCaption("Desktop",undefined),"Desktop");

for (const [logo, motif] of Object.entries({
  claude: "sunburst", openai: "weave", cursor: "facets", opencode: "frames",
  continue: "silk", pi: "pixels", gemini: "spark", "deepseek-harness": "tide",
})) {
  assert.equal(cardArtwork(logo).motif, motif);
}
assert.deepEqual(cardArtwork("my-agent"), cardArtwork("my-agent"), "custom artwork survives a re-render");
assert.notDeepEqual(cardArtwork("my-agent"), cardArtwork("new-agent"), "unmapped agents get individual variations");

// Use synthetic marks so the test is independent of catalog or asset changes.
function swatch(bg: number[], symbol: number[]) {
  const pixels = new Uint8ClampedArray(32*32*4);
  for (let y = 0; y < 32; y++) for (let x = 0; x < 32; x++) {
    const inBox = (x >= 9 && x < 23 && y >= 7 && y < 25);
    const hole = (x >= 13 && x < 19 && y >= 11 && y < 21);
    pixels.set(inBox && !hole ? symbol : bg, (32*y+x)*4);
  }
  return markMask(pixels, 32);
}
const black = [0,0,0,255], white = [255,255,255,255], clear = [0,0,0,0];
for (const [bg, fg] of [[clear, black], [white, black], [black, white], [clear, [225,82,30,255]]]) {
  const mark = swatch(bg, fg)!;
  assert.ok(mark, "extract a real icon before using the generic artwork");
  assert.equal(mark.alpha[0], 0, "the square icon tile must not enter the artwork");
  assert.equal(mark.alpha[16*32 + 16], 0, "preserve negative space");
  assert.equal(mark.alpha[16*32 + 10], 255, "retain the stroke");
  assert.deepEqual(mark.bounds, { x: 9, y: 7, width: 14, height: 18 });
}
assert.equal(swatch(black, black), null, "flat tiles have no mark");
assert.equal(swatch(clear, clear), null, "empty icons use the fallback");
// Low-resolution tiles include pixel-sized specks. Preserve their main stroke.
const noisy = new Uint8ClampedArray(32*32);
for (let y = 8; y < 24; y++) noisy.fill(255, y*32+8, y*32+24);
noisy[3*32+3] = 255;
const clean = smoothMask(noisy, 32, 2);
assert.equal(clean[3*32+3], 0);
assert.equal(clean[16*32+16], 255);
assert.ok(clean[16*32+8] > clean[16*32+7]);
const fine = contourStyle(2400, 200, 200);
const simple = contourStyle(800, 200, 200);
assert.ok(simple.echo > fine.echo && simple.rim > fine.rim);
assert.deepEqual(contourStyle(4800, 400, 400), fine, "density must be invariant to raster size");
assert.equal(artworkPan(0), 0);
assert.equal(artworkPan(.4), -artworkPan(-.4));
assert.ok(Math.abs(artworkPan(.4)) > 0 && Math.abs(artworkPan(.4)) <= 15);
const geminiSvg = readFileSync(new URL("../assets/agents/gemini.svg", import.meta.url), "utf8");
const star = geminiContour(geminiSvg);
assert.ok(star && star.startsWith("M") && star.endsWith("Z"), "use the closed vector silhouette, not the blurred color layers");
assert.equal(geminiContour("<svg><path d='something'/></svg>"), undefined);
assert.ok(geminiSvg.split("</mask>")[0].includes(star));
for (const progress of [0, .5, 1]) {
  const text = cardTextPosition(1, progress, true);
  assert.equal(text.title, 36 - progress*7);
  assert.equal(text.title - text.caption, 10, "keep the version spacing steady");
  assert.equal(cardTextPosition(1, progress, false).title, 27 - progress*7);
  assert.equal(cardTextPosition(0, progress, true).title, 11, "side cards keep their baseline");
}

const paddedTile = new Uint8ClampedArray(32*32*4);
for (let x=4; x<28; x++) for (let y=4; y<28; y++) {
  const ink = y >= 9 && y <= 22 && x >= 12 && x <= 19;
  paddedTile.set(ink ? [236,145,0,255] : white, (y*32+x)*4);
}
assert.deepEqual(markMask(paddedTile, 32)?.bounds, { x:12, y:9, width:8, height:14 },
  "ignore white app grounds surrounded by transparent padding");

const layered = new Uint8ClampedArray(32*32*4);
for (let y = 4; y < 28; y++) for (let x = 4; x < 28; x++) {
  const pigment = x < 13 ? [220,40,40,255] : x < 20 ? [20,95,240,255] : white;
  layered.set(pigment, (y*32+x)*4);
}
const surfaceMask = new Uint8ClampedArray(32*32).fill(255);
const { innerEdges } = await import("./cardArtwork.ts");
const edges = innerEdges(layered, surfaceMask, 32);
assert.ok(edges[16*32+12] > 100, "preserve internal color boundaries even with identical alpha");
assert.ok(edges[16*32+20] > 100, "preserve white symbols inside a filled logo");
assert.equal(edges[16*32+8], 0, "flat color must not create texture");
assert.equal(edges[16*32+3], 0, "an alpha edge is drawn only once");
for (const logo of ["freehand","lmstudio","qwenwork","openhands"]) {
  const plate = new Uint8ClampedArray(32*32*4);
  for (let i = 0; i < 1024; i++) {
    const x = i%32, y = Math.floor(i/32);
    plate.set(x>10 && x<21 && y>9 && y<22 ? white : [x*5,50+y*4,210,255], i*4);
  }
  assert.deepEqual(markMask(plate, 32, logo)?.bounds,{x:11,y:10,width:10,height:12});
}

const pale = new Uint8ClampedArray(32*32*4);
for (let i=0; i<1024; i++) pale.set(i%32 >= 11 && i%32 <= 20 ? [170,235,202,255] : [85,219,96,255], i*4);
assert.equal(markMask(pale, 32, "qwenwork")?.bounds.width, 10, "retain the pale lower arrow on QwenWork's green ground");

const { assetPosition } = await import("./AgentDeckLayout.ts");
for (const [w,h] of [[900,496], [1200,724], [1640,965]]) {
  const g = deckGeometry(w,h,1);
  for (const n of [3,4,5,6]) {
    const points = Array.from({length:n}, (_,i) => assetPosition(g,i,n,1));
    points.forEach((point,i) => {
      const compact = assetPosition(g,i,n,0);
      assert.ok(Math.abs(compact.x - ((i + .5) / n - .5) * g.barW) < .001,
        "each available asset has its own evenly spaced slot before opening");
      assert.equal(compact.y, 2);
      assert.ok(g.barW/n >= 46, "six assets must retain distinct pointer targets");
      if (n === 3) assert.equal(compact.x, (i-1)*(g.barW/3));
      for (const p of [.1, .33, .65, .9]) {
        const intermediate = assetPosition(g,i,n,p);
        if (i > 0) assert.ok(intermediate.x - assetPosition(g,i-1,n,p).x >= 46, "neighboring icons never cross");
      }
      assert.ok(Math.abs(point.x + points[n-1-i].x) < .001);
      assert.ok(Math.abs(point.x) + point.labelWidth / 2 + 12 < w / 2);
      assert.ok(point.labelWidth >= 128 && g.anchor + point.y + 78 < h-12);
      if (i > 0) assert.ok(point.x - points[i-1].x > point.labelWidth + 5);
    });
    assert.equal(points[0].y, g.drop);
    if (n === 3) assert.equal(points[0].x, -g.reach);
  }
}

console.log("PASS Agent hand sizing, cycling, handoff, captions and icon artwork");
