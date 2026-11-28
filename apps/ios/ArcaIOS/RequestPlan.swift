import Foundation

typealias JSONObject = [String: Any]

enum ResponseFormat {
    case json, sse, eventStream

    var mimeType: String {
        switch self {
        case .json: "application/json"
        case .sse: "text/event-stream"
        case .eventStream: "application/vnd.amazon.eventstream"
        }
    }
}

struct RequestPlan {
    let url: URL
    let kind: ModelProtocol
    let format: ResponseFormat
    let headers: [String: String]
    let authenticationHeader: String?
    let body: Data

    init(connection: ProviderConnection, kind: ModelProtocol, model: String,
         prompt: String, options: RequestOptions, context: [ConversationMessage] = [],
         agent: AgentCapability? = nil) throws {
        let model = model.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !model.isEmpty, model != ".", model != "..", model.utf8.count <= 1024,
              !model.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains) else {
            throw ArcaError.message("Enter a valid model ID.")
        }
        guard !prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              prompt.utf8.count <= 65_536, options.instructions.utf8.count <= 16_384 else {
            throw ArcaError.message("Enter a prompt. The limits are 64 KiB for prompts and 16 KiB for system instructions.")
        }
        if !context.isEmpty && kind == .geminiInteractions {
            throw ArcaError.message("Choose Gemini generateContent for multi-turn Chat.")
        }
        guard context.reduce(prompt.utf8.count, { $0 + $1.text.utf8.count }) <= 524_288 else {
            throw ArcaError.message("This chat exceeds 512 KiB of text. Start a new chat to send another message.")
        }

        var options = options
        if let agent {
            guard AgentCapability.forProtocol(kind) == agent else {
                throw ArcaError.message("Choose Chat Completions or Responses for Agent.")
            }
            options.streaming = false
        }

        let connection = try connection.normalized()
        var components = try connection.baseComponents()
        var path = try connection.endpoint(kind)
        var format: ResponseFormat = options.streaming ? .sse : .json
        if options.streaming {
            switch kind {
            case .geminiGenerate:
                guard path.hasSuffix(":generateContent") else {
                    throw ArcaError.message("Turn off streaming for this Gemini endpoint.")
                }
                path = String(path.dropLast(":generateContent".count)) + ":streamGenerateContent"
                components.queryItems = [URLQueryItem(name: "alt", value: "sse")]
            case .bedrock:
                guard path.hasSuffix("/converse") else {
                    throw ArcaError.message("Turn off streaming for this Bedrock endpoint.")
                }
                path += "-stream"
                format = .eventStream
            default: break
            }
        }
        let unreserved = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~")
        let encodedModel = model.addingPercentEncoding(withAllowedCharacters: unreserved) ?? ""
        let expanded = path.replacingOccurrences(of: "{model}", with: encodedModel)
        guard let relative = URLComponents(string: expanded) else {
            throw ArcaError.message("Could not build the request URL.")
        }
        components.percentEncodedPath += relative.percentEncodedPath
        guard let url = components.url else { throw ArcaError.message("Could not build the request URL.") }

        var headers = ["Accept": format.mimeType, "Content-Type": "application/json"]
        if kind == .anthropic { headers["anthropic-version"] = "2023-06-01" }
        let authenticationHeader: String?
        if connection.authentication == .none {
            authenticationHeader = nil
        } else {
            switch kind {
            case .anthropic: authenticationHeader = "x-api-key"
            case .geminiGenerate, .geminiInteractions: authenticationHeader = "x-goog-api-key"
            default: authenticationHeader = "Authorization"
            }
        }

        self.url = url
        self.kind = kind
        self.format = format
        self.headers = headers
        self.authenticationHeader = authenticationHeader
        var payload = try Self.payload(kind, provider: connection.providerKind, model: model,
            prompt: prompt, options: options, context: context)
        try agent?.configure(&payload)
        body = try JSONSerialization.data(withJSONObject: payload, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
    }

    var preview: String {
        var lines = ["POST \(url.absoluteString)"]
        lines += headers.sorted(by: { $0.key < $1.key }).map { "\($0.key): \($0.value)" }
        if let authenticationHeader { lines.append("\(authenticationHeader): [API Key]") }
        lines += ["", String(decoding: body, as: UTF8.self)]
        return lines.joined(separator: "\n")
    }

