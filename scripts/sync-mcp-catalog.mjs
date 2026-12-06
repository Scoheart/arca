import { catalogOptions, publishSnapshot, readSnapshot } from "./catalog-artifacts.mjs";

const options = catalogOptions();
const { bytes, sha256 } = await readSnapshot(options, "mcps/registry.json");
const entries = JSON.parse(bytes);
if (!Array.isArray(entries) || entries.length === 0) throw new Error("Expected a nonempty MCP registry array.");
const keys = new Set();
for (const entry of entries) {
  const { name, description, tags, config, origin } = entry ?? {};
  const { stdio, http } = config ?? {};
  if (typeof name !== "string" || !name.trim() || typeof description !== "string" ||
      !Array.isArray(tags) || tags.some(tag => typeof tag !== "string") || origin != null ||
      Boolean(stdio) === Boolean(http) ||
      (stdio && (typeof stdio.command !== "string" || !stdio.command.trim())) ||
      (http && (typeof http.url !== "string" || !http.url.startsWith("https://")))) {
    throw new Error(`Invalid curated MCP registry entry: ${name}`);
  }
  const key = JSON.stringify([name, stdio ? "stdio" : "http"]);
  if (keys.has(key)) throw new Error(`Duplicate curated MCP registry entry: ${key}`);
  keys.add(key);
}

const data = new URL("../packages/data/", import.meta.url);
publishSnapshot(new URL("registry.json", data), bytes, options.check);
publishSnapshot(new URL("registry.json.sha256", data), sha256 + "\n", options.check);
console.log(`${options.check ? "Verified" : "Synced"} ${entries.length} Arca MCP templates from shared snapshot ${sha256}.`);
