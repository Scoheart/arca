const NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;

// Match the authority only: spaces in credentials, paths and other variables are data.
const PROXY_PORT_GAP = /^([ \t]*(?:export[ \t]+)?(?:https?|all)_proxy[ \t]*=[ \t]*["']?(?:[a-z][a-z0-9+.-]*:\/\/)?(?:[^\s/@?#"']+@)?(?:\[[a-f0-9:.%\w-]+\]|[^\s:/@?#"'\[\]]+):)([^\S\r\n]+)(?=\d+(?:[/?#]|["']?[ \t]*\r?$))/gim;

export function cleanProxyPortSpacing(input: HTMLTextAreaElement) {
  // Work backwards so offsets stay valid when a whole block is pasted.
  for (const match of Array.from(input.value.matchAll(PROXY_PORT_GAP)).reverse()) {
    const start = match.index! + match[1].length;
    input.setRangeText("", start, start + match[2].length, "preserve");
  }
}

export function formatLaunchEnvironment(env: Record<string, string> | undefined): string {
  return Object.entries(env ?? {}).map(([name, value]) => `${name}=${value}`).join("\n");
}

export function parseLaunchEnvironment(text: string): {
  env: Record<string, string>; error: string | null;
  errorCode?: "assignment" | "limit" | "name" | "duplicate" | "value"; line?: number;
} {
  const env: Record<string, string> = {};
  const lines = text.split(/\r?\n/);
  let count = 0;
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index].trim();
    if (!line || line.startsWith("#")) continue;
    const body = line.replace(/^export\s+/, "");
    const eq = body.indexOf("=");
    if (eq <= 0) return { env: sorted(env), error: `第 ${index + 1} 行需要 NAME=VALUE`, errorCode: "assignment", line: index + 1 };
    const name = body.slice(0, eq).trim();
    let value = body.slice(eq + 1).trim();
    const quote = value[0];
    if (value.length >= 2 && (quote === "\"" || quote === "'") && value.endsWith(quote)) value = value.slice(1, -1);
    count += 1;
    if (count > 64) return { env: sorted(env), error: "环境变量最多 64 项", errorCode: "limit" };
    if (!NAME.test(name) || name.length > 256) return { env: sorted(env), error: "请输入有效变量名，例如 NODE_USE_SYSTEM_CA", errorCode: "name" };
    if (Object.prototype.hasOwnProperty.call(env, name)) return { env: sorted(env), error: "环境变量名不能重复", errorCode: "duplicate" };
    if (value.includes("\0") || new TextEncoder().encode(value).length > 8192) return { env: sorted(env), error: "环境变量值无效或过长", errorCode: "value" };
    env[name] = value;
  }
  return { env: sorted(env), error: null };
}

function sorted(env: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(env).sort(([a], [b]) => a.localeCompare(b)));
}
