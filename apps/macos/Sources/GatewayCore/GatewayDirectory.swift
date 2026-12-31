import Foundation

/// The executable adapters and user state are deliberately outside the public directory.
public struct GatewayDirectory: Codable, Sendable {
    public struct Backend: Codable, Sendable { public let agent, label: String }
    public struct Template: Codable, Identifiable, Sendable {
        public let id, category, name, summary: String
        public let instructions, event, command, host, selector, source: String?
    }
    public let version: Int
    public let ref, sha256: String
    public let backends: [String: Backend]
    public let templates: [Template]
    public let links: [String: AgentResources]

    public static func load(resources: URL) throws -> Self {
        let file = resources.appending(path: "gateway-directory.json")
        guard let data = try? Data(contentsOf: file), data.count < 2_000_000,
              let directory = try? JSONDecoder().decode(Self.self, from: data), directory.version == 1,
              directory.ref.range(of: #"^[0-9a-f]{40}$"#, options: .regularExpression) != nil,
              !directory.links.isEmpty, directory.links.values.allSatisfy({ $0.valid }),
              Set(directory.templates.map(\.id)).count == directory.templates.count,
              Set(directory.backends.values.map(\.agent)).count == directory.backends.count
        else { throw AIRegistryCatalogError.damaged(file.lastPathComponent) }
        return directory
    }

    public static let packaged: Self? = {
        #if DEBUG
        if Bundle.main.bundleURL.pathExtension != "app" {
            let source = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
                .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            return try? load(resources: source.appending(path: "packages/data"))
        }
        #endif
        return try? load(resources: WorkspaceReader.local().resources)
    }()

    public func plugins(for host: PluginHost) -> [Template] {
        templates.filter { $0.category == "plugins" && $0.host == host.tool && host.accepts($0.selector ?? "") }
    }
}

/// Only a validated public endpoint can be saved alongside a new model. No API key is inferred.
public struct RegistryProvider: Sendable {
    public let id, name: String
    public let endpoint: ProviderEndpoint

    public init?(_ template: ProviderTemplate) {
        guard let base = template.baseURL ?? template.defaultBaseURL,
              let kind = template.defaultProtocol, let path = template.protocols[kind]?.endpointPath,
              !base.contains("{"), !base.contains("<"),
              let endpoint = try? ProviderEndpoint(baseURL: base, protocolName: kind, endpointPath: path)
        else { return nil }
        self.id = template.id
        self.name = template.name
        self.endpoint = endpoint
    }

    var record: [String: Any] {
        ["name": name, "provider": id, "base_url": endpoint.baseURL.absoluteString,
         "default_protocol": endpoint.protocolName,
         "protocols": [endpoint.protocolName: ["endpoint_path": endpoint.endpointPath]]]
    }
}
