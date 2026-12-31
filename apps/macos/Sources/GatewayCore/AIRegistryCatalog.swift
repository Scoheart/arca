import Foundation
import CryptoKit

public enum AIRegistryCatalogError: Error, LocalizedError, Equatable {
    case missing(String)
    case damaged(String)

    public var errorDescription: String? {
        switch self {
        case .missing(let file): "AI Registry catalog file is missing: \(file)"
        case .damaged(let file): "AI Registry catalog file is invalid: \(file)"
        }
    }
}

public struct RegistryProtocol: Sendable, Equatable {
    public let endpointPath: String?
    public let rawJSON: Data
}

public struct ProviderTemplate: Identifiable, Sendable, Equatable {
    public let id: String
    public let catalogID: String?
    public let name: String
    public let baseURL: String?
    public let defaultBaseURL: String?
    public let defaultProtocol: String?
    public let protocols: [String: RegistryProtocol]
    public let aliases: [String]
    public let source: String
    public let rawJSON: Data
}

public struct ModelCatalogEntry: Identifiable, Sendable, Equatable {
    public let id: String
    public let modelID: String
    public let providerID: String
    public let providerName: String
    public let name: String
    public let contextLength: Int?
    public let quotaLabel: String?
    public let source: String
    public let rawJSON: Data
}

public struct MCPRecipe: Identifiable, Sendable, Equatable {
    public let id: String
    public let name: String
    public let summary: String
    public let tags: [String]
    /// Full public registry row. It is descriptive configuration data and is never run by this API.
    public let rawJSON: Data
    public let variables: [MCPVariableRequirement]
    public var requiredVariables: [String] { variables.filter(\.required).map(\.name) }
    public let source: String
}

public struct MCPVariableRequirement: Identifiable, Sendable, Equatable {
    public let name: String
    public let required: Bool
    public let secret: Bool
    public var id: String { name }
}

/// Immutable, read-only view of the packaged AI Registry snapshot.
/// The decoded snapshot is cached per Resources directory, so SwiftUI refreshes do not reparse 17k models.
public final class AIRegistryCatalog: @unchecked Sendable {
    private struct Snapshot: Sendable {
        let providers: [ProviderTemplate]
        let providerIndex: [String: ProviderTemplate]
        let models: [ModelCatalogEntry]
        let recipes: [MCPRecipe]
        let gatewayRecipes: [MCPRecipe]
        let sourceDigests: [String: String]
        let declaredRegistrySHA: String?
    }

    private static let cacheLock = NSLock()
    nonisolated(unsafe) private static var snapshots: [String: Snapshot] = [:]
    private let snapshot: Snapshot

    public var sourceDigests: [String: String] { snapshot.sourceDigests }
    public let declaredRegistrySHA: String?

    public static func decodeJSONRow(_ data: Data) throws -> [String: Any] {
        guard let value = try? JSONSerialization.jsonObject(with: data), let row = value as? [String: Any] else {
            throw AIRegistryCatalogError.damaged("registry row")
        }
        return row
    }

    public init(resources: URL) throws {
        let key = resources.standardizedFileURL.path
        Self.cacheLock.lock()
        if let cached = Self.snapshots[key] {
            snapshot = cached
            declaredRegistrySHA = cached.declaredRegistrySHA
            Self.cacheLock.unlock()
            return
        }
        do {
            let built = try Self.load(resources: resources)
            Self.snapshots[key] = built
            snapshot = built
            declaredRegistrySHA = built.declaredRegistrySHA
            Self.cacheLock.unlock()
        } catch {
            Self.cacheLock.unlock()
            throw error
        }
    }

    public func provider(id: String) -> ProviderTemplate? { snapshot.providerIndex[id] }

    public func providerTemplates(matching query: String = "", limit: Int = 100, offset: Int = 0) -> [ProviderTemplate] {
        let needle = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let filtered = needle.isEmpty ? snapshot.providers : snapshot.providers.filter {
            $0.id.lowercased().contains(needle) || $0.name.lowercased().contains(needle)
                || ($0.catalogID?.lowercased().contains(needle) ?? false)
                || $0.aliases.contains { $0.lowercased().contains(needle) }
        }
        return Self.page(filtered, limit: limit, offset: offset)
    }

