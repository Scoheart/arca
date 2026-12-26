import test from "node:test";
import assert from "node:assert/strict";
import { selectLibraryItems, libraryLayout } from "./libraryIndex.ts";

const rows = [{ key:"alpha" }, { key:"beta" }, { key:"gamma" }, { key:"delta" }];
const links = new Map([["alpha",["pi","pi","cursor"]],["beta",["pi"]],["delta",["hidden"]]]);
const select = (items, filter) => selectLibraryItems(items, item => links.get(item.key) ?? [], filter, id => id !== "hidden");
test("The Agent filter counts assets, removes duplicate links and respects existing search", () => {
  const result = select(rows,"pi");
  assert.deepEqual(result.items, rows.slice(0,2));
  assert.deepEqual([...result.counts], [["pi",2],["cursor",1]]);
  assert.deepEqual(select(rows.slice(1),"cursor").items, []);
  assert.equal(select(rows,"").items.length, 4);
});
test("Hidden Agent links never become clickable and are not counted as unassigned", () => {
  const selected = select(rows,null);
  assert.equal(selected.unassigned,1);
  assert.deepEqual(selected.items,[rows[2]]);
  assert.equal(selected.counts.has("hidden"), false);
});
test("Library presentation is stable with missing or old settings", () => {
  assert.equal(libraryLayout(null),"list");
  assert.equal(libraryLayout("invalid"),"list");
  assert.equal(libraryLayout("grid"),"grid");
});

test("Hook editor and review stay mounted when no list items match", async () => {
  const { readFile } = await import("node:fs/promises");
  const source = await readFile(new URL("../components/HooksView.tsx", import.meta.url),"utf8");
  const end = source.indexOf("</ResourceWorkspace>");
  assert.ok(end > 0 && source.indexOf("<HookEditorDialog") > end);
  assert.ok(source.indexOf("<ReviewDialog") > end);
});

test("Library never labels items from domains missing in core inventory as unlinked", async () => {
  const { readFile } = await import("node:fs/promises");
  for (const name of ["Hooks", "Subagents", "StartupAgents"]) {
    const source = await readFile(new URL("../components/"+name+"View.tsx", import.meta.url),"utf8");
    assert.equal(source.includes("observedAgentIndex("), false, name);
  }
});

test("Library links include assigned, disabled and externally present resources irrespective of switch drift", async () => {
  const { linkedAgentIndex } = await import("./consumption.ts");
  const asset = { domain:"model", profile_id:"one" };
  const inventory = {
    consumptions: [
      { agent_id:"A", asset, desired:true, observed:false, enabled:false },
      { agent_id:"B", asset, desired:true, observed:true, enabled:false, observed_enabled:true },
      { agent_id:"C", asset, desired:false, observed:false },
      { agent_id:"A", asset, desired:true, observed:true },
    ],
    external: [
      { agent_id:"D", asset, desired:false, observed:true, observed_enabled:false },
      { agent_id:"E", asset:{domain:"mcp",key:"two"}, desired:false, observed:true },
    ],
  };
  assert.deepEqual([...linkedAgentIndex(inventory,"model")], [["one",["A","B","D"]]]);
  assert.deepEqual([...linkedAgentIndex(inventory,"mcp")], [["two",["E"]]]);
  assert.equal(linkedAgentIndex(null,"model"), null);
  const partial = { ...inventory, capability_errors:[{capability:"mcp",code:"unavailable"}] };
  assert.equal(linkedAgentIndex(partial,"mcp"), null, "an unavailable domain must never be called unlinked");
  assert.deepEqual(linkedAgentIndex(partial,"model").get("one"), ["A","B","D"]);
});

test("The last category follows the displayed resource, including incoming links from Agents", async () => {
  const { readFile } = await import("node:fs/promises");
  const source = await readFile(new URL("../components/Layout.tsx", import.meta.url), "utf8");
  assert.ok(source.includes("setLastCategory(activeResource.id)"));
  assert.ok(source.includes("navigate(lastCategory)"));
});
