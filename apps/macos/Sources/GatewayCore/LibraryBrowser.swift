import Foundation

/// Only presentation fields cross the boundary from the provider registry.
public struct ModelIdentity: Encodable, Sendable {
    public let model, vendor, providerName, channel, api: String
}

public struct ServerInfo: Encodable, Sendable {
    public let summary: String
    public let tags: [String]
}

extension Asset {
    public func linkStatus(for id: String) -> String {
        guard let enabled = connections[id] else { return "Unlinked" }
        if changed.contains(id) { return "External change" }
        if pendingAgents.contains(id) { return enabled ? "Pending · On" : "Pending · Off" }
        if active.contains(id) { return "Current" }
        return (externalAgents.contains(id) ? "External · " : "") + (enabled ? "On" : "Off")
    }
}

public struct LibraryBrowser: Sendable {
    public enum Scope: Hashable, Sendable { case all, linked, unlinked, agent(String) }
    public enum Sort: Hashable, Sendable { case connections, name }
    public var category = AssetCategory.models {
        didSet {
            if oldValue != category {
                clearFilters()
                selectedID = nil
            }
        }
    }
    public var query = ""
    public var scope = Scope.all
    public var sort = Sort.connections
    public var selectedID: String?
    public init() {}

    public mutating func clearFilters() {
        query = ""
        scope = .all
    }

    public func results(in workspace: Workspace) -> [Asset] {
        let terms = query.split(whereSeparator: \.isWhitespace)
        let agents = Dictionary(uniqueKeysWithValues: workspace.agents.map { ($0.id, "\($0.name) \($0.kind) \($0.id)") })
        return workspace.assets.filter { asset in
            guard asset.category == category else { return false }
            switch scope {
            case .all: break
            case .linked: if asset.connections.isEmpty { return false }
            case .unlinked: if !asset.connections.isEmpty { return false }
            case let .agent(id): if asset.connections[id] == nil { return false }
            }
            guard !terms.isEmpty else { return true }
            var fields = [asset.title, asset.key, asset.detail]
            if let m = asset.modelInfo { fields += [m.model, m.vendor, m.channel, m.providerName, m.api] }
            if let server = asset.catalogInfo { fields += [server.summary] + server.tags }
            fields += asset.connections.keys.compactMap { agents[$0] }
            let text = fields.joined(separator: " ")
            return terms.allSatisfy { text.localizedCaseInsensitiveContains(String($0)) }
        }.sorted { a, b in
            if sort == .connections && a.connections.count != b.connections.count {
                return a.connections.count > b.connections.count
            }
            let order = a.title.localizedStandardCompare(b.title)
            return order == .orderedSame ? a.id < b.id : order == .orderedAscending
        }
    }

    public func selection(in rows: [Asset]) -> Asset? {
        guard let selectedID else { return nil }
        return rows.first { $0.id == selectedID }
    }
}