    public func providers(matching query: String = "", limit: Int = 100, offset: Int = 0) -> [ProviderTemplate] {
        providerTemplates(matching: query, limit: limit, offset: offset)
    }

    public func models(matching query: String = "", providerID: String? = nil, limit: Int = 100, offset: Int = 0) -> [ModelCatalogEntry] {
        let needle = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let filtered = snapshot.models.filter { model in
            (providerID == nil || model.providerID == providerID)
                && (needle.isEmpty || model.modelID.lowercased().contains(needle)
                    || model.name.lowercased().contains(needle) || model.providerName.lowercased().contains(needle) || model.providerID.lowercased().contains(needle))
        }
        return Self.page(Self.prioritizeExact(filtered, query: needle, key: \.modelID), limit: limit, offset: offset)
    }

    private static func prioritizeExact<T>(_ rows: [T], query: String, key: KeyPath<T, String>) -> [T] {
        guard !query.isEmpty else { return rows }
        var exact: [T] = [], partial: [T] = []
        for row in rows {
            if row[keyPath: key].lowercased() == query { exact.append(row) }
            else { partial.append(row) }
        }
        return exact + partial
    }

    public func modelCount(matching query: String = "", providerID: String? = nil) -> Int {
        let needle = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return snapshot.models.reduce(into: 0) { count, model in
            if providerID != nil && model.providerID != providerID { return }
            if needle.isEmpty || model.modelID.lowercased().contains(needle)
                || model.name.lowercased().contains(needle) || model.providerName.lowercased().contains(needle) || model.providerID.lowercased().contains(needle) { count += 1 }
        }
    }

    public func mcpRecipes(matching query: String = "", limit: Int = 100, offset: Int = 0,
                           includeGatewayRemotes: Bool = false) -> [MCPRecipe] {
        let needle = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let recipes = includeGatewayRemotes ? snapshot.gatewayRecipes : snapshot.recipes
        let filtered = needle.isEmpty ? recipes : recipes.filter {
            $0.id.lowercased().contains(needle) || $0.name.lowercased().contains(needle)
                || $0.summary.lowercased().contains(needle) || $0.tags.contains { $0.lowercased().contains(needle) }
        }
        return Self.page(Self.prioritizeExact(filtered, query: needle, key: \.name), limit: limit, offset: offset)
    }

    private static func page<T>(_ values: [T], limit: Int, offset: Int) -> [T] {
        let start = min(max(0, offset), values.count)
        let end = min(values.count, start + min(max(0, limit), 10_000))
        return Array(values[start..<end])
    }

