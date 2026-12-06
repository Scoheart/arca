import { createHash } from "node:crypto";
import { readFileSync, renameSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { parseArgs } from "node:util";

const { values: options } = parseArgs({
  options: { check: { type: "boolean" }, source: { type: "string" }, ref: { type: "string" } },
});
if (options.source && options.ref) throw new Error("Use either --source or --ref.");
if (options.ref && !/^[0-9a-f]{40}$/.test(options.ref)) throw new Error("--ref requires a full Git commit SHA.");

const data = new URL("../packages/data/", import.meta.url);
const readJson = (name) => JSON.parse(readFileSync(new URL(name, data), "utf8"));
const definitions = readJson("model-protocols.json");
const runtime = readJson("provider-runtime.json");
const paths = new Map(definitions.map(({ id, endpoint_path }) => [id, endpoint_path]));
const sourceRef = options.ref ?? "main";
const url = `https://raw.githubusercontent.com/Scoheart/model-providers/${sourceRef}/data/model-providers.json`;

const protocols = {
  "openai-compatible": "openai-completions",
  "openai-responses": "openai-responses",
  anthropic: "anthropic-messages",
  gemini: "gemini-generate-content",
  "gemini-interactions": "gemini-interactions",
  "bedrock-converse": "aws-bedrock-converse",
};
async function fetchFile(url) {
  const response = await fetch(url, { redirect: "error", signal: AbortSignal.timeout(30_000) });
  if (!response.ok) throw new Error(`Catalog download returned HTTP ${response.status}`);
  return Buffer.from(await response.arrayBuffer());
}

const [bytes, checksum] = options.source
  ? [readFileSync(resolve(options.source)), readFileSync(resolve(options.source) + ".sha256")]
  : await Promise.all([fetchFile(url), fetchFile(url + ".sha256")]);
const sha256 = createHash("sha256").update(bytes).digest("hex");
if (checksum.toString("utf8").trim() !== sha256) throw new Error("Shared provider catalog checksum mismatch.");

const catalog = JSON.parse(bytes);
if (!catalog || typeof catalog !== "object" || Array.isArray(catalog) || !Object.keys(catalog).length) {
  throw new Error("Expected a nonempty Models.dev provider map.");
}

function httpsUrl(value, endpoint = false) {
  if (value == null) return null;
  const url = typeof value === "string" && URL.parse(value);
  if (!url || url.protocol !== "https:" || url.username || url.password ||
      /\s|\\/u.test(value) || (endpoint && (url.search || url.hash || /[<>{}]|%3[ce]|%7[bd]/i.test(value)))) {
    throw new Error("Invalid public provider URL in shared catalog.");
  }
  return endpoint ? url.origin + url.pathname.replace(/\/+$/, "") : url.href;
}

function buildRoutes(id, provider, policy) {
  const routes = (provider.connections ?? []).map(({ protocol, base_url, auth_required }) => {
    if (!Object.hasOwn(protocols, protocol)) throw new Error(`Unsupported catalog protocol for ${id}`);
    const kind = protocols[protocol];
    const url = httpsUrl(base_url, true);
    const basePath = policy.base_paths?.[kind];
    if (basePath !== undefined && (!url || !basePath.startsWith("/") || basePath.startsWith("//") ||
        /[?#\\\s]/u.test(basePath))) {
      throw new Error(`Invalid base path override for ${id}`);
    }
    const base = policy.local_base_url ??
      (basePath === undefined ? url : new URL(url).origin + basePath.replace(/\/+$/, ""));
    if (policy.local_base_url && !/^http:\/\/(?:localhost|127\.0\.0\.1):\d+\/v1$/.test(base)) {
      throw new Error(`Invalid local preset for ${id}`);
    }
    const path = policy.endpoint_paths?.[kind] ??
      (url && kind === "anthropic-messages" ? "/messages" : paths.get(kind));
    if (!path?.startsWith("/") || path.startsWith("//") || /[?#\\\s]/u.test(path)) {
      throw new Error(`Invalid request path for ${id}`);
    }
    const fullUrl = base && base + path;
    const defaultPath = paths.get(kind);
    return { kind, base, path, fullUrl, auth_required,
      defaultBase: fullUrl?.endsWith(defaultPath) ? fullUrl.slice(0, -defaultPath.length) : base };
  });
  const candidates = routes.filter(route => !policy.origin || (route.base && new URL(route.base).origin === policy.origin));
  if (policy.default_protocol && !candidates.some(route => route.kind === policy.default_protocol)) {
    throw new Error(`Preferred protocol is missing for ${id}`);
  }
  const primary = candidates.find(route => route.kind === policy.default_protocol) ?? candidates[0];
  if (!primary) return null;
  const origin = primary.base ? new URL(primary.base).origin : null;
  const byKind = new Map([[primary.kind, primary]]);
  for (const route of candidates) {
    if (!byKind.has(route.kind) && (route.base ? new URL(route.base).origin : null) === origin) {
      byKind.set(route.kind, route);
    }
  }
  const chosen = [...byKind.values()];
  const base = chosen.every(route => route.defaultBase === primary.defaultBase) ? primary.defaultBase : origin;
  return {
    primary,
    base,
    protocols: Object.fromEntries(chosen.toSorted((a, b) => a.kind.localeCompare(b.kind, "en"))
      .map(route => [route.kind, { endpoint_path: base ? route.fullUrl.slice(base.length) : route.path }])),
    additionalEndpoints: chosen.slice(1).flatMap(route => route.defaultBase ? [{
      protocol: route.kind, base_url: route.defaultBase,
    }] : []),
  };
}

const entries = [];
const models = Object.create(null);
const kinds = new Set();
for (const [id, provider] of Object.entries(catalog)) {
  if (!/^[a-z0-9][a-z0-9._-]*$/i.test(id) || !provider || provider.id !== id || typeof provider.name !== "string" ||
      !provider.models || typeof provider.models !== "object" || Array.isArray(provider.models)) {
    throw new Error(`Invalid Models.dev provider record: ${id}`);
  }
  const policy = Object.hasOwn(runtime, id) ? runtime[id] : {};
  const connection = buildRoutes(id, provider, policy);
  if (!connection) continue;
  const { primary, base, protocols, additionalEndpoints } = connection;
  const kind = policy.kind ?? id;
  if (kinds.has(kind)) throw new Error(`Duplicate Arca provider kind: ${kind}`);
  kinds.add(kind);
  const docs = httpsUrl(provider.doc);
  const portal = httpsUrl(provider.api_key_url) ?? docs;
  const auth = policy.auth ?? (primary.auth_required === false ? "none" : undefined);
  const seed = policy.seed?.map(entry => {
    const item = typeof entry === "string" ? { id: entry } : entry;
    if (!Object.hasOwn(provider.models, item.id)) throw new Error(`Missing model ${id}/${item.id} in shared catalog`);
    return { id: item.id, name: item.name ?? null, context_length: item.context ?? null };
  });
  const bundledModels = Object.entries(provider.models).flatMap(([id, model]) => {
    if (model.status === "deprecated" || model.type && model.type !== "language") return [];
    if (model.modalities?.output && !model.modalities.output.includes("text")) return [];
    return [{ id, name: model.name, context_length: model.limit?.context ?? null }];
  });
  if (seed?.length || bundledModels.length) {
    models[kind] = {
      ...(seed?.length ? { seed } : {}),
      ...(bundledModels.length ? { catalog: bundledModels } : {}),
    };
  }
  // Listing requires a verified adapter, an explicit user URL, or bundled model
  // IDs. An inferred /models URL does not establish endpoint behavior.
  const defaultDiscovery = primary.kind === "aws-bedrock-converse" || !primary.base
    ? (bundledModels.length ? "static" : "manual")
    : "live";
  const discovery = policy.discovery ?? defaultDiscovery;
  const aliases = [...new Set([id, ...(provider.aliases ?? []), ...(provider.search_names ?? [])])].filter(alias => alias !== kind);
  entries.push({
    id: kind,
    catalog_id: id,
    name: policy.display_name ?? provider.name,
    aliases,
    docs_url: kind === "custom" ? null : docs,
    portal: kind === "custom" || !portal ? null : {
      url: portal, kind: policy.portal_kind ?? (portal === docs ? "setup" : "console"),
    },
    default_base_url: primary.defaultBase,
    default_protocol: primary.kind,
    additional_endpoints: additionalEndpoints,
    base_url: base,
    protocols,
    ...(auth ? { default_auth_requirement: auth } : {}),
    category: policy.category ?? "gateway",
    setup: policy.setup ?? null,
    model_discovery_supported: discovery !== "manual",
    discovery,
  });
}
if (!entries.some(entry => entry.id === "custom")) throw new Error("The shared catalog must include Custom Provider.");
const byId = (a, b) => a.id.localeCompare(b.id, "en");
const output = new Map([
  ["provider-templates.json", JSON.stringify({ sha256, protocols: definitions, providers: entries.sort(byId) }, null, 2) + "\n"],
  ["provider-models.json", "{\n" + Object.entries(models).sort(([a], [b]) => a.localeCompare(b, "en"))
    .map(([id, provider]) => `  ${JSON.stringify(id)}: ${JSON.stringify(provider)}`).join(",\n") + "\n}\n"],
]);

for (const [name, contents] of output) {
  const target = new URL(name, data);
  if (options.check) {
    if (readFileSync(target, "utf8") !== contents) throw new Error(`${name} needs npm run catalog:sync.`);
  } else {
    const temporary = new URL(`.${name}.${process.pid}.tmp`, data);
    writeFileSync(temporary, contents, { flag: "wx" });
    renameSync(temporary, target);
  }
}
console.log(`${options.check ? "Verified" : "Synced"} ${entries.length} Arca providers from shared snapshot ${sha256}.`);
