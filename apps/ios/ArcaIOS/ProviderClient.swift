import Foundation

final class ProviderClient {
    private let session: URLSession
    private let maxWireBytes = 16 * 1024 * 1024
    private let maxTextBytes = 2 * 1024 * 1024

    init() {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpCookieStorage = nil
        configuration.urlCache = nil
        configuration.urlCredentialStorage = nil
        configuration.timeoutIntervalForRequest = 60
        configuration.timeoutIntervalForResource = 180
        session = URLSession(configuration: configuration, delegate: RedirectPolicy(), delegateQueue: nil)
    }

    func listModels(_ plan: ModelListPlan, key: String?) async throws -> [CatalogModel] {
        let deadline = Date().addingTimeInterval(30)
        var url = plan.url
        var seen = Set<URL>()
        var models = [String: CatalogModel]()
        for _ in 0..<10 {
            try Task.checkCancellation()
            guard seen.insert(url).inserted else { throw ArcaError.message("The provider repeated a model list page.") }
            let page = try await modelListPage(plan, at: url, key: key, deadline: deadline)
            let before = models.count
            for model in page.models where models[model.id] == nil {
                models[model.id] = model
                guard models.count <= 2_000 else { throw ArcaError.message("The model list exceeds 2,000 entries.") }
            }
            guard let next = page.nextURL else {
                return models.values.sorted { $0.id.localizedStandardCompare($1.id) == .orderedAscending }
            }
            if plan.usesNumberedPages && models.count == before {
                throw ArcaError.message("The provider repeated a model list page.")
            }
            url = next
        }
        throw ArcaError.message("The model list exceeds 10 pages.")
    }

    private func modelListPage(_ plan: ModelListPlan, at url: URL, key: String?,
                               deadline: Date) async throws -> ModelCatalogPage {
        let remaining = deadline.timeIntervalSinceNow
        let timeout = ArcaError.message("The provider's model list timed out.")
        guard remaining > 0 else { throw timeout }
        let request = plan.request(at: url, key: key, timeout: min(15, remaining))
        let (bytes, response) = try await session.bytes(for: request)
        defer { bytes.task.cancel() }
        guard let status = (response as? HTTPURLResponse)?.statusCode else { throw ArcaError.invalidResponse }
        guard (200...299).contains(status) else {
            if status == 404 || status == 405 {
                throw ArcaError.message("The provider does not expose a model list at this address.")
            }
            throw ArcaError.http(status)
        }
        let maximum = 4 * 1024 * 1024
        var data = Data()
        for try await byte in bytes {
            guard data.count < maximum else { throw ArcaError.message("The provider's model list exceeds 4 MB.") }
            if data.count.isMultiple(of: 4096) {
                guard deadline.timeIntervalSinceNow > 0 else { throw timeout }
            }
            data.append(byte)
        }
        return try plan.decodePage(data, at: url, key: key)
    }