    func request(key: String?) -> URLRequest {
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.httpMethod = "POST"
        request.httpBody = body
        for (name, value) in headers { request.setValue(value, forHTTPHeaderField: name) }
        if let key, let authenticationHeader {
            let value = authenticationHeader == "Authorization" ? "Bearer \(key)" : key
            request.setValue(value, forHTTPHeaderField: authenticationHeader)
        }
        return request
    }

    private static func payload(_ kind: ModelProtocol, provider: String, model: String,
                                prompt: String, options: RequestOptions, context: [ConversationMessage]) throws -> JSONObject {
        let temperature = try decimal(options.temperature, range: 0...2, field: "Temperature")
        let topP = try decimal(options.topP, range: 0...1, field: "Top P")
        let maxTokens = try tokenLimit(options.maxTokens)
        let effortText = options.effort.trimmingCharacters(in: .whitespacesAndNewlines)
        let effort = effortText.isEmpty ? nil : effortText
        if let effort {
            guard kind.supportsEffort, effort.utf8.count <= 24,
                  effort.utf8.allSatisfy({ (97...122).contains($0) || $0 == 95 }) else {
                throw ArcaError.message("Use lowercase letters for reasoning effort, or enter the protocol-specific option in Advanced JSON.")
            }
        }
        if !kind.supportsSampling && (temperature != nil || topP != nil) {
            throw ArcaError.message("Configure Gemini Interactions sampling parameters in Advanced JSON.")
        }

        var body = try parseAdvanced(options.advancedJSON)
        let system = options.instructions.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? nil : options.instructions
        let turns = context + [ConversationMessage(role: .user, text: prompt)]
        let messages = turns.map { ["role": $0.role.rawValue, "content": $0.text] }
        switch kind {
        case .openAIChat:
            let official = provider == "openai" || provider == "azure-openai"
            let prefix = system.map { [["role": official ? "developer" : "system", "content": $0]] } ?? []
            body["model"] = model
            body["messages"] = prefix + messages
            body["stream"] = options.streaming
            if official {
                body["store"] = false
                if options.streaming { body["stream_options"] = ["include_usage": true] }
            }
            if maxTokens != nil, body["max_tokens"] != nil || body["max_completion_tokens"] != nil {
                throw duplicate("max_tokens / max_completion_tokens")
            }
            try parameters(&body, temperature: temperature, topP: topP, tokens: maxTokens,
                keys: ("temperature", "top_p", official ? "max_completion_tokens" : "max_tokens"))
            try put(&body, "reasoning_effort", effort)
        case .openAIResponses:
            body["model"] = model
            body["input"] = context.isEmpty ? (prompt as Any) : messages
            body["stream"] = options.streaming
            body["store"] = false
            body["instructions"] = system
            try parameters(&body, temperature: temperature, topP: topP, tokens: maxTokens,
                keys: ("temperature", "top_p", "max_output_tokens"))
            if effort != nil || options.requestReasoningSummary == true {
                var reasoning = try object(body, "reasoning")
                try put(&reasoning, "effort", effort)
                if options.requestReasoningSummary == true, reasoning["summary"] == nil {
                    reasoning["summary"] = "auto"
                }
                body["reasoning"] = reasoning
            }
        case .anthropic:
            body["model"] = model
            body["messages"] = messages
            body["stream"] = options.streaming
            body["system"] = system
            try parameters(&body, temperature: temperature, topP: topP, tokens: maxTokens,
                keys: ("temperature", "top_p", "max_tokens"))
            if body["max_tokens"] == nil { body["max_tokens"] = 4096 }
        case .geminiGenerate:
            body["contents"] = turns.map { turn in
                ["role": turn.role == .assistant ? "model" : "user", "parts": [["text": turn.text]]] as JSONObject
            }
            if let system { body["systemInstruction"] = ["parts": [["text": system]]] }
            if temperature != nil || topP != nil || maxTokens != nil || body["generationConfig"] != nil {
                var config = try object(body, "generationConfig")
                try parameters(&config, temperature: temperature, topP: topP, tokens: maxTokens,
                    keys: ("temperature", "topP", "maxOutputTokens"))
                body["generationConfig"] = config
            }
        case .geminiInteractions:
            body["model"] = model
            body["input"] = prompt
            body["stream"] = options.streaming
            body["store"] = false
            body["system_instruction"] = system
            if let maxTokens {
                var config = try object(body, "generation_config")
                try put(&config, "max_output_tokens", maxTokens)
                body["generation_config"] = config
            }
        case .bedrock:
            body["messages"] = turns.map { ["role": $0.role.rawValue, "content": [["text": $0.text]]] as JSONObject }
            if let system { body["system"] = [["text": system]] }
            if temperature != nil || topP != nil || maxTokens != nil {
                var config = try object(body, "inferenceConfig")
                try parameters(&config, temperature: temperature, topP: topP, tokens: maxTokens,
                    keys: ("temperature", "topP", "maxTokens"))
                body["inferenceConfig"] = config
            }
            if model.hasPrefix("arn:"), model.contains(":prompt/"),
               ["system", "inferenceConfig", "additionalModelRequestFields"].contains(where: { body[$0] != nil }) {
                throw ArcaError.message("A saved Bedrock prompt controls its system instructions and inference parameters.")
            }
        }
        return body
    }

