import Foundation

struct ModelCatalogSpec: Decodable {
    enum Adapter: String, Decodable {
        case openAI = "open-ai"
        case anthropic, gemini, cohere, fireworks, cloudflare
        case deepInfra = "deep-infra"
        case vercel
        case blockRun = "block-run"
        case infomaniak, sarvam
    }

    enum Credential: String, Decodable {
        case optional, required
    }

    let adapter: Adapter
    let credential: Credential

    static func forProtocol(_ kind: ModelProtocol) -> Self? {
        let adapter: Adapter
        switch kind {
        case .openAIChat, .openAIResponses: adapter = .openAI
        case .anthropic: adapter = .anthropic
        case .geminiGenerate, .geminiInteractions: adapter = .gemini
        case .bedrock: return nil
        }
        return Self(adapter: adapter, credential: .optional)
    }
}

struct CatalogModel: Decodable, Identifiable {
    let id: String
    let name: String?
}

struct ModelCatalogPage {
    let models: [CatalogModel]
    let nextURL: URL?
}

struct ModelListPlan {
    private static let cloudflarePageSize = 200
    private static let invalidEndpoint = ArcaError.message("Could not find a model list endpoint for this connection.")
    private static let invalidList = ArcaError.message("The provider returned an invalid model list.")

    let url: URL
    let spec: ModelCatalogSpec

    var usesAPIKey: Bool { spec.adapter != .blockRun }
    var usesNumberedPages: Bool { spec.adapter == .cloudflare }

    init(connection: ProviderConnection, spec: ModelCatalogSpec,
         preferred: ModelProtocol, catalog: ProviderCatalog?) throws {
        let connection = try connection.normalized()
        var components = try connection.baseComponents()

        func derivedPath(_ kind: ModelProtocol, replacingWith replacement: String) throws -> String {
            let endpoint = try connection.endpoint(kind)
            guard let path = URLComponents(string: endpoint)?.percentEncodedPath,
                  let operation = catalog?.definition(kind)?.endpointPath,
                  let suffix = URLComponents(string: operation)?.percentEncodedPath else {
                throw Self.invalidEndpoint
            }
            let fullPath = components.percentEncodedPath + path
            guard fullPath.hasSuffix(suffix) else { throw Self.invalidEndpoint }
            return String(fullPath.dropLast(suffix.count)) + replacement
        }

        switch spec.adapter {
        case .openAI, .vercel, .deepInfra, .blockRun, .infomaniak, .sarvam:
            guard let kind = [preferred, .openAIResponses, .openAIChat].first(where: {
                ($0 == .openAIResponses || $0 == .openAIChat) && connection.routes[$0.rawValue] != nil
            }) else { throw Self.invalidEndpoint }
            components.percentEncodedPath = try derivedPath(kind, replacingWith: "/models")
            if connection.providerKind == "siliconflow-cn" {
                components.queryItems = [URLQueryItem(name: "sub_type", value: "chat")]
            }
        case .anthropic:
            components.percentEncodedPath = try derivedPath(.anthropic, replacingWith: "/v1/models")
            components.queryItems = [URLQueryItem(name: "limit", value: "1000")]
        case .gemini:
            let kind: ModelProtocol = connection.routes[ModelProtocol.geminiGenerate.rawValue] != nil
                ? .geminiGenerate : .geminiInteractions
            components.percentEncodedPath = try derivedPath(kind, replacingWith: "/models")
            components.queryItems = [URLQueryItem(name: "pageSize", value: "1000")]
        case .cohere:
            components.percentEncodedPath = "/v1/models"
        case .fireworks:
            components.percentEncodedPath = "/v1/accounts/fireworks/models"
            components.queryItems = [
                URLQueryItem(name: "filter", value: "supports_serverless=true"),
                URLQueryItem(name: "pageSize", value: "200"),
            ]
        case .cloudflare:
            let path = try derivedPath(.openAIChat, replacingWith: "/models")
            let suffix = "/ai/v1/models"
            guard path.hasSuffix(suffix) else { throw Self.invalidEndpoint }
            components.percentEncodedPath = String(path.dropLast(suffix.count)) + "/ai/models/search"
            components.queryItems = [
                URLQueryItem(name: "format", value: "openrouter"),
                URLQueryItem(name: "task", value: "Text Generation"),
                URLQueryItem(name: "per_page", value: String(Self.cloudflarePageSize)),
                URLQueryItem(name: "page", value: "1"),
            ]
        }
        guard let url = components.url else { throw Self.invalidEndpoint }
        self.url = url
        self.spec = spec
    }

