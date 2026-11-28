import type { Protocol } from "./settings";

export const parameterGroups = [
  "Input", "Sampling", "Output", "Reasoning", "Tools", "Safety", "Caching", "Delivery", "Headers",
] as const;
type Group = typeof parameterGroups[number];
type JsonShape = "object" | "array" | "string" | "boolean";

type ValueType =
  | { kind: "string"; placeholder?: string; maxLength?: number }
  | { kind: "number" | "integer"; min?: number; max?: number }
  | { kind: "choice"; choices: readonly string[] }
  | { kind: "multi"; choices: readonly string[] }
  | { kind: "boolean" }
  | { kind: "json"; shapes: readonly JsonShape[]; example: unknown };

export type Parameter = ValueType & {
  path: string;
  help: string;
  group: Group;
  nullable?: boolean;
  target?: "model" | "streaming" | "header";
  requestOnly?: boolean;
  structuredInput?: boolean;
  tabOnly?: boolean;
};

type Field = Omit<Parameter, "group"> & ValueType;

const str = (path: string, help: string, placeholder?: string, maxLength?: number): Field =>
  ({ path, help, kind: "string", placeholder, maxLength });
const num = (path: string, help: string, min?: number, max?: number): Field =>
  ({ path, help, kind: "number", min, max });
const int = (path: string, help: string, min?: number, max?: number): Field =>
  ({ path, help, kind: "integer", min, max });
const flag = (path: string, help: string): Field => ({ path, help, kind: "boolean" });
const pick = (path: string, help: string, ...choices: string[]): Field => ({ path, help, kind: "choice", choices });
const multi = (path: string, help: string, ...choices: string[]): Field => ({ path, help, kind: "multi", choices });
const json = (path: string, help: string, example: unknown, ...shapes: JsonShape[]): Field =>
  ({ path, help, kind: "json", example, shapes: shapes.length ? shapes : [Array.isArray(example) ? "array" : "object"] });
const nullable = (field: Field): Field => ({ ...field, nullable: true });
const requestOnly = (field: Field): Field => ({ ...field, requestOnly: true });
const tabOnly = (field: Field): Field => ({ ...field, tabOnly: true });
const group = (name: Group, ...fields: Field[]): Parameter[] => fields.map((field) => ({ ...field, group: name }));
const header = (path: string, help: string, placeholder?: string, tabOnly = true): Field =>
  ({ ...str(path, help, placeholder), target: "header", tabOnly });
const model: Field = { ...str("model", "Model ID from the provider. Also editable in Request Settings."), target: "model" };
const stream: Field = { ...flag("stream", "Receive server-sent events as the model generates output."), target: "streaming" };
const structured = (field: Field): Field => ({ ...field, structuredInput: true, requestOnly: true, tabOnly: true });

