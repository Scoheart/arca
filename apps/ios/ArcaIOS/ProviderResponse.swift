import Foundation

struct TokenUsage {
    var input: Int?
    var output: Int?
    var total: Int?

    mutating func read(_ kind: ModelProtocol, _ counts: JSONObject) {
        let keys: (String, String, String)
        switch kind {
        case .openAIChat: keys = ("prompt_tokens", "completion_tokens", "total_tokens")
        case .openAIResponses, .anthropic: keys = ("input_tokens", "output_tokens", "total_tokens")
        case .geminiInteractions: keys = ("total_input_tokens", "total_output_tokens", "total_tokens")
        case .geminiGenerate: keys = ("promptTokenCount", "candidatesTokenCount", "totalTokenCount")
        case .bedrock: keys = ("inputTokens", "outputTokens", "totalTokens")
        }
        input = counts[keys.0] as? Int ?? input
        output = counts[keys.1] as? Int ?? output
        total = counts[keys.2] as? Int ?? total
    }

    mutating func add(_ usage: TokenUsage) {
        func sum(_ current: Int?, _ added: Int?) -> Int? {
            guard let added, added >= 0 else { return current }
            let (value, overflow) = (current ?? 0).addingReportingOverflow(added)
            return overflow ? Int.max : value
        }
        input = sum(input, usage.input)
        output = sum(output, usage.output)
        total = sum(total, usage.total)
    }
}

struct ProviderText: Equatable, Sendable {
    var text = ""
    var reasoning = ""

    var isEmpty: Bool { text.isEmpty && reasoning.isEmpty }
    var byteCount: Int { text.utf8.count + reasoning.utf8.count }

    mutating func append(_ fragment: Self) {
        text += fragment.text
        reasoning += fragment.reasoning
    }
}

struct Answer {
    let content: ProviderText
    let usage: TokenUsage
    let elapsed: TimeInterval
    let firstText: TimeInterval?
    let finish: String?
}

struct ProviderOutput {
    let kind: ModelProtocol
    var usage = TokenUsage()
    var finish: String?
    var terminal = false
    private var interactionOutputs = Set<Int>()

    func text(from value: JSONObject) throws -> (ProviderText, TokenUsage, String?) {
        try checkProviderError("", value)
        var usage = TokenUsage()
        var content = ProviderText()
        var finish: String?
        var counts = value.object("usage")
        switch kind {
        case .openAIChat:
            let choice = value.rows("choices").first ?? [:]
            let message = choice.object("message")
            content.text = message.string("content") ?? message.string("refusal") ?? parts(message.rows("content"))
            content.reasoning = chatReasoning(message)
            finish = choice.string("finish_reason")
        case .openAIResponses:
            let items = value.rows("output")
            content.text = items.filter { $0.string("type") == "message" }
                .map { parts($0.rows("content")) }.joined()
            if content.text.isEmpty { content.text = value.string("output_text") ?? "" }
            content.reasoning = items.filter { $0.string("type") == "reasoning" }
                .map { item in
                    let summary = reasoningText(item.rows("summary"), type: "summary_text")
                    return summary.isEmpty ? reasoningText(item.rows("content"), type: "reasoning_text") : summary
                }
                .filter { !$0.isEmpty }.joined(separator: "\n\n")
            finish = value.object("incomplete_details").string("reason") ?? value.string("status")
        case .anthropic:
            let blocks = value.rows("content")
            content.text = parts(blocks)
            content.reasoning = blocks.compactMap { block in
                block.string("type") == "thinking" ? block.string("thinking") : nil
            }.joined(separator: "\n\n")
            finish = value.string("stop_reason")
        case .geminiGenerate:
            let candidate = value.rows("candidates").first ?? [:]
            content = geminiParts(candidate.object("content").rows("parts"))
            counts = value.object("usageMetadata")
            finish = candidate.string("finishReason") ?? value.object("promptFeedback").string("blockReason")
        case .geminiInteractions:
            let steps = value.rows("steps")
            content.text = steps.filter { $0.string("type") == "model_output" }
                .map { parts($0.rows("content")) }.joined()
            if content.text.isEmpty { content.text = parts(value.rows("outputs")) }
            content.reasoning = steps.filter { $0.string("type") == "thought" }
                .map { parts($0.rows("summary")) }.filter { !$0.isEmpty }.joined(separator: "\n\n")
            finish = value.string("status")
        case .bedrock:
            let blocks = value.object("output").object("message").rows("content")
            content.text = parts(blocks)
            content.reasoning = blocks.compactMap {
                $0.object("reasoningContent").object("reasoningText").string("text")
            }.joined(separator: "\n\n")
            finish = value.string("stopReason")
        }
        usage.read(kind, counts)
        return (content, usage, finish)
    }

