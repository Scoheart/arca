// Cost units for Gmail MCP, not Gmail REST. Keep headroom for other clients.
// https://developers.google.com/workspace/gmail/api/guides/quotas
import { createHash } from "node:crypto";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

const costs = new Map(Object.entries({
  search_threads: 700, list_drafts: 600, get_thread: 110, get_message: 60,
  get_draft: 45, list_labels: 1, list_filters: 1,
}));
const budget = 13500, windowMs = 62000;
const tool = "mcp__omni__invoke_tool";

// One database per gateway worker home. No mail, arguments, credentials,
// thread IDs or session IDs. BEGIN IMMEDIATE serializes admissions across Pi processes.
export function ledger(path) {
  const { DatabaseSync } = process.getBuiltinModule("node:sqlite");
  const db = new DatabaseSync(path);
  db.exec("PRAGMA busy_timeout=1000; CREATE TABLE IF NOT EXISTS calls (bucket TEXT, at INTEGER, cost INTEGER)");
  const trim = db.prepare("DELETE FROM calls WHERE at <= ? OR at > ?");
  const list = db.prepare("SELECT at, cost FROM calls WHERE bucket=? ORDER BY at");
  const add = db.prepare("INSERT INTO calls VALUES (?, ?, ?)");
  return {
    reserve(bucket, cost, now, spacing) {
      db.exec("BEGIN IMMEDIATE");
      try {
        trim.run(now - windowMs, now + windowMs);
        const rows = list.all(bucket);
        let excess = rows.reduce((total, r) => total + r.cost, cost) - budget;
        let at = rows.length ? rows.at(-1).at + spacing : now;
        for (const row of rows) {
          if (excess <= 0) break;
          excess -= row.cost;
          at = Math.max(at, row.at + windowMs);
        }
        if (at <= now) add.run(bucket, now, cost);
        db.exec("COMMIT");
        return Math.max(0, at - now);
      } catch (err) {
        db.exec("ROLLBACK");
        throw err;
      }
    },
    pause(bucket, now) { add.run(bucket, now, budget); },
    close() { db.close(); },
  };
}

export function bind(pi, open, now = Date.now, wait = (ms, signal) => sleep(ms, undefined, {signal})) {
  const queues = new Map(), pending = new Map();
  pi.on("tool_call", async (event, ctx) => {
    if (event.toolName !== tool) return;
    const { serverId, toolName } = event.input ?? {};
    if (typeof serverId !== "string" || !/^gmail(?:-[a-f0-9]{1,32})?$/.test(serverId)) return;
    const cost = costs.get(toolName);
    if (!cost) return; // Never delay or replay mutations.
    const bucket = createHash("sha256").update(serverId).digest("hex");
    const signal = ctx.signal;
    // Queue admission only. Top-level siblings finish preflight before any
    // execute, so waiting for a sibling result here would deadlock Pi.
    const previous = queues.get(bucket);
    let release;
    const next = new Promise(resolve => { release = resolve; });
    queues.set(bucket, next);
    try {
      await previous;
      for (;;) {
        signal?.throwIfAborted();
        const delay = open().reserve(bucket, cost, now(), event.parentToolCallId ? 300 : 0);
        if (!delay) break;
        await wait(delay, signal);
      }
      pending.set(event.toolCallId, bucket);
    } catch {
      return {block: true, reason: signal?.aborted ? "Gmail read cancelled" : "Gmail quota state unavailable"};
    } finally {
      release();
      if (queues.get(bucket) === next) queues.delete(bucket);
    }
  });
  pi.on("tool_execution_end", event => {
    if (event.toolName !== tool) return;
    const bucket = pending.get(event.toolCallId);
    pending.delete(event.toolCallId);
    if (!bucket || !event.isError) return;
    const blocks = event.result?.content;
    if (Array.isArray(blocks) && blocks.some(b => b?.type === "text" &&
        /^MCP upstream rate limited \(HTTP 429\)/i.test(b.text))) {
      open().pause(bucket, now());
    }
  });
}

export default function register(pi) {
  let db;
  bind(pi, () => db ??= ledger(join(process.env.HOME, ".agw-gmail-budget.sqlite")));
  pi.on("session_shutdown", () => { db?.close(); db = undefined; });
}
