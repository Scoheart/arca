import { readFileSync } from "node:fs";
import { digest } from "./catalog-artifacts.mjs";

const resourceNames = ["agents.json", "agent-launchers.json", "instruction-files.json",
  "agent-catalog.json", "gateway-directory.json", "provider-runtime.json", "model-protocols.json",
  "provider-templates.json", "provider-models.json", "servers.json"];
const file = value => JSON.stringify(value, null, 2) + "\n";
const safe = path => typeof path === "string" && path.startsWith("~/") &&
  !/[\\\x00-\x1f:%]/.test(path) && path.slice(2).split("/").every(part => part && part !== ".." && part !== ".");

// The public schema describes portable resources. The native writers retain
// their own allowlists for formats, capabilities and executable arguments.
export function projectAgents(snapshot) {
  if (snapshot.version !== 1 || !Array.isArray(snapshot.agents) || !snapshot.agents.length ||
      !Array.isArray(snapshot.instructions) || !snapshot.launchers || !snapshot.plugin_hosts) {
    throw new Error("Invalid Agent configuration snapshot");
  }
  const agents = Object.create(null);
  const launchers = { ...snapshot.launchers };
  for (const { id, capabilities, launcher, ...identity } of snapshot.agents) {
    if (!/^[a-z0-9][a-z0-9_-]*$/.test(id) || Object.hasOwn(agents, id) ||
        Object.hasOwn(launchers, id) || !identity.name || !capabilities?.mcp) {
      throw new Error("Invalid or duplicate agent");
    }
    const { mcp, plugins, ...rest } = capabilities;
    const paths = [mcp.global, rest.skills?.global_dir, rest.subagents?.global_dir,
      rest.hooks?.config_file, rest.startup_agents?.global_dir, rest.startup_agents?.config_file,
      ...rest.models?.paths ?? [], ...(rest.skills?.aliases ?? []).map(alias => alias.global_dir)];
    if (paths.some(path => path != null && !safe(path))) throw new Error("Unsafe configuration template");
    if (launcher) launchers[id] = launcher;
    agents[id] = { ...identity, ...mcp, ...rest };
    if (plugins) {
      const host = snapshot.plugin_hosts[plugins.host];
      if (!host || !safe(host.root) || !host.paths.every(path => safe(path) && path.startsWith(host.root + "/"))) {
        throw new Error("Invalid plugin host");
      }
      agents[id].plugins = { ...plugins, ...host };
    }
  }
  const declared = new Set();
  for (const profile of snapshot.instructions) {
    for (const id of profile.agent_ids) {
      if (!Object.hasOwn(agents, id) || declared.has(id)) throw new Error("Invalid instruction ownership");
      declared.add(id);
    }
  }
  return {
    "agents.json": file(agents),
    "agent-launchers.json": file(launchers),
    "instruction-files.json": file({ schema_version: 1, profiles: snapshot.instructions }),
  };
}

export function verifyAgentResources(base) {
  const lock = JSON.parse(readFileSync(new URL("agent-config.lock.json", base), "utf8"));
  if (lock.version !== 1 || !/^[a-f0-9]{40}$/.test(lock.ref) || !/^[a-f0-9]{64}$/.test(lock.sha256)) {
    throw new Error("Invalid Agent configuration lock");
  }
  for (const name of resourceNames) {
    const data = readFileSync(new URL(name, base));
    if (digest(data) !== lock.files[name]) throw new Error(name + " drifted from the AI Registry projection");
  }
  const directory = JSON.parse(readFileSync(new URL("gateway-directory.json", base)));
  if (directory.ref !== lock.ref || lock.sources.agents !== lock.sha256 ||
      lock.sources.mcps !== lock.files["servers.json"] || directory.sha256 !== lock.sources.gateway ||
      lock.sources.models !== JSON.parse(readFileSync(new URL("provider-templates.json", base))).sha256) {
    throw new Error("Catalog projections must share one AI Registry revision");
  }
  return lock;
}
