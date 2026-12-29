import AppKit
import SwiftUI
import Testing
@testable import GatewayCore
@testable import GatewayMac

@MainActor struct ContextControlTests {
    private func agent(_ categories: [AssetCategory], skills: Bool = true) -> Agent {
        Agent(id: "demo", name: "Demo Terminal", kind: "CLI", logo: "fixture",
              custom: false, categories: categories, version: nil, installed: true, hasSkillTarget: skills)
    }

    @Test func controlsFollowIntent() throws {
        let views = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().appending(path: "Sources/GatewayMac/Views")
        for (name, token) in [("AgentHand", ".accessibilityRepresentation"),
                              ("LibraryInspector", ".toggleStyle(.checkbox)"),
                              ("AgentDetail", "store.setConsumption("),
                              ("RemoteView", ".toggleStyle(.switch)"),
                              ("GatewaySettingsView", ".pickerStyle(.segmented)"),
                              ("LibraryView", "category.addTitle")] {
            let code = try String(contentsOf: views.appending(path: name + ".swift"), encoding: .utf8)
            let found = code.contains(token)
            #expect(found, "Missing contextual control in \(name)")
        }
    }

    @Test func disabledIsStillAssigned() throws {
        let root = URL(filePath: "/private/tmp").appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let resources = root.appending(path: "resources")
        try FileManager.default.createDirectory(at: resources.appending(path: "agents"), withIntermediateDirectories: true)
        try Data(#"{"demo":{"name":"Demo","skills":{"target_id":"demo"}}}"#.utf8).write(to: resources.appending(path: "agents.json"))
        try Data().write(to: resources.appending(path: "agents/demo.png"))
        let store = GatewayWorkspaceStore(root: root.appending(path: "workspace"), resources: resources, home: root)
        _ = try store.addToAgent("demo", category: .mcp, key: "sample::stdio", record: ["name":"sample","config":["command":"test"]])
        for value in [false, true] {
            let result = try store.setConsumption(assetID: "mcp:sample::stdio", agentID: "demo", enabled: value)
            #expect(result.disposition == .pending)
            let links = try store.read().links(for: "demo", in: .mcp)
            #expect(links.count == 1 && links.first?.enabled == value && links.first?.pending == true)
        }
    }
}

extension ContextControlTests {
    @Test func consumptionScope() {
        let all = agent(AssetCategory.allCases)
        for kind in AssetCategory.allCases {
            var item = Asset(key: "a", title: "Sample", detail: "", category: kind)
            item.source = .central
            #expect(!item.canToggleConsumption(for: all))
            item.connections[all.id] = false
            #expect(item.canToggleConsumption(for: all) == [.models, .skills, .mcp].contains(kind))
            #expect(!item.canToggleConsumption(for: agent([])))
            if kind == .skills { #expect(!item.canToggleConsumption(for: agent([.skills], skills: false))) }
            if kind == .models {
                item.active.insert(all.id)
                #expect(!item.canToggleConsumption(for: all))
                item.active.removeAll()
            }
            item.externalAgents.insert(all.id)
            #expect(!item.canToggleConsumption(for: all))
            item.externalAgents.removeAll()
            item.source = .native
            #expect(!item.canToggleConsumption(for: all))
        }
    }

    @Test func remoteSwitchRequestsConfirmationOnly() {
        func host(_ enabled: Bool, available: Bool = true) -> RemoteJSON {
            .object(["id": .string("test"), "enabled": .bool(enabled), "available": .bool(available)])
        }
        let off = RemoteAccessControl(host: host(false), exclusive: false, busy: false)
        #expect(off.request(true)?.id == "enable:test")
        #expect(off.request(false) == nil && !off.enabled)
        #expect(RemoteAccessControl(host: host(true, available: false), exclusive: false, busy: false).request(false)?.id == "disable:test")
        #expect(RemoteAccessControl(host: host(false, available: false), exclusive: false, busy: false).request(true) == nil)
        #expect(RemoteAccessControl(host: host(true), exclusive: true, busy: false).request(false) == nil)
        #expect(RemoteAccessControl(host: host(true), exclusive: false, busy: true).request(false) == nil)
        #expect(RemoteAccessControl(host: .object(["available": .bool(true)]), exclusive: false, busy: false).request(true) == nil)
    }

    @Test func categorySpecificCreation() {
        for category in AssetCategory.allCases {
            let plan = LibraryCreation(category: category, agents: [agent([.hooks, .startup])])
            #expect(plan.needsAgent == [.subagents, .hooks, .startup].contains(category))
            #expect(plan.targets.map(\.id) == ([.hooks, .startup].contains(category) ? ["demo"] : []))
            #expect(plan.available == (category != .subagents))
        }
    }

    @Test func desktopLayoutsFit() throws {
        let suite = "context-test-" + UUID().uuidString
        let defaults = try #require(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = LibraryStore(defaults: defaults)
        let target = agent(AssetCategory.allCases)
        store.snapshot.agents = [target]
        store.ordered = [target]
        let remote = RemoteStore(defaults: defaults)
        store.remote = remote
        remote.snapshot = .object(["agents": .array([.object(["id": .string("test"), "name": .string(String(repeating: "A", count: 80)),
                                                              "enabled": .bool(true), "available": .bool(true)])])])
        remote.selectedID = "test"
        let size = CGSize(width: 900, height: 600)
        func measure<V: View>(_ view: V) {
            let host = NSHostingView(rootView: view)
            host.frame = CGRect(origin: .zero, size: size)
            host.layoutSubtreeIfNeeded()
            #expect(host.fittingSize.width <= size.width + 0.5, "\(V.self) \(store.library.category) measured \(host.fittingSize)")
            #expect(host.fittingSize.height <= size.height + 0.5)
        }
        measure(RemoteView(store: store))
        for category in AssetCategory.allCases {
            store.library.category = category
            measure(LibraryView(store: store))
        }
    }
}

extension ContextControlTests {
    @Test func handNavigationIsBounded() {
        #expect(DeckPosition.slot(at: -5, width: 230, count: 116) == 0)
        #expect(DeckPosition.slot(at: 100, width: 230, count: 116) == 50)
        #expect(DeckPosition.slot(at: 250, width: 230, count: 116) == 115)
        #expect(DeckPosition.slot(at: 100, width: 230, count: 0) == nil)
        #expect(DeckPosition.slot(at: 100, width: 0, count: 1) == nil)
    }

    @Test func contextualSheetsStayOnTheirCategory() throws {
        let views = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().appending(path: "Sources/GatewayMac/Views")
        let form = try String(contentsOf: views.appending(path: "AssetManagementSheets.swift"), encoding: .utf8)
        let offersWrongCategories = form.contains("Picker(\"Category\"")
        #expect(!offersWrongCategories)
        let binding = try String(contentsOf: views.appending(path: "RemoteModelBindingSheet.swift"), encoding: .utf8)
        let opensModels = binding.contains("store.library.category = .models")
        #expect(opensModels)
    }
}

extension ContextControlTests {
    @Test func libraryReservesSpaceForSelectionAndDock() throws {
        let views = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().appending(path: "Sources/GatewayMac/Views")
        let library = try String(contentsOf: views.appending(path: "LibraryView.swift"), encoding: .utf8)
        // macOS uses the anchor view’s edge. Expand toward the interior of the window.
        let sidebarAnchor = library.contains("arrowEdge: .leading")
        let dockOverContent = library.contains(".safeAreaInset(edge: .bottom")
        let carriesTarget = library.contains("target: selection.target")
        #expect(sidebarAnchor)
        #expect(!dockOverContent)
        #expect(carriesTarget)
    }
}
