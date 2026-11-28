import { parameterCatalog, type Parameter } from "./parameterCatalog";
import type { Json, Mode, Protocol, Settings } from "./settings";

export type ParameterValues = Record<string, string | null>;
export type ParameterScopes = Record<string, ParameterValues>;

export const secretField = /^(?:api[_-]?key|x[-_][\w-]*key|access[_-]?token|refresh[_-]?token|auth[_-]?token|client[_-]?secret|authorization(?:[_-]?token)?|fallback[_-]?credit[_-]?token|proxy[_-]?authorization|continuation[_-]?token|password|secret|cookie|token)$/i;

export function parameterScope(s: Settings) {
  let endpoint = "";
  try {
    const url = new URL(s.base);
    endpoint = url.origin + url.pathname.replace(/\/+$/, "");
  } catch { /* An incomplete base URL has its own scope. */ }
  return JSON.stringify([s.provider, endpoint, s.protocol]);
}

export function configuredParameters(s: Settings): ParameterValues {
  return s.parameters?.[parameterScope(s)] ?? {};
}

const isObject = (value: unknown): value is Json => !!value && typeof value === "object" && !Array.isArray(value);
const isSelection = (value: unknown, choices: readonly string[]): value is string =>
  typeof value === "string" && choices.includes(value);

export function readParameter(field: Parameter, value: string | null): unknown {
  const fail = (message: string): never => { throw new Error(field.path + " " + message); };
  if (value === null) {
    if (field.nullable) return null;
    return fail("does not accept null.");
  }
  switch (field.kind) {
    case "string":
      if (field.maxLength !== undefined && value.length > field.maxLength) return fail("exceeds its character limit.");
      if (field.target === "header" && /[\r\n]/.test(value)) return fail("must fit on a single line.");
      return field.target === "header" ? value.trim() : value;
    case "number":
    case "integer": {
      const number = Number(value);
      if (!value.trim() || !Number.isFinite(number)) return fail("must be a number.");
      if (field.kind === "integer" && !Number.isSafeInteger(number)) return fail("must be a safe integer.");
      if (field.min !== undefined && number < field.min) return fail("must be at least " + field.min + ".");
      if (field.max !== undefined && number > field.max) return fail("must be at most " + field.max + ".");
      return number;
    }
    case "boolean":
      if (value !== "true" && value !== "false") return fail("must be true or false.");
      return value === "true";
    case "choice":
      if (!field.choices.includes(value)) return fail("has an unrecognized value.");
      return value;
    case "multi":
    case "json": {
      let parsed: unknown;
      try { parsed = JSON.parse(value); } catch { return fail("must be valid JSON."); }
      if (parsed === null && field.nullable) return null;
      if (field.kind === "multi") {
        if (Array.isArray(parsed) && parsed.every((item) => isSelection(item, field.choices))) return parsed;
        return fail("must be a list of supported values.");
      }
      const shape = Array.isArray(parsed) ? "array" : isObject(parsed) ? "object" : typeof parsed;
      if (field.shapes.some((allowed) => allowed === shape)) return parsed;
      return fail("must be JSON of type " + field.shapes.join(" or ") + ".");
    }
  }
}

export function parameterError(field: Parameter, value: string | null | undefined) {
  if (value === undefined) return "";
  try { readParameter(field, value); return ""; }
  catch (error) { return error instanceof Error ? error.message : "Check " + field.path + "."; }
}

function setBodyValue(body: Json, path: string, value: unknown) {
  const [first, ...remaining] = path.split(".");
  let target = body;
  let key = first;
  // The paths are static declarations. Clone existing objects before changing a nested value.
  for (const segment of remaining) {
    const current = target[key];
    const next = isObject(current) ? { ...current } : {};
    target[key] = next;
    target = next;
    key = segment;
  }
  target[key] = value;
}

export function applyParameters(s: Settings, mode: Mode, extra: Json, headersOnly = false) {
  const configured = configuredParameters(s);
  const body = { ...extra };
  const headers: Record<string, string> = {};
  let manualInput: unknown;
  for (const field of parameterCatalog[s.protocol]) {
    if (headersOnly && field.target !== "header") continue;
    const raw = configured[field.path];
    if (raw === undefined || (field.requestOnly && mode !== "Request")) continue;
    if (field.target === "model" || field.target === "streaming") continue;
    const value = readParameter(field, raw);
    if (field.target === "header") {
      if (typeof value === "string" && value) headers[field.path] = value;
    } else if (field.structuredInput) manualInput = value;
    else setBodyValue(body, field.path, value);
  }
  return { body, headers, manualInput };
}

export function structuredInputField(protocol: Protocol) {
  return parameterCatalog[protocol].find((field) => field.structuredInput);
}

export function usesStructuredInput(s: Settings, mode: Mode) {
  const field = structuredInputField(s.protocol);
  return mode === "Request" && field !== undefined && configuredParameters(s)[field.path] !== undefined;
}

export function hasResponsesInput(body: Json) {
  return Boolean(body.prompt || body.previous_response_id || body.conversation);
}

export function hasConfiguredInput(s: Settings, mode: Mode) {
  if (usesStructuredInput(s, mode)) return true;
  if (mode !== "Request" || s.protocol !== "openai-responses") return false;
  try {
    const extra: unknown = JSON.parse(s.extra.trim() || "{}");
    return hasResponsesInput(applyParameters(s, mode, isObject(extra) ? extra : {}).body);
  } catch { return false; }
}

export function isSensitiveField(name: string, value: unknown) {
  return secretField.test(name) || (name.toLowerCase() === "headers" && isObject(value));
}

export function persistentParameters(scopes: ParameterScopes) {
  const clean: ParameterScopes = {};
  for (const [scope, values] of Object.entries(scopes ?? {})) {
    let key: unknown;
    try { key = JSON.parse(scope); } catch { continue; }
    if (!Array.isArray(key) || !Object.hasOwn(parameterCatalog, key[2]) || !isObject(values)) continue;
    const stored: ParameterValues = {};
    for (const field of parameterCatalog[key[2] as Protocol]) {
      if (field.target === "streaming" || field.target === "model" || field.tabOnly) continue;
      const raw = values[field.path];
      if (typeof raw !== "string" && raw !== null) continue;
      try {
        const parsed = readParameter(field, raw);
        let privateValue = false;
        JSON.stringify(parsed, (name, value) => {
          if (isSensitiveField(name, value)) privateValue = true;
          return value;
        });
        if (!privateValue) stored[field.path] = raw;
      } catch { /* An invalid value can only remain in the current tab. */ }
    }
    if (Object.keys(stored).length) clean[scope] = stored;
  }
  return clean;
}
