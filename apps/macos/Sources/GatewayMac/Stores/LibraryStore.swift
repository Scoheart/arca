import GatewayCore
import SwiftUI

func gatewayWriteMessage(_ action: String, _ outcome: WriteOutcome) -> String {
    switch outcome.disposition {
    case .applied: "\(action) saved."
    case .pending: "Pending: \(outcome.detail ?? "\(action) is saved but has not been projected.")"
    case .noOp: "No change: \(action) was already set."
    case .unsupported: "Not applied: \(outcome.detail ?? "This native target is unsupported.")"
    case .failed: "Failed: \(outcome.detail ?? "The native target could not be updated.")"
    }
}

private struct TransferJSON: @unchecked Sendable {
    let value: [String: Any]
}

enum Route: Hashable {
    case agents, library, remote, detail

    var title: String {
        switch self {
        case .agents: "Agents"
        case .library: "Capabilities"
        case .remote: "Remote"
        case .detail: "Agent Details"
        }
    }
}

@MainActor @Observable final class LibraryStore {
    var plugins = [NativePlugin]()
    var pluginErrors = [PluginHost: String]()
    var pluginMessage: String?
    var pluginManager: PluginManager { PluginManager(home: reader.home, workspace: reader.data) }
    var snapshot = Workspace()
    var current = ""
    var expanded = false
    var route = Route.agents {
        didSet {
            if oldValue == .library && route != .library { library.selectedID = nil }
            if oldValue == .remote && route != .remote { remote.leave() }
        }
    }
    var library = LibraryBrowser()
    var remote = RemoteStore()
    var detailOrigin = Route.agents
    var detailCategory = AssetCategory.models
    var finding = false
    var problem: String?
    var busy = false
    var writing = false
    var operationMessage: String?
    var pins = [String]()
    var providerChoices = [ProviderSummary]()
    let reader = WorkspaceReader.local()
    let gateway = GatewayWorkspaceStore()
    var providerManager: ProviderManager { ProviderManager(workspace: gateway) }
    let marks = MarkCache()
    let assetArt = LibraryArt()
    var selection: Agent? { snapshot.agents.first { $0.id == current } }
    var ordered = [Agent]()
    private let defaults: UserDefaults

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    func selectHandSlot(_ slot: Int) {
        guard !ordered.isEmpty else { return }
        let id = ordered[HandTravel.wrapped(slot, count: ordered.count)].id
        if id != current { select(id) }
    }

