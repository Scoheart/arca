import AppKit
import ArcaCore
import Testing
@testable import ArcaMac

@Test(arguments: [CGSize(width: 900, height: 600), CGSize(width: 1200, height: 820)])
func libraryDockFitsEveryLabelAndKeepsTheLensOnItsTab(window: CGSize) {
    let dock = LibraryDockLayout(availableWidth: window.width)
    let categories = AssetCategory.allCases
    #expect(categories == [.models, .mcp, .skills, .subagents, .hooks, .startup])
    #expect(dock.width <= window.width - 44)
    #expect(dock.tabHeight >= 32)
    #expect(dock.tabHeight + 2 * dock.padding <= 44)
    let font = NSFont.systemFont(ofSize: 12, weight: .semibold)
    for (index, category) in categories.enumerated() {
        let text = (category.title as NSString).size(withAttributes: [.font: font])
        #expect(text.width + 16 + 6 + 16 <= dock.tabWidth)
        let center = dock.offset(for: category) + dock.tabWidth / 2
        let expected = Double(index * 2 + 1) / Double(categories.count * 2)
        #expect(abs(center / (dock.width - 2 * dock.padding) - expected) < 0.001)
    }
}

@Test func libraryDockLeavesRoomBelowBothScrollViews() {
    let dock = LibraryDockLayout(availableWidth: 900)
    #expect(dock.bottomInset >= dock.tabHeight + 2 * dock.padding + dock.bottomMargin + 8)
    #expect(dock.bottomInset <= 76)
}


@Test func workspaceGlassTabsKeepTheLensCenteredAndFitTheLongerTitle() {
    let tabs = GlassTabLayout<Route>.workspace
    #expect(tabs.items == [.agents, .library])
    #expect(tabs.tabHeight + 2 * tabs.padding <= 38)
    let font = NSFont.systemFont(ofSize: 13, weight: .semibold)
    for (index, route) in tabs.items.enumerated() {
        let text = (route.title as NSString).size(withAttributes: [.font: font])
        #expect(text.width + 24 <= tabs.tabWidth)
        let center = tabs.offset(for: route) + tabs.tabWidth / 2
        #expect(center == (tabs.width - 2 * tabs.padding) * (index == 0 ? 0.25 : 0.75))
    }
}

@MainActor
@Test func returningToCapabilitiesDoesNotReopenPreviousInspector() {
    let store = LibraryStore()
    store.route = .library
    store.library.selectedID = "models:a"
    store.library.query = "kept"
    store.route = .agents
    store.route = .library
    #expect(store.library.selectedID == nil)
    #expect(store.library.query == "kept")
}
