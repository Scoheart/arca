import ArcaCore
import SwiftUI

enum Route: Hashable {
    case agents, library, detail

    var title: String {
        switch self {
        case .agents: "Agents"
        case .library: "Capabilities"
        case .detail: "Agent Details"
        }
    }
}

@MainActor @Observable final class LibraryStore {
    var snapshot = Workspace()
    var current = ""
    var expanded = false
    var route = Route.agents {
        didSet {
            if oldValue == .library && route != .library { library.selectedID = nil }
        }
    }
    var library = LibraryBrowser()
    var detailOrigin = Route.agents
    var detailCategory = AssetCategory.models
    var finding = false
    var problem: String?
    var busy = false
    var pins = [String]()
    let reader = WorkspaceReader.local()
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
        let source = reader
        do {
            let data = try await Task.detached(priority: .userInitiated) { try source.read() }.value
            snapshot = data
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
}
