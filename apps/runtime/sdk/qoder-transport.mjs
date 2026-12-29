// A per-query native process transport. The SDK's default daemon may be shared
// across queries, so this provider owns a fresh process for each turn.
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { mkdtempSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const cli = fileURLToPath(new URL('./node_modules/@qoder-ai/qodercli/bundle/qodercli.js', import.meta.url));

class QoderProcess {
  constructor(cfg, auth) {
    this.cfg = cfg; this.auth = auth; this.child = null; this.closed = false;
    this.authDir = null;
  }
  cleanup() {
    if (this.authDir) {
      rmSync(this.authDir, { recursive: true, force: true });
      this.authDir = null;
    }
  }
  async initialize() {
    const args = [cli, '--print', '--output-format', 'stream-json',
      '--input-format', 'stream-json', '--permission-mode', 'default',
      '--permission-prompt-tool', 'stdio', '--include-partial-messages',
      '--tools', 'default', '--setting-sources', '', '--disable-builtin-skills'];
    if (this.cfg.model) args.push('--model', this.cfg.model);
    if (this.cfg.session) args.push('--resume', this.cfg.session);
    const env = { ...process.env };
    delete env.NODE_OPTIONS;
    delete env.QODER_AGENT_SDK_DAEMON;
    env.QODER_AGENT_SDK_ENTRYPOINT = 'sdk-ts';
    env.QODER_AGENT_SDK_VERSION = '1.0.63';
    if (!this.auth) throw new Error('Qoder authentication is required');
    let payload;
    if (this.auth.type === 'qodercli') payload = { type: 'qodercli' };
    else if (this.auth.type === 'accessToken') {
      const token = typeof this.auth.accessToken === 'string' ? this.auth.accessToken
        : env[this.auth.accessToken?.envVar];
      if (!token) throw new Error('Qoder token is unavailable');
      payload = { type: 'accessToken', accessToken: token };
    } else throw new Error('Unsupported Qoder authentication');
    this.authDir = mkdtempSync(join(tmpdir(), 'qoder-sdk-auth-'));
    const authFile = join(this.authDir, 'payload.json');
    writeFileSync(authFile, JSON.stringify(payload), { mode: 0o600 });
    env.QODER_SDK_AUTH_PAYLOAD_FILE = authFile;
    process.once('exit', () => this.cleanup());
    process.once('SIGTERM', () => { this.cleanup(); process.exit(143); });
    this.child = spawn(process.execPath, args, {
      cwd: this.cfg.cwd, env, stdio: ['pipe', 'pipe', 'ignore'], shell: false,
    });
    this.child.stdin.on('error', () => {});
    await new Promise((resolve, reject) => {
      this.child.once('spawn', resolve);
      this.child.once('error', reject);
    });
  }
  isReady() { return !!this.child && !this.closed && this.child.exitCode === null; }
  write(data) {
    if (!this.isReady()) throw new Error('Qoder process closed');
    return new Promise((resolve, reject) => this.child.stdin.write(data + '\n', e => e ? reject(e) : resolve()));
  }
  endInput() { this.child?.stdin.end(); }
  close() {
    this.closed = true;
    this.child?.stdin.end();
    this.child?.kill('SIGTERM');
    this.cleanup();
  }
  async *readMessages() {
    if (!this.child) throw new Error('Qoder process not started');
    const lines = createInterface({ input: this.child.stdout, crlfDelay: Infinity });
    try {
      for await (const line of lines) {
        let message;
        try { message = JSON.parse(line); } catch { continue; }
        if (message && typeof message === 'object') yield message;
      }
    } finally { lines.close(); }
  }
}

export function qoderTransport(cfg, auth) {
  return { create() { return new QoderProcess(cfg, auth); } };
}
