import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { verifyAgentResources, projectAgents } from "./agent-config.mjs";

test("the offline native projections are digest-bound and share agent targets", () => {
  const lock = verifyAgentResources(new URL("../packages/data/", import.meta.url));
  assert.match(lock.ref, /^[0-9a-f]{40}$/);
  assert.match(lock.sha256, /^[0-9a-f]{64}$/);
  const profiles = JSON.parse(readFileSync(new URL("../packages/data/agents.json", import.meta.url)));
  assert.equal(Object.keys(profiles).length, lock.count);
  assert.equal(profiles["codex-desktop"].plugins.host, profiles.codex.plugins.host);
  assert.deepEqual(profiles.pi.models.paths, ["~/.pi/agent/models.json", "~/.pi/agent/settings.json"]);
  assert.equal(profiles["grok-build"].startup_agents.global_dir, "~/.grok/agents");
});
test("reject unknown schemas, duplicate profiles and unsafe template paths", () => {
  const agent = {id:"demo",name:"Demo",capabilities:{mcp:{global:"~/.demo"},models:{paths:["~/.demo"]}}};
  const input = {version:1,agents:[agent],launchers:{},instructions:[],plugin_hosts:{}};
  assert.throws(()=>projectAgents({...input,version:99}));
  assert.throws(()=>projectAgents({...input,agents:[agent,agent]}));
  for (const path of ["~/../escape", "/Users/another/.demo", "https://example.com"]) {
    const record=structuredClone(input);
    record.agents[0].capabilities.models.paths=[path];
    assert.throws(()=>projectAgents(record));
  }
});

test("the unified pin covers the runtime map, discovery, provider policy, models and MCP", () => {
  const data = new URL("../packages/data/", import.meta.url);
  const read = name => JSON.parse(readFileSync(new URL(name, data)));
  const lock = verifyAgentResources(data);
  const directory = read("gateway-directory.json");
  assert.equal(directory.ref, lock.ref);
  assert.equal(directory.backends.grok.agent, "grok-build");
  assert.equal(Object.keys(directory.backends).length, 27);
  assert.deepEqual(new Set(directory.templates.map(t => t.category)), new Set(["skills", "plugins", "subagents", "hooks", "startup"]));
  for (const file of ["gateway-directory.json", "agent-catalog.json", "provider-models.json", "provider-templates.json",
    "provider-runtime.json", "model-protocols.json", "servers.json"]) assert.match(lock.files[file], /^[0-9a-f]{64}$/);
  assert.equal(lock.sources.models, read("provider-templates.json").sha256);
  assert.equal(lock.sources.mcps, lock.files["servers.json"]);
  const profiles = read("agents.json");
  assert.ok(Object.keys(read("agent-catalog.json")).every(id => !Object.hasOwn(profiles, id)));
});

test("unified imports cannot fall back to mutable branch downloads", async () => {
  const helpers = await import("./catalog-artifacts.mjs");
  assert.equal(helpers.catalogOptions, undefined);
  assert.equal(helpers.catalogUrl, undefined);
  assert.equal(helpers.download, undefined);
  await assert.rejects(helpers.readSnapshot({}, "agents/gateway.json"), /source/i);
});

test("the shipped resource directory covers every catalog surface and keeps native and CLI links separate", () => {
  const read = name => JSON.parse(readFileSync(new URL("../packages/data/" + name + ".json", import.meta.url)));
  const {links} = read("gateway-directory");
  assert.deepEqual(Object.keys(links).sort(), Object.keys({...read("agents"),...read("agent-catalog")}).sort());
  assert.equal(links.windsurf.access.kind, "download");
  assert.equal(links.windsurf.guides.mcp, "https://docs.devin.ai/desktop/cascade/mcp");
  assert.equal(links.devin.github, "https://github.com/CognitionAI/devin-cli");
});
