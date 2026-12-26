import test from "node:test";
import assert from "node:assert/strict";
import { agentSearchRows } from "./agentSearch.ts";

const rows = [
  { id:"codex-desktop", name:"Codex", builtin:true, category:"desktop" },
  { id:"codebuddy", name:"CodeBuddy", builtin:true, category:"IDE" },
  { id:"codex", name:"Codex CLI", builtin:true, category:"cli" },
  { id:"workagent", name:"Work Agent", builtin:false },
];
const find = (query, group = "builtin") =>
  agentSearchRows(rows, ["workagent","codex"], group, query).map(a => a.id);

test("query matches across tabs with exact id, exact title, prefix, then substring", () => {
  assert.deepEqual(find(" Codex ","custom"), ["codex","codex-desktop"]);
  assert.deepEqual(find("work agent"), ["workagent"]);
  assert.deepEqual(find("IDE"), ["codebuddy"]);
  assert.deepEqual(find("codex desk"), ["codex-desktop"]);
  assert.deepEqual(find("not-a-match"), []);
});

test("clearing a query restores the group including pin order", () => {
  assert.deepEqual(find("  ","pinned"), ["workagent","codex"]);
  assert.deepEqual(find("","custom"), ["workagent"]);
  assert.equal(find("").length, 3);
});

test("displayed type is searchable even when the registry category differs", async () => {
  const { agentTypeLabel } = await import("./agentSearch.ts");
  assert.equal(agentTypeLabel("cli"), "CLI");
  assert.equal(agentTypeLabel("ide"), "IDE");
  assert.equal(agentTypeLabel("plugin"), "Extension");
  assert.deepEqual(agentSearchRows(rows, [], "builtin", "code extension", () => "Extension").map(a => a.id),
    ["codex-desktop","codebuddy","codex"]);
});