    mutating func consume(event header: String, value: JSONObject, needsText: Bool, needsReasoning: Bool)
        throws -> (fragment: ProviderText, close: Bool) {
        let event = value.string("type") ?? value.string("event_type") ?? header
        try checkProviderError(event, value)
        switch kind {
        case .openAIChat:
            let choice = value.rows("choices").first ?? [:]
            let delta = choice.object("delta")
            usage.read(kind, value.object("usage"))
            stop(choice.string("finish_reason"))
            return (ProviderText(text: delta.string("content") ?? delta.string("refusal") ?? "",
                                 reasoning: chatReasoning(delta)), false)
        case .openAIResponses:
            switch event {
            case "response.output_text.delta", "response.refusal.delta":
                return (ProviderText(text: value.string("delta") ?? ""), false)
            case "response.reasoning_summary_text.delta", "response.reasoning_text.delta":
                return (ProviderText(reasoning: value.string("delta") ?? ""), false)
            case "response.completed", "response.incomplete":
                let response = value.object("response")
                usage.read(kind, response.object("usage"))
                stop(response.object("incomplete_details").string("reason") ?? response.string("status") ?? event)
                return (try fallback(from: response, text: needsText, reasoning: needsReasoning), true)
            default: break
            }
        case .anthropic:
            let delta = value.object("delta")
            switch event {
            case "message_start":
                usage.read(kind, value.object("message").object("usage"))
            case "content_block_start":
                let block = value.object("content_block")
                if block.string("type") == "text" { return (ProviderText(text: block.string("text") ?? ""), false) }
                if block.string("type") == "thinking" {
                    return (ProviderText(reasoning: block.string("thinking") ?? ""), false)
                }
            case "content_block_delta":
                if delta.string("type") == "text_delta" { return (ProviderText(text: delta.string("text") ?? ""), false) }
                if delta.string("type") == "thinking_delta" {
                    return (ProviderText(reasoning: delta.string("thinking") ?? ""), false)
                }
            case "message_delta":
                usage.read(kind, value.object("usage"))
                finish = delta.string("stop_reason") ?? finish
            case "message_stop":
                terminal = true
                return (ProviderText(), true)
            default: break
            }
        case .geminiGenerate:
            let candidate = value.rows("candidates").first ?? [:]
            usage.read(kind, value.object("usageMetadata"))
            stop(candidate.string("finishReason") ?? value.object("promptFeedback").string("blockReason"))
            return (geminiParts(candidate.object("content").rows("parts")), false)
        case .geminiInteractions:
            let delta = value.object("delta")
            let index = value["index"] as? Int
            switch event {
            case "step.start" where value.object("step").string("type") == "model_output":
                if let index { interactionOutputs.insert(index) }
            case "step.stop":
                if let index { interactionOutputs.remove(index) }
            case "step.delta" where delta.string("type") == "text" && index.map(interactionOutputs.contains) == true:
                return (ProviderText(text: delta.string("text") ?? ""), false)
            case "content.delta" where delta.string("type") == "text":
                return (ProviderText(text: delta.string("text") ?? ""), false)
            case "step.delta", "content.delta":
                if delta.string("type") == "thought_summary" {
                    let part = delta.object("content")
                    return (ProviderText(reasoning: part.string("type") == "text" ? part.string("text") ?? "" : ""), false)
                }
            case "interaction.completed", "interaction.complete":
                let interaction = value["interaction"] as? JSONObject ?? value
                try checkProviderError(event, interaction)
                usage.read(kind, interaction.object("usage"))
                stop(interaction.string("status") ?? "completed")
                return (try fallback(from: interaction, text: needsText, reasoning: needsReasoning), true)
            default: break
            }
        case .bedrock:
            switch event {
            case "contentBlockDelta":
                let delta = value.object("delta")
                return (ProviderText(text: delta.string("text") ?? "",
                                     reasoning: delta.object("reasoningContent").string("text") ?? ""), false)
            case "messageStop": stop(value.string("stopReason") ?? event)
            case "metadata":
                usage.read(kind, value.object("usage"))
                return (ProviderText(), terminal)
            default: break
            }
        }
        return (ProviderText(), false)
    }

    private func fallback(from response: JSONObject, text needsText: Bool, reasoning needsReasoning: Bool) throws -> ProviderText {
        guard needsText || needsReasoning else { return ProviderText() }
        let result = try text(from: response).0
        return ProviderText(text: needsText ? result.text : "", reasoning: needsReasoning ? result.reasoning : "")
    }

    private func chatReasoning(_ message: JSONObject) -> String {
        for key in ["reasoning_content", "reasoning"] {
            if let content = message.string(key), !content.isEmpty { return content }
        }
        return message.rows("reasoning_details").compactMap { detail in
            switch detail.string("type") {
            case "reasoning.summary": return detail.string("summary")
            case "reasoning.text": return detail.string("text")
            default: return nil
            }
        }.joined()
    }

    private func geminiParts(_ rows: [JSONObject]) -> ProviderText {
        let thoughts = rows.filter { $0["thought"] as? Bool == true }.compactMap { $0.string("text") }
        return ProviderText(text: parts(rows), reasoning: thoughts.joined())
    }

    private func reasoningText(_ rows: [JSONObject], type: String) -> String {
        rows.compactMap { $0.string("type") == type ? $0.string("text") : nil }.joined(separator: "\n\n")
    }

    private mutating func stop(_ cause: String?) {
        guard let cause, !cause.isEmpty else { return }
        finish = cause
        terminal = true
    }

    private func checkProviderError(_ event: String, _ value: JSONObject) throws {
        if ["error", "response.failed", "interaction.failed", "bedrock.exception"].contains(event)
            || value.string("status") == "failed"
            || (value["error"] != nil && value["error"] is NSNull == false) {
            throw ArcaError.message("The provider could not complete the request. Check the model and parameters.")
        }
    }

    private func parts(_ rows: [JSONObject]) -> String {
        rows.compactMap { row in
            guard row["thought"] as? Bool != true else { return nil }
            switch row.string("type") {
            case nil, "text", "output_text": return row.string("text")
            case "refusal": return row.string("refusal")
            default: return nil
            }
        }.joined()
    }
}

extension Dictionary where Key == String, Value == Any {
    func object(_ key: String) -> JSONObject { self[key] as? JSONObject ?? [:] }
    func rows(_ key: String) -> [JSONObject] { self[key] as? [JSONObject] ?? [] }
    func string(_ key: String) -> String? { self[key] as? String }
}
