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
