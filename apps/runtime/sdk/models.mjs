// Read-only SDK model metadata. No user message is ever submitted.
import { spawn } from 'node:child_process';
import { isAbsolute, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const kinds = new Set(['claude', 'copilot', 'codebuddy', 'qoder']);
const effortPattern = /^[a-zA-Z0-9_-]{1,32}$/;

function sdkEnv(env, kind) {
  const common = ['HOME', 'PATH', 'TMPDIR', 'LANG', 'NO_PROXY', 'HTTP_PROXY',
    'HTTPS_PROXY', 'ALL_PROXY', 'SSL_CERT_FILE'];
  const credentials = kind === 'claude'
    ? ['ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL']
    : kind === 'codebuddy'
      ? ['CODEBUDDY_API_KEY', 'CODEBUDDY_AUTH_TOKEN'] : [];
  return Object.fromEntries(Object.entries(env).filter(([k]) =>
    common.includes(k) || credentials.includes(k) || k.startsWith('XDG_') || k.startsWith('LC_')));
}

export function projectModels(rows) {
  if (!Array.isArray(rows)) return [];
  const result = [], seen = new Set();
  for (const row of rows) {
    if (row?.policy?.state === 'disabled' || row?.isEnabled === false) continue;
    const id = row?.id ?? row?.value;
    const name = row?.name ?? row?.displayName;
    if (typeof id !== 'string' || !/^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,249}$/.test(id) ||
        id.includes('://') || seen.has(id) || typeof name !== 'string' ||
        !name.trim() || /[\x00-\x1f\x7f]/.test(name)) continue;
    const raw = row.supportedReasoningEfforts ?? row.supportedEffortLevels ?? row.efforts;
    const efforts = Array.isArray(raw)
      ? [...new Set(raw.filter(e => typeof e === 'string' && effortPattern.test(e)))] : [];
    const d = row.defaultReasoningEffort ?? row.defaultEffort ?? row.default_effort;
    seen.add(id);
    result.push({ id, name: name.trim().slice(0, 150), efforts,
      default_effort: efforts.includes(d) ? d : null,
      is_default: row.isDefault === true || row.is_default === true });
    if (result.length >= 500) break;
  }
  return result;
}

// Explicit provider credentials are required. Never fall back to a login
// store, CLI account, BYOK discovery or an interactive authentication flow.
export async function collectModels(kind, cli, env, load = name => import(name)) {
  if (!kinds.has(kind) || !isAbsolute(cli)) return [];
  const abortController = new AbortController();
  let query, client;
  try {
    if (kind === 'qoder') return [];
    if (kind === 'copilot') {
      if (!env.COPILOT_ACCESS_TOKEN || env.OPENAI_API_KEY || env.OPENAI_BASE_URL) return [];
      const sdk = await load('@github/copilot-sdk');
      client = new sdk.CopilotClient({
        connection: sdk.RuntimeConnection.forStdio({ path: cli }),
        gitHubToken: env.COPILOT_ACCESS_TOKEN,
        useLoggedInUser: false, mode: 'empty', baseDirectory: env.HOME + '/.copilot',
        workingDirectory: process.cwd(), env: sdkEnv(env, kind), logLevel: 'none',
      });
      await client.start();
      return projectModels(await client.listModels());
    }
    if (kind === 'claude' && !env.ANTHROPIC_API_KEY && !env.ANTHROPIC_AUTH_TOKEN) return [];
    if (kind === 'codebuddy' && !env.CODEBUDDY_API_KEY && !env.CODEBUDDY_AUTH_TOKEN) return [];
    const sdk = await load(kind === 'claude'
      ? '@anthropic-ai/claude-agent-sdk' : '@tencent-ai/agent-sdk');
    // An empty input stream starts the control channel without a user turn.
    async function* emptyInput() {
      await new Promise(resolve => {
        if (abortController.signal.aborted) resolve();
        else abortController.signal.addEventListener('abort', resolve, { once: true });
      });
    }
    const options = {
      cwd: process.cwd(), env: sdkEnv(env, kind), abortController, settingSources: [],
      permissionMode: 'default', tools: [], strictMcpConfig: true,
      canUseTool: async () => ({ behavior: 'deny', message: 'Tools disabled' }),
      ...(kind === 'claude' ? { pathToClaudeCodeExecutable: cli } : { pathToCodebuddyCode: cli }),
    };
    query = sdk.query({ prompt: emptyInput(), options });
    // Drive the control channel; no input is yielded.
    void query.next().catch(() => {});
    return projectModels(await query.supportedModels());
  } catch {
    return [];
  } finally {
    abortController.abort();
    try { query?.close?.(); } catch {}
    try { await client?.stop(); } catch {}
  }
}

// Isolate SDK subprocesses in their own process group. Kill the entire group
// on timeout and after completion, including any remaining CLI children.
async function supervise(kind, cli) {
  if (!kinds.has(kind) || !cli || !isAbsolute(cli)) return [];
  return await new Promise(resolveResult => {
    let child;
    try {
      child = spawn(process.execPath, [resolve(process.argv[1]), '--worker', kind, cli], {
        detached: true, stdio: ['ignore', 'pipe', 'ignore'],
      });
    } catch { resolveResult([]); return; }
    let output = '', done = false;
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      try { process.kill(-child.pid, 'SIGKILL'); } catch {}
      try { resolveResult(projectModels(JSON.parse(output))); }
      catch { resolveResult([]); }
    };
    const timer = setTimeout(() => { output = ''; finish(); }, 9000);
    child.stdout.on('data', chunk => {
      output += chunk.toString();
      if (output.length > 256000) { output = ''; finish(); }
    });
    child.on('error', () => { output = ''; finish(); });
    child.on('close', code => { if (code !== 0) output = ''; finish(); });
  });
}

async function main() {
  console.log = console.info = console.warn = console.error = () => {};
  const [kind, cli, extra] = process.argv.slice(2);
  if (kind === '--worker') {
    const rows = await collectModels(cli, extra, process.env);
    process.stdout.write(JSON.stringify(rows), () => process.exit(0));
    return;
  }
  const rows = await supervise(kind, cli);
  process.stdout.write(JSON.stringify(rows) + '\n');
}
if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  void main().catch(() => process.stdout.write('[]\n'));
}
