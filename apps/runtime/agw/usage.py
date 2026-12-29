"""Pi per-completion usage -> Codex v2. Only bounded counters cross the bridge."""

NOTICE = "thread/tokenUsage/updated"


def counter(value):
    return value if type(value) is int and 0 <= value < 2**63 else 0


def update(previous, usage, window):
    if not isinstance(usage, dict):
        return None
    read = counter(usage.get("cacheRead"))
    write = counter(usage.get("cacheWrite"))
    # Pi reports uncached input separately. Reasoning is part of output.
    inputs = counter(usage.get("input")) + read + write
    outputs = counter(usage.get("output"))
    total = counter(usage.get("totalTokens")) or inputs + outputs
    if not total or total < inputs + outputs:
        return None
    last = dict(inputTokens=inputs, cachedInputTokens=read,
                cacheWriteInputTokens=write, outputTokens=outputs,
                reasoningOutputTokens=min(outputs, counter(usage.get("reasoning"))),
                totalTokens=total)
    prior = (previous or {}).get("total", {})
    cumulative = {k: prior.get(k, 0) + v for k, v in last.items()}
    if max(cumulative.values()) >= 2**63:
        return None
    return dict(last=last, total=cumulative, modelContextWindow=counter(window) or None)


def replay(host, meta, delivery):
    value = meta.get("_tokenUsage")
    if value and meta.get("_usageModel") == meta["model"]:
        key = meta["id"]
        delivery.notify(key, NOTICE, threadId=key, turnId=meta["_usageTurn"], tokenUsage=value)
