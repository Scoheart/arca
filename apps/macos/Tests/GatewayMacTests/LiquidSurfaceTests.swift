import Foundation
import Testing
@testable import GatewayMac
@testable import GatewayCore

struct LiquidSurfaceTests {
    private let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent().appending(path: "Sources/GatewayMac")

    @Test func routesAndSheetsRetainNativeGlass() throws {
        let app = try String(contentsOf: root.appending(path: "App/GatewayMacApp.swift"), encoding: .utf8)
        #expect(!app.contains("Color.white.ignoresSafeArea()"))
        for name in ["AgentHand", "AgentFinder", "AgentDetail", "ConfigurationBar", "AgentActionsSheets",
                     "LibraryItem", "LibraryView", "RegistryBrowserSheet", "ProviderManagementSheet",
                     "AssetManagementSheets", "RemoteView", "RemoteModelBindingSheet", "RuntimePanel",
                     "RuntimeActivity", "GatewaySettingsView"] {
            let source = try String(contentsOf: root.appending(path: "Views/\(name).swift"), encoding: .utf8)
            #expect(source.contains(".liquid") || source.contains("LiquidSurface"), "Missing material in \(name)")
            #expect(!source.contains(".borderedProminent"), "Unstyled primary control in \(name)")
        }
    }

    @Test func sheetActionsShareEnabledTreatment() throws {
        for name in ["AgentActionsSheets", "AssetManagementSheets", "ProviderManagementSheet"] {
            let source = try String(contentsOf: root.appending(path: "Views/\(name).swift"), encoding: .utf8)
            #expect(source.contains(".buttonStyle(LiquidPrimaryStyle())"), "Missing enabled treatment in \(name)")
        }
    }

    @Test func keepGlassGroupsAwayFromEditableContent() throws {
        // A shared glass group can composite background material over native field text.
        for name in ["AssetManagementSheets", "GatewaySettingsView"] {
            let source = try String(contentsOf: root.appending(path: "Views/\(name).swift"), encoding: .utf8)
            #expect(!source.contains(".liquidGroup()"))
        }
    }

    @Test func glassSupportsReducedTransparency() throws {
        let source = try String(contentsOf: root.appending(path: "Views/GlassControls.swift"), encoding: .utf8)
        #expect(source.contains("accessibilityReduceTransparency"))
        #expect(source.contains("GlassEffectContainer"))
    }

    @Test func startupSourceAndDefaultAreIndependent() throws {
        let root = URL(filePath: "/private/tmp").appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        try FileManager.default.createDirectory(at: root.appending(path: "agents"), withIntermediateDirectories: true)
        try Data().write(to: root.appending(path: "agents/demo.png"))
        try Data(#"{"demo":{"name":"Demo","startup_agents":{"config_file":"~/config.toml","config_format":"toml","config_key":"agent.name","global_dir":"~/profiles","builtins":[{"id":"main","is_default":true}]}}}"#.utf8)
            .write(to: root.appending(path: "agents.json"))
        try FileManager.default.createDirectory(at: root.appending(path: "profiles"), withIntermediateDirectories: true)
        try Data("profile".utf8).write(to: root.appending(path: "profiles/work.md"))
        let reader = WorkspaceReader(home: root, data: root, resources: root)
        let original = try reader.read().links(for: "demo", in: .startup)
        #expect(original.first(where: \.current)?.title == "main")
        try Data("[agent]\nname = \"work\" # local\n".utf8).write(to: root.appending(path: "config.toml"))
        let links = try reader.read().links(for: "demo", in: .startup)
        #expect(links.filter(\.current).map(\.title) == ["work"])
        #expect(links.first { $0.title == "main" }?.observedEnabled == nil)
        #expect(links.first { $0.title == "work" }?.observedEnabled == true)
    }

    @Test func defaultStartupAgentIsExplicitEvenWhenExternal() throws {
        let detail = try String(contentsOf: root.appending(path: "Views/AgentDetail.swift"), encoding: .utf8)
        #expect(detail.contains("category == .startup && entry.current"))
        #expect(detail.contains("Label(\"Default\""))
    }

    @Test func glassListFollowsViewportNotScrollingContent() throws {
        let controls = try String(contentsOf: root.appending(path: "Views/GlassControls.swift"), encoding: .utf8)
        #expect(controls.contains(".onScrollGeometryChange"))
        #expect(controls.contains(".scrollBounceBehavior(.basedOnSize)"))
        for name in ["AgentDetail", "LibraryView"] {
            let view = try String(contentsOf: root.appending(path: "Views/\(name).swift"), encoding: .utf8)
            let list = try #require(view.components(separatedBy: "LazyVStack(spacing: 0) {").dropFirst().first)
            let viewport = list.components(separatedBy: ".liquidListViewport")
            #expect(viewport.count > 1, "Missing stationary glass around \(name)")
            #expect(!viewport[0].contains(".liquidSurface(18)"), "Glass shadow would clip inside \(name)")
        }
    }
}
