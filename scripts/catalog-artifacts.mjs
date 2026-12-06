import { createHash } from "node:crypto";
import { readFileSync, renameSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { parseArgs } from "node:util";

export function catalogOptions() {
  const { values } = parseArgs({
    options: { check: { type: "boolean" }, source: { type: "string" }, ref: { type: "string" } },
  });
  if (values.source && values.ref) throw new Error("Use either --source or --ref.");
  if (values.ref && !/^[0-9a-f]{40}$/.test(values.ref)) throw new Error("--ref requires a full Git commit SHA.");
  return values;
}

export function catalogUrl(ref, path) {
  return `https://raw.githubusercontent.com/Scoheart/model-providers/${ref ?? "main"}/dist/${path}`;
}

export async function download(url) {
  const response = await fetch(url, { redirect: "error", signal: AbortSignal.timeout(30_000) });
  if (!response.ok) throw new Error(`Catalog download returned HTTP ${response.status}: ${url}`);
  return Buffer.from(await response.arrayBuffer());
}

export function digest(bytes) {
  return createHash("sha256").update(bytes).digest("hex");
}

export async function readSnapshot(options, path) {
  const current = options.source && resolve(options.source);
  const url = catalogUrl(options.ref, path);
  const [bytes, checksum] = current
    ? [readFileSync(current), readFileSync(current + ".sha256")]
    : await Promise.all([download(url), download(url + ".sha256")]);
  const sha256 = digest(bytes);
  if (checksum.toString("utf8").trim() !== sha256) throw new Error(`Shared catalog checksum mismatch: ${path}`);
  return { bytes, sha256 };
}

export function publishSnapshot(target, contents, check) {
  const bytes = Buffer.isBuffer(contents) ? contents : Buffer.from(contents);
  if (check) {
    if (!readFileSync(target).equals(bytes)) throw new Error(`${target.pathname} needs catalog sync.`);
  } else {
    const temporary = new URL(target);
    temporary.pathname += `.${process.pid}.tmp`;
    writeFileSync(temporary, bytes, { flag: "wx" });
    renameSync(temporary, target);
  }
}
