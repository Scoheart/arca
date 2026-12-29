import Foundation
import Testing
@testable import GatewayMac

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
}
