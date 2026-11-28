import { EventStreamCodec } from "@smithy/core/event-streams";
import type { Json } from "./settings";

const limit = 8 * 1024 * 1024;

export async function* bedrockEvents(body: ReadableStream<Uint8Array>): AsyncGenerator<Json> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  const encoder = new TextEncoder();
  const codec = new EventStreamCodec((bytes) => decoder.decode(bytes), (value) => encoder.encode(value));
  const prefix = new Uint8Array(4);
  let position = 0;
  let size = 0;
  let frame: Uint8Array | undefined;

  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > limit) throw new Error("The provider response exceeds 8 MiB.");
      let offset = 0;
      while (offset < value.byteLength) {
        const target = frame ?? prefix;
        const count = Math.min(value.byteLength - offset, target.byteLength - position);
        target.set(value.subarray(offset, offset + count), position);
        offset += count;
        position += count;
        if (position !== target.byteLength) continue;
        if (!frame) {
          const length = new DataView(prefix.buffer).getUint32(0);
          if (length < 16 || length > limit) throw new Error("Invalid Bedrock EventStream frame length.");
          frame = new Uint8Array(length);
          frame.set(prefix);
          continue;
        }

        const { headers, body: payload } = codec.decode(frame);
        const data = payload.byteLength ? JSON.parse(decoder.decode(payload)) as Json : {};
        const message = headers[":message-type"]?.value;
        const event = headers[":event-type"]?.value;
        if (message === "exception" || message === "error") {
          throw new Error(String(data.message ?? headers[":error-message"]?.value ??
            headers[":exception-type"]?.value ?? "Bedrock could not complete the response."));
        }
        if (message !== "event" || typeof event !== "string") throw new Error("Invalid Bedrock EventStream message.");
        frame = undefined;
        position = 0;
        yield { [event]: data };
      }
    }
    if (position) throw new Error("The Bedrock EventStream ended mid-frame.");
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
