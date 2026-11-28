import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { extname, join } from "node:path";
import { fileURLToPath } from "node:url";

const shared = new URL("../../packages/provider-icons/", import.meta.url);
const directory = new URL("assets/", shared);
const artwork = new Map();
for (const file of readdirSync(directory).sort()) {
  const extension = extname(file);
  if (![".png", ".svg", ".webp", ".ico"].includes(extension)) continue;
  const id = file.slice(0, -extension.length);
  if (artwork.has(id)) throw new Error("Duplicate provider icon " + id);
  artwork.set(id, new URL(file, directory));
}

const aliases = JSON.parse(readFileSync(new URL("aliases.json", shared), "utf8"));
const index = Object.fromEntries([...artwork.keys()].map(id => [id, "provider-" + id]));
for (const [id, target] of Object.entries(aliases)) {
  if (!artwork.has(target)) throw new Error("Missing provider icon target " + target);
  index[id] = index[target];
}

const generated = fileURLToPath(new URL("Generated/", import.meta.url));
mkdirSync(generated, { recursive: true });
const staging = mkdtempSync(join(generated, ".provider-icons-"));
const catalog = join(staging, "ProviderIcons.xcassets");
const info = { author: "xcode", version: 1 };

try {
  mkdirSync(catalog);
  writeFileSync(join(catalog, "Contents.json"), JSON.stringify({ info }) + "\n");
  for (const [id, file] of artwork) {
    const set = join(catalog, "provider-" + id + ".imageset");
    mkdirSync(set);
    execFileSync("/usr/bin/sips", ["-s", "format", "png", "-Z", "144", fileURLToPath(file), "--out", join(set, "icon.png")]);
    writeFileSync(join(set, "Contents.json"), JSON.stringify({
      images: [{ filename: "icon.png", idiom: "universal" }],
      info,
      properties: { "template-rendering-intent": "original" },
    }) + "\n");
  }
  const indexFile = join(staging, "ProviderIconIndex.json");
  writeFileSync(indexFile, JSON.stringify(index, null, 2) + "\n");
  const destination = join(generated, "ProviderIcons.xcassets");
  rmSync(destination, { force: true, recursive: true });
  renameSync(catalog, destination);
  renameSync(indexFile, join(generated, "ProviderIconIndex.json"));
  console.log(Object.keys(index).length + " provider icon mappings from shared artwork");
} finally {
  rmSync(staging, { force: true, recursive: true });
}
