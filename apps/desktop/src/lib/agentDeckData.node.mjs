import test from "node:test";
import assert from "node:assert/strict";
import {
  buildDeckAgentOrder,
  resolveDeckModelLabel,
  resolveEffectiveDeckAgentId,
  shouldAutoSelectSkillsTab,
  summarizeDeckRelationships,
} from "./agentDeckData.ts";

const agents = [
  { id: "unconfigured", name: "Zulu" },
  { id: "configured", name: "Beta" },
  { id: "pinned", name: "Alpha" },
  { id: "hidden", name: "Hidden" },
];

test("deck puts visible pins first, then configured agents, without inventing entries", () => {
  const result = buildDeckAgentOrder(
    agents,
    ["pinned", "missing"],
    ["configured"],
    (agent) => agent.id !== "hidden",
  );
  assert.deepEqual(result.map(({ id }) => id), ["pinned", "configured", "unconfigured"]);
});

test("MCP and Skill enabled state comes from observed_enabled, not desired enabled", () => {
  assert.equal(summarizeDeckRelationships([
    { desired: true, enabled: false, observed_enabled: false },
  ]), "0 of 1 on");
  assert.equal(summarizeDeckRelationships([
    { desired: true, enabled: true, observed_enabled: false },
  ]), "0 on · 1 desired");
});

test("model selection uses only current active and marks a different desired profile pending", () => {
  const profiles = [{ id: "current", name: "Current profile" }, { id: "next", name: "Next profile" }];
  assert.equal(resolveDeckModelLabel([
    { desired: true, enabled: true, active: false, desired_active: false, asset: { domain: "model", profile_id: "current" } },
  ], profiles), "Not configured");
  assert.equal(resolveDeckModelLabel([
    { desired: true, active: true, desired_active: false, asset: { domain: "model", profile_id: "current" } },
    { desired: true, active: false, desired_active: true, asset: { domain: "model", profile_id: "next" } },
  ], profiles, "next"), "Current profile · pending");
});

test("failed model profile reads never surface a stale name", () => {
  assert.equal(resolveDeckModelLabel([
    { active: true, asset: { domain: "model", profile_id: "current" } },
  ], [{ id: "current", name: "Old profile name" }], "current", { error: true }), "Unavailable");
});

test("effective deck selection is shared by summary and open even before stored ID settles", () => {
  assert.equal(resolveEffectiveDeckAgentId(["first", "second"], "removed"), "first");
  assert.equal(resolveEffectiveDeckAgentId(["first", "second"], "second"), "second");
  assert.equal(resolveEffectiveDeckAgentId([], "removed"), "");
});

test("relationship summary distinguishes loading, unsupported and unassigned", () => {
  assert.equal(summarizeDeckRelationships([], { loading: true }), "Loading…");
  assert.equal(summarizeDeckRelationships([], { supported: false }), "Not supported");
  assert.equal(summarizeDeckRelationships([]), "Not assigned");
  assert.equal(summarizeDeckRelationships([{ desired: true, enabled: true, observed_enabled: true, status: "unsupported" }]), "Not supported");
  assert.equal(summarizeDeckRelationships([{ desired: true, enabled: true, observed_enabled: false, status: "unparseable" }]), "Needs review");
});

test("an explicit Agent tab is not replaced by the skills-only default", () => {
  assert.equal(shouldAutoSelectSkillsTab("models", true), false);
  assert.equal(shouldAutoSelectSkillsTab(undefined, true), true);
});

test("All Agent editions remain accessible without a row of identical marks", () => {
  const editions = ["cline", "cline-cli", "codebuddy", "codebuddy-cli", "codebuddy-cn", "pi", "cursor", "codex", "zed", "xcode"];
  const family = id => id.split("-")[0];
  const ordered = buildDeckAgentOrder(editions.map(id => ({ id, name: id })), ["cline", "pi"], editions,
    () => true, agent => family(agent.id)).map(a => a.id);
  assert.deepEqual(ordered.slice(0, 2), ["cline", "pi"]);
  assert.deepEqual([...ordered].sort(), [...editions].sort());
  assert.equal(new Set(ordered.slice(0, 5).map(family)).size, 5);
  for (let i = 0; i < ordered.length; i++) assert.notEqual(family(ordered[i]), family(ordered[(i+1) % ordered.length]));
});

test("an assignment cannot override a model that Arca observed as inactive", () => {
  const rows = [{ active: false, desired_active: true, asset: { domain: "model", profile_id: "next" } }];
  const profiles = [{ id: "next", name: "Next" }];
  assert.equal(resolveDeckModelLabel(rows, profiles, "next"), "Next · pending");
  assert.equal(resolveDeckModelLabel([], profiles, "next"), "Next · pending");
});

test("observed external models do not require a managed profile name", () => {
  assert.equal(resolveDeckModelLabel([
    { active: true, ownership: "external", asset: { domain: "model", profile_id: "external-x" } },
  ], []), "External");
});

test("additional nodes follow the current Agent, including custom capabilities", async () => {
  const { deckCapabilities } = await import("./agentDeckData.ts");
  const capability = (id) => deckCapabilities({id,builtin:true});
  assert.deepEqual(capability("claude-code"), {subagents:true, hooks:true, agents:true});
  assert.deepEqual(capability("codex"), {subagents:false, hooks:true, agents:false});
  assert.deepEqual(capability("opencode"), {subagents:false, hooks:false, agents:true});
  assert.deepEqual(deckCapabilities({id:"claude-code",builtin:false}), {subagents:false, hooks:false, agents:false});
  assert.deepEqual(deckCapabilities({id:"mine",builtin:false,has_hooks:true},true), {subagents:true, hooks:true, agents:false});
});
