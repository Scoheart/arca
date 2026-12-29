import { createHash } from "node:crypto";
import { readFileSync, renameSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

export function digest(bytes) {
  return createHash("sha256").update(bytes).digest("hex");
}

export async function readSnapshot(options, path) {
  if (!options.source) throw new Error("Expected an extracted Registry source");
  const current = resolve(options.source);
  const bytes = readFileSync(current);
  const checksum = readFileSync(current + ".sha256");
  const sha256 = digest(bytes);
  if (checksum.toString("utf8").trim() !== sha256) throw new Error(`Shared catalog checksum mismatch: ${path ?? current}`);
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