const requestExample = [{ role: "user", content: "Explain in one sentence." }];
const objectSchema = {
  type: "object",
  properties: { summary: { type: "string" } },
  required: ["summary"],
  additionalProperties: false,
};
const functionArgs = { type: "object", properties: {}, additionalProperties: false };
const functionDefinition = { name: "get_status", description: "Look up status", parameters: functionArgs };
const effort = ["none", "minimal", "low", "medium", "high", "xhigh", "max"];
const verbosity = ["low", "medium", "high"];
const tiers = ["auto", "default", "flex", "scale", "priority", "fast"];
const toolDefinitions = "Send provider tool definitions or function schemas. Client function calls can be inspected in Provider response.";
const metadata = nullable(json("metadata", "Attach up to 16 string key–value pairs.", { purpose: "evaluation" }));
const logprobCount = nullable(int("top_logprobs", "How many alternative token probabilities to return.", 0, 20));
const moderation = nullable(json("moderation", "Provider moderation model and optional input/output policies.", {
  model: "omni-moderation-latest", policy: { input: { mode: "block" }, output: { mode: "block" } },
}));
const openaiSafety = group("Safety",
  moderation,
  nullable(str("safety_identifier", "A stable, preferably hashed user identifier.", "user-hash", 128)),
  nullable(str("user", "Legacy end-user identifier. Prefer safety_identifier or prompt_cache_key.")),
);
const openaiSampling = group("Sampling",
  nullable(num("temperature", "Sampling randomness. Model support varies.", 0, 2)),
  nullable(num("top_p", "Cumulative probability cutoff for nucleus sampling.", 0, 1)),
);
const openaiCache = group("Caching",
  nullable(flag("store", "Allow the provider to store the result. Arca defaults to false for ordinary OpenAI requests.")),
  nullable(str("prompt_cache_key", "Stable key for routing related prompt prefixes to the cache.")),
  pick("prompt_cache_options.mode", "Use automatic or explicit cache breakpoints.", "implicit", "explicit"),
  nullable(pick("prompt_cache_retention", "Legacy maximum lifetime for the prefix cache.", "in_memory", "24h")),
);
const openaiHeaders = group("Headers",
  header("OpenAI-Organization", "Organization to bill or use for access.", "org_…"),
  header("OpenAI-Project", "Project to bill or use for access.", "proj_…"),
  header("X-Client-Request-Id", "Your correlation ID for request tracing."),
);

const chat = [
  ...group("Input", model, structured(json("messages",
    "Replace the full message array in Request mode. Accepts role, parts, media and tool result messages.", requestExample))),
  ...openaiSampling,
  ...group("Sampling",
    nullable(int("max_completion_tokens", "Cap on visible and reasoning tokens.", 1)),
    nullable(int("max_tokens", "Legacy completion limit used by some compatible endpoints.", 1)),
    nullable(num("frequency_penalty", "Adjust repetition based on how often each token has appeared.", -2, 2)),
    nullable(num("presence_penalty", "Adjust repetition based on whether a token has appeared.", -2, 2)),
    nullable(int("seed", "Best-effort deterministic sampling. Integers must fit JavaScript’s safe range.")),
    nullable(json("stop", "One string or up to four stop sequences.", ["END"], "string", "array")),
    nullable(json("logit_bias", "Map token IDs to biases from −100 to 100.", { "198": -5 })),
  ),
  ...group("Output",
    nullable(int("n", "Number of completions. Supported on select models.", 1, 128)),
    nullable(flag("logprobs", "Include generated token log probabilities.")),
    { ...logprobCount, help: "Number of alternative token probabilities. Requires logprobs to be true." },
    nullable(pick("verbosity", "Preferred level of detail in the generated text.", ...verbosity)),
    nullable(multi("modalities", "Request text, audio or both.", "text", "audio")),
    nullable(json("audio", "Audio format and voice. Voice may also be an object with an ID.", { format: "wav", voice: "alloy" })),
    json("response_format", "Output format object. Use text, json_object or json_schema.", {
      type: "json_schema", json_schema: { name: "answer", strict: true, schema: objectSchema },
    }),
    nullable(json("prediction", "Supply a known output prefix or predicted content for supported models.", {
      type: "content", content: "Known content",
    })),
  ),
  ...group("Reasoning", nullable(pick("reasoning_effort", "Reasoning effort on supported models.", ...effort))),
  ...group("Tools",
    json("tools", toolDefinitions, [{ type: "function", function: functionDefinition }]),
    json("tool_choice", "Use a choice string or an object selecting an allowed tool.", "auto", "string", "object"),
    flag("parallel_tool_calls", "Allow more than one function call per turn."),
    json("web_search_options", "Configure search context size and an optional approximate location.", { search_context_size: "medium" }),
    json("functions", "Legacy function schemas for older endpoints.", [functionDefinition]),
    json("function_call", "Legacy function selection. Accepts a string or an object with name.", "auto", "string", "object"),
  ),
  ...openaiSafety,
  ...openaiCache,
  ...group("Caching", pick("prompt_cache_options.ttl", "Minimum lifetime for a cache breakpoint.", "30m")),
  ...group("Delivery",
    stream,
    flag("stream_options.include_usage", "Include usage in the final stream chunk."),
    flag("stream_options.include_obfuscation", "Configure event padding for the stream."),
    nullable(pick("service_tier", "Processing tier. Priority or flex may affect price and latency.", ...tiers)),
    metadata,
  ),
  ...openaiHeaders,
];

