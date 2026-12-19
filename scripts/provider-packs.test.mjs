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
  const pack = [];
  for (const id of ["alpha", "beta2"]) {
    const provider = { id, name: id, aliases: [id + "-alias"],
      models: { model: { id: "model", name: "Model", type: "chat", canonical_model_id: "lab/model" } } };
    const bytes = Buffer.from(JSON.stringify(provider) + "\n");
    providers[id] = { id, name: id, aliases: provider.aliases, hash: hash(bytes), bytes: bytes.length,
      model_count: 1, types: ["chat"], pack: "8" };
    pack.push(bytes);
  }
  const source = join(root, "index.json");
  const index = { version: 2, providers };
  const packFile = join(root, "packs", "8.jsonl");
  const saveIndex = () => {
    const bytes = Buffer.from(JSON.stringify(index) + "\n");
    writeFileSync(source, bytes);
    writeFileSync(source + ".sha256", hash(bytes) + "\n");
  };
  saveIndex();
  writeFileSync(packFile, Buffer.concat(pack));
  return { source, index, packFile, pack, saveIndex };
}

test("reads validated provider packs and uses the index checksum as provenance", async t => {
  const f = fixture(t);
  const { catalog, sha256 } = await readProviderCatalog({ source: f.source });
  assert.deepEqual(Object.keys(catalog), ["alpha", "beta2"]);
  assert.equal(catalog.alpha.models.model.canonical_model_id, "lab/model");
  assert.equal(sha256, hash(readFileSync(f.source)));
});

test("rejects incompatible or unsafe indexes", async t => {
  for (const change of [
    f => { f.index.version = 1; },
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
