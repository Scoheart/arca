import AppKit
import SwiftUI
@testable import GatewayCore
@testable import GatewayMac
import Foundation
import Testing

// Guard the view declarations as SwiftUI does not expose its Menu children to unit tests.
private func viewSource(_ name: String) throws -> String {
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent()
    return try String(contentsOf: root.appending(path: "Sources/GatewayMac/Views/\(name).swift"), encoding: .utf8)
}

@Test func detailCommandsRemainDirectlyAvailable() throws {
    let detail = try viewSource("AgentDetail")
    #expect(!detail.contains("Menu {"))
    for title in ["Open in Remote", "Launch…", "Instructions…", "Apply Skills…", "Set as current model", "Unassign"] {
        #expect(detail.contains("\"\(title)\""))
    }
    #expect(detail.contains(".confirmationDialog("))
}

@Test func capabilityMenusOnlySelectOptions() throws {
    let library = try viewSource("LibraryView")
    for menu in library.components(separatedBy: "Menu {").dropFirst() {
        let options = try #require(menu.components(separatedBy: "} label:").first)
        #expect(!options.contains("composerCategory ="))
        #expect(!options.contains("openRegistryBrowser("))
        #expect(!options.contains("manageProviders ="))
    }
}

@Test func finderPinAvailableWithoutHover() throws {
    let finder = try viewSource("AgentFinder")
    #expect(!finder.contains(".allowsHitTesting(showPin)"))
    #expect(finder.contains("Button(pinLabel, systemImage:"))
}

@Test func remoteHeaderExposesLocalNameActions() throws {
    let source = try viewSource("RemoteView")
    let header = try #require(source.components(separatedBy: "private func hostHeader").last?
        .components(separatedBy: "private func pairingCard").first)
    #expect(header.contains("beginRename(host)"))
    #expect(header.contains("Restore Default Name"))
    #expect(header.contains("localName(for:"))
}

@MainActor
@Test(arguments: [CGSize(width: 900, height: 600), CGSize(width: 1200, height: 820)])
func capabilityActionsFitAlongsideSearchAndFilters(size: CGSize) {
    let suite = "AgentGateway.CapabilityActions.\(UUID().uuidString)"
    let defaults = UserDefaults(suiteName: suite)!
    defer { defaults.removePersistentDomain(forName: suite) }
    let store = LibraryStore(defaults: defaults)
    for category in [AssetCategory.models, .mcp, .skills] {
        store.library.category = category
        let host = NSHostingView(rootView: LibraryView(store: store))
        host.frame = CGRect(origin: .zero, size: size)
        host.layoutSubtreeIfNeeded()
        #expect(host.fittingSize.width <= size.width + 0.5)
        #expect(host.fittingSize.height <= size.height + 0.5)
    }
}

@Test func inlineActionsKeepTitlesBeforeFallingBackToSymbols() throws {
    let controls = try viewSource("GlassControls")
    let actions = try #require(controls.components(separatedBy: "struct InlineActions").last)
    let full = try #require(actions.range(of: ".labelStyle(.titleAndIcon)"))
    let text = try #require(actions.range(of: ".labelStyle(.titleOnly)"))
    let icons = try #require(actions.range(of: ".labelStyle(.iconOnly)"))
    #expect(full.upperBound < text.lowerBound && text.upperBound < icons.lowerBound)
}
