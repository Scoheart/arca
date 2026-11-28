import { bedrockRegion, bedrockStreamType, blockedHeader, canRelay, secretHeader } from "../relay-policy.mjs";
import { applyParameters, hasResponsesInput, isSensitiveField, secretField } from "./parameters";
import { sendViaRelay } from "./providerRelay";
import type { Json, Mode, ModelMessage, Protocol, Settings, Usage } from "./settings";

export type Plan = { url: URL; method: "GET" | "POST"; headers: Headers; body?: string; relay: boolean; verbatim?: boolean; rememberInteraction?: boolean };
type Update = { text: string; reasoning: string; usage?: Usage; interactionId?: string };
export type ResponseData = { format: "JSON" | "SSE" | "AWS events"; content: string; truncated: boolean };
export type Preview = { url: string; method: string; headers: Record<string, string>; body: string; relay: boolean; verbatim?: boolean };

function object(value: unknown): Json {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Json : {};
}

const entries = (value: unknown): Json[] => Array.isArray(value) ? value.map(object) : [];
const string = (value: unknown) => typeof value === "string" ? value : "";
const number = (value: unknown) => typeof value === "number" && Number.isFinite(value) ? value : undefined;
const geminiProtocol = (protocol: Protocol) => protocol === "gemini-generate-content" || protocol === "gemini-interactions";
const readText = (items: unknown, predicate: (part: Json) => boolean = () => true) =>
  entries(items).filter(predicate).map((part) => string(part.text)).join("");

function parseObject(raw: string, label: string): Json {
  if (!raw.trim()) return {};
  let value: unknown;
  try { value = JSON.parse(raw); } catch { throw new Error(label + " must be valid JSON."); }
  if (!value || Array.isArray(value) || typeof value !== "object") throw new Error(label + " must be a JSON object.");
  return value as Json;
}

function optional(raw: string, label: string, min: number, max: number, integer = false) {
  if (!raw.trim()) return undefined;
  const value = Number(raw);
  if (!Number.isFinite(value) || value < min || value > max || (integer && !Number.isInteger(value))) {
    throw new Error(label + " must be " + (integer ? "an integer" : "a number") + " from " + min + " to " + max + ".");
  }
  return value;
}

export const timeoutMs = (s: Settings) => (optional(s.timeout, "Timeout", 1, 300, true) ?? 90) * 1000;