    func runAgent(_ plan: RequestPlan, capability: AgentCapability, key: String?,
                  update: @MainActor (AgentActivity) -> Void) async throws -> AgentReply {
        let started = Date()
        let deadline = started.addingTimeInterval(120)
        let request = plan.request(key: key)
        switch capability {
        case .webSearch:
            let eventID = UUID()
            await update(AgentActivity(id: eventID, title: "Web Search", detail: "Searching the web", state: .running))
            do {
                let response = try await agentResponse(request, deadline: deadline)
                let (content, usage, finish) = try ProviderOutput(kind: plan.kind).text(from: response)
                let visible = redacting(content, key: key)
                try checkText(visible.text, finish: finish)
                let sources = webSources(in: response, key: key, includePositions: visible.text == content.text)
                await update(AgentActivity(id: eventID, title: "Web Search",
                    detail: sources.count == 1 ? "1 source" : "\(sources.count) sources", state: .completed))
                let answer = Answer(content: visible, usage: usage, elapsed: Date().timeIntervalSince(started),
                                    firstText: nil, finish: finish)
                return AgentReply(answer: answer, sources: sources)
            } catch {
                if !Task.isCancelled {
                    await update(AgentActivity(id: eventID, title: "Web Search", detail: "Search failed", state: .failed))
                }
                throw error
            }
        case .deviceTools:
            var body = try parse(plan.body)
            guard var messages = body["messages"] as? [JSONObject] else { throw ArcaError.invalidResponse }
            var total = TokenUsage()
            var seenCalls = Set<String>()
            for round in 0...3 {
                try Task.checkCancellation()
                body["messages"] = messages
                var next = request
                next.httpBody = try JSONSerialization.data(withJSONObject: body)
                let response = try await agentResponse(next, deadline: deadline)
                let (content, usage, finish) = try ProviderOutput(kind: plan.kind).text(from: response)
                total.add(usage)
                let message = (response.rows("choices").first ?? [:]).object("message")
                let calls = try message["tool_calls"].flatMap { $0 is NSNull ? nil : $0 }
                    .map(LocalToolCall.read) ?? []
                if calls.isEmpty {
                    let visible = redacting(content, key: key)
                    try checkText(visible.text, finish: finish)
                    let answer = Answer(content: visible, usage: total, elapsed: Date().timeIntervalSince(started),
                                        firstText: nil, finish: finish)
                    return AgentReply(answer: answer, sources: [])
                }
                guard round < 3, seenCalls.count + calls.count <= 6 else {
                    throw ArcaError.message("The agent reached its tool call limit.")
                }
                var assistant: JSONObject = ["role": "assistant", "tool_calls": calls.map(\.wire)]
                if let content = message["content"] as? String { assistant["content"] = content }
                messages.append(assistant)
                for call in calls {
                    try Task.checkCancellation()
                    guard seenCalls.insert(call.id).inserted else {
                        throw ArcaError.message("The provider repeated a tool call ID.")
                    }
                    let tool = call.function.name
                    let activity: AgentActivity
                    do {
                        let result = try tool.run(arguments: call.function.arguments)
                        activity = AgentActivity(title: tool.title, detail: result, state: .completed)
                    } catch {
                        activity = AgentActivity(title: tool.title, detail: error.localizedDescription, state: .failed)
                    }
                    await update(activity)
                    let output = activity.state == .failed ? "Error: \(activity.detail)" : activity.detail
                    messages.append(["role": "tool", "tool_call_id": call.id, "content": output])
                }
            }
            throw ArcaError.message("The agent reached its tool call limit.")
        }
    }

    private func agentResponse(_ request: URLRequest, deadline: Date) async throws -> JSONObject {
        try Task.checkCancellation()
        let remaining = deadline.timeIntervalSinceNow
        let timeout = ArcaError.message("The agent timed out.")
        guard remaining > 0 else { throw timeout }
        var request = request
        request.timeoutInterval = min(60, remaining)
        let (bytes, response) = try await session.bytes(for: request)
        defer { bytes.task.cancel() }
        guard let status = (response as? HTTPURLResponse)?.statusCode else { throw ArcaError.invalidResponse }
        guard (200...299).contains(status) else { throw ArcaError.http(status) }
        var data = Data()
        for try await byte in bytes {
            guard data.count < maxTextBytes else { throw ArcaError.responseLimit }
            if data.count.isMultiple(of: 4096) {
                guard deadline.timeIntervalSinceNow > 0 else { throw timeout }
            }
            data.append(byte)
        }
        return try parse(data)
    }

    private func redacting(_ value: String, key: String?) -> String {
        key.map { value.replacingOccurrences(of: $0, with: "[API key hidden]") } ?? value
    }

    private func redacting(_ content: ProviderText, key: String?) -> ProviderText {
        ProviderText(text: redacting(content.text, key: key), reasoning: redacting(content.reasoning, key: key))
    }

    private func webSources(in response: JSONObject, key: String?, includePositions: Bool) -> [WebSource] {
        let output = response.rows("output")
        var sources = [WebSource]()
        var seen = Set<URL>()
        var offset = 0

        func add(_ row: JSONObject, inText: Bool) {
            guard sources.count < 12, let raw = row.string("url"), raw.utf8.count <= 2048,
                  key.map({ !raw.contains($0) }) ?? true,
                  let parts = URLComponents(string: raw),
                  let scheme = parts.scheme?.lowercased(), ["https", "http"].contains(scheme),
                  let host = parts.host, !host.isEmpty, parts.user == nil, parts.password == nil,
                  let url = parts.url, seen.insert(url).inserted else { return }
            let title = String(redacting(row.string("title") ?? host, key: key).prefix(160))
            var source = WebSource(url: url, title: title)
            if inText && includePositions, let start = row["start_index"] as? Int,
               let end = row["end_index"] as? Int, start >= 0, end > start, end <= maxTextBytes {
                source.start = offset + start
                source.end = offset + end
            }
            sources.append(source)
        }

        for part in output.filter({ $0.string("type") == "message" }).flatMap({ $0.rows("content") }) {
            for annotation in part.rows("annotations") where annotation.string("type") == "url_citation" {
                add(annotation, inText: true)
            }
            offset += (part.string("text") ?? part.string("refusal") ?? "").count
        }
        for item in output where item.string("type") == "web_search_call" {
            for row in item.object("action").rows("sources") { add(row, inText: false) }
        }
        return sources
    }

