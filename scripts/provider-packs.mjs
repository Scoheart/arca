import {validModelQuotas} from "./free-quota.mjs";
import { readFile } from "node:fs/promises";
import { dirname, join, resolve, basename } from "node:path";
import { isDeepStrictEqual } from "node:util";
import { digest, readSnapshot } from "./catalog-artifacts.mjs";

const providerId = /^[a-z0-9][a-z0-9._-]{0,249}$/;
const reserved = new Set(["__proto__", "constructor", "prototype"]);
const hash = /^[0-9a-f]{64}$/;
const maxIndexBytes = 4 * 1024 * 1024;
const maxDeclaredBytes = 32 * 1024 * 1024;
const indexFields = new Set(["id", "name", "doc", "aliases", "search_names", "hash", "bytes", "model_count", "types", "pack",
  "has_free_models", "free_model_count", "all_models_free", "free_until"]);
const providerFields = new Set(["id", "name", "npm", "api", "models_url", "api_key_url", "doc", "icon",
  "connections", "aliases", "search_names", "source", "sources", "free_until", "models",
  "has_free_models", "free_model_count", "all_models_free"]);
const record = value => value !== null && typeof value === "object" && !Array.isArray(value);
const strings = value => Array.isArray(value) && value.every(item => typeof item === "string");
const validId = id => typeof id === "string" && providerId.test(id) && !reserved.has(id);

// JSON.parse accepts duplicate object keys. Reject them at every depth before
// using an index or a provider row as authoritative data.
function strictJson(bytes) {
  let text, value;
  try {
    text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
    value = JSON.parse(text);
  } catch {
    throw new Error("Invalid shared catalog JSON.");
  }
  const stack = [];
  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (char === "{") stack.push(new Set());
    else if (char === "[") stack.push(null);
    else if (char === "}" || char === "]") stack.pop();
    else if (char === '"') {
      const start = i++;
      while (i < text.length && text[i] !== '"') {
        if (text[i] === "\\") i++;
        i++;
      }
      let next = i + 1;
      while (/\s/.test(text[next] ?? "") && next < text.length) next++;
      if (text[next] === ":") {
        const keys = stack.at(-1);
        const key = JSON.parse(text.slice(start, i + 1));
        if (!(keys instanceof Set) || reserved.has(key) || keys.has(key)) throw new Error("Duplicate or unsafe shared catalog key.");
        keys.add(key);
      }
    }
  }
  return value;
}

function validateIndex(index) {
  if (!record(index) || index.version !== 4 || Object.keys(index).some(key => !["version", "providers"].includes(key)) ||
      !record(index.providers) || !Object.keys(index.providers).length) throw new Error("Invalid shared provider index.");
  const groups = new Map();
  let declaredBytes = 0;
  for (const [id, entry] of Object.entries(index.providers)) {
    if (!validId(id) || !record(entry) || Object.keys(entry).some(key => !indexFields.has(key)) ||
        entry.id !== id || typeof entry.name !== "string" || !entry.name ||
        (entry.doc !== undefined && typeof entry.doc !== "string") ||
        (entry.free_until !== undefined && typeof entry.free_until !== "string") ||
        (entry.aliases !== undefined && !strings(entry.aliases)) ||
        (entry.search_names !== undefined && !strings(entry.search_names)) ||
        typeof entry.hash !== "string" || !hash.test(entry.hash) ||
        !Number.isSafeInteger(entry.bytes) || entry.bytes < 1 ||
        !Number.isSafeInteger(entry.model_count) || entry.model_count < 0 ||
        typeof entry.has_free_models !== "boolean" ||
        !Number.isSafeInteger(entry.free_model_count) || entry.free_model_count < 0 || entry.free_model_count > entry.model_count ||
        typeof entry.all_models_free !== "boolean" ||
        entry.has_free_models !== (entry.free_model_count > 0) ||
        entry.all_models_free !== (entry.model_count > 0 && entry.free_model_count === entry.model_count) ||
        !strings(entry.types) || typeof entry.pack !== "string" || !/^[0-9a-f]$/.test(entry.pack)) {
      throw new Error("Invalid shared provider index entry.");
    }
    if (digest(Buffer.from(id, "utf8"))[0] !== entry.pack) {
      throw new Error("Incorrect shared provider pack group.");
    }
    declaredBytes += entry.bytes;
    if (declaredBytes > maxDeclaredBytes) throw new Error("Shared provider declarations exceed the size limit.");
    if (!groups.has(entry.pack)) groups.set(entry.pack, []);
    groups.get(entry.pack).push(id);
  }
  for (const ids of groups.values()) ids.sort();
  return groups;
}

