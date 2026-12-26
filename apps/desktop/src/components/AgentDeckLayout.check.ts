import assert from "node:assert/strict";
import { cardPose, deckGeometry, isRestingCard, motionSample, movingSlots, nearestIndex } from "./AgentDeckLayout.ts";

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
console.log("PASS Agent hand sizing, cycling, handoff and reversal");