    func send(_ plan: RequestPlan, key: String?, update: @MainActor (ProviderText) -> Void) async throws -> Answer {
        let started = Date()
        let (bytes, response) = try await session.bytes(for: plan.request(key: key))
        defer { bytes.task.cancel() }
        guard let status = (response as? HTTPURLResponse)?.statusCode else { throw ArcaError.invalidResponse }
        guard (200...299).contains(status) else { throw ArcaError.http(status) }
        let mimeType = response.mimeType?.lowercased()
        if plan.format != .json, mimeType == plan.format.mimeType {
            return try await readStream(bytes, plan: plan, key: key, started: started, update: update)
        }

        var data = Data()
        for try await byte in bytes {
            guard data.count < maxTextBytes else { throw ArcaError.responseLimit }
            data.append(byte)
        }
        let (content, usage, finish) = try ProviderOutput(kind: plan.kind).text(from: parse(data))
        let visible = redacting(content, key: key)
        if !visible.reasoning.isEmpty { await update(ProviderText(reasoning: visible.reasoning)) }
        try checkText(visible.text, finish: finish)
        return Answer(content: visible, usage: usage, elapsed: Date().timeIntervalSince(started), firstText: nil, finish: finish)
    }

    private func readStream(_ bytes: URLSession.AsyncBytes, plan: RequestPlan, key: String?,
                            started: Date, update: @MainActor (ProviderText) -> Void) async throws -> Answer {
        var sse = SSEFrames()
        var bedrock = BedrockFrames()
        var output = ProviderOutput(kind: plan.kind)
        var textRedactor = CredentialRedactor(key: key)
        var reasoningRedactor = CredentialRedactor(key: key)
        var received = 0
        var content = ProviderText()
        var visibleBytes = 0
        var receivedText = false
        var receivedReasoning = false
        var firstText: TimeInterval?

        func append(_ fragment: ProviderText) async throws {
            if fragment.isEmpty { return }
            visibleBytes += fragment.byteCount
            guard visibleBytes <= maxTextBytes else { throw ArcaError.responseLimit }
            if firstText == nil, !fragment.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                firstText = Date().timeIntervalSince(started)
            }
            content.append(fragment)
            await update(fragment)
        }

        func consume(_ frame: StreamFrame) async throws -> Bool {
            switch frame {
            case .done:
                output.terminal = true
                return true
            case .payload(let event, let data):
                if event == "bedrock.exception" { throw ArcaError.message("The provider could not finish streaming the response.") }
                let decoded = try output.consume(event: event, value: parse(data),
                    needsText: !receivedText, needsReasoning: !receivedReasoning)
                receivedText = receivedText || !decoded.fragment.text.isEmpty
                receivedReasoning = receivedReasoning || !decoded.fragment.reasoning.isEmpty
                try await append(ProviderText(text: textRedactor.append(decoded.fragment.text),
                                              reasoning: reasoningRedactor.append(decoded.fragment.reasoning)))
                return decoded.close
            }
        }

        for try await byte in bytes {
            received += 1
            guard received <= maxWireBytes else { throw ArcaError.responseLimit }
            let frame = try plan.format == .eventStream ? bedrock.push(byte) : sse.push(byte)
            if let frame, try await consume(frame) { break }
        }
        if plan.format == .eventStream, !bedrock.isEmpty { throw ArcaError.interruptedStream }
        if plan.format == .sse, let frame = try sse.finish() { _ = try await consume(frame) }
        guard output.terminal else { throw ArcaError.interruptedStream }
        try await append(ProviderText(text: textRedactor.finish(), reasoning: reasoningRedactor.finish()))
        try checkText(content.text, finish: output.finish)
        return Answer(content: content, usage: output.usage, elapsed: Date().timeIntervalSince(started),
                      firstText: firstText, finish: output.finish)
    }

    private func parse(_ data: Data) throws -> JSONObject {
        guard let value = try? JSONSerialization.jsonObject(with: data) as? JSONObject else {
            throw ArcaError.invalidResponse
        }
        return value
    }

    private func checkText(_ text: String, finish: String?) throws {
        if !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return }
        switch finish {
        case "length", "max_tokens", "MAX_TOKENS", "max_output_tokens", "budget_exceeded":
            throw ArcaError.message("The model reached its output limit before returning text. Increase the token limit and try again.")
        case "SAFETY", "content_filter", "guardrail_intervened":
            throw ArcaError.message("The provider filtered the response.")
        default:
            throw ArcaError.message("The provider returned no visible text. Check the model, protocol, and output limit.")
        }
    }
}

private final class RedirectPolicy: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}
