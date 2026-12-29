import { randomUUID } from 'node:crypto';
import { homedir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import readline from 'node:readline';

// Keep SDK diagnostics off the protocol stream. The caller owns approvals.
function providerOptions(env, model) {
  const key = env.OPENAI_API_KEY;
  const baseUrl = env.OPENAI_BASE_URL;
  if (!key && !baseUrl) return undefined;
  if (!key || !baseUrl || !model) throw new Error('Invalid provider configuration');
  const url = new URL(baseUrl);
  if (url.username || url.password || url.search || url.hash ||
      (url.protocol !== 'https:' &&
       !(url.protocol === 'http:' && ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)))) {
    throw new Error('Invalid provider configuration');
  }
  return { type: 'openai', baseUrl: url.href.replace(/\/$/, ''), apiKey: key };
}

function permissionDetails(request) {
  const kind = typeof request?.kind === 'string' ? request.kind : '';
  // Unknown permission kinds cannot be safely represented by the gateway.
  if (!['shell', 'write', 'read', 'url', 'mcp'].includes(kind)) return null;
  const command = request.fullCommandText || request.command || request.fileName ||
    request.path || request.url || request.toolName || kind;
  if (typeof command !== 'string' || !command || command.length > 16384) return null;
  return { command, reason: 'Copilot permission: ' + kind };
}

export async function runCopilot(cfg, sdk, io, env = process.env) {
  const provider = providerOptions(env, cfg.model);
  const token = env.COPILOT_ACCESS_TOKEN;
  if (!provider && !token) {
    const error = new Error('Authentication required');
    error.code = 'login_required';
    throw error;
  }
  const client = new sdk.CopilotClient({
    workingDirectory: cfg.cwd,
    baseDirectory: join(homedir(), '.copilot'),
    mode: 'empty',
    env: Object.fromEntries(Object.entries(env).filter(([key]) =>
      ['HOME', 'PATH', 'TMPDIR', 'LANG', 'NO_COLOR', 'PYTHONDONTWRITEBYTECODE',
        'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'SSL_CERT_FILE']
        .includes(key) || key.startsWith('XDG_') || key.startsWith('LC_'))),
    useLoggedInUser: false,
    ...(!provider && token ? { gitHubToken: token } : {}),
    logLevel: 'none',
  });
  let session;
  let unsubscribe;
  try {
    const options = {
      workingDirectory: cfg.cwd,
      streaming: true,
      availableTools: ['builtin:bash', 'builtin:read', 'builtin:write',
        'builtin:edit', 'builtin:grep', 'builtin:glob'],
      enableConfigDiscovery: false,
      managedSettings: { permissions: {
        disableBypassPermissionsMode: 'disable',
        disableAssistedPermissionsMode: true,
      } },
      hooks: { onPreToolUse: async input => {
        const name = input?.toolName;
        const args = input?.toolArgs;
        if (typeof name !== 'string' || !/^[a-zA-Z0-9_-]{1,80}$/.test(name))
          return { permissionDecision: 'deny' };
        const command = typeof args?.command === 'string' ? args.command
          : typeof args === 'string' ? args : JSON.stringify(args ?? {});
        if (!command || command.length > 16384) return { permissionDecision: 'deny' };
        const allowed = await io.approve({ command, reason: 'Copilot tool: ' + name });
        return { permissionDecision: allowed === true ? 'allow' : 'deny' };
      } },
      onPermissionRequest: async request => {
        const details = permissionDetails(request);
        const allowed = details && await io.approve(details);
        return allowed === true
          ? { kind: 'approve-once', approvedInteractively: true }
          : { kind: 'reject' };
      },
      onMcpAuthRequest: async () => ({ kind: 'rejected', reason: 'Unsupported interaction' }),
      onElicitationRequest: async () => ({ action: 'decline' }),
      onUserInputRequest: async () => { throw new Error('Unsupported interaction'); },
      ...(cfg.model ? { model: cfg.model } : {}),
      ...(['low', 'medium', 'high', 'xhigh', 'max'].includes(cfg.effort)
        ? { reasoningEffort: cfg.effort } : {}),
      ...(provider ? { provider } : {}),
    };
    session = cfg.session
      ? await client.resumeSession(cfg.session, options)
      : await client.createSession(options);
    io.emit({ type: 'session', id: session.sessionId });
    let partial = false;
    unsubscribe = session.on(event => {
      if (event.agentId) return;
      const d = event.data || {};
      if (event.type === 'assistant.message_delta' && typeof d.deltaContent === 'string') {
        partial = true;
        io.emit({ type: 'text', delta: d.deltaContent });
      } else if (event.type === 'assistant.message') {
        if (!partial && typeof d.content === 'string' && d.content)
          io.emit({ type: 'text', delta: d.content });
        partial = false;
      } else if (event.type === 'tool.execution_start') {
        io.emit({ type: 'tool_start', id: d.toolCallId, name: d.toolName,
          command: typeof d.arguments === 'object' ? JSON.stringify(d.arguments) : String(d.arguments || d.toolName || '') });
      } else if (event.type === 'tool.execution_complete') {
        io.emit({ type: 'tool_end', id: d.toolCallId, ok: d.success === true,
          output: typeof d.result?.content === 'string' ? d.result.content : '' });
      }
    });
    do {
      const prompt = await io.nextPrompt();
      if (typeof prompt !== 'string' || !prompt) throw new Error('Invalid prompt');
      const result = await session.sendAndWait({ prompt });
      if (!result) throw new Error('No response');
    } while (io.hasPrompt());
  } finally {
    try { unsubscribe?.(); } catch {}
    try { await session?.disconnect(); } catch {}
    try { await client.stop(); } catch {}
  }
}

async function main() {
  console.log = console.info = console.warn = console.error = () => {};
  const emit = value => process.stdout.write(JSON.stringify(value) + '\n');
  const pending = new Map(), prompts = [];
  let wake, started = false;
  const enqueue = p => {
    if (typeof p !== 'string' || !p) return;
    prompts.push(p);
    if (wake) { const f = wake; wake = undefined; f(); }
  };
  const io = {
    emit,
    approve: details => new Promise(resolveApproval => {
      const id = randomUUID();
      pending.set(id, resolveApproval);
      emit({ type: 'approval', id, ...details });
    }),
    hasPrompt: () => prompts.length > 0,
    nextPrompt: async () => {
      if (!prompts.length) await new Promise(r => { wake = r; });
      return prompts.shift();
    },
  };
  const finish = (ok, code) => {
    process.stdout.write(JSON.stringify({ type: 'done', ok, ...(code ? { code } : {}) }) + '\n',
      () => process.exit(0));
  };
  const lines = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
  lines.on('line', line => {
    let m;
    try { m = JSON.parse(line); } catch { return; }
    if (m.type === 'start' && !started) {
      started = true;
      enqueue(m.prompt);
      void import('@github/copilot-sdk')
        .then(sdk => runCopilot(m, sdk, io))
        .then(() => finish(true), e => finish(false,
          ['login_required', 'UNAUTHENTICATED'].includes(e?.code) || e?.status === 401 ? 'login_required' : undefined));
    } else if (m.type === 'steer' && started) {
      enqueue(m.prompt);
    } else if (m.type === 'decision') {
      const answer = pending.get(m.id);
      if (answer) { pending.delete(m.id); answer(m.allow === true); }
    }
  });
  lines.on('close', () => {
    for (const answer of pending.values()) answer(false);
    if (started) process.exit(1);
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  void main().catch(() => process.exit(1));
}
