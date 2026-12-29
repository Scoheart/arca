import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync, existsSync} from "node:fs";
const root = new URL("../", import.meta.url);
const read = path => readFileSync(new URL(path, root), "utf8");
test("release sources and dependencies belong to one product tree", () => {
  for (const file of ["apps/macos/Package.swift", "apps/runtime/uv.lock", "apps/runtime/sdk/package-lock.json",
                       "apps/runtime/transport/Cargo.lock", "apps/runtime/agw/service.py", "Makefile"])
    assert.ok(existsSync(new URL(file, root)), file);
  assert.match(read("scripts/release-local.sh"), /git archive .*apps\/runtime/);
  for (const file of ["scripts/release-local.sh","apps/macos/Runtime/package.py"])
    assert.doesNotMatch(read(file), /GATEWAY_RUNTIME_SOURCE|tools\/agent-gateway-runtime|git\("show"|LOCK\["overlay"\]/);
});
test("Desktop and Runtime share the reviewed catalog and protocol", () => {
  const {version,ref,sha256,backends} = JSON.parse(read("packages/data/gateway-directory.json"));
  assert.deepEqual(JSON.parse(read("apps/runtime/agw/registry.json")), {version,ref,sha256,backends});
  assert.equal(JSON.parse(read("packages/protocol/control.schema.json")).properties.op.type, "string");
});
test("the cached binary is pinned to reviewed Rust inputs", async () => {
  const {createHash} = await import("node:crypto");
  const lock = JSON.parse(read("apps/macos/Runtime/runtime.lock.json"));
  const inputs = ["COMPAT_VERSION","Cargo.lock","Cargo.toml","build.py","src/main.rs","sync_metadata.rs"];
  assert.deepEqual(lock.inputs, Object.fromEntries(inputs.map(name =>
    [name,createHash("sha256").update(read("apps/runtime/transport/" + name)).digest("hex")])));
});
test("packager accepts only the transport and output path", async () => {
  const {execFileSync} = await import("node:child_process");
  const usage = execFileSync("python3", ["apps/macos/Runtime/package.py","--help"], {encoding:"utf8"});
  assert.match(usage, /\[-h\] binary output/);
});