    func refresh() async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        let manager = pluginManager
        (plugins, pluginErrors) = await Task.detached(priority: .utility) {
            var items = [NativePlugin]()
            var failures = [PluginHost: String]()
            for host in PluginHost.allCases {
                do { items += try manager.list(host) }
                catch { failures[host] = error.localizedDescription }
            }
            return (items, failures)
        }.value
        let source = reader, gateway = gateway
        do {
            let (data, providers) = try await Task.detached(priority: .userInitiated) {
                (try source.read(), try gateway.providers())
            }.value
            snapshot = data
            providerChoices = providers
            pins = (defaults.stringArray(forKey: "pins") ?? data.pinned).filter { id in data.agents.contains { $0.id == id } }
            sortHand()
            let requested = current.isEmpty ? defaults.string(forKey: "selection") ?? "claude-code" : current
            current = ordered.first { $0.id == requested }?.id ?? ordered.first?.id ?? ""
            problem = nil
        } catch {
            problem = error.localizedDescription
        }
    }
    func sortHand() {
        let ids = pins
        let base = snapshot.agents.sorted { (ids.firstIndex(of: $0.id) ?? 1000) < (ids.firstIndex(of: $1.id) ?? 1000) }
        var remaining = Array(base.dropFirst(ids.count))
        var result = Array(base.prefix(ids.count))
        while !remaining.isEmpty {
            let recent = Set(result.suffix(4).map(\.logo))
            let index = remaining.firstIndex { !recent.contains($0.logo) } ?? 0
            result.append(remaining.remove(at: index))
        }
        ordered = result
    }
    func select(_ id: String) {
        current = id
        defaults.set(id, forKey: "selection")
    }
    func pin(_ id: String) {
        if pins.contains(id) { pins.removeAll { $0 == id } } else { pins.append(id) }
        savePins()
    }
    func move(_ id: String, before target: String) {
        guard id != target, pins.contains(id), pins.contains(target) else { return }
        pins.removeAll { $0 == id }
        pins.insert(id, at: pins.firstIndex(of: target) ?? pins.count)
        savePins()
    }
    private func savePins() {
        defaults.set(pins, forKey: "pins")
        sortHand()
    }
    func open(_ id: String, _ category: AssetCategory = .models) {
        if route != .detail { detailOrigin = route }
        select(id)
        detailCategory = selection?.availableCategory(category) ?? .models
        route = .detail
    }
    func openRemote(for agentID: String) async {
        guard let agent = snapshot.agents.first(where: { $0.id == agentID }) else { return }
        let previouslySelectedHostID = remote.selectedID
        await remote.refresh()
        guard let hostID = RemoteAgentResolver.remoteHostID(forAgentID: agentID, hosts: remote.hosts,
                                                            selectedHostID: previouslySelectedHostID) else {
            problem = "No unique Remote profile maps to \(agent.name). Choose a matching profile in Remote first."
            return
        }
        await remote.select(hostID)
        problem = nil
        route = .remote
    }
    func addToAgent(_ id: String, category: AssetCategory, key: String, record: [String: Any],
                    skillFolder: URL? = nil, newProvider: RegistryProvider? = nil) async -> WriteOutcome? {
        let gateway = gateway, payload = TransferJSON(value: record)
        let result = await performWrite("Add to Agent") {
            try gateway.addToAgent(id, category: category, key: key, record: payload.value, skillFolder: skillFolder, newProvider: newProvider)
        }
        if result?.disposition == .failed { await refresh() }
        return result
    }

    func createAsset(category: AssetCategory, key: String, record: [String: Any], newProvider: RegistryProvider? = nil) async -> WriteOutcome? {
        let gateway = gateway, payload = TransferJSON(value: record)
        return await performWrite("Create capability") { try gateway.createAsset(category: category, key: key, record: payload.value, newProvider: newProvider) }
    }

    func providerDetails(_ id: String) async throws -> ProviderDetails {
        let manager = providerManager
        return try await Task.detached { try manager.details(id: id) }.value
    }

    func providerRevision() async throws -> String {
        let gateway = gateway
        return try await Task.detached { try gateway.revision(of: "assets/models/registry.json") }.value
    }

    func saveProvider(id: String, name: String, provider: String, endpoint: ProviderEndpoint,
                      credential: String?, existing: Bool, expectedRevision: String?) async -> WriteOutcome? {
        let manager = providerManager
        return await performWrite(existing ? "Update provider" : "Create provider") {
            if existing {
                return try manager.update(id: id, name: name, provider: provider, endpoint: endpoint,
                                          credential: credential, expectedRevision: expectedRevision)
            }
            return try manager.create(id: id, name: name, provider: provider, endpoint: endpoint, credential: credential)
        }
    }

    func removeProvider(_ id: String, expectedRevision: String) async -> WriteOutcome? {
        let manager = providerManager
        return await performWrite("Remove provider") { try manager.remove(id: id, expectedRevision: expectedRevision) }
    }

    func assetRevision(_ asset: Asset) async throws -> String {
        guard let path = registryPath(for: asset.category) else {
            throw GatewayWorkspaceError.unsupportedAssetCategory
        }
        let gateway = gateway
        return try await Task.detached { try gateway.revision(of: path) }.value
    }

    func updateAsset(_ asset: Asset, fields: [String: Any], expectedRevision: String) async -> WriteOutcome? {
        guard registryPath(for: asset.category) != nil else {
            operationMessage = "Not applied: this asset category cannot be edited here."
            return nil
        }
        let gateway = gateway, payload = TransferJSON(value: fields), category = asset.category, key = asset.key
        return await performWrite("Update capability") {
            try gateway.updateAsset(category: category, key: key, fields: payload.value, expectedRevision: expectedRevision)
        }
    }

    func removeAsset(_ asset: Asset, expectedRevision: String) async -> WriteOutcome? {
        guard registryPath(for: asset.category) != nil else {
            operationMessage = "Not applied: this asset category cannot be removed here."
            return nil
        }
        let gateway = gateway, category = asset.category, key = asset.key
        return await performWrite("Remove capability") {
            try gateway.removeAsset(category: category, key: key, expectedRevision: expectedRevision)
        }
    }

    func setAssignment(asset: Asset, agentID: String, assigned: Bool) async -> WriteOutcome? {
        let gateway = gateway, id = asset.id
        return await performWrite(assigned ? "Assign capability" : "Unassign capability") {
            try gateway.setAssignment(assetID: id, agentID: agentID, assigned: assigned)
        }
    }

    func setConsumption(asset: Asset, agentID: String, enabled: Bool) async -> WriteOutcome? {
        let gateway = gateway, id = asset.id
        return await performWrite(enabled ? "Enable capability" : "Disable capability") {
            try gateway.setConsumption(assetID: id, agentID: agentID, enabled: enabled)
        }
    }

    func setCurrentModel(asset: Asset, agentID: String) async -> WriteOutcome? {
        guard asset.category == .models else { return nil }
        let gateway = gateway, modelID = asset.key
        return await performWrite("Set current model") { try gateway.setCurrentModel(modelID: modelID, agentID: agentID) }
    }

    func projectNativeTarget(agentID: String, capability: AssetCategory) async -> [WriteOutcome]? {
        guard !writing else { return nil }
        writing = true
        defer { writing = false }
        do {
            let gateway = gateway
            let outcomes = try await Task.detached(priority: .userInitiated) {
                try gateway.projectNativeTarget(agentID: agentID, capability: capability)
            }.value
            operationMessage = outcomes.map { "\($0.disposition.rawValue): \($0.target)" }.joined(separator: " · ")
            await refresh()
            return outcomes
        } catch {
            operationMessage = "Not applied: \(error.localizedDescription)"
            return nil
        }
    }

    func importSkill(from source: URL, id: String) async -> WriteOutcome? {
        let gateway = gateway
        return await performWrite("Import Skill") { try gateway.importSkill(from: source, id: id) }
    }

    private func performWrite(_ action: String, operation: @escaping @Sendable () throws -> WriteOutcome) async -> WriteOutcome? {
        guard !writing else { return nil }
        writing = true
        defer { writing = false }
        do {
            let outcome = try await Task.detached(priority: .userInitiated, operation: operation).value
            operationMessage = gatewayWriteMessage(action, outcome)
            if outcome.disposition == .applied || outcome.disposition == .pending { await refresh() }
            return outcome
        } catch {
            operationMessage = "Not applied: \(error.localizedDescription)"
            return nil
        }
    }

    private func registryPath(for category: AssetCategory) -> String? {
        switch category {
        case .models: "assets/models/registry.json"
        case .mcp: "assets/mcps/catalog.json"
        case .skills: "assets/skills/catalog.json"
        default: nil
        }
    }
}
