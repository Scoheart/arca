import catalog from "../../../packages/data/provider-templates.json";
import { providerIconUrl } from "../../../packages/provider-icons";
import type { ParameterScopes } from "./parameters";

export const protocols = {
  "openai-completions": "OpenAI Chat Completions",
  "openai-responses": "OpenAI Responses",
  "anthropic-messages": "Anthropic Messages",
  "gemini-generate-content": "Gemini generateContent",
  "gemini-interactions": "Gemini Interactions",
  "aws-bedrock-converse": "AWS Bedrock Converse",
} as const;

export type Protocol = keyof typeof protocols;
export type Mode = "Request" | "Chat";
export type Json = Record<string, unknown>;

export type Provider = {
  id: string;
  name: string;
  base: string;
  paths: Partial<Record<Protocol, string>>;
  protocol: Protocol;
  image?: string;
  aliases?: string[];
  authentication?: "api-key" | "none";
  discovery?: string;
  basePlaceholder?: string;
};

const custom: Provider = {
  id: "custom", name: "Custom", base: "", paths: {}, protocol: "openai-completions",
};

function isProtocol(id: string): id is Protocol {
  return Object.hasOwn(protocols, id);
}

const templates = catalog.providers.flatMap((template): Provider[] => {
  const { id, name } = template;
  const base = template.base_url ?? "";
  if (id === custom.id || (base && !/^https?:\/\//.test(base))) return [];

  const paths: Provider["paths"] = {};
  for (const [protocol, route] of Object.entries(template.protocols)) {
    if (isProtocol(protocol) && route?.endpoint_path) paths[protocol] = route.endpoint_path;
  }
  const firstProtocol = Object.keys(paths).find(isProtocol);
  if (!firstProtocol) return [];
  const preferred = template.default_protocol;
  return [{
    id, name, base, paths, aliases: template.aliases, discovery: template.discovery,
    authentication: "default_auth_requirement" in template && template.default_auth_requirement === "none" ? "none" : "api-key",
    protocol: isProtocol(preferred) && paths[preferred] ? preferred : firstProtocol,
    image: providerIconUrl(id),
    basePlaceholder: !base ? template.setup?.base_url_placeholder : undefined,
  }];
});

export const providers = [custom, ...templates.sort((a, b) => a.name.localeCompare(b.name, "en", { sensitivity: "base" }))];
const providersById = new Map(providers.map((provider) => [provider.id, provider]));
export const providerOf = (id: string) => providersById.get(id) ?? custom;

const paths: Record<Protocol, string> = {
  "openai-completions": "/chat/completions",
  "openai-responses": "/responses",
  "anthropic-messages": "/v1/messages",
  "gemini-generate-content": "/models/{model}:generateContent",
  "gemini-interactions": "/interactions",
  "aws-bedrock-converse": "/model/{model}/converse",
};

export const endpointHelp: Record<string, string> = {
  cucloud: "Use the Base URL and API key from your Token Plan console.",
  "infomaniak-ai-services": "Replace <product_id> with your AI Services product ID.",
  "azure-openai": "Use your Azure OpenAI resource URL and enter the deployment name as the model ID.",
  "amazon-bedrock-mantle": "Replace <region> with your AWS Region and enter a Bedrock API key.",
  "amazon-bedrock": "Use the Bedrock Runtime URL for your AWS Region and enter a Bedrock API key.",
  "cloudflare-workers-ai": "Use your Cloudflare account ID and a Workers AI API token.",
};

export type Settings = {
  provider: string;
  protocol: Protocol;
  base: string;
  path: string;
  modelListPath: string;
  auth: "api-key" | "none";
  transport: "auto" | "browser";
  model: string;
  system: string;
  streaming: boolean;
  temperature: string;
  topP: string;
  topK: string;
  maxTokens: string;
  frequency: string;
  presence: string;
  seed: string;
  stop: string;
  effort: string;
  summary: boolean;
  thinkingBudget: string;
  format: "default" | "json" | "schema";
  schemaName: string;
  schema: string;
  strict: boolean;
  extra: string;
  parameters: ParameterScopes;
  timeout: string;
};

export function requestPath(provider: Provider, protocol: Protocol) {
  return provider.paths[protocol] ?? paths[protocol];
}

export function modelListPath(base: string, protocol: Protocol, provider?: string) {
  if (protocol === "aws-bedrock-converse") return "/foundation-models";
  if (provider === "cloudflare-workers-ai") return "/models/search";
  if (provider === "cucloud") return "";
  if (provider === "google" && protocol.startsWith("openai-")) return "/v1beta/openai/models";
  if (protocol !== "anthropic-messages" && provider !== "teleai") return "/models";
  try {
    return new URL(base).pathname.replace(/\/+$/, "").endsWith("/v1") ? "/models" : "/v1/models";
  } catch {
    return "/v1/models";
  }
}

export function selectProvider(current: Settings, provider: Provider): Settings {
  return {
    ...current, provider: provider.id, base: provider.base, protocol: provider.protocol,
    path: requestPath(provider, provider.protocol), modelListPath: modelListPath(provider.base, provider.protocol, provider.id),
    model: "", auth: provider.authentication ?? "api-key", transport: "auto", effort: "", summary: false, thinkingBudget: "",
    format: ["anthropic-messages", "aws-bedrock-converse"].includes(provider.protocol) && current.format === "json" ?
      "default" : current.format,
  };
}

const initialProvider = providers.find((item) => item.id === "openai") ?? custom;
export const defaults: Settings = {
  provider: initialProvider.id,
  protocol: initialProvider.protocol,
  base: initialProvider.base,
  path: requestPath(initialProvider, initialProvider.protocol),
  modelListPath: "/models",
  auth: "api-key",
  transport: "auto",
  model: "",
  system: "",
  streaming: true,
  temperature: "",
  topP: "",
  topK: "",
  maxTokens: "",
  frequency: "",
  presence: "",
  seed: "",
  stop: "",
  effort: "",
  summary: false,
  thinkingBudget: "",
  format: "default",
  schemaName: "response",
  schema: "",
  strict: true,
  extra: "",
  parameters: {},
  timeout: "90",
};

export type Usage = { input?: number; output?: number; total?: number };
export type ModelMessage = { role: "user" | "assistant"; content: string };
export type Turn = {
  id: string;
  prompt: string;
  configuredInput?: boolean;
  text: string;
  reasoning: string;
  status: "running" | "complete" | "error" | "stopped";
  provider: string;
  model: string;
  created: number;
  elapsed?: number;
  firstText?: number;
  usage?: Usage;
  error?: string;
  interaction?: { id: string; scope: string };
};
export type Session = { id: string; title: string; mode: Mode; updated: number; turns: Turn[] };
export type Preset = { id: string; name: string; settings: Settings };