    private static func load(resources: URL) throws -> Snapshot {
        let templatesURL = resources.appending(path: "provider-templates.json")
        let modelsURL = resources.appending(path: "provider-models.json")
        let serversURL = resources.appending(path: "servers.json")
        let templatesData = try read(templatesURL)
        let modelsData = try read(modelsURL)
        let serversData = try read(serversURL)
        guard let templatesRoot = try? JSONSerialization.jsonObject(with: templatesData) as? [String: Any],
              let templateRows = templatesRoot["providers"] as? [[String: Any]],
              let modelRoot = try? JSONSerialization.jsonObject(with: modelsData) as? [String: Any],
              let serversRoot = try? JSONSerialization.jsonObject(with: serversData) as? [String: Any],
              let serverRows = serversRoot["servers"] as? [[String: Any]] else {
            throw AIRegistryCatalogError.damaged("AI Registry snapshot")
        }
        let providers = templateRows.compactMap { row -> ProviderTemplate? in
            guard let id = row["id"] as? String, let name = row["name"] as? String else { return nil }
            var protocols: [String: RegistryProtocol] = [:]
            for (protocolID, raw) in row["protocols"] as? [String: [String: Any]] ?? [:] {
                guard let data = try? JSONSerialization.data(withJSONObject: raw, options: [.sortedKeys, .withoutEscapingSlashes]) else { continue }
                protocols[protocolID] = RegistryProtocol(endpointPath: raw["endpoint_path"] as? String, rawJSON: data)
            }
            guard let data = try? JSONSerialization.data(withJSONObject: row, options: [.sortedKeys, .withoutEscapingSlashes]) else { return nil }
            return ProviderTemplate(id: id, catalogID: row["catalog_id"] as? String, name: name,
                                    baseURL: row["base_url"] as? String, defaultBaseURL: row["default_base_url"] as? String,
                                    defaultProtocol: row["default_protocol"] as? String, protocols: protocols,
                                    aliases: row["aliases"] as? [String] ?? [], source: "ai-registry", rawJSON: data)
        }
        var providerIndex: [String: ProviderTemplate] = [:]
        for provider in providers { providerIndex[provider.id] = provider }
        var modelRows: [ModelCatalogEntry] = []
        for providerID in modelRoot.keys.sorted() {
            guard let provider = modelRoot[providerID] as? [String: Any] else { continue }
            let providerName = providerIndex[providerID]?.name ?? providerID
            var byModelID: [String: [String: Any]] = [:]
            for item in provider["seed"] as? [[String: Any]] ?? [] {
                if let modelID = item["id"] as? String { byModelID[modelID] = item }
            }
            for item in provider["catalog"] as? [[String: Any]] ?? [] {
                if let modelID = item["id"] as? String { byModelID[modelID] = item }
            }
            for modelID in byModelID.keys.sorted() {
                guard let item = byModelID[modelID],
                      let data = try? JSONSerialization.data(withJSONObject: item, options: [.sortedKeys, .withoutEscapingSlashes]) else { continue }
                modelRows.append(ModelCatalogEntry(id: providerID + "::" + modelID, modelID: modelID, providerID: providerID,
                                                   providerName: providerName, name: item["name"] as? String ?? modelID,
                                                   contextLength: item["context_length"] as? Int, quotaLabel: item["quota_label"] as? String, source: "ai-registry", rawJSON: data))
            }
        }
        modelRows = Dictionary(grouping: modelRows, by: \.id).compactMap { $0.value.first }.sorted {
            let providerOrder = $0.providerName.localizedCaseInsensitiveCompare($1.providerName)
            if providerOrder != .orderedSame { return providerOrder == .orderedAscending }
            return $0.modelID.localizedCaseInsensitiveCompare($1.modelID) == .orderedAscending
        }
        let recipes = serverRows.compactMap { row -> MCPRecipe? in
            let server = row["server"] as? [String: Any] ?? [:]
            guard let arca = ((row["_meta"] as? [String: Any])?["com.scoheart/catalog"] as? [String: Any])?["arca"] as? [String: Any],
                  let name = arca["name"] as? String ?? server["title"] as? String ?? server["name"] as? String else { return nil }
            let transport = arca["remote"] != nil || arca["http"] != nil ? "http" : "stdio"
            let tags = arca["tags"] as? [String] ?? []
            guard let data = try? JSONSerialization.data(withJSONObject: row, options: [.sortedKeys, .withoutEscapingSlashes]) else { return nil }
            var variables: [String: MCPVariableRequirement] = [:]
            Self.collectVariables(in: row, into: &variables)
            let summary = server["description"] as? String ?? ""
            return MCPRecipe(id: name + "::" + transport, name: name, summary: summary, tags: tags, rawJSON: data,
                             variables: variables.values.sorted { $0.name < $1.name }, source: "ai-registry")
        }
        let uniqueRecipes = Dictionary(grouping: recipes, by: \.id).compactMap { $0.value.first }.sorted { $0.name < $1.name }
        // Gateway-only remotes have a single explicit public transport. Embedded tools belong to their hosts.
        var identities = Set(uniqueRecipes.map(\.id))
        let additional = serverRows.compactMap { row -> MCPRecipe? in
            guard let hints = (row["_meta"] as? Object)?["com.scoheart/catalog"] as? Object, hints["arca"] == nil,
                  let gateway = hints["gateway"] as? Object, gateway.string("auth") == "none",
                  gateway["transport"] == nil, let server = row["server"] as? Object,
                  let remotes = server["remotes"] as? [Object], remotes.count == 1,
                  remotes[0].string("type") == "streamable-http",
                  let identifier = server.string("name")?.split(separator: "/").last else { return nil }
            var name = String(identifier)
            if identities.contains(name + "::http"), let title = server.string("title") {
                name = title.lowercased().split(separator: " ").joined(separator: "-")
            }
            guard name.range(of: #"^[a-z0-9][a-z0-9._-]*$"#, options: .regularExpression) != nil,
                  identities.insert(name + "::http").inserted,
                  let data = try? JSONSerialization.data(withJSONObject: row, options: [.sortedKeys, .withoutEscapingSlashes]) else { return nil }
            var variables: [String: MCPVariableRequirement] = [:]
            Self.collectVariables(in: row, into: &variables)
            return MCPRecipe(id: name + "::http", name: name, summary: server.string("description") ?? "", tags: [],
                             rawJSON: data, variables: variables.values.sorted { $0.name < $1.name }, source: "ai-registry")
        }
        let sourceDigests = [templatesURL.lastPathComponent: digest(templatesData), modelsURL.lastPathComponent: digest(modelsData),
                             serversURL.lastPathComponent: digest(serversData)]
        return Snapshot(providers: providers, providerIndex: providerIndex, models: modelRows, recipes: uniqueRecipes,
                        gatewayRecipes: (uniqueRecipes + additional).sorted { $0.id < $1.id },
                        sourceDigests: sourceDigests, declaredRegistrySHA: templatesRoot["sha256"] as? String)
    }

    private static func read(_ file: URL) throws -> Data {
        guard FileManager.default.fileExists(atPath: file.path) else { throw AIRegistryCatalogError.missing(file.lastPathComponent) }
        guard let size = try? file.resourceValues(forKeys: [.fileSizeKey]).fileSize, size < 64_000_000,
              let data = try? Data(contentsOf: file) else { throw AIRegistryCatalogError.damaged(file.lastPathComponent) }
        return data
    }

    private static func digest(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    private static let variableReferenceRegex = try! NSRegularExpression(pattern: #"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?|\{([A-Za-z_][A-Za-z0-9_]*)\}"#)

    private static func collectVariables(in value: Any, into variables: inout [String: MCPVariableRequirement]) {
        if let object = value as? [String: Any] {
            for (key, child) in object {
                if key == "variables", let declarations = child as? [String: [String: Any]] {
                    for (name, declaration) in declarations {
                        variables[name] = MCPVariableRequirement(name: name, required: declaration["isRequired"] as? Bool ?? true,
                                                                 secret: declaration["isSecret"] as? Bool ?? false)
                    }
                    continue
                }
                if key == "env", let names = child as? [String: Any] {
                    for name in names.keys where variables[name] == nil {
                        variables[name] = MCPVariableRequirement(name: name, required: true, secret: false)
                    }
                    continue
                }
                collectVariables(in: child, into: &variables)
            }
        } else if let array = value as? [Any] {
            for child in array { collectVariables(in: child, into: &variables) }
        } else if let text = value as? String {
            let range = NSRange(text.startIndex..<text.endIndex, in: text)
            for match in variableReferenceRegex.matches(in: text, range: range) where match.numberOfRanges > 1 {
                let capture = (1..<match.numberOfRanges).first { match.range(at: $0).location != NSNotFound }
                if let capture, let range = Range(match.range(at: capture), in: text) {
                    let name = String(text[range])
                    if variables[name] == nil { variables[name] = MCPVariableRequirement(name: name, required: true, secret: false) }
                }
            }
        }
    }
}
