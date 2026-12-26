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

assert.match(source, /d="M4 6l4 4 4-4"/, "the branch junction points down toward the assets");
assert.match(source, /pathLength="100"/, "normalize traveling strokes across short and long paths");
assert.match(style, /@media \(prefers-reduced-motion: no-preference\)[\s\S]*hand-scan/);
assert.match(style, /@keyframes hand-arrival/);
const artwork = readFileSync(new URL("./AgentCardArt.tsx", import.meta.url), "utf8");
assert.match(artwork, /logo === "boltai"/, "BoltAI must use the lightning silhouette, not its app tile");

const resources = readFileSync(new URL("./resourcePresentation.tsx", import.meta.url), "utf8");
assert.match(source, /<ResourceIcon domain=\{domain\}/, "asset dock must use the shared domain marks");
for (const mark of ["ModelMarkIcon", "McpMarkIcon", "SkillMarkIcon"]) assert.ok(resources.includes("Icon: " + mark));

const entry = source.match(/<button[^>]*className="hand-identity"[\s\S]*?<\/button>/)?.[0] ?? "";
assert.ok(entry.includes("hand-detail") && entry.includes('aria-hidden="true"'), "show a decorative detail preview inside the title action");
assert.ok(!entry.includes("M5 15 15 5"), "do not signal an external link for internal navigation");
assert.match(style, /\.hand-identity:is\(:hover, :focus-visible\) .*hand-detail/);

assert.ok(!source.includes("optional && p === 0"), "supported optional assets remain mounted in the compact bar");
assert.ok(source.includes('className="hand-tip"') && style.includes(":focus-visible) .hand-tip"),
  "compact asset names and states are available to both keyboard and pointer users");

console.log("PASS Agent deck measurement, title action, artwork inset and workspace brand");
