import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const source = readFileSync(new URL("./AgentDeck.tsx", import.meta.url), "utf8");

assert.match(source, /useLayoutEffect/, "deck measurement must run before the first painted frame");
assert.match(source, /<section\s+ref=\{deckRef\}/, "the measured section must own the ref");
assert.equal((source.match(/<section\b/g) ?? []).length, 1, "empty and populated states must share one measured section");
assert.doesNotMatch(source, /useEffect\(\(\)\s*=>\s*\{[\s\S]*?deckRef\.current[\s\S]*?\}, \[\]\)/,
  "a one-time passive effect cannot measure a section that mounts after empty state");

assert.doesNotMatch(source, /Current agent|className="hand-open"/);
assert.match(source, /<button[^>]*className="hand-identity"[^>]*onClick=\{onOpen\}/, "the agent title has its own accessible action");

const layout = readFileSync(new URL("./Layout.tsx", import.meta.url), "utf8");
const brand = layout.match(/<button className="workspace-brand"[\s\S]*?<\/button>/)?.[0] ?? "";
assert.match(brand, /<\/svg>\s*Agent Gateway\s*<\/button>/, "workspace brand must display Agent Gateway");
assert.match(brand, /aria-label="Agent Gateway home"/);

const style = readFileSync(new URL("./AgentDeck.css", import.meta.url), "utf8");
assert.match(style, /--art-inset:\s*5%;/, "keep art inset proportional to the card as the window changes");
assert.ok((style.match(/var\(--art-inset\)/g) ?? []).length >= 3, "shift relief, vector and fallback together");
console.log("PASS Agent deck measurement, title action, artwork inset and workspace brand");