    private static let reserved: Set<String> = [
        "model", "input", "messages", "contents", "instructions", "system", "systeminstruction",
        "store", "stream", "streamoptions", "background", "tools", "toolconfig", "toolchoice",
        "functions", "functioncall", "paralleltoolcalls", "agent", "agentconfig", "environment",
        "previousresponseid", "previousinteractionid", "conversation", "prompt", "container",
        "webhookconfig", "websearchoptions", "plugins", "modalities", "audio", "image", "video",
        "cachedcontent", "continuationtoken", "n"
    ]
    private static let privateFields: Set<String> = [
        "authorization", "apikey", "xapikey", "xgoogapikey", "headers", "password",
        "accesstoken", "refreshtoken", "secret", "responsemodalities", "outputmodalities"
    ]

    private static func parseAdvanced(_ text: String) throws -> JSONObject {
        if text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return [:] }
        guard text.utf8.count <= 65_536,
              let body = try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? JSONObject else {
            throw ArcaError.message("Advanced JSON must be a JSON object under 64 KiB.")
        }
        if let key = body.keys.sorted().first(where: { reserved.contains(fieldName($0)) }) {
            throw ArcaError.message("Set \(key) in the request editor.")
        }
        guard allowed(body, depth: 0) else {
            throw ArcaError.message("Enter text model parameters in Advanced JSON and credentials in provider settings.")
        }
        return body
    }

    private static func fieldName(_ value: String) -> String {
        value.lowercased().filter(\.isLetter)
    }

    private static func allowed(_ value: Any, depth: Int) -> Bool {
        guard depth < 32 else { return false }
        if let object = value as? JSONObject {
            return object.allSatisfy { !privateFields.contains(fieldName($0.key)) && allowed($0.value, depth: depth + 1) }
        }
        if let list = value as? [Any] {
            return list.allSatisfy { allowed($0, depth: depth + 1) }
        }
        return true
    }

    private static func decimal(_ text: String, range: ClosedRange<Double>, field: String) throws -> Double? {
        let text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty { return nil }
        guard let value = Double(text.replacingOccurrences(of: ",", with: ".")), range.contains(value) else {
            throw ArcaError.message("\(field) must be between \(range.lowerBound) and \(range.upperBound).")
        }
        return value
    }

    private static func tokenLimit(_ text: String) throws -> Int? {
        let text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty { return nil }
        guard let value = Int(text), (1...131_072).contains(value) else {
            throw ArcaError.message("The output limit must be between 1 and 131,072 tokens.")
        }
        return value
    }

    private static func duplicate(_ key: String) -> ArcaError {
        .message("Choose one place to set \(key). It appears in both a field and Advanced JSON.")
    }

    private static func object(_ body: JSONObject, _ key: String) throws -> JSONObject {
        guard let field = body[key] else { return [:] }
        guard let value = field as? JSONObject else { throw ArcaError.message("\(key) must be a JSON object.") }
        return value
    }

    private static func put<T>(_ body: inout JSONObject, _ key: String, _ value: T?) throws {
        guard let value else { return }
        guard body[key] == nil else { throw duplicate(key) }
        body[key] = value
    }

    private static func parameters(_ body: inout JSONObject, temperature: Double?, topP: Double?, tokens: Int?,
                                   keys: (String, String, String)) throws {
        try put(&body, keys.0, temperature)
        try put(&body, keys.1, topP)
        try put(&body, keys.2, tokens)
    }
}
