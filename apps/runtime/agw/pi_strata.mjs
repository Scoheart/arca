// Loaded only by the gateway's local Pi profile. The host validates the preset.
export default function register(pi) {
  const option = JSON.parse(process.env.AGW_STRATA_OPTIONS ?? "null");
  if (!option || !["low", "high", "max"].includes(option.reasoning_effort) ||
      !Number.isInteger(option.reasoning_budget_tokens) || option.reasoning_budget_tokens < 0 ||
      option.reasoning_budget_tokens >= 8192) throw new Error("Invalid local reasoning preset");
  pi.on("before_provider_request", (event, ctx) => {
    const model = ctx.model;
    const r = event.payload;
    if (model?.provider !== "windows" || model.id !== "mistral-5-nano" ||
        model.api !== "openai-completions" || model.baseUrl !== "http://127.0.0.1:18765/v1" ||
        r?.model !== model.id || !Array.isArray(r.messages)) return;
    // The separate checkpoint/priming path owns its explicit short budget.
    if (r.reasoning_budget_tokens !== undefined) return;
    return {...r, ...option};
  });
}