const responses = [
  ...group("Input", model,
    structured(json("input", "Replace the entire Request input with text or a list of typed input items.", requestExample, "string", "array")),
    nullable(str("instructions", "Top-level system or developer instructions.")),
    nullable(json("prompt", "Use a saved prompt ID, optional version and variables from your project.", {
      id: "pmpt_…", version: "1", variables: { topic: "math" },
    })),
    nullable(requestOnly(json("conversation", "A provider-managed conversation ID or an object with id.", "conv_…", "string", "object"))),
    nullable(requestOnly(str("previous_response_id", "Continue a stored OpenAI response from Request mode.", "resp_…"))),
    pick("image.context_compression", "Control compression of image context.", "auto", "enabled", "disabled"),
  ),
  ...openaiSampling,
  ...group("Sampling",
    nullable(int("max_output_tokens", "Cap covering both visible output and reasoning tokens.", 1)),
    nullable(pick("truncation", "Choose whether to drop older items if the input exceeds the context window.", "auto", "disabled")),
    nullable(json("context_management", "Context policy entries such as compaction and its optional threshold.", [{ type: "compaction" }])),
  ),
  ...group("Output",
    nullable(pick("text.verbosity", "Preferred level of detail in the generated text.", ...verbosity)),
    json("text.format", "Text output format. Also accepts JSON object and JSON Schema definitions.", {
      type: "json_schema", name: "answer", strict: true, schema: objectSchema,
    }),
    nullable(multi("include", "Extra data that the provider should return with the response.",
      "file_search_call.results", "web_search_call.results", "web_search_call.action.sources",
      "message.input_image.image_url", "computer_call_output.output.image_url",
      "code_interpreter_call.outputs", "reasoning.encrypted_content", "message.output_text.logprobs")),
    logprobCount,
  ),
  ...group("Reasoning",
    nullable(pick("reasoning.effort", "Reasoning effort on supported models.", ...effort)),
    nullable(pick("reasoning.summary", "Request a provider-generated reasoning summary.", "auto", "concise", "detailed")),
    nullable(pick("reasoning.context", "Select which turns can contribute reasoning context.", "auto", "current_turn", "all_turns")),
    nullable(str("reasoning.mode", "Reasoning mode supported by the model.", "standard or pro")),
    nullable(pick("reasoning.generate_summary", "Legacy summary option.", "auto", "concise", "detailed")),
  ),
  ...group("Tools",
    json("tools", toolDefinitions, [{ type: "function", ...functionDefinition, strict: true }]),
    json("tool_choice", "Choose a mode, a specific tool, or a set of allowed tools.", "auto", "string", "object"),
    nullable(flag("parallel_tool_calls", "Allow parallel function calls.")),
    nullable(int("max_tool_calls", "Cap on built-in tool invocations.", 1)),
  ),
  ...openaiSafety,
  ...group("Safety", json("access_programs", "Account-gated access program options.", { cyber: "standard" })),
  ...openaiCache,
  ...group("Caching",
    pick("prompt_cache_options.ttl", "Minimum lifetime for a written prompt prefix.", "30m", "12h"),
    flag("prompt_cache_options.prewarm", "Warm the cache without generating a full output on eligible models."),
    nullable(str("prompt_cache_options.comparison_response_id", "Reference response for cache diagnostics.", "resp_…")),
  ),
  ...group("Delivery",
    stream, flag("stream_options.include_obfuscation", "Configure event padding for the stream."),
    nullable(pick("service_tier", "Provider processing tier.", ...tiers, "ultrafast")),
    nullable(flag("background", "Submit a background job. The provider temporarily retains its result. Inspect the job ID and status in Provider response.")),
    pick("background_options.completion_window", "Provider window for background processing.", "soonest", "2h", "8h"),
    requestOnly(str("background_options.continuation_id", "Opaque ID for prioritizing related background requests.")),
    metadata,
  ),
  ...openaiHeaders,
];

