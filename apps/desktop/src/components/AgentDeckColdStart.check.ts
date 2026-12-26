import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const source = readFileSync(new URL("./AgentDeck.tsx", import.meta.url), "utf8");

assert.match(source, /useLayoutEffect/, "deck measurement must run before the first painted frame");
assert.match(source, /<section\s+ref=\{deckRef\}/, "the measured section must own the ref");
assert.equal((source.match(/<section\b/g) ?? []).length, 1, "empty and populated states must share one measured section");
assert.doesNotMatch(source, /useEffect\(\(\)\s*=>\s*\{[\s\S]*?deckRef\.current[\s\S]*?\}, \[\]\)/,
  "a one-time passive effect cannot measure a section that mounts after empty state");

console.log("PASS AgentDeck cold-start measurement lifecycle");
