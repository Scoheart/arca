import assert from "node:assert/strict";
import { test } from "node:test";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { mkdtempSync, rmSync } from "node:fs";
import { bind, ledger } from "../agw/pi_gmail.mjs";

const input = (toolName, serverId = "gmail") => ({
  toolName: "mcp__omni__invoke_tool", toolCallId: "test", input: {serverId, toolName},
});
const fake = (db, clock) => {
  const handlers = {};
  bind({ on: (k, fn) => { handlers[k] = fn; } }, () => db,
    () => clock.now, async ms => { clock.now += ms; });
  return {
    async call(e, error, ctx = {}) {
      const blocked = await handlers.tool_call(e, ctx);
      if (!blocked) handlers.tool_execution_end({
        ...e, isError: !!error, result: {content: [{type: "text", text: error ?? "OK"}]}
      });
      return blocked;
    },
  };
};

test("10 searches then 375 reads in parallel batches of 25 stay under the Gmail minute quota", async t => {
  const clock = { now: 100000 };
  const db = ledger(":memory:");
  t.after(() => db.close());
  const samples = [];
  const pi = fake({ reserve(bucket, cost, now, spacing) {
    const delay = db.reserve(bucket, cost, now, spacing);
    if (!delay) samples.push({now, cost});
    return delay;
  }}, clock);
  for (let i = 0; i < 10; i++) await pi.call(input("search_threads"));
  const start = clock.now;
  for (let i = 0; i < 375; i += 25) {
    const batch = await Promise.all(Array.from({length: 25}, (_, j) =>
      pi.call({...input("get_thread"), parentToolCallId: "code", toolCallId: String(i + j)})));
    assert.ok(batch.every(x => x === undefined));
  }
  assert.ok(clock.now - start < 240000);
  assert.ok(clock.now - start > 180000);
  assert.equal(samples.length, 385);
  for (const {now} of samples) {
    const total = samples.filter(s => s.now > now - 60000 && s.now <= now)
      .reduce((sum, s) => sum + s.cost, 0);
    assert.ok(total <= 13500, String(total));
  }
});

test("windows shared across workers and cold starts, distinct accounts remain independent", async t => {
  const dir = mkdtempSync(join(tmpdir(), "agw-quota-"));
  const path = join(dir, "calls.sqlite");
  t.after(() => rmSync(dir, {recursive: true}));
  const clock = {now: 100000};
  let a = ledger(path);
  const b = ledger(path);
  t.after(() => { a.close(); b.close(); });
  const one = fake(a, clock), two = fake(b, clock);
  for (let i = 0; i < 19; ++i) await (i % 2 ? one : two).call(input("search_threads"));
  a.close();
  a = ledger(path);
  await fake(a, clock).call(input("search_threads", "gmail-123abc"));
  assert.ok(clock.now < 120000);
  await fake(a, clock).call(input("search_threads"));
  assert.ok(clock.now >= 160000);
});

test("429 pauses new calls without replaying a failed call, other tools and cancellation unaffected", async t => {
  const db = ledger(":memory:");
  t.after(() => db.close());
  const clock = {now: 100000};
  const pi = fake(db, clock);
  await pi.call(input("get_thread"), "MCP upstream rate limited (HTTP 429): private");
  await pi.call(input("get_thread", "other"));
  await pi.call({...input("get_thread"), toolName: "bash"});
  await pi.call(input("send_message"));
  const result = await pi.call(input("get_thread"), null, {signal: AbortSignal.abort()});
  assert.equal(result.block, true);
  assert.equal(clock.now, 100000);
  await pi.call(input("search_threads"), "bad input");
  assert.ok(clock.now >= 160000);
  const before = clock.now;
  await pi.call(input("get_thread"));
  assert.ok(clock.now - before < 1000);
});

test("a real wait is cancellable and does not leak a permit or block unrelated work", async t => {
  const db = ledger(":memory:");
  t.after(() => db.close());
  const hooks = {};
  bind({on: (key, fn) => { hooks[key] = fn; }}, () => db);
  const call = {...input("get_thread"), parentToolCallId: "code"};
  await hooks.tool_call(call, {});
  const stop = new AbortController();
  const blocked = hooks.tool_call({...call, toolCallId: "blocked"}, {signal:stop.signal});
  await new Promise(resolve => setImmediate(resolve));
  stop.abort();
  assert.equal((await blocked).block, true);
  assert.equal(await hooks.tool_call(input("list_labels"), {}), undefined);
});
