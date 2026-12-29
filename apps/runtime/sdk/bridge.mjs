import readline from 'node:readline';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { randomUUID } from 'node:crypto';
import { qoderTransport } from './qoder-transport.mjs';

// SDK diagnostics must never share the JSONL channel.
console.log = console.info = console.warn = console.error = () => {};
const out = (obj) => process.stdout.write(JSON.stringify(obj) + '\n');
const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
const pending = new Map();
const prompts = [];
let wake, started = false, outstanding = 0;
const notify = () => { if (wake) { const f = wake; wake = null; f(); } };
function enqueue(prompt) { prompts.push(prompt); outstanding++; notify(); }
async function* inputs() {
  while (true) {
    if (!prompts.length) await new Promise(resolve => { wake = resolve; });
    while (prompts.length) {
      yield { type: 'user', message: { role: 'user', content: prompts.shift() },
              parent_tool_use_id: null, session_id: '' };
    }
  }
}
rl.on('line', line => {
  let m;
  try { m = JSON.parse(line); } catch { return; }
  if (m.type === 'start' && !started) {
    started = true;
    enqueue(m.prompt);
    void run(m).catch(() => finish(false));
  } else if (m.type === 'steer' && started) {
    enqueue(m.prompt);
  } else if (m.type === 'decision') {
    const resolve = pending.get(m.id);
    if (resolve) { pending.delete(m.id); resolve(m.allow === true); }
  }
});
function finish(ok) {
  process.stdout.write(JSON.stringify({ type: 'done', ok }) + '\n', () => process.exit(0));
}
async function run(cfg) {
  const packages = { claude: '@anthropic-ai/claude-agent-sdk',
    qoder: '@qoder-ai/qoder-agent-sdk', codebuddy: '@tencent-ai/agent-sdk' };
  if (!packages[cfg.agent]) return finish(false);
  const sdk = await import(packages[cfg.agent]);
  const { query } = sdk;
  const canUseTool = async (name, input) => {
    const id = randomUUID();
    const answer = new Promise(resolve => pending.set(id, resolve));
    out({ type: 'approval', id, command: JSON.stringify(input), reason: name });
    return await answer ? { behavior: 'allow', updatedInput: input }
                        : { behavior: 'deny', message: 'Permission denied by user' };
  };
  const options = { cwd: cfg.cwd, permissionMode: 'default', canUseTool,
    includePartialMessages: true, settingSources: [],
    ...(cfg.model ? { model: cfg.model } : {}),
    ...(cfg.session ? { resume: cfg.session } : {}) };
  if (cfg.agent === 'claude') {
    options.pathToClaudeCodeExecutable = cfg.command;
    if (['low', 'medium', 'high', 'xhigh', 'max'].includes(cfg.effort))
      options.effort = cfg.effort;
  }
  if (cfg.agent === 'qoder') {
    const auth = process.env.QODER_PERSONAL_ACCESS_TOKEN
      ? sdk.accessTokenFromEnv() : sdk.qodercliAuth();
    options.auth = auth;
    options.transport = qoderTransport(cfg, auth);
  }
  if (cfg.agent === 'codebuddy') {
    options.pathToCodebuddyCode = join(dirname(fileURLToPath(import.meta.url)),
      'node_modules/@tencent-ai/agent-sdk/cli/dist/codebuddy-headless.js');
  }
  // CodeBuddy query() drains its prompt iterable before reading any output.
  // Its session API reads a turn immediately. Do not send the next message
  // until the current result arrives: send() discards pending SDK events.
  const session = cfg.agent === 'codebuddy' && sdk.unstable_v2_createSession
    ? (cfg.session ? sdk.unstable_v2_resumeSession(cfg.session, options)
                   : sdk.unstable_v2_createSession(options))
    : null;
  async function* turns() {
    try {
      while (prompts.length) {
        await session.send(prompts.shift());
        let completed = false;
        for await (const event of session.stream()) {
          if (event.type === 'error') throw new Error('CodeBuddy session error');
          completed = event.type === 'result';
          yield event;
        }
        if (!completed) throw new Error('CodeBuddy session ended early');
      }
    } finally { session.close(); }
  }
  const stream = session ? turns() : query({ prompt: inputs(), options });
  const toolNames = new Map();
  let partial = false, lastSession = '';
  for await (const m of stream) {
    if (m.session_id && m.session_id !== lastSession) {
      lastSession = m.session_id;
      out({ type: 'session', id: lastSession });
    }
    if (m.type === 'stream_event') {
      const e = m.event || {};
      if (e.type === 'message_start') partial = false;
      if (e.type === 'content_block_delta' && e.delta?.type === 'text_delta') {
        partial = true;
        out({ type: 'text', delta: e.delta.text || '' });
      }
    } else if (m.type === 'assistant') {
      for (const b of m.message?.content || []) {
        if (b.type === 'text' && !partial) out({ type: 'text', delta: b.text || '' });
        if (b.type === 'tool_use') {
          toolNames.set(b.id, b.name);
          out({ type: 'tool_start', id: b.id, name: b.name, command: JSON.stringify(b.input || {}) });
        }
      }
      partial = false;
    } else if (m.type === 'user') {
      for (const b of m.message?.content || []) {
        if (b.type === 'tool_result') {
          out({ type: 'tool_end', id: b.tool_use_id, ok: !b.is_error,
                output: typeof b.content === 'string' ? b.content : JSON.stringify(b.content) });
        }
      }
    } else if (m.type === 'result') {
      outstanding--;
      if (outstanding <= 0) {
        try { if (session) await stream.return(); else await stream.close?.(); } catch {}
        return finish(!m.is_error && (m.subtype === 'success' || !m.subtype));
      }
    }
  }
  finish(false);
}
