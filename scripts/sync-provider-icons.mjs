import { readFileSync, readdirSync, unlinkSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { catalogUrl, digest, download, publishSnapshot } from "./catalog-artifacts.mjs";

const directory = new URL("../packages/provider-icons/", import.meta.url);
const assets = new URL("assets/", directory);
const iconName = /^([a-z0-9][a-z0-9._-]*)\.(png|svg|webp|ico)$/;

export async function syncProviderIcons(options, catalog, providers) {
  const local = options.source && dirname(resolve(options.source));
  let manifest;
  if (local) {
    try {
      manifest = readFileSync(join(local, "icons.sha256"), "utf8");
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
      // A bare --source file can still refresh the models from local fixtures.
      return;
    }
  } else {
    manifest = (await download(catalogUrl(options.ref, "models/icons.sha256"))).toString("utf8");
  }

  const files = new Map();
  const names = new Set();
  for (const line of manifest.trimEnd().split("\n")) {
    const match = /^([0-9a-f]{64})  (.+)$/.exec(line);
    const file = match?.[2];
    const name = file && iconName.exec(file)?.[1];
    if (!name || names.has(name)) throw new Error(`Invalid or duplicate provider icon: ${file}`);
    files.set(file, match[1]);
    names.add(name);
  }

  const aliases = new Map();
  const kinds = new Map(providers.map(({ catalog_id, id }) => [catalog_id, id]));
  for (const [id, provider] of Object.entries(catalog)) {
    if (provider.icon == null) continue;
    if (!files.has(provider.icon)) throw new Error(`Missing shared icon for provider ${id}.`);
    const icon = iconName.exec(provider.icon)[1];
    for (const alias of [id, kinds.get(id)]) {
      if (alias && alias !== icon) aliases.set(alias, icon);
    }
  }

  async function getChangedIcon([file, sha256]) {
    const target = new URL(file, assets);
    try {
      if (digest(readFileSync(target)) === sha256) return null;
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
    }
    if (options.check) throw new Error(`${target.pathname} needs catalog sync.`);
    const bytes = local
      ? readFileSync(join(local, "icons", file))
      : await download(catalogUrl(options.ref, `models/icons/${file}`));
    if (digest(bytes) !== sha256) throw new Error(`Shared provider icon checksum mismatch: ${file}`);
    return [target, bytes];
  }

  const stale = readdirSync(assets).filter(file => iconName.test(file) && !files.has(file));
  if (options.check && stale.length) throw new Error(`Provider icons no longer in the shared catalog: ${stale.join(", ")}`);
  const declared = [...files];
  const changes = [];
  for (let start = 0; start < declared.length; start += 12) {
    const batch = await Promise.all(declared.slice(start, start + 12).map(getChangedIcon));
    changes.push(...batch.filter(Boolean));
  }
  for (const [target, bytes] of changes) publishSnapshot(target, bytes, false);
  for (const file of stale) unlinkSync(new URL(file, assets));
  const byId = ([a], [b]) => a.localeCompare(b, "en");
  const contents = JSON.stringify(Object.fromEntries([...aliases].sort(byId)), null, 2) + "\n";
  publishSnapshot(new URL("aliases.json", directory), contents, options.check);
}
