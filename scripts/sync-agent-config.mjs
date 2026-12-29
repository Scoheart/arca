import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { catalogOptions, digest, publishSnapshot, readSnapshot } from "./catalog-artifacts.mjs";
import { projectAgents, verifyAgentResources } from "./agent-config.mjs";

const base = new URL("../packages/data/", import.meta.url);
const lockURL = new URL("agent-config.lock.json", base);
const options = catalogOptions();
const current = () => JSON.parse(readFileSync(lockURL, "utf8"));
const ref = options.ref ?? current().ref;
if (!/^[a-f0-9]{40}$/.test(ref)) throw new Error("Pin a reviewed Registry commit with --ref.");
async function load() {
  const path = "agents/configurations.json";
  try {
    return await readSnapshot(options.source ? options : { ref }, path);
  } catch (error) {
    if (options.source || !(error instanceof TypeError) || !error.cause) throw error;
    // Some networks expose the GitHub API but not the raw content host.
    const fetchFile = name => execFileSync("gh", ["api",
      "repos/Scoheart/ai-registry/contents/dist/" + name + "?ref=" + ref,
      "-H", "Accept: application/vnd.github.raw+json"], { timeout: 60000, maxBuffer: 4 * 1024 * 1024 });
    const bytes = fetchFile(path);
    const sha256 = digest(bytes);
    if (fetchFile(path + ".sha256").toString().trim() !== sha256) throw new Error("Agent checksum mismatch");
    return {bytes, sha256};
  }
}
const { bytes, sha256 } = await load();
if ((!options.ref || options.check) && sha256 !== current().sha256) throw new Error("Unexpected pinned snapshot digest");
const snapshot = JSON.parse(bytes);
const files = projectAgents(snapshot);
const lock = { version: snapshot.version, ref, sha256, count: snapshot.agents.length,
  files: Object.fromEntries(Object.entries(files).map(([name, data]) => [name, digest(data)])) };
for (const [name, data] of Object.entries(files)) publishSnapshot(new URL(name, base), data, options.check);
publishSnapshot(lockURL, JSON.stringify(lock, null, 2) + "\n", options.check);
verifyAgentResources(base);
console.log("Verified %d native profiles at %s",lock.count,ref);