function readPack(bytes, ids, index, catalog) {
  let start = 0;
  for (const id of ids) {
    const end = bytes.indexOf(10, start);
    if (end < 0) throw new Error("Missing shared provider pack row.");
    const row = bytes.subarray(start, end + 1);
    const entry = index.providers[id];
    if (row.includes(13) || row.length !== entry.bytes || digest(row) !== entry.hash) {
      throw new Error("Shared provider pack row checksum or size mismatch.");
    }
    const provider = strictJson(row);
    if (!record(provider) || Object.keys(provider).some(key => !providerFields.has(key)) ||
        provider.id !== id || provider.name !== entry.name || provider.doc !== entry.doc ||
        !isDeepStrictEqual(provider.aliases, entry.aliases) ||
        !isDeepStrictEqual(provider.search_names, entry.search_names) || !record(provider.models) ||
        provider.free_until !== entry.free_until ||
        typeof provider.has_free_models !== "boolean" ||
        !Number.isSafeInteger(provider.free_model_count) || provider.free_model_count < 0 ||
        provider.free_model_count > entry.model_count || typeof provider.all_models_free !== "boolean" ||
        provider.has_free_models !== entry.has_free_models ||
        provider.free_model_count !== entry.free_model_count || provider.all_models_free !== entry.all_models_free) {
      throw new Error("Shared provider pack metadata mismatch.");
    }
    if (!validModelQuotas(provider.models)) throw new Error("Invalid model quota.");
    const models = Object.entries(provider.models);
    if (models.length !== entry.model_count || models.some(([key, model]) => !record(model) || model.id !== key ||
      (model.free !== undefined && typeof model.free !== "boolean"))) {
      throw new Error("Shared provider pack model identity or count mismatch.");
    }
    const freeModelCount = models.filter(([, model]) => model.free === true).length;
    if (freeModelCount !== entry.free_model_count || (freeModelCount > 0) !== entry.has_free_models ||
        (models.length > 0 && freeModelCount === models.length) !== entry.all_models_free) {
      throw new Error("Shared provider pack free-model summary mismatch.");
    }
    const types = [...new Set(models.flatMap(([, model]) => typeof model.type === "string" ? [model.type] : []))].sort();
    if (!isDeepStrictEqual(types, entry.types)) throw new Error("Shared provider pack model types mismatch.");
    catalog[id] = provider;
    start = end + 1;
  }
  if (start !== bytes.length) throw new Error("Unexpected shared provider pack rows.");
}

export async function readProviderCatalog(options) {
  if (options.source && basename(resolve(options.source)) !== "index.json") {
    throw new Error("Local provider source must be index.json.");
  }
  const { bytes, sha256 } = await readSnapshot(options, "models/index.json");
  if (bytes.length > maxIndexBytes) throw new Error("Shared provider index exceeds the size limit.");
  const index = strictJson(bytes);
  const groups = validateIndex(index);
  const catalog = Object.create(null);
  const packs = [...groups];
  let cursor = 0;
  async function worker() {
    while (cursor < packs.length) {
      const [pack, ids] = packs[cursor++];
      const file = "packs/" + pack + ".jsonl";
      const data = await readFile(join(dirname(resolve(options.source)), file));
      readPack(data, ids, index, catalog);
    }
  }
  await Promise.all(Array.from({ length: Math.min(4, packs.length) }, worker));
  return { catalog: Object.fromEntries(Object.entries(catalog).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)), sha256 };
}