    func request(at url: URL, key: String?, timeout: TimeInterval) -> URLRequest {
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        request.httpMethod = "GET"
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if spec.adapter == .anthropic {
            request.setValue("2023-06-01", forHTTPHeaderField: "anthropic-version")
        }
        if let key {
            switch spec.adapter {
            case .anthropic: request.setValue(key, forHTTPHeaderField: "x-api-key")
            case .gemini: request.setValue(key, forHTTPHeaderField: "x-goog-api-key")
            case .blockRun: break
            default: request.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
            }
        }
        return request
    }

    func decodePage(_ data: Data, at url: URL, key: String?) throws -> ModelCatalogPage {
        guard let value = try? JSONSerialization.jsonObject(with: data) else { throw Self.invalidList }
        let envelope = value as? JSONObject ?? [:]
        let rows: [Any]?
        switch spec.adapter {
        case .gemini, .cohere, .fireworks:
            rows = envelope["models"] as? [Any]
        case .anthropic:
            rows = envelope["data"] as? [Any]
        case .infomaniak:
            if let model = envelope["data"] as? JSONObject, model["object"] as? String == "model" {
                rows = [model]
            } else {
                rows = (value as? [Any]) ?? (envelope["data"] as? [Any])
            }
        default:
            rows = (value as? [Any]) ?? (envelope["data"] as? [Any])
        }
        guard let rows else { throw Self.invalidList }
        let models = rows.compactMap { ($0 as? JSONObject).flatMap { model($0, key: key) } }
        if usesNumberedPages && models.count != rows.count { throw Self.invalidList }
        return ModelCatalogPage(models: models, nextURL: try nextPage(envelope, at: url, rowCount: rows.count))
    }

    private func model(_ entry: JSONObject, key: String?) -> CatalogModel? {
        func text(_ field: String) -> String? {
            guard let value = (entry[field] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
                  !value.isEmpty, value.utf8.count <= 1024,
                  !value.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains),
                  key.map({ !value.contains($0) }) ?? true else { return nil }
            return value
        }

        let id: String?
        switch spec.adapter {
        case .gemini:
            guard (entry["supportedGenerationMethods"] as? [String])?.contains("generateContent") == true else { return nil }
            id = text("baseModelId") ?? text("name").map { $0.hasPrefix("models/") ? String($0.dropFirst(7)) : $0 }
        case .cohere, .fireworks:
            id = text("name")
        default:
            id = text("id")
        }
        guard let id, !id.isEmpty, id != ".", id != ".." else { return nil }
        switch spec.adapter {
        case .blockRun:
            guard entry["billing_mode"] as? String == "free", entry["available"] as? Bool == true,
                  (entry["categories"] as? [String])?.contains("chat") == true else { return nil }
        case .sarvam:
            guard entry["type"] as? String == "chat" else { return nil }
        case .vercel:
            if let type = entry["type"] as? String, type != "language" { return nil }
        case .deepInfra:
            if let tags = (entry["metadata"] as? JSONObject)?["tags"] as? [String], !tags.contains("chat") { return nil }
        default: break
        }
        if entry["owned_by"] as? String == "MBZUAI", id.hasPrefix("IFM/"),
           let endpoints = entry["supported_endpoints"] as? [String],
           !endpoints.contains("/v1/chat/completions"), !endpoints.contains("/v1/responses") {
            return nil
        }
        let name = ["display_name", "displayName", "title", "name"].lazy.compactMap(text).first
        return CatalogModel(id: id, name: name == id ? nil : name)
    }

    private func nextPage(_ envelope: JSONObject, at url: URL, rowCount: Int) throws -> URL? {
        guard var components = URLComponents(url: url, resolvingAgainstBaseURL: false) else { throw Self.invalidEndpoint }
        let items = components.queryItems ?? []
        let parameter: String
        let cursor: Any?
        switch spec.adapter {
        case .anthropic:
            guard envelope["has_more"] as? Bool == true else { return nil }
            parameter = "after_id"
            cursor = envelope["last_id"]
        case .gemini, .fireworks:
            parameter = "pageToken"
            cursor = envelope["nextPageToken"]
        case .cohere:
            parameter = "page_token"
            cursor = envelope["next_page_token"] ?? envelope["nextPageToken"]
        case .cloudflare:
            guard rowCount == Self.cloudflarePageSize,
                  let page = items.first(where: { $0.name == "page" })?.value.flatMap(Int.init) else { return nil }
            parameter = "page"
            cursor = String(page + 1)
        default: return nil
        }
        guard let cursor, !(cursor is NSNull) else {
            if spec.adapter == .anthropic { throw Self.invalidList }
            return nil
        }
        guard let token = (cursor as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
              token.utf8.count <= 2048,
              !token.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains) else { throw Self.invalidList }
        if token.isEmpty {
            if spec.adapter == .anthropic { throw Self.invalidList }
            return nil
        }
        components.queryItems = items.filter { $0.name != parameter } + [URLQueryItem(name: parameter, value: token)]
        guard let next = components.url else { throw Self.invalidList }
        return next
    }
}
