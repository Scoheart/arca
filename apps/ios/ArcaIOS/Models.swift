import Foundation

enum ModelProtocol: String, CaseIterable, Codable, Identifiable {
    case openAIChat = "openai-completions"
    case openAIResponses = "openai-responses"
    case anthropic = "anthropic-messages"
    case geminiGenerate = "gemini-generate-content"
    case geminiInteractions = "gemini-interactions"
    case bedrock = "aws-bedrock-converse"

    var id: String { rawValue }

    var supportsSampling: Bool { self != .geminiInteractions }
    var supportsEffort: Bool { self == .openAIChat || self == .openAIResponses }
}

enum Authentication: String, CaseIterable, Codable, Identifiable {
    case required, optional, none

    var id: String { rawValue }

    var label: String {
        switch self {
        case .required: "API Key Required"
        case .optional: "Optional API Key"
        case .none: "No Authentication"
        }
    }
}

struct ProtocolDefinition: Decodable {
    let id: ModelProtocol
    let label: String
    let endpointPath: String
}

struct ProviderRoute: Codable {
    let endpointPath: String
}

struct ProviderTemplate: Decodable, Identifiable {
    let id: String
    let name: String
    let aliases: [String]
    let discovery: String
    let baseUrl: String?
    let defaultBaseUrl: String?
    let defaultProtocol: ModelProtocol
    let defaultAuthRequirement: Authentication?
    fileprivate(set) var liveModelCatalog: ModelCatalogSpec?
    let protocols: [String: ProviderRoute]

    var connection: ProviderConnection {
        ProviderConnection(
            name: name, providerKind: id, baseURL: baseUrl ?? "",
            routes: protocols.mapValues(\.endpointPath),
            authentication: defaultAuthRequirement ?? .required
        )
    }
}

struct ProviderCatalog: Decodable {
    let protocols: [ProtocolDefinition]
    private(set) var providers: [ProviderTemplate]

    private var modelDirectory: [String: BundledModels] = [:]

    private enum CodingKeys: String, CodingKey {
        case protocols, providers
    }

    private struct BundledModels: Decodable {
        let seed: [CatalogModel]?
        let catalog: [CatalogModel]?
    }

    func bundledModels(for id: String) -> [CatalogModel] {
        modelDirectory[id]?.seed ?? modelDirectory[id]?.catalog ?? []
    }

    static func load() throws -> Self {
        guard let resource = Bundle.main.url(forResource: "provider-templates", withExtension: "json") else {
            throw ArcaError.message("Could not find the bundled provider catalog.")
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        var catalog = try decoder.decode(Self.self, from: Data(contentsOf: resource))
        guard let modelSpecs = Bundle.main.url(forResource: "ModelCatalogSpecs", withExtension: "json") else {
            throw ArcaError.message("Could not find the bundled model list settings.")
        }
        let specs = try decoder.decode([String: ModelCatalogSpec].self, from: Data(contentsOf: modelSpecs))
        if let resource = Bundle.main.url(forResource: "provider-models", withExtension: "json") {
            catalog.modelDirectory = try decoder.decode([String: BundledModels].self, from: Data(contentsOf: resource))
        }
        for index in catalog.providers.indices {
            let id = catalog.providers[index].id
            catalog.providers[index].liveModelCatalog = specs[id]
        }
        return catalog
    }

    func definition(_ kind: ModelProtocol) -> ProtocolDefinition? {
        protocols.first { $0.id == kind }
    }

    func label(_ kind: ModelProtocol) -> String {
        definition(kind)?.label ?? kind.rawValue
    }
}

struct ProviderConnection: Codable, Equatable, Identifiable {
    var id = UUID()
    var name: String
    var providerKind: String
    var baseURL: String
    var routes: [String: String]
    var authentication: Authentication
    var credentialID: UUID?
    var importedID: String?

    var availableProtocols: [ModelProtocol] {
        ModelProtocol.allCases.filter { routes[$0.rawValue] != nil }
    }

    func normalized() throws -> Self {
        var result = self
        result.name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !result.name.isEmpty, result.name.count <= 120 else {
            throw ArcaError.message("Enter a connection name of 1 to 120 characters.")
        }
        result.baseURL = try baseComponents().string ?? baseURL
        guard !availableProtocols.isEmpty else {
            throw ArcaError.message("Enable at least one protocol.")
        }
        for kind in availableProtocols {
            result.routes[kind.rawValue] = try endpoint(kind)
        }
        if authentication != .none, try baseComponents().scheme != "https" {
            throw ArcaError.message("API key connections require HTTPS. Local services without authentication can use HTTP.")
        }
        return result
    }

