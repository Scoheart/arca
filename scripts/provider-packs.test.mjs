import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { readProviderCatalog } from "./provider-packs.mjs";

const hash = bytes => createHash("sha256").update(bytes).digest("hex");

function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), "arca-provider-packs-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  mkdirSync(join(root, "packs"));
  const providers = {};
  const rows = {};
  for (const id of ["alpha", "beta2"]) {
    const provider = { id, name: id, aliases: [id + "-alias"],
      models: { model: { id: "model", name: "Model", type: "chat", canonical_model_id: "lab/model", ...(id === "alpha" ? { free: true, free_quota: {status: "unknown", reason: "no_terms"} } : {}) } } };
    rows[id] = { ...provider, has_free_models: id === "alpha", free_model_count: id === "alpha" ? 1 : 0,
      all_models_free: id === "alpha" };
    providers[id] = { id, name: id, aliases: provider.aliases, model_count: 1, types: ["chat"], pack: "8",
      has_free_models: id === "alpha", free_model_count: id === "alpha" ? 1 : 0, all_models_free: id === "alpha",
      hash: "0".repeat(64), bytes: 1 };
  }
  const source = join(root, "index.json");
  const index = { version: 4, providers };
  const packFile = join(root, "packs", "8.jsonl");
  const saveIndex = () => {
    const bytes = Buffer.from(JSON.stringify(index) + "\n");
    writeFileSync(source, bytes);
    writeFileSync(source + ".sha256", hash(bytes) + "\n");
  };
  const savePack = () => {
    const pack = ["alpha", "beta2"].map(id => Buffer.from(JSON.stringify(rows[id]) + "\n"));
    for (const id of ["alpha", "beta2"]) {
      index.providers[id].hash = hash(Buffer.from(JSON.stringify(rows[id]) + "\n"));
      index.providers[id].bytes = Buffer.byteLength(JSON.stringify(rows[id]) + "\n");
    }
    writeFileSync(packFile, Buffer.concat(pack));
    saveIndex();
  };
  savePack();
  const pack = ["alpha", "beta2"].map(id => Buffer.from(JSON.stringify(rows[id]) + "\n"));
  return { source, index, rows, packFile, pack, saveIndex, savePack };
}

test("reads validated provider packs and uses the index checksum as provenance", async t => {
  const f = fixture(t);
  const { catalog, sha256 } = await readProviderCatalog({ source: f.source });
  assert.deepEqual(Object.keys(catalog), ["alpha", "beta2"]);
  assert.equal(catalog.alpha.models.model.canonical_model_id, "lab/model");
  assert.equal(catalog.alpha.free_model_count, 1);
  assert.equal(catalog.alpha.models.model.free, true);
  assert.equal(sha256, hash(readFileSync(f.source)));
});

test("rejects free-model aggregates that disagree with index, packs, or model flags", async t => {
  for (const change of [
    f => { f.index.providers.alpha.has_free_models = false; f.saveIndex(); },
    f => { f.index.providers.alpha.free_model_count = 0; f.saveIndex(); },
    f => { f.index.providers.alpha.all_models_free = false; f.saveIndex(); },
    f => { f.rows.alpha.free_model_count = 0; f.savePack(); },
    f => { delete f.rows.alpha.models.model.free_quota; f.savePack(); },
    f => { f.rows.alpha.models.model.free = false; f.savePack(); },
    f => { f.rows.beta2.models.model.free = "false"; f.savePack(); },
  ]) {
    const f = fixture(t);
    change(f);
    await assert.rejects(readProviderCatalog({ source: f.source }));
  }
});

test("rejects incompatible or unsafe indexes", async t => {
  for (const change of [
    f => { f.index.version = 2; },
    f => { f.index.version = 3; },
    f => { f.index.providers.alpha.id = "../alpha"; },
    f => { f.index.providers.alpha.pack = "../a"; },
    f => { f.index.providers.alpha.pack = "7"; },
    f => { f.index.providers.alpha.hash = "A".repeat(64); },
    f => { f.index.providers.alpha.model_count = 2; },
  ]) {
    const f = fixture(t);
    change(f);
    f.saveIndex();
    await assert.rejects(readProviderCatalog({ source: f.source }));
  }
});

test("rejects oversized index and aggregate provider declarations", async t => {
  const oversized = fixture(t);
  const bytes = Buffer.concat([readFileSync(oversized.source), Buffer.alloc(4 * 1024 * 1024, 32)]);
  writeFileSync(oversized.source, bytes);
  writeFileSync(oversized.source + ".sha256", hash(bytes) + "\n");
  await assert.rejects(readProviderCatalog({ source: oversized.source }), /index exceeds/i);

  const aggregate = fixture(t);
  aggregate.index.providers.alpha.bytes = 32 * 1024 * 1024;
  aggregate.saveIndex();
  await assert.rejects(readProviderCatalog({ source: aggregate.source }), /declarations exceed/i);
});

test("rejects missing, reordered, extra and corrupted pack rows", async t => {
  for (const change of [
    f => Buffer.concat([f.pack[0]]),
    f => Buffer.concat([f.pack[1], f.pack[0]]),
    f => Buffer.concat([...f.pack, f.pack[0]]),
    f => Buffer.from(Buffer.concat(f.pack).toString().replace("Model", "Other")),
    f => Buffer.concat(f.pack).subarray(0, -1),
  ]) {
    const f = fixture(t);
    writeFileSync(f.packFile, change(f));
    await assert.rejects(readProviderCatalog({ source: f.source }));
  }
});

test("rejects duplicate JSON keys and mismatched index checksums", async t => {
  const f = fixture(t);
  const bytes = Buffer.from('{"version":2,"version":2,"providers":{}}\n');
  writeFileSync(f.source, bytes);
  writeFileSync(f.source + ".sha256", hash(bytes) + "\n");
  await assert.rejects(readProviderCatalog({ source: f.source }), /duplicate/i);
  f.saveIndex();
  writeFileSync(f.source + ".sha256", "0".repeat(64));
  await assert.rejects(readProviderCatalog({ source: f.source }), /checksum/i);
});
