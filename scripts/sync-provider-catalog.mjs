import { readFileSync } from "node:fs";
import { catalogOptions, publishSnapshot } from "./catalog-artifacts.mjs";
import { readProviderCatalog } from "./provider-packs.mjs";
import { syncProviderIcons } from "./sync-provider-icons.mjs";

const options = catalogOptions();
const data = new URL("../packages/data/", import.meta.url);
const readJson = (name) => JSON.parse(readFileSync(new URL(name, data), "utf8"));
const definitions = readJson("model-protocols.json");
const runtime = readJson("provider-runtime.json");
const paths = new Map(definitions.map(({ id, endpoint_path }) => [id, endpoint_path]));

const protocols = {
  "openai-compatible": "openai-completions",
  "openai-responses": "openai-responses",
  anthropic: "anthropic-messages",
  gemini: "gemini-generate-content",
  "gemini-interactions": "gemini-interactions",
  "bedrock-converse": "aws-bedrock-converse",
};

const { catalog, sha256 } = await readProviderCatalog(options);

// Validate all configured seeds, including providers without a callable route.
for (const [id, policy] of Object.entries(runtime)) {
  const seen = new Set();
  if (policy.seed !== undefined && !Array.isArray(policy.seed)) throw new Error("Invalid seed policy for " + id);
  for (const seed of policy.seed ?? []) {
    const key = typeof seed === "string" ? seed : seed?.id;
    if (typeof key !== "string" || seen.has(key) || !Object.hasOwn(catalog[id]?.models ?? {}, key)) {
      throw new Error("Missing or duplicate model seed for " + id);
    }
    seen.add(key);
  }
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
    const model = provider.models[item.id];
    if (!model) throw new Error(`Missing model ${id}/${item.id} in shared catalog`);
    return { id: item.id, name: item.name ?? null, context_length: item.context ?? null, free: model.free === true };
  });
  const bundledModels = Object.entries(provider.models).flatMap(([id, model]) => {
    if (model.status === "deprecated" || model.type && !["language", "chat"].includes(model.type)) return [];
    if (model.modalities?.output && !model.modalities.output.includes("text")) return [];
    return [{ id, name: model.name, context_length: model.limit?.context ?? null, free: model.free === true }];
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
    has_free_models: provider.has_free_models,
    free_model_count: provider.free_model_count,
    all_models_free: provider.all_models_free,
    ...(provider.free_until ? { free_until: provider.free_until } : {}),
  });
}
if (!entries.some(entry => entry.id === "custom")) throw new Error("The shared catalog must include Custom Provider.");
const byId = (a, b) => a.id.localeCompare(b.id, "en");
const output = new Map([
  ["provider-templates.json", JSON.stringify({ sha256, protocols: definitions, providers: entries.sort(byId) }, null, 2) + "\n"],
  ["provider-models.json", "{\n" + Object.entries(models).sort(([a], [b]) => a.localeCompare(b, "en"))
    .map(([id, provider]) => `  ${JSON.stringify(id)}: ${JSON.stringify(provider)}`).join(",\n") + "\n}\n"],
]);

await syncProviderIcons(options, catalog, entries);
for (const [name, contents] of output) {
  publishSnapshot(new URL(name, data), contents, options.check);
}
console.log(`${options.check ? "Verified" : "Synced"} ${entries.length} Arca providers from shared snapshot ${sha256}.`);
