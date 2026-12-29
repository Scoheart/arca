import AppKit
import SwiftUI
import Testing
@testable import GatewayCore
@testable import GatewayMac

@MainActor struct ComposerLayoutTests {
    @Test func sheetsUseAvailableWidthAndFitSmallWindow() throws {
        let suite = "composer-test-" + UUID().uuidString
        let defaults = try #require(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = LibraryStore(defaults: defaults)
        let agent = Agent(id: "grok-build", name: "Grok Build", kind: "CLI", logo: "grok-build",
                          custom: false, categories: AssetCategory.allCases, version: nil, installed: true)
        for category in AssetCategory.allCases {
            let view = AssetComposerSheet(store: store, category: category, target: agent)
            let host = NSHostingController(rootView: view)
            let size = host.sizeThatFits(in: CGSize(width: 900, height: 600))
            #expect((500...570).contains(size.width), "Unexpected width for \(category): \(size)")
            #expect(size.height <= 520, "Footer offscreen for \(category): \(size)")
        }
    }
}

extension ComposerLayoutTests {
    @Test func libraryTransportSwitchAndRegistryHintsFit() throws {
        let suite = "composer-test-" + UUID().uuidString
        let defaults = try #require(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = LibraryStore(defaults: defaults)
        func measure(_ json: String) -> CGSize {
            let recipe = MCPRecipe(id: "docs", name: "docs", summary: "Docs", tags: [],
                                   rawJSON: Data(json.utf8), variables: [], source: "ai-registry")
            let view = AssetComposerSheet(store: store, category: .mcp, registryRecipe: recipe)
            return NSHostingController(rootView: view).sizeThatFits(in: CGSize(width: 900, height: 600))
        }
        let command = measure("{}")
        let http = measure(#"{"server":{"remotes":[{"url":"https://example.com/mcp"}]}}"#)
        #expect(command.width == http.width)
        #expect(command.height <= 520)
        #expect(http.height < command.height)
    }
}