    func baseComponents() throws -> URLComponents {
        let trimmed = baseURL.trimmingCharacters(in: .whitespacesAndNewlines)
        let lower = trimmed.lowercased()
        let placeholders = ["{", "}", "<", ">", "%7b", "%7d", "%3c", "%3e"]
        guard !trimmed.isEmpty, !trimmed.contains(where: \.isWhitespace),
              !placeholders.contains(where: { lower.contains($0) }),
              var components = URLComponents(string: trimmed),
              let scheme = components.scheme?.lowercased(), ["https", "http"].contains(scheme),
              let host = components.host?.lowercased(), !host.isEmpty,
              components.user == nil, components.password == nil, components.query == nil,
              components.fragment == nil, components.port.map({ (1...65535).contains($0) }) ?? true else {
            throw ArcaError.message("Enter a valid base URL with your account or region filled in.")
        }
        if scheme == "http", !Self.isLocal(host) {
            throw ArcaError.message("Public providers require HTTPS.")
        }
        components.scheme = scheme
        components.host = host
        while components.percentEncodedPath.hasSuffix("/") {
            components.percentEncodedPath.removeLast()
        }
        return components
    }

    func origin() throws -> String {
        var base = try baseComponents()
        base.percentEncodedPath = ""
        if (base.scheme == "https" && base.port == 443) || (base.scheme == "http" && base.port == 80) {
            base.port = nil
        }
        return base.string ?? baseURL
    }

    func endpoint(_ kind: ModelProtocol) throws -> String {
        guard let path = routes[kind.rawValue]?.trimmingCharacters(in: .whitespacesAndNewlines),
              path.hasPrefix("/"), !path.hasPrefix("//"), !path.contains("://"),
              !path.contains("?"), !path.contains("#"), !path.contains("\\"),
              !path.contains(where: \.isWhitespace) else {
            throw ArcaError.message("Start the request path with /, as in /chat/completions.")
        }
        let expanded = path.replacingOccurrences(of: "{model}", with: "model")
        guard !expanded.contains("{"), !expanded.contains("}"),
              !expanded.split(separator: "/").contains(where: { segment in
                  let value = segment.removingPercentEncoding
                  return value == nil || value == "." || value == ".."
                    || value?.contains("/") == true || value?.contains("\\") == true
              }) else {
            throw ArcaError.message("The request path contains an invalid segment or placeholder.")
        }
        return path
    }

    private static func isLocal(_ host: String) -> Bool {
        if host == "localhost" || host.hasSuffix(".local") || host == "::1" || host == "[::1]" {
            return true
        }
        let octets = host.split(separator: ".", omittingEmptySubsequences: false).compactMap { UInt8($0) }
        guard octets.count == 4 else { return false }
        return octets[0] == 127 || octets[0] == 10
            || (octets[0] == 192 && octets[1] == 168)
            || (octets[0] == 172 && (16...31).contains(octets[1]))
    }
}

struct RequestOptions: Codable, Equatable {
    var instructions = ""
    var temperature = ""
    var topP = ""
    var maxTokens = ""
    var effort = ""
    var requestReasoningSummary: Bool?
    var streaming = true
    var advancedJSON = ""

    var configuredCount: Int {
        [instructions, temperature, topP, maxTokens, effort, advancedJSON].filter { !$0.isEmpty }.count
    }
}

struct RequestPreset: Codable, Equatable, Identifiable {
    var id = UUID()
    let name: String
    let connectionID: UUID
    let kind: ModelProtocol
    let model: String
    let options: RequestOptions
}

struct WorkspaceData: Codable {
    var connections: [ProviderConnection] = []
    var presets: [RequestPreset] = []
    var pinnedTemplateIDs: Set<String>?
    var pinnedConnectionIDs: Set<UUID>?
}

struct ArcaRegistry: Decodable {
    struct Provider: Decodable {
        let name: String
        let provider: String
        let baseUrl: String
        let protocols: [String: ProviderRoute]
        let authRequirement: Authentication
    }

    struct Profile: Decodable {
        let name: String
        let providerId: String?
        let model: String
        let protocolType: ModelProtocol
        let maxOutputTokens: Int?

        enum CodingKeys: String, CodingKey {
            case name, providerId, model, maxOutputTokens
            case protocolType = "protocol"
        }
    }

    let providers: [String: Provider]?
    let profiles: [String: Profile]?
}

enum ArcaError: LocalizedError {
    case message(String)
    case keychain(Int32)
    case http(Int)
    case invalidResponse
    case interruptedStream
    case responseLimit

    var errorDescription: String? {
        switch self {
        case .message(let value): value
        case .keychain(let status): "Could not access the iOS Keychain (\(status))."
        case .http(401): "The provider rejected the API key (401). Check the connection settings."
        case .http(403): "This connection needs access to the model (403)."
        case .http(404): "The provider could not find the model or request path (404)."
        case .http(429): "The provider reached its rate limit or quota (429)."
        case .http(let status): "The provider returned HTTP \(status). Check the connection and request settings."
        case .invalidResponse: "Could not read the provider's text response. Check the protocol."
        case .interruptedStream: "The stream ended before the provider finished. Try sending the request again."
        case .responseLimit: "The response exceeded the length limit. Lower the output token limit and try again."
        }
    }
}
