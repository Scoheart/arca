import { createHash, createPrivateKey, createPublicKey } from "node:crypto";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { decodeProtectedHeader, jwtDecrypt } from "jose";
import { bedrockStreamType, blockedHeader, canRelay, relayRequest } from "../relay-policy.mjs";

const maxUpstreamBytes = 8 * 1024 * 1024;

function loadKeys() {
  try {
    const der = Buffer.from(process.env.ARCA_RELAY_PRIVATE_KEY ?? "", "base64");
    const privateKey = createPrivateKey({ key: der, format: "der", type: "pkcs8" });
    if (privateKey.asymmetricKeyType !== "rsa" || privateKey.asymmetricKeyDetails.modulusLength < 2048) return undefined;
    const publicKey = createPublicKey(privateKey);
    const kid = createHash("sha256").update(publicKey.export({ format: "der", type: "spki" })).digest("base64url");
    const jwk = { ...publicKey.export({ format: "jwk" }), kid, use: "enc", alg: relayRequest.algorithm };
    return { privateKey, jwk };
  } catch {
    return undefined;
  }
}

const keys = loadKeys();

function fail(res, status, message) {
  res.setHeader("Cache-Control", "no-store");
  return res.status(status).json({ error: { message } });
}

export default async function handler(req, res) {
  if (req.method === "GET") {
    if (!keys) return fail(res, 503, "Provider request encryption is unavailable.");
    res.setHeader("Cache-Control", "no-store");
    return res.status(200).json({ key: keys.jwk, serverTime: Math.floor(Date.now() / 1000) });
  }
  if (req.method !== "POST") return fail(res, 405, "Use POST for the provider relay.");
  let origin;
  try { origin = new URL(req.headers.origin); } catch { return fail(res, 403, "Open the Arca workbench to use the relay."); }
  if (origin.protocol !== "https:" || origin.host !== req.headers.host) {
    return fail(res, 403, "Use the provider relay from this workbench.");
  }

  const encrypted = req.headers[relayRequest.header];
  if (typeof encrypted !== "string" || !encrypted) {
    return fail(res, 400, "Reload Arca to send encrypted provider credentials.");
  }
  if (encrypted.length > relayRequest.maxHeaderBytes) return fail(res, 431, "The provider request headers are too large.");
  if (!keys) return fail(res, 503, "Provider request encryption is unavailable.");

  let payload;
  try {
    if (decodeProtectedHeader(encrypted).kid !== keys.jwk.kid) {
      res.setHeader(relayRequest.keyChangedHeader, "1");
      return fail(res, 409, "The provider relay encryption key changed. Reload Arca.");
    }
    ({ payload } = await jwtDecrypt(encrypted, keys.privateKey, {
      keyManagementAlgorithms: [relayRequest.algorithm],
      contentEncryptionAlgorithms: [relayRequest.encryption],
      typ: relayRequest.type,
      audience: origin.origin,
      requiredClaims: ["iat", "exp"],
      maxTokenAge: relayRequest.lifetimeSeconds,
      clockTolerance: 15,
    }));
  } catch {
    return fail(res, 400, "The encrypted provider credentials are invalid or expired.");
  }

  let endpoint;
  try {
    endpoint = new URL(payload.url);
  } catch {
    return fail(res, 400, "Enter a valid request endpoint.");
  }

  const method = payload.method;
  if (!["GET", "POST"].includes(method) || !canRelay(endpoint, method)) {
    return fail(res, 400, "This endpoint uses a direct browser request.");
  }
  if (req.headers["content-type"] !== relayRequest.contentType || !Buffer.isBuffer(req.body)) {
    return fail(res, 400, "Send the request body as raw bytes.");
  }
  const body = req.body;
  if (body.length > relayRequest.maxBodyBytes) return fail(res, 413, "The request is too large.");
  if ((method === "POST") !== (body.length > 0) || payload.bodyHash !== createHash("sha256").update(body).digest("base64url")) {
    return fail(res, 400, "The request body does not match the encrypted credentials.");
  }

  let headers;
  try {
    headers = new Headers(payload.headers);
  } catch {
    return fail(res, 400, "Check the custom request headers.");
  }
  for (const name of [...headers.keys()]) {
    if (blockedHeader.test(name)) headers.delete(name);
  }
  if (!["authorization", "api-key", "x-api-key", "x-goog-api-key"].some((name) => headers.has(name))) {
    return fail(res, 400, "Enter a provider API key.");
  }
  headers.delete("anthropic-dangerous-direct-browser-access");

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 110_000);
  res.once("close", () => controller.abort());
  try {
    const upstream = await fetch(endpoint, {
      method, headers,
      body: method === "POST" ? body : undefined,
      redirect: "error",
      signal: controller.signal,
    });
    res.status(upstream.status);
    res.setHeader("Cache-Control", "no-store, no-transform");
    res.setHeader("X-Content-Type-Options", "nosniff");
    const type = upstream.headers.get("content-type")?.split(";")[0].trim().toLowerCase();
    res.setHeader("Content-Type", type === bedrockStreamType ? type :
      type === "text/event-stream" ? "text/event-stream; charset=utf-8" : "application/json; charset=utf-8");
    if (!upstream.body) return res.end();
    const stream = upstream.body;
    let bytes = 0;
    async function* chunks() {
      for await (const chunk of stream) {
        bytes += chunk.length;
        if (bytes > maxUpstreamBytes) throw new Error("Provider response too large");
        yield chunk;
      }
    }
    await pipeline(Readable.from(chunks()), res);
  } catch {
    if (!res.headersSent && !res.destroyed) {
      return fail(res, controller.signal.aborted ? 504 : 502, "The relay could not finish the provider request.");
    }
    if (!res.destroyed) res.end();
  } finally {
    clearTimeout(timer);
  }
}
