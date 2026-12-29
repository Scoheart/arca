import Foundation

public enum AssetCategory: String, Codable, CaseIterable, Identifiable, Sendable {
    case models, mcp, skills, subagents, hooks, startup
    public var id: String { rawValue }
    public var title: String {
        switch self {
        case .models: "Models"
        case .mcp: "MCP Servers"
        case .skills: "Skills"
        case .subagents: "Subagents"
        case .hooks: "Hooks"
        case .startup: "Startup Agents"
        }
    }
    public var definitionFolder: String? {
        switch self {
        case .subagents: "subagents"
        case .hooks: "hooks"
        case .startup: "agents"
        default: nil
        }
    }
    public var symbol: String {
        switch self {
        case .models: "cube"
        case .mcp: "point.3.connected.trianglepath.dotted"
        case .skills: "doc.text"
        case .subagents: "person.2"
        case .hooks: "arrow.triangle.branch"
        case .startup: "power"
        }
    }
}

public struct Agent: Identifiable, Encodable, Sendable {
    public let id, name, kind, logo: String
    public let custom: Bool
    public let categories: [AssetCategory]
    public let version: String?
    public let installed: Bool
    public var hasSkillTarget = true
    public var pluginHostID: String?

    // Registry declarations select a host. Executable adapters are approved in code.
    public var pluginHost: PluginHost? {
        guard !custom, let host = PluginHost.agent(id), host.tool == pluginHostID else { return nil }
        return host
    }

    public func availableCategory(_ requested: AssetCategory) -> AssetCategory {
        categories.contains(requested) ? requested : categories.first ?? .models
    }
}

public struct Asset: Identifiable, Encodable, Sendable {
    public let key, title, detail: String
    public let category: AssetCategory
    public var source: AssetSource = .catalog
    public var id: String { category.rawValue + ":" + key }
    public var connections: [String: Bool] = [:]
    public var observedConnections: [String: Bool] = [:]
    public var pendingAgents: Set<String> = []
    public var active: Set<String> = []
    public var externalAgents: Set<String> = []
    public var changed: Set<String> = []
    public var modelInfo: ModelIdentity?
    public var catalogInfo: ServerInfo?
}

public enum AssetSource: String, Codable, Sendable { case central, catalog, native }

public struct Connection: Identifiable, Sendable {
    public let asset: Asset
    public let enabled: Bool
    public let current: Bool
    public let pending: Bool
    public let observedEnabled: Bool?
    public var id: String { asset.id }
    public var title: String { asset.title }
}

public struct Workspace: Encodable, Sendable {
    public var agents: [Agent] = []
    public var assets: [Asset] = []
    public var pinned: [String] = []
    public var warnings: [String] = []
    public init() {}

    public func search(_ query: String) -> [Agent] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !q.isEmpty else { return agents }
        let words = q.split(whereSeparator: \.isWhitespace)
        let matches = agents.filter { agent in
            let text = "\(agent.id) \(agent.name) \(agent.kind)".lowercased()
            return words.allSatisfy { text.contains($0) }
        }
        return matches.sorted { ($0.id == q ? 0 : 1) < ($1.id == q ? 0 : 1) }
    }

    public func links(for agent: String, in category: AssetCategory) -> [Connection] {
        assets.compactMap { item in
            guard item.category == category, let enabled = item.connections[agent] else { return nil }
            return Connection(asset: item, enabled: enabled, current: item.active.contains(agent),
                              pending: item.pendingAgents.contains(agent), observedEnabled: item.observedConnections[agent])
        }
    }

    public func label(_ category: AssetCategory, agent: String) -> String {
        let assigned = links(for: agent, in: category)
        if assigned.contains(where: { $0.asset.changed.contains(agent) }) { return "External change" }
        if let pending = assigned.first(where: \.pending) { return "Pending projection · \(pending.title)" }
        if let active = assigned.first(where: \.current) { return active.title }
        if assigned.isEmpty { return "Not assigned" }
        let managed = assigned.filter { !$0.asset.externalAgents.contains(agent) }
        if managed.isEmpty { return "External · \(assigned.filter(\.enabled).count) on" }
        return "\(managed.filter(\.enabled).count) of \(managed.count) on"
    }
}

public struct HandLayout: Sendable {
    public let cardWidth, cardHeight, anchor, joint, drop, barWidth, span, progress: Double
    private static let centerDrop = 18.0
    public var wireBounds: CGRect {
        // The lowest ring extends beyond the glass. Reserve its stroke
        // without changing the hit area or resizing the canvas each frame.
        let bottom = drop + Self.centerDrop + DockNode.fullRadius + WirePulse.rippleSpread + 1
        return CGRect(x: -span / 2, y: -3, width: span, height: bottom + 3)
    }
    public var dockBounds: CGRect {
        // Relative to the joint. The bar straddles the bottom edge by 21 pt.
        CGRect(x: -span / 2, y: -24, width: span, height: drop + 129)
    }
    public init(width: Double, height: Double, progress: Double) {
        self.progress = min(1, max(0, progress))
        span = min(1180, width)
        cardWidth = min(396, max(316, span * 0.345), height * 0.71)
        cardHeight = cardWidth * 0.60
        barWidth = min(356, cardWidth - 28)
        drop = min(136, height * 0.18)
        anchor = height * 0.47 * (1 - self.progress) + ((height - drop - 94) / 2 - 4) * self.progress
        joint = anchor + cardHeight * 0.5
    }
    public func node(_ index: Int, count: Int) -> CGPoint {
        let n = Double(count)
        let offset = Double(index) - (n - 1) / 2
        let step = min(span * 0.2, 236 - 22 * (n - 3), (span - 32) / n)
        let spread = Self.spread(progress)
        let x = offset * ((1 - spread) * barWidth / n + spread * step)
        let y = 2 * (1 - progress) + (drop + Self.centerDrop * (1 - pow(2 * offset / (n - 1), 2))) * progress
        return CGPoint(x: x, y: y)
    }

    /// Let the bar separate vertically before the outer branches fan out.
    static func spread(_ progress: Double) -> Double {
        progress - 0.4 * progress * (1 - progress)
    }
}
