import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { parseArgs } from "node:util";
import { digest, publishSnapshot, readSnapshot } from "./catalog-artifacts.mjs";
import { projectAgents, verifyAgentResources } from "./agent-config.mjs";
import { readProviderCatalog } from "./provider-packs.mjs";
import { projectProviders } from "./sync-provider-catalog.mjs";
import { validateMCP } from "./sync-mcp-catalog.mjs";
import { syncProviderIcons } from "./sync-provider-icons.mjs";

const base = new URL("../packages/data/", import.meta.url);
const lockURL = new URL("agent-config.lock.json", base);
const { values: { source, ref: requested, check } } = parseArgs({
  options: { source: {type: "string"}, ref: {type: "string"}, check: {type: "boolean", default: false} },
});
const current = JSON.parse(readFileSync(lockURL));
const ref = requested ?? current.ref;
if (!/^[a-f0-9]{40}$/.test(ref)) throw new Error("Pin a reviewed AI Registry commit with --ref.");
const json = value => JSON.stringify(value, null, 2) + "\n";
const temp = mkdtempSync(join(tmpdir(), "gateway-catalog-"));
try {
  // Always read Git objects from one immutable commit, including when a local checkout has edits.
  const repo = source ? resolve(source) : join(temp, "registry");
  if (!source) {
    execFileSync("git", ["init", "--quiet", repo]);
    execFileSync("git", ["-C", repo, "fetch", "--depth=1", "--quiet", "https://github.com/Scoheart/ai-registry.git", ref]);
  }
  const bytes = execFileSync("git", ["-C", repo, "archive", ref, "--", "dist/agents", "dist/models/index.json",
    "dist/models/index.json.sha256", "dist/models/packs", "dist/models/icons", "dist/models/icons.sha256",
    "dist/mcps/servers.json", "dist/mcps/servers.json.sha256"], { maxBuffer: 128 * 1024 * 1024 });
  execFileSync("tar", ["-xf", "-", "-C", temp], {input: bytes});
  const from = name => ({source: join(temp, "dist", name), check});
  const index = from("models/index.json");
  const [config, gateway, models, mcps] = await Promise.all([
    readSnapshot(from("agents/configurations.json")), readSnapshot(from("agents/gateway.json")),
    readProviderCatalog(index), readSnapshot(from("mcps/servers.json")),
  ]);
  const snapshot = JSON.parse(config.bytes);
  const profiles = projectAgents(snapshot);
  const { version, discovery, links, backends, templates, protocols, providers } = JSON.parse(gateway.bytes);
  const clients = new Set(snapshot.agents.map(item => item.id));
  if (version !== 1 || !templates?.length || !Object.keys(backends).length) throw new Error("Invalid Gateway directory");
  for (const id of Object.keys(discovery)) {
    if (clients.has(id) || !/^[a-z0-9][a-z0-9_-]*$/.test(id)) throw new Error("Invalid discovery identity");
    clients.add(id);
  }
  if (!links || Object.keys(links).length !== clients.size || [...clients].some(id => !Object.hasOwn(links, id))) {
    throw new Error("Missing or orphaned Agent resources");
  }
  for (const backend of Object.values(backends)) {
    if (!clients.has(backend.agent)) throw new Error("Unknown backend identity");
  }
  const {output, entries} = projectProviders(models.catalog, models.sha256, protocols, providers);
  const count = validateMCP(mcps.bytes);
  const sources = {agents: config.sha256, gateway: gateway.sha256, models: models.sha256, mcps: mcps.sha256};
  const files = {...profiles, ...Object.fromEntries(output),
    "agent-catalog.json": json(discovery),
    "gateway-directory.json": json({version, ref, sha256: gateway.sha256, backends, templates, links}),
    "model-protocols.json": json(protocols), "provider-runtime.json": json(providers), "servers.json": mcps.bytes};
  const lock = { version, ref, sha256: config.sha256, count: snapshot.agents.length, sources,
    files: Object.fromEntries(Object.entries(files).map(([name, data]) => [name, digest(data)])) };
  if (!requested && JSON.stringify(lock.sources) !== JSON.stringify(current.sources)) throw new Error("Unexpected source digests");
  await syncProviderIcons(index, models.catalog, entries);
  for (const [name, data] of Object.entries(files)) publishSnapshot(new URL(name, base), data, check);
  publishSnapshot(new URL("servers.json.sha256", base), mcps.sha256 + "\n", check);
  publishSnapshot(new URL("../apps/runtime/agw/registry.json", import.meta.url),
    json({version, ref, sha256: gateway.sha256, backends}), check);
  publishSnapshot(lockURL, json(lock), check);
  verifyAgentResources(base);
  console.log("AI Registry %s · %d clients · %d providers · %d MCP recipes · %d templates",
    ref, clients.size, entries.length, count, templates.length);
} finally {
  rmSync(temp, {recursive: true, force: true});
}
