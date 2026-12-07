import { catalogOptions, publishSnapshot, readSnapshot } from "./catalog-artifacts.mjs";

const options = catalogOptions();
const { bytes, sha256 } = await readSnapshot(options, "mcps/servers.json");
const { servers, metadata } = JSON.parse(bytes);
if (!Array.isArray(servers) || !servers.length || metadata?.count !== servers.length) {
  throw new Error("Expected an MCP Registry response with a matching server count.");
}

const keys = new Set();
for (const { server, _meta } of servers) {
  if (!server || [server.$schema, server.name, server.description, server.version]
      .some(value => typeof value !== "string" || !value.trim())) {
    throw new Error(`Invalid MCP Registry server: ${server?.name}`);
  }
  const recipe = _meta?.["com.scoheart/catalog"]?.arca;
  if (!recipe) continue;
  const { remote, package: packageIndex, stdio, http, tags } = recipe;
  const selected = [remote, packageIndex, stdio, http].filter(value => value !== undefined);
  const name = recipe.name ?? server.title ?? server.name;
  if (typeof name !== "string" || !name.trim() || selected.length !== 1 ||
      !Array.isArray(tags) || tags.some(tag => typeof tag !== "string") ||
      (remote !== undefined && (!Number.isInteger(remote) || !server.remotes?.[remote])) ||
      (packageIndex !== undefined && (!Number.isInteger(packageIndex) || !server.packages?.[packageIndex])) ||
      (stdio !== undefined && (typeof stdio?.command !== "string" || !stdio.command.trim())) ||
      (http !== undefined && (typeof http?.url !== "string" || !http.url.startsWith("https://")))) {
    throw new Error(`Invalid Arca recipe: ${name}`);
  }
  const key = JSON.stringify([name, packageIndex !== undefined || stdio ? "stdio" : "http"]);
  if (keys.has(key)) throw new Error(`Duplicate curated MCP registry entry: ${key}`);
  keys.add(key);
}
if (!keys.size) throw new Error("The shared catalog contains no Arca recipes.");

const data = new URL("../packages/data/", import.meta.url);
publishSnapshot(new URL("servers.json", data), bytes, options.check);
publishSnapshot(new URL("servers.json.sha256", data), sha256 + "\n", options.check);
console.log(`${options.check ? "Verified" : "Synced"} ${keys.size} Arca MCP templates from ${servers.length} shared server records (${sha256}).`);