const claude = [
  ...group("Input", model,
    structured(json("messages", "Replace the entire Request message array. Accepts typed content blocks, media, and tool results.", requestExample)),
    json("system", "A system instruction string or text blocks with per-block settings.", "Answer concisely.", "string", "array")),
  ...group("Sampling",
    int("max_tokens", "Output token limit. Set 0 for cache pre-warming on supported versions.", 0),
    num("temperature", "Sampling temperature. Used by older models and API versions.", 0, 1),
    num("top_p", "Nucleus sampling. Used by older models and API versions.", 0, 1),
    int("top_k", "Token candidate limit. Used by older models and API versions.", 1),
    json("stop_sequences", "Sequences that end output generation.", ["END"])),
  ...group("Output",
    nullable(json("output_config.format", "Structured output schema definition.", { type: "json_schema", schema: objectSchema })),
    nullable(json("output_format", "Legacy beta structured output option.", { type: "json_schema", schema: objectSchema })),
  ),
  ...group("Reasoning",
    nullable(pick("output_config.effort", "Preferred level of effort.", "low", "medium", "high", "xhigh", "max")),
    nullable(json("output_config.task_budget", "Beta total token budget for the task across tool calls.", { type: "tokens", total: 20000 })),
    pick("thinking.type", "Extended thinking mode. Supported modes vary by model.", "adaptive", "enabled", "disabled", "between_tools"),
    int("thinking.budget_tokens", "Token budget for enabled thinking. Must be below max_tokens.", 1024),
    nullable(pick("thinking.display", "Return summarized or omitted thinking.", "summarized", "omitted")),
  ),
  ...group("Tools",
    json("tools", toolDefinitions, [{ name: "get_status", description: "Look up status", input_schema: functionArgs }]),
    json("tool_choice", "Choose auto, any, none, or a named tool. The object can also control parallel calls.", { type: "auto", disable_parallel_tool_use: false }),
    nullable(json("container", "Reuse a container ID or configure a container and its skills.", { id: "container_…" }, "string", "object")),
    json("mcp_servers", "Beta provider-side MCP server definitions. Authentication fields are kept in this tab.", [
      { type: "url", name: "example", url: "https://example.com/mcp" },
    ]),
  ),
  ...group("Caching",
    nullable(json("cache_control", "Configure request-wide ephemeral prompt caching.", { type: "ephemeral", ttl: "5m" })),
    nullable(str("diagnostics.previous_message_id", "Compare against a previous message for cache diagnostics.", "msg_…")),
    nullable(json("compaction", "Beta provider summarization settings.", { type: "summarize" })),
    nullable(json("context_management", "Beta context edits such as compaction or clearing prior tool results.", {
      edits: [{ type: "compact_20260112" }],
    })),
  ),
  ...group("Delivery",
    stream, nullable(str("inference_geo", "Specify a geographic region supported by your account.")),
    pick("service_tier", "Choose automatic routing or standard capacity only.", "auto", "standard_only"),
    nullable(pick("speed", "Provider speed mode. Requires a compatible model and account.", "standard", "fast")),
    nullable(str("metadata.user_id", "Opaque identifier used to attribute usage.")),
    nullable(json("billing_policy", "Beta account attribution policy.", { type: "billing_policy", bill_to: "self" })),
    nullable(json("fallbacks", "Beta model fallback list or the provider default policy.", "default", "string", "array")),
    tabOnly(nullable(json("fallback_credit_token", "Beta fallback credit credential. Kept in this tab.", { token: "…", mode: "strict" }, "string", "object"))),
    requestOnly(nullable(json("thread", "Beta provider-managed thread. Create a thread or continue from a previous message.", { type: "create" }))),
  ),
  ...group("Headers",
    header("anthropic-version", "Claude API version. Arca defaults to 2023-06-01. Use 2026-10-21 for the latest version.", "2023-06-01", false),
    header("anthropic-beta", "Comma-separated opt-in API feature versions.", undefined, false),
    header("anthropic-workspace-id", "Workspace selector for a credential with access to multiple workspaces.", "wrkspc_…"),
    header("anthropic-user-profile-id", "User profile for attributed requests."),
  ),
];

