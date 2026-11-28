const openAIChat = { GET: /^\/v1\/models$/, POST: /^\/v1\/chat\/completions$/ };
const openAIResponses = { ...openAIChat, POST: /^\/v1\/(?:chat\/completions|responses)$/ };
const apiV1Chat = { GET: /^\/api\/v1\/models$/, POST: /^\/api\/v1\/chat\/completions$/ };
const region = "[a-z]{2}(?:-[a-z0-9]+){1,3}-[1-9][0-9]?";
const bedrockRuntime = new RegExp("^bedrock-runtime\\.(" + region + ")\\.amazonaws\\.com$");
const bedrockControl = new RegExp("^bedrock\\." + region + "\\.amazonaws\\.com$");
const bedrockMantle = new RegExp("^bedrock-mantle\\." + region + "\\.api\\.aws$");
const azure = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.(?:openai\.azure\.com|services\.ai\.azure\.com)$/;
export const bedrockRegion = (hostname) => bedrockRuntime.exec(hostname)?.[1];
export const bedrockStreamType = "application/vnd.amazon.eventstream";

const paths = new Map([
  ["api.openai.com", { GET: /^\/v1\/models$/, POST: /^\/v1\/(?:chat\/completions|responses)$/ }],
  ["api.anthropic.com", { GET: /^\/v1\/models$/, POST: /^\/v1\/messages$/ }],
  ["generativelanguage.googleapis.com", {
    GET: /^\/v1(?:beta)?\/models$/,
    POST: /^\/v1(?:beta)?\/(?:interactions|models\/[a-zA-Z0-9_.-]+:(?:generateContent|streamGenerateContent))$/,
  }],
  ["oai.aihorde.net", openAIChat],
  ["api.arena.ai", { ...openAIChat, POST: /^\/v1\/(?:chat\/completions|responses|messages)$/ }],
  ["api.axforge.ai", openAIChat],
  ["kyrune.com", apiV1Chat],
  ["chat.merkium.nl", apiV1Chat],
  ["api.openference.com", openAIResponses],
  ["api.packet.ai", openAIChat],
  ["api.baichuan-ai.com", openAIChat],
  ["api.ai.sakura.ad.jp", openAIResponses],
  ["api.infomaniak.com", {
    GET: /^\/2\/ai\/\d+\/openai\/v1\/models$/,
    POST: /^\/2\/ai\/\d+\/openai\/v1\/chat\/completions$/,
  }],
  ["api.cloudflare.com", {
    GET: /^\/client\/v4\/accounts\/[a-f0-9]{32}\/ai\/models\/search$/,
    POST: /^\/client\/v4\/accounts\/[a-f0-9]{32}\/ai\/v1\/(?:chat\/completions|responses)$/,
  }],
  ["openrouter.ai", { GET: /^\/api\/v1\/models$/, POST: /^\/api\/v1\/(?:chat\/completions|responses)$/ }],
  ["api.deepseek.com", { GET: /^(?:\/v1)?\/models$/, POST: /^(?:(?:\/v1)?\/chat\/completions|\/anthropic\/v1\/messages)$/ }],
  ["api.groq.com", { GET: /^\/openai\/v1\/models$/, POST: /^\/openai\/v1\/chat\/completions$/ }],
  ["api.mistral.ai", openAIChat],
  ["api.x.ai", openAIChat],
]);

const queryKeys = new Set(["alt", "limit", "pageSize", "pageToken", "after_id", "before_id"]);
export const secretHeader = /(?:authorization|key|token|secret|password|cookie)/i;
export const blockedHeader = /^(?:host|origin|referer|cookie|set-cookie|content-length|accept-encoding|connection|forwarded|transfer-encoding|upgrade|te|trailer|via|proxy-.+|sec-.+|x-forwarded-.+|x-vercel-.+)$/i;

export const relayRequest = {
  path: "/api/provider",
  header: "x-arca-request",
  keyChangedHeader: "x-arca-key-changed",
  contentType: "application/octet-stream",
  algorithm: "RSA-OAEP-256",
  encryption: "A256GCM",
  type: "arca-relay+jwt",
  lifetimeSeconds: 90,
  maxBodyBytes: 768 * 1024,
  maxHeaderBytes: 8 * 1024,
};

export function canRelay(url, method) {
  if (url.protocol !== "https:" || url.port || url.username || url.password || url.hash) return false;
  const host = url.hostname;
  const query = [...url.searchParams.keys()];
  if (bedrockRegion(host)) return method === "POST" && !query.length &&
    /^\/model\/(?:[a-z0-9_.:-]|%3A|%2F){1,6144}\/converse(?:-stream)?$/i.test(url.pathname);
  if (bedrockControl.test(host)) return method === "GET" && !query.length && url.pathname === "/foundation-models";
  if (bedrockMantle.test(host)) return !query.length && !!openAIResponses[method]?.test(url.pathname);
  if (azure.test(host)) {
    const allowedPath = method === "GET" ? /^\/openai\/v1\/models$/ :
      method === "POST" ? /^\/openai\/(?:v1\/(?:chat\/completions|responses)|deployments\/[a-z0-9_.-]+\/chat\/completions)$/i : null;
    return !!allowedPath?.test(url.pathname) && query.every((key) => key === "api-version");
  }
  const search = host === "api.cloudflare.com" && method === "GET";
  return !!paths.get(host)?.[method]?.test(url.pathname) &&
    query.every((key) => search ? ["page", "per_page", "task"].includes(key) : queryKeys.has(key));
}