function endpoint(s: Settings, path: string, apiKey: string): URL {
  let url: URL;
  try { url = new URL(s.base.trim()); } catch { throw new Error("Enter a valid provider base URL."); }
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (url.protocol !== "https:" && !(local && url.protocol === "http:" && s.auth === "none" && !apiKey)) {
    throw new Error("Use HTTPS. HTTP is available for local endpoints without authentication.");
  }
  if (url.username || url.password || url.hash) throw new Error("Remove credentials and fragments from the base URL.");
  if (!path.startsWith("/") || path.startsWith("//") || /[\\#]/.test(path)) {
    throw new Error("Enter a relative API path starting with /.");
  }
  const relative = new URL(path, "https://endpoint.invalid");
  const basePath = url.pathname.replace(/\/+$/, "");
  url.pathname = basePath && relative.pathname.startsWith(basePath + "/") ?
    relative.pathname : basePath + relative.pathname;
  for (const [key, value] of relative.searchParams) url.searchParams.set(key, value);
  return url;
}

function credentials(s: Settings, key: string, rawHeaders: string, method: "GET" | "POST", requireKey: boolean,
  documentedHeaders: Record<string, string>, raw = false) {
  const streamType = s.protocol === "aws-bedrock-converse" ? bedrockStreamType : "text/event-stream";
  const accept = method === "POST" && (s.streaming || raw) ? "application/json, " + streamType : "application/json";
  const headers = new Headers({ Accept: accept });
  if (method === "POST") headers.set("Content-Type", "application/json");
  if (s.protocol === "anthropic-messages") headers.set("anthropic-version", "2023-06-01");
  for (const [name, value] of Object.entries({ ...parseObject(rawHeaders, "Custom headers"), ...documentedHeaders })) {
    if (blockedHeader.test(name) || typeof value !== "string") throw new Error("Check the custom header " + name + ".");
    try { headers.set(name, value); } catch { throw new Error("Check the custom header " + name + "."); }
  }
  if (s.auth === "api-key" && key.trim()) {
    const value = key.trim();
    if (s.protocol === "anthropic-messages") headers.set("x-api-key", value);
    else if (geminiProtocol(s.protocol)) headers.set("x-goog-api-key", value);
    else if (s.provider === "azure-openai") headers.set("api-key", value);
    else headers.set("Authorization", "Bearer " + value);
  }
  if (requireKey && s.auth === "api-key" && !key.trim() && ![...headers.keys()].some((name) => secretHeader.test(name))) {
    throw new Error("Enter your API key in Request Settings.");
  }
  return headers;
}

function plan(s: Settings, url: URL, headers: Headers, method: "GET" | "POST", body?: string): Plan {
  const hasAuth = ["authorization", "api-key", "x-api-key", "x-goog-api-key"].some((name) => headers.has(name));
  const relay = import.meta.env.PROD && s.transport === "auto" && hasAuth && canRelay(url, method);
  if (s.protocol === "anthropic-messages" && !relay && url.hostname === "api.anthropic.com") {
    headers.set("anthropic-dangerous-direct-browser-access", "true");
  }
  return { url, headers, method, body, relay };
}

function validModelId(model: string, protocol: Protocol) {
  return model.length > 0 && model.length <= (protocol === "aws-bedrock-converse" ? 2048 : 260) &&
    !/[\u0000-\u001f\u007f]/.test(model) && model !== "." && model !== "..";
}

function generationEndpoint(s: Settings, model: string, key: string) {
  const gemini = s.protocol === "gemini-generate-content";
  let path = s.path.trim().replace(/%7Bmodel%7D/gi, "{model}");
  const pathModel = gemini ? model.replace(/^models\//, "") : model;
  if (path.includes("{model}") && !validModelId(pathModel, s.protocol)) {
    throw new Error("Enter a model ID for the request path.");
  }
  if (gemini && s.streaming) path = path.replace(":generateContent", ":streamGenerateContent");
  if (s.protocol === "aws-bedrock-converse") {
    path = path.replace(/\/converse(?:-stream)?(?=\?|$)/, s.streaming ? "/converse-stream" : "/converse");
  }
  const url = endpoint(s, path.replaceAll("{model}", encodeURIComponent(pathModel)), key);
  if (gemini && s.streaming) url.searchParams.set("alt", "sse");
  return url;
}

function fallback(override: Json, key: string, raw: string, label: string, min: number, max: number, integer = false) {
  return override[key] === undefined ? optional(raw, label, min, max, integer) : undefined;
}

function sampling(s: Settings, override: Json, maxTokensKey: string, temperatureMax = 2, minTokens = 1): Json {
  return {
    temperature: fallback(override, "temperature", s.temperature, "Temperature", 0, temperatureMax),
    top_p: fallback(override, "top_p", s.topP, "Top P", 0, 1),
    [maxTokensKey]: fallback(override, maxTokensKey, s.maxTokens, "Max output tokens", minTokens, 2_000_000, true),
  };
}

function mergeConfig(defaults: Json, override: unknown): unknown {
  if (override !== undefined && (override === null || Array.isArray(override) || typeof override !== "object")) return override;
  const combined = { ...defaults, ...object(override) };
  return Object.values(combined).some((value) => value !== undefined) ? combined : undefined;
}

function formatOverridden(protocol: Protocol, raw: Json) {
  switch (protocol) {
    case "openai-completions": return raw.response_format !== undefined;
    case "openai-responses": return raw.text === null || object(raw.text).format !== undefined;
    case "anthropic-messages": return raw.output_format !== undefined || raw.output_config === null ||
      object(raw.output_config).format !== undefined;
    case "gemini-generate-content": {
      const generation = object(raw.generationConfig);
      return geminiSchemaKeys.some((key) => generation[key] !== undefined) ||
        generation.responseFormat !== undefined ||
        (generation.responseMimeType !== undefined && generation.responseMimeType !== "application/json");
    }
    case "gemini-interactions": return raw.response_format !== undefined;
    case "aws-bedrock-converse": return raw.outputConfig === null || object(raw.outputConfig).textFormat !== undefined;
  }
}
const geminiSchemaKeys = ["responseSchema", "responseJsonSchema", "_responseJsonSchema"];

export function buildPlan(s: Settings, key: string, headersJSON: string, input: ModelMessage[], previewOnly = false,
  mode: Mode = "Request", previousInteractionId?: string): Plan {
  const { body: raw, headers, manualInput } = applyParameters(s, mode, parseObject(s.extra, "Extra JSON"));
  const selectedModel = s.model.trim();
  const model = s.protocol === "gemini-interactions" ? selectedModel.replace(/^models\//, "") : selectedModel;
  const savedPrompt = s.protocol === "openai-responses" && !!string(object(raw.prompt).id);
  const agent = s.protocol === "gemini-interactions" && mode === "Request" && string(raw.agent).trim();
  if (!agent && (model ? !validModelId(model, s.protocol) : !savedPrompt)) {
    throw new Error("Choose or enter a model ID.");
  }
  const hasMessage = !!input.at(-1)?.content.trim();
  const inputless = mode === "Request" && s.protocol === "openai-responses" && hasResponsesInput(raw);
  if (manualInput === undefined && !hasMessage && !inputless) throw new Error("Enter a message.");
  if (manualInput === undefined && input.reduce((n, item) => n + item.content.length, s.system.length) > 260_000) {
    throw new Error("This chat is too large. Start a new chat.");
  }
  timeoutMs(s);
  const stop = s.stop.split("\n").map((value) => value.trim()).filter(Boolean);
  const jsonMode = s.format !== "default" && !formatOverridden(s.protocol, raw);
  const schema = jsonMode && s.format === "schema" ? parseObject(s.schema, "JSON schema") : undefined;
  if (schema && !Object.keys(schema).length) throw new Error("Enter a JSON schema for the response.");
  if (schema && (s.protocol.startsWith("openai-") || s.protocol === "aws-bedrock-converse") &&
    !/^[a-zA-Z0-9_-]{1,64}$/.test(s.schemaName)) {
    throw new Error("Use letters, digits, dashes or underscores for the schema name.");
  }
  const schemaSpec = { name: s.schemaName, schema, strict: s.strict };
  const instructions = s.system.trim() || undefined;
  const useStream = s.streaming;
  const common = { model: model || undefined, stream: useStream };
  const effort = s.effort || undefined;
  let body: Json;

  switch (s.protocol) {
    case "openai-completions": {
      const official = s.provider === "openai" || s.provider === "azure-openai";
      const tokenLimit = official || s.provider === "infomaniak-ai-services" ? "max_completion_tokens" : "max_tokens";
      const hasLimit = raw.max_tokens !== undefined || raw.max_completion_tokens !== undefined;
      if (raw.max_tokens != null && raw.max_completion_tokens != null) {
        throw new Error("Set either max_tokens or max_completion_tokens.");
      }
      body = {
        ...sampling(hasLimit ? { ...s, maxTokens: "" } : s, raw, tokenLimit),
        store: official ? false : undefined, reasoning_effort: effort,
        frequency_penalty: fallback(raw, "frequency_penalty", s.frequency, "Frequency penalty", -2, 2),
        presence_penalty: fallback(raw, "presence_penalty", s.presence, "Presence penalty", -2, 2),
        seed: fallback(raw, "seed", s.seed, "Seed", -2147483648, 2147483647, true),
        stop: stop.length ? stop : undefined,
        response_format: jsonMode ? schema ? { type: "json_schema", json_schema: schemaSpec } : { type: "json_object" } : undefined,
        ...raw, ...common,
        stream_options: mergeConfig({ include_usage: official && useStream ? true : undefined }, raw.stream_options),
        messages: manualInput ?? (instructions ? [{ role: official ? "developer" : "system", content: instructions }, ...input] : input),
      };
      break;
    }

    case "openai-responses":
      if (raw.previous_response_id && raw.conversation) throw new Error("Set either previous_response_id or conversation.");
      const completionWindow = object(raw.background_options).completion_window;
      if ((completionWindow === "2h" || completionWindow === "8h") && (useStream || raw.background !== true)) {
        throw new Error("For a 2h or 8h completion window, enable background and turn off Streaming.");
      }
      body = {
        ...sampling(s, raw, "max_output_tokens"), store: false, instructions,
        ...raw, ...common,
        input: manualInput ?? (hasMessage ? input : undefined),
        reasoning: mergeConfig({ effort, summary: s.summary ? "auto" : undefined }, raw.reasoning),
        text: mergeConfig({
          format: jsonMode ? schema ? { type: "json_schema", ...schemaSpec } : { type: "json_object" } : undefined,
        }, raw.text),
      };
      break;

    case "anthropic-messages": {
      const parameters = sampling(s, raw, "max_tokens", 1, 0);
      const customThinking = object(raw.thinking);
      const budget = (customThinking.type === undefined || customThinking.type === "enabled") && raw.thinking !== null
        ? number(customThinking.budget_tokens) ?? optional(s.thinkingBudget, "Thinking budget", 1024, 128_000, true)
        : undefined;
      const thinking = mergeConfig({ type: budget === undefined ? undefined : "enabled", budget_tokens: budget }, raw.thinking);
      const max = number(raw.max_tokens) ?? number(parameters.max_tokens) ?? (budget ? Math.max(4096, budget + 1024) : 4096);
      if (budget !== undefined && (object(thinking).type !== "enabled" || budget >= max)) {
        throw new Error("Enabled thinking requires a budget below max_tokens.");
      }
      if (jsonMode && !schema) throw new Error("Anthropic structured output requires a JSON schema.");
      body = {
        ...parameters, system: instructions,
        top_k: fallback(raw, "top_k", s.topK, "Top K", 1, 200, true),
        stop_sequences: stop.length ? stop : undefined,
        ...raw, ...common, max_tokens: raw.max_tokens ?? max, thinking,
        messages: manualInput ?? input,
        output_config: mergeConfig({ effort, format: schema ? { type: "json_schema", schema } : undefined }, raw.output_config),
      };
      break;
    }

    case "gemini-generate-content": {
      const generation = object(raw.generationConfig);
      const thinking = object(generation.thinkingConfig);
      const schemaCount = geminiSchemaKeys.filter((name) => generation[name] != null).length;
      if (schemaCount > 1) throw new Error("Set one Gemini legacy response schema.");
      const hasThinkingOverride = thinking.thinkingLevel !== undefined || thinking.thinkingBudget !== undefined;
      const budget = effort || hasThinkingOverride ? undefined : optional(s.thinkingBudget, "Thinking budget", -1, 32768, true);
      const thinkingConfig = mergeConfig({
        thinkingLevel: !hasThinkingOverride && effort ? effort.toUpperCase() : undefined,
        thinkingBudget: budget,
        includeThoughts: s.summary || undefined,
      }, generation.thinkingConfig);
      const generationConfig = mergeConfig({
        temperature: fallback(generation, "temperature", s.temperature, "Temperature", 0, 2),
        topP: fallback(generation, "topP", s.topP, "Top P", 0, 1),
        maxOutputTokens: fallback(generation, "maxOutputTokens", s.maxTokens, "Max output tokens", 1, 2_000_000, true),
        topK: fallback(generation, "topK", s.topK, "Top K", 1, 200, true),
        seed: fallback(generation, "seed", s.seed, "Seed", -2147483648, 2147483647, true),
        stopSequences: stop.length ? stop : undefined,
        responseMimeType: jsonMode || schemaCount ? "application/json" : undefined,
        responseJsonSchema: schema,
        ...generation, thinkingConfig,
      }, undefined);
      body = {
        systemInstruction: instructions ? { parts: [{ text: instructions }] } : undefined,
        ...raw,
        generationConfig,
        contents: manualInput ?? input.map((message) => ({
          role: message.role === "assistant" ? "model" : "user", parts: [{ text: message.content }],
        })),
      };
      break;
    }

    case "gemini-interactions": {
      const previous = string(raw.previous_interaction_id) || (raw.store === false ? undefined : previousInteractionId);
      const store = raw.store ?? (mode === "Chat" || !!previous || raw.background === true);
      if (store === false && (previous || raw.background === true)) {
        throw new Error("Enable store to continue a saved interaction or run in the background.");
      }
      const generation = object(raw.generation_config);
      const generationConfig = mergeConfig({
        max_output_tokens: fallback(generation, "max_output_tokens", s.maxTokens, "Max output tokens", 1, 2_000_000, true),
        seed: fallback(generation, "seed", s.seed, "Seed", -2147483648, 2147483647, true),
        stop_sequences: stop.length ? stop : undefined,
        thinking_level: effort,
        thinking_summaries: s.summary ? "auto" : undefined,
      }, raw.generation_config);
      const conversation = input.length > 1 && !previous ? input.map(({ role, content }) => ({
        type: role === "assistant" ? "model_output" : "user_input",
        content: [{ type: "text", text: content }],
      })) : input.at(-1)?.content;
      body = {
        system_instruction: instructions,
        response_format: jsonMode ? { type: "text", mime_type: "application/json", schema: schema ?? { type: "object" } } : undefined,
        ...raw, stream: useStream, store, previous_interaction_id: previous,
        model: agent ? undefined : model, agent: agent || undefined,
        generation_config: agent ? undefined : generationConfig,
        input: manualInput ?? raw.input ?? conversation,
      };
      break;
    }

    case "aws-bedrock-converse": {
      const managedPrompt = /^arn:[^:]+:bedrock:[^:]+:[^:]+:prompt\//.test(model);
      const inference = object(raw.inferenceConfig);
      body = {
        ...raw,
        system: managedPrompt ? undefined : raw.system ?? (instructions ? [{ text: instructions }] : undefined),
        inferenceConfig: managedPrompt ? undefined : mergeConfig({
          temperature: fallback(inference, "temperature", s.temperature, "Temperature", 0, 1),
          topP: fallback(inference, "topP", s.topP, "Top P", 0, 1),
          maxTokens: fallback(inference, "maxTokens", s.maxTokens, "Max output tokens", 1, 2_000_000, true),
          stopSequences: stop.length ? stop : undefined,
        }, raw.inferenceConfig),
        toolConfig: managedPrompt ? undefined : raw.toolConfig,
        additionalModelRequestFields: managedPrompt ? undefined : raw.additionalModelRequestFields,
        outputConfig: mergeConfig({
          effort,
          textFormat: schema ? {
            type: "json_schema", structure: { jsonSchema: { name: s.schemaName, schema: JSON.stringify(schema) } },
          } : undefined,
        }, raw.outputConfig),
        messages: manualInput ?? raw.messages ?? input.map(({ role, content }) => ({ role, content: [{ text: content }] })),
      };
      break;
    }
  }

  if (!useStream && body.stream_options != null) throw new Error("Enable Streaming to send stream_options.");
  const url = generationEndpoint(s, model, key);
  const request = plan(s, url, credentials(s, key, headersJSON, "POST", !previewOnly, headers), "POST", JSON.stringify(body));
  return { ...request, rememberInteraction: s.protocol === "gemini-interactions" && mode === "Chat" && body.store === true };
}

export function buildRawPlan(s: Settings, key: string, headersJSON: string, body: string, previewOnly: boolean): Plan {
  if (!body.trim()) throw new Error("Enter a raw JSON body.");
  // Parse for validation only. The plan keeps the original request text.
  parseObject(body, "Raw body");
  timeoutMs(s);
  const url = generationEndpoint(s, s.model.trim(), key);
  const { headers } = applyParameters(s, "Request", {}, true);
  const requestHeaders = credentials(s, key, headersJSON, "POST", !previewOnly, headers, true);
  return { ...plan(s, url, requestHeaders, "POST", body), verbatim: true };
}

export function preview(plan: Plan): Preview {
  const url = new URL(plan.url);
  for (const key of [...url.searchParams.keys()]) if (secretField.test(key)) url.searchParams.set(key, "[Redacted]");
  const headers = Object.fromEntries([...plan.headers.entries()].map(([name, value]) =>
    [name, secretHeader.test(name) || !["accept", "content-type", "anthropic-version", "anthropic-beta"].includes(name) ? "[Redacted]" : value]));
  const body = plan.body === undefined ? "" :
    JSON.stringify(JSON.parse(plan.body), (key, value) => isSensitiveField(key, value) ? "[Redacted]" : value, 2);
  return { method: plan.method, url: url.toString(), headers, body, relay: plan.relay, verbatim: plan.verbatim };
}

async function transport(p: Plan, signal: AbortSignal) {
  let response: Response;
  if (p.relay) {
    response = await sendViaRelay(p, signal);
  } else {
    try {
      response = await fetch(p.url, {
        method: p.method, headers: p.headers, signal, redirect: "error", credentials: "omit",
        body: p.body,
      });
    } catch (error) {
      if (signal.aborted) throw error;
      throw new Error("Could not reach the endpoint. Check its URL and browser CORS support.");
    }
  }
  if (!response.ok) {
    const payload = object(await response.json().catch(() => ({})));
    throw new Error(string(object(payload.error).message ?? payload.message) || "Provider returned HTTP " + response.status + ".");
  }
  return response;
}

export async function loadModels(s: Settings, key: string, headersJSON: string, signal: AbortSignal) {
  const listPath = s.modelListPath.trim();
  if (!listPath) throw new Error("Enter a model ID from your provider console, or set its model list path in HTTP.");
  const url = endpoint(s, listPath, key);
  const region = s.protocol === "aws-bedrock-converse" && bedrockRegion(url.hostname);
  if (region && listPath === "/foundation-models") {
    url.hostname = "bedrock." + region + ".amazonaws.com";
    url.pathname = "/foundation-models";
  }
  const cloudflare = s.provider === "cloudflare-workers-ai" && url.hostname === "api.cloudflare.com" &&
    listPath === "/models/search";
  if (cloudflare) {
    url.pathname = url.pathname.replace(/\/ai\/v1\/models\/search$/, "/ai/models/search");
    url.searchParams.set("per_page", "50");
    url.searchParams.set("page", "1");
  }
  const { headers: documentedHeaders } = applyParameters(s, "Chat", {}, true);
  const headers = credentials(s, key, headersJSON, "GET", true, documentedHeaders);
  const result = new Set<string>();
  const pages = new Set<string>();
  for (let index = 0; index < 10 && !pages.has(url.toString()); index++) {
    pages.add(url.toString());
    const response = await transport(plan(s, url, headers, "GET"), signal);
    const payload = object(await response.json());
    for (const model of entries(payload.data ?? payload.models ?? payload.modelSummaries ?? payload.result)) {
      if (geminiProtocol(s.protocol) && Array.isArray(model.supportedGenerationMethods) &&
        !model.supportedGenerationMethods.includes("interactions") &&
        !model.supportedGenerationMethods.includes("generateContent")) continue;
      if (region && Array.isArray(model.outputModalities) && !model.outputModalities.includes("TEXT")) continue;
      if (cloudflare && object(model.task).name && object(model.task).name !== "Text Generation") continue;
      const id = string(model.modelId ?? (cloudflare ? model.name : model.id ?? model.name)).replace(/^models\//, "");
      if (id) result.add(id);
    }
    const nextPage = string(payload.nextPageToken);
    const lastId = string(payload.last_id);
    if (geminiProtocol(s.protocol) && nextPage) url.searchParams.set("pageToken", nextPage);
    else if (s.protocol === "anthropic-messages" && payload.has_more === true && lastId) url.searchParams.set("after_id", lastId);
    else if (cloudflare && index + 1 < (number(object(payload.result_info).total_pages) ?? 1)) url.searchParams.set("page", String(index + 2));
    else break;
  }
  return [...result].sort((a, b) => a.localeCompare(b));
}

function usage(value: unknown): Usage | undefined {
  const values = object(value);
  const input = number(values.prompt_tokens ?? values.input_tokens ?? values.promptTokenCount ?? values.total_input_tokens ?? values.inputTokens);
  const output = number(values.completion_tokens ?? values.output_tokens ?? values.candidatesTokenCount ?? values.total_output_tokens ?? values.outputTokens);
  const total = number(values.total_tokens ?? values.totalTokenCount ?? values.totalTokens);
  return input !== undefined || output !== undefined || total !== undefined ? { input, output, total } : undefined;
}

function decode(payload: Json, protocol: Protocol, stream: boolean): Update {
  let text = "";
  let reasoning = "";
  let tokens = usage(payload.usage ?? payload.usageMetadata);
  let interactionId: string | undefined;
  if (protocol === "openai-completions") {
    const first = entries(payload.choices)[0] ?? {};
    const message = object(stream ? first.delta : first.message);
    text = string(message.content) || readText(message.content);
    reasoning = string(message.reasoning_content ?? message.reasoning);
  } else if (protocol === "openai-responses") {
    const response = stream ? object(payload.response) : payload;
    if (stream && payload.type === "response.output_text.delta") text = string(payload.delta);
    else if (!stream) {
      text = string(response.output_text) || entries(response.output).map((item) => readText(item.content)).join("");
      reasoning = entries(response.output).map((item) => readText(item.summary)).join("");
    }
    if (stream && ["response.reasoning_summary_text.delta", "response.reasoning_text.delta"].includes(String(payload.type))) {
      reasoning = string(payload.delta);
    }
    tokens = usage(response.usage) ?? tokens;
  } else if (protocol === "anthropic-messages") {
    const parts = stream ? [object(payload.delta), object(payload.content_block)] : entries(payload.content);
    text = parts.map((item) => string(item.text)).join("");
    reasoning = parts.map((item) => string(item.thinking)).join("");
    tokens = usage(object(payload.message).usage) ?? tokens;
  } else if (protocol === "gemini-generate-content") {
    const parts = object(entries(payload.candidates)[0]?.content).parts;
    text = readText(parts, (part) => part.thought !== true);
    reasoning = readText(parts, (part) => part.thought === true);
  } else if (protocol === "gemini-interactions") {
    const event = string(payload.event_type ?? payload.type);
    const interaction = stream ? object(payload.interaction) : payload;
    if (stream && (event === "step.delta" || event === "content.delta")) {
      const delta = object(payload.delta);
      if (delta.type === "text") text = string(delta.text);
      if (delta.type === "thought_summary") reasoning = string(object(delta.content).text) || readText(delta.content);
    } else if (!stream) {
      const steps = entries(interaction.steps ?? interaction.outputs);
      text = string(interaction.output_text) || steps.map((step) =>
        step.type === "model_output" ? readText(step.content, (part) => part.type === "text") :
        step.type === "text" ? string(step.text) : "").join("");
      reasoning = steps.filter((step) => step.type === "thought").map((step) => readText(step.summary)).join("\n");
    }
    if (interaction.status === "completed") interactionId = string(interaction.id) || undefined;
    tokens = usage(interaction.usage ?? object(payload.metadata).total_usage) ?? tokens;
  } else if (protocol === "aws-bedrock-converse") {
    const parts = stream ? [object(object(payload.contentBlockDelta).delta)] : entries(object(object(payload.output).message).content);
    text = parts.map((part) => string(part.text)).join("");
    reasoning = parts.map((part) => {
      const content = object(part.reasoningContent);
      return string(content.text ?? object(content.reasoningText).text);
    }).join("");
    tokens = usage(object(payload.metadata).usage) ?? tokens;
  }
  return { text, reasoning, usage: tokens, interactionId };
}

function responseCapture(p: Plan, format: ResponseData["format"]) {
  const limit = 512 * 1024;
  const chunks: string[] = [];
  let length = 0;
  let truncated = false;
  const secrets = [...p.headers.entries()].filter(([name]) => secretHeader.test(name))
    .flatMap(([, value]) => [value, value.replace(/^(?:Bearer|Basic) /i, "")]).filter(Boolean);

  return {
    add(payload: Json) {
      if (truncated) return;
      const safe = JSON.stringify(payload, (name, value) => {
        if (isSensitiveField(name, value)) return "[Redacted]";
        return typeof value === "string" ? secrets.reduce((text, secret) => text.split(secret).join("[Redacted]"), value) : value;
      }, format === "JSON" ? 2 : undefined);
      const frame = format === "SSE" ? "data: " + safe + "\n\n" : format === "AWS events" ? safe + "\n" : safe;
      chunks.push(frame.slice(0, limit - length));
      length += frame.length;
      truncated = length > limit;
    },
    result(): ResponseData { return { format, content: chunks.join(""), truncated }; },
  };
}

export async function run(p: Plan, protocol: Protocol, signal: AbortSignal, onUpdate: (update: Update) => void) {
  const response = await transport(p, signal);
  const contentType = response.headers.get("content-type")?.split(";")[0].trim().toLowerCase();
  const awsEvents = protocol === "aws-bedrock-converse" && contentType === bedrockStreamType;
  if (!awsEvents && contentType !== "text/event-stream") {
    const payload = object(await response.json());
    if (payload.error) throw new Error(string(object(payload.error).message) || "The provider returned an error.");
    if (protocol === "gemini-interactions" && payload.status === "failed") throw new Error("The interaction failed.");
    const result = decode(payload, protocol, false);
    const capture = responseCapture(p, "JSON");
    capture.add(payload);
    onUpdate(result);
    return { ...result, data: capture.result() };
  }

  if (!response.body) throw new Error("The provider returned an empty response.");
  const capture = responseCapture(p, awsEvents ? "AWS events" : "SSE");
  let result: Update = { text: "", reasoning: "" };
  function append(payload: Json) {
    capture.add(payload);
    const delta = decode(payload, protocol, true);
    result = {
      text: result.text + delta.text,
      reasoning: result.reasoning + delta.reasoning,
      usage: delta.usage ? { ...result.usage, ...Object.fromEntries(Object.entries(delta.usage).filter(([, value]) => value !== undefined)) } : result.usage,
      interactionId: delta.interactionId ?? result.interactionId,
    };
    onUpdate(result);
  }
  if (awsEvents) {
    const { bedrockEvents } = await import("./bedrockEvents");
    let stopped = false;
    for await (const payload of bedrockEvents(response.body)) {
      stopped ||= !!payload.messageStop;
      append(payload);
    }
    if (!stopped) throw new Error("The Bedrock stream ended before the message completed.");
    return { ...result, data: capture.result() };
  }

  const reader = response.body.getReader();
  const utf8 = new TextDecoder();
  let buffer = "";
  let size = 0;
  let finished = false;
  const consume = (record: string) => {
    const data = record.split(/\r?\n/).filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).replace(/^ /, "")).join("\n");
    if (!data) return;
    if (data === "[DONE]") { finished = true; return; }
    let payload: Json;
    try { payload = object(JSON.parse(data)); } catch { return; }
    const interaction = object(payload.interaction);
    if (payload.error || payload.type === "response.failed" || payload.event_type === "error" || interaction.status === "failed") {
      const failure = payload.error ?? object(payload.response).error ?? interaction.error ?? payload;
      throw new Error(string(object(failure).message) || "The provider could not complete the response.");
    }
    append(payload);
  };

  try {
    while (!finished) {
      const { value, done } = await reader.read();
      size += value?.byteLength ?? 0;
      if (size > 8 * 1024 * 1024) throw new Error("The provider response exceeds 8 MiB.");
      buffer += done ? utf8.decode() : utf8.decode(value, { stream: true });
      const records = buffer.split(/\r?\n\r?\n/);
      buffer = records.pop() ?? "";
      for (const record of records) { consume(record); if (finished) break; }
      if (done) {
        if (buffer.trim()) consume(buffer);
        break;
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
  return { ...result, data: capture.result() };
}