const gen = "generationConfig.";
const response = gen + "responseFormat.";
const thoughts = gen + "thinkingConfig.";
const speech = gen + "speechConfig.";
const asr = gen + "audioTranscriptionConfig.";
const delivery = ["INLINE", "URI"];
const aspectRatios = [
  "ONE_BY_ONE", "TWO_BY_THREE", "THREE_BY_TWO", "THREE_BY_FOUR", "FOUR_BY_THREE", "FOUR_BY_FIVE",
  "FIVE_BY_FOUR", "NINE_BY_SIXTEEN", "SIXTEEN_BY_NINE", "TWENTY_ONE_BY_NINE",
  "ONE_BY_EIGHT", "EIGHT_BY_ONE", "ONE_BY_FOUR", "FOUR_BY_ONE",
].map((ratio) => "ASPECT_RATIO_" + ratio);
const gemini = [
  ...group("Input",
    { ...model, help: "Model ID substituted into the endpoint URL." },
    structured(json("contents", "Replace the entire Request contents array. Supports media parts and function results.", [
      { role: "user", parts: [{ text: "Explain in one sentence." }] },
    ])),
    json("systemInstruction", "System instruction content with a parts array.", { parts: [{ text: "Answer concisely." }] }),
    pick(gen + "mediaResolution", "Media token resolution for supported models.", "MEDIA_RESOLUTION_LOW", "MEDIA_RESOLUTION_MEDIUM", "MEDIA_RESOLUTION_HIGH"),
  ),
  ...group("Sampling",
    num(gen + "temperature", "Sampling randomness where supported.", 0, 2),
    num(gen + "topP", "Cumulative probability cutoff for nucleus sampling.", 0, 1),
    int(gen + "topK", "Limit candidate tokens where supported.", 1),
    int(gen + "maxOutputTokens", "Output token limit.", 1),
    int(gen + "seed", "Seed for sampling.", -2147483648, 2147483647),
    num(gen + "presencePenalty", "Adjust repetition based on whether a token appeared.", -2, 2),
    num(gen + "frequencyPenalty", "Adjust repetition based on how often a token appeared.", -2, 2),
    json(gen + "stopSequences", "Up to five stop sequences.", ["END"]),
  ),
  ...group("Output",
    int(gen + "candidateCount", "Number of generated candidates on supported models.", 1),
    flag(gen + "responseLogprobs", "Return probabilities for generated tokens."),
    int(gen + "logprobs", "Alternative token probabilities to include when responseLogprobs is enabled.", 0, 20),
    multi(gen + "responseModalities", "Select response modalities supported by the selected model.", "TEXT", "IMAGE", "AUDIO"),
    str(gen + "responseMimeType", "Legacy output MIME type such as text/plain, application/json or text/x.enum.", "application/json"),
    json(gen + "responseSchema", "Gemini Schema object. Requires a compatible MIME type.", { type: "OBJECT", properties: { summary: { type: "STRING" } } }),
    json(gen + "responseJsonSchema", "Legacy JSON Schema. Requires a compatible MIME type.", objectSchema, "object", "boolean"),
    json(gen + "_responseJsonSchema", "Legacy alternate wire spelling listed in Google Discovery.", objectSchema, "object", "boolean"),
    pick(response + "text.mimeType", "MIME enum for the text output format.", "TEXT_PLAIN", "APPLICATION_JSON"),
    json(response + "text.schema", "JSON Schema for the text output format.", objectSchema, "object", "boolean"),
    pick(response + "audio.mimeType", "Audio output format.", "AUDIO_MP3", "AUDIO_OGG_OPUS", "AUDIO_L16", "AUDIO_WAV", "AUDIO_ALAW", "AUDIO_MULAW"),
    int(response + "audio.sampleRate", "Audio sample rate in hertz.", 1),
    int(response + "audio.bitRate", "Bits per second for compressed audio.", 1),
    pick(response + "audio.delivery", "Return audio inline or as a URI.", ...delivery),
    pick(response + "image.mimeType", "Image output MIME enum.", "IMAGE_JPEG"),
    pick(response + "image.delivery", "Return images inline or as URIs.", ...delivery),
    pick(response + "image.aspectRatio", "Aspect-ratio enum for the image output format.", ...aspectRatios),
    pick(response + "image.imageSize", "Resolution enum for the image output format.",
      "IMAGE_SIZE_FIVE_TWELVE", "IMAGE_SIZE_ONE_K", "IMAGE_SIZE_TWO_K", "IMAGE_SIZE_FOUR_K"),
    str(gen + "imageConfig.aspectRatio", "Legacy image aspect ratio.", "16:9"),
    pick(gen + "imageConfig.imageSize", "Legacy image resolution.", "512", "1K", "2K", "4K"),
    str(speech + "languageCode", "Speech language as a BCP 47 tag.", "en-US"),
    pick(speech + "textNormalization", "Normalize text before speech synthesis.", "AUTO", "ENABLED", "DISABLED"),
    json(speech + "voiceConfig", "Voice ID or a prebuilt voice selection.", { prebuiltVoiceConfig: { voiceName: "Kore" } }),
    json(speech + "multiSpeakerVoiceConfig", "Assign separate voices to speakers.", {
      speakerVoiceConfigs: [{ speaker: "Host", voiceConfig: { prebuiltVoiceConfig: { voiceName: "Kore" } } }],
    }),
    flag(gen + "enableAffectiveDialog", "Allow affect-aware dialog on supported audio models."),
    pick(asr + "mode", "Select verbatim or edited transcription.", "VERBATIM", "SMART"),
    json(asr + "languageAuto", "Use automatic transcription language detection.", {}),
    json(asr + "languageHints.languageCodes", "Expected transcription languages as BCP 47 tags.", ["en-US"]),
    json(asr + "languageCodes", "Transcription language codes for compatible versions.", ["en-US"]),
    json(asr + "customVocabulary", "Product names or other phrases to bias recognition toward.", ["Arca"]),
    json(asr + "adaptationPhrases", "Phrases to bias the selected speech model toward.", ["model request"]),
    flag(asr + "diarization", "Return speaker labels when supported."),
    flag(asr + "wordTimestamp", "Return word-level timestamps."),
    str(asr + "sourceText", "Text to revise from spoken instructions in SMART mode."),
    str(gen + "translationConfig.targetLanguageCode", "Target translation language as a BCP 47 tag.", "en"),
    flag(gen + "translationConfig.echoTargetLanguage", "Include target-language text with translation output."),
  ),
  ...group("Reasoning",
    pick(thoughts + "thinkingLevel", "Reasoning depth for models with thinking levels.", "MINIMAL", "LOW", "MEDIUM", "HIGH", "XHIGH"),
    int(thoughts + "thinkingBudget", "Token budget. Use −1 for dynamic budgeting where supported.", -1),
    flag(thoughts + "includeThoughts", "Return provider-generated thought summaries."),
  ),
  ...group("Tools",
    json("tools", toolDefinitions, [{ googleSearch: {} }]),
    pick("toolConfig.functionCallingConfig.mode", "Control whether the model may or must call a function.", "AUTO", "ANY", "NONE", "VALIDATED"),
    json("toolConfig.functionCallingConfig.allowedFunctionNames", "Limit the allowed function names.", ["get_status"]),
    json("toolConfig.retrievalConfig", "Language and optional location hints for retrieval tools.", { languageCode: "en" }),
    flag("toolConfig.includeServerSideToolInvocations", "Include server-executed tool events in the returned data."),
  ),
  ...group("Safety",
    json("safetySettings", "One category and threshold per safety rule. Availability varies by model.", [
      { category: "HARM_CATEGORY_HARASSMENT", threshold: "BLOCK_MEDIUM_AND_ABOVE" },
    ]),
    flag(gen + "enableEnhancedCivicAnswers", "Enable enhanced civic answers on supported models.")),
  ...group("Caching",
    str("cachedContent", "Reference an existing cached prompt resource.", "cachedContents/…"),
    flag("store", "Override the project-level request logging setting.")),
  ...group("Delivery",
    { ...stream, path: "streamGenerateContent", help: "Use the streaming endpoint with SSE." },
    pick("serviceTier", "Gemini processing tier.", "standard", "flex", "priority"),
    json("labels", "String labels for the request.", { purpose: "evaluation" }),
    requestOnly(tabOnly(str("continuationToken", "Opaque continuation token. Send the same contents as the original request."))),
  ),
  ...group("Headers", header("x-goog-user-project", "Quota or billing project for requests that use Google Cloud credentials.")),
];

const interactionConfig = "generation_config.";
const interactions = [
  ...group("Input",
    model,
    structured(json("input", "Provide text, multimodal content or the complete sequence of interaction steps.",
      [{ type: "text", text: "Explain in one sentence." }], "string", "object", "array")),
    str("system_instruction", "Instructions for a model interaction."),
    requestOnly(str("agent", "Use a managed agent ID in place of the model.")),
    requestOnly(json("agent_config", "Provider-specific settings for the selected managed agent.", { type: "deep-research" })),
    requestOnly(tabOnly(str("previous_interaction_id", "Continue a stored interaction using its ID."))),
    requestOnly(tabOnly(str("continuation_token", "Resume an interaction that returned a continuation token."))),
  ),
  ...group("Sampling",
    int(interactionConfig + "max_output_tokens", "Maximum tokens in the response.", 1),
    int(interactionConfig + "seed", "Seed used for reproducible decoding."),
    json(interactionConfig + "stop_sequences", "Strings that stop generation.", ["END"])),
  ...group("Output",
    json("response_format", "Text, schema-constrained JSON, or media formats supported by the model.",
      { type: "text", mime_type: "application/json", schema: objectSchema }, "object", "array"),
    json(interactionConfig + "structured_speech_config", "Voice and language configuration for speech output.", { speakers: [] }, "object", "array"),
    json(interactionConfig + "video_config", "Generation task and settings for video-capable models.", { task: "text_to_video" }),
    json(interactionConfig + "transcription_config", "Language and transcription settings.", { language_codes: ["en-US"] })),
  ...group("Reasoning",
    pick(interactionConfig + "thinking_level", "Reasoning depth for supported models.", "minimal", "low", "medium", "high", "xhigh"),
    pick(interactionConfig + "thinking_summaries", "Return the model's supported summaries.", "auto", "none")),
  ...group("Tools",
    json("tools", toolDefinitions, [{ type: "google_search" }]),
    json(interactionConfig + "tool_choice", "Choose which tools are available and whether they may be called.", "auto", "string", "object"),
    requestOnly(tabOnly(json("environment", "Select or configure a provider-hosted environment.", "environments/…", "string", "object")))),
  ...group("Safety", json("safety_settings", "Set content thresholds for the selected model.",
    [{ type: "harassment", threshold: "block_medium_and_above" }])),
  ...group("Delivery", stream,
    flag("store", "Save the interaction at Google so it can be retrieved or continued. Chat enables this by default."),
    requestOnly(flag("background", "Start an asynchronous interaction on supported models or agents. Requires storage.")),
    pick("service_tier", "Processing tier for supported models.", "standard", "flex", "priority"),
    json("labels", "Attach string labels.", { purpose: "evaluation" }),
    requestOnly(tabOnly(json("webhook_config", "Configure callbacks for interaction events.", { uris: ["https://example.com/events"] })))),
  ...group("Headers", header("x-goog-user-project", "Quota or billing project for Google Cloud credentials.")),
];

const bedrock = [
  ...group("Input",
    { ...model, help: "Model ID or ARN placed in the request URL." },
    structured(json("messages", "Supply Bedrock message content blocks, including text, media, and tool results.",
      [{ role: "user", content: [{ text: "Explain in one sentence." }] }])),
    json("system", "System content blocks, including optional cache points.", [{ text: "Be concise." }]),
    json("promptVariables", "Values for a Prompt Management ARN.", { topic: { text: "Model evaluation" } })),
  ...group("Sampling",
    num("inferenceConfig.temperature", "Sampling temperature.", 0, 1),
    num("inferenceConfig.topP", "Nucleus sampling probability.", 0, 1),
    int("inferenceConfig.maxTokens", "Maximum generated tokens.", 1),
    json("inferenceConfig.stopSequences", "Strings that stop generation.", ["END"])),
  ...group("Output",
    json("outputConfig", "Structured text output settings for supported models.", {
      textFormat: { type: "json_schema", structure: { jsonSchema: { name: "response", schema: JSON.stringify(objectSchema) } } },
    }),
    json("additionalModelResponseFieldPaths", "JSON Pointers for model-specific response fields.", ["/stop_sequence"])),
  ...group("Reasoning",
    pick("outputConfig.effort", "Reasoning effort for supported models.", "low", "medium", "high", "xhigh", "max"),
    json("additionalModelRequestFields", "Fields defined by the selected model, including supported reasoning controls.",
      { thinking: { type: "enabled", budget_tokens: 1024 } })),
  ...group("Tools",
    json("toolConfig.tools", toolDefinitions, [{ toolSpec: {
      name: functionDefinition.name, description: functionDefinition.description, inputSchema: { json: functionArgs },
    } }]),
    json("toolConfig.toolChoice", "Tool selection strategy.", { auto: {} })),
  ...group("Safety",
    json("guardrailConfig", "Reference an AWS guardrail by ID and version.", { guardrailIdentifier: "your-guardrail-id", guardrailVersion: "1" })),
  ...group("Delivery",
    { ...stream, path: "ConverseStream", help: "Use the ConverseStream endpoint and receive AWS EventStream data." },
    pick("performanceConfig.latency", "Latency profile for supported models.", "standard", "optimized"),
    pick("serviceTier.type", "Service tier for the inference request.", "default", "flex", "priority", "reserved"),
    str("projectIdentifier", "Bedrock project identifier where supported."),
    json("requestMetadata", "Attach string values for AWS invocation logging.", { purpose: "evaluation" })),
];

export const parameterCatalog: Record<Protocol, readonly Parameter[]> = {
  "openai-completions": chat,
  "openai-responses": responses,
  "anthropic-messages": claude,
  "gemini-generate-content": gemini,
  "gemini-interactions": interactions,
  "aws-bedrock-converse": bedrock,
};

export const parameterReference: Record<Protocol, string> = {
  "openai-completions": "https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create",
  "openai-responses": "https://developers.openai.com/api/reference/resources/responses/methods/create",
  "anthropic-messages": "https://platform.claude.com/docs/en/api/messages/create",
  "gemini-generate-content": "https://aistudio.google.com/api-reference/generate-content/generate-content",
  "gemini-interactions": "https://aistudio.google.com/api-reference/interactions-api/create-interaction",
  "aws-bedrock-converse": "https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html",
};
