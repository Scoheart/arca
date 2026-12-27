import AppKit
import GatewayCore
import Testing
@testable import GatewayMac

@Test func agentDetailGlassTabsPreserveAgentCategoryOrderAndCompactSpacing() {
    let items: [AssetCategory] = [.skills, .models, .startup, .mcp]
    let layout = GlassTabLayout<AssetCategory>.detail(items: items, availableWidth: 900)

    #expect(layout.items == items)
    #expect(layout.tabHeight >= 30)
    #expect(layout.tabHeight + 2 * layout.padding <= 42)
    #expect(layout.width < 900)
    for (index, item) in items.enumerated() {
        #expect(layout.offset(for: item) == CGFloat(index) * layout.tabWidth)
    }
}

@Test func agentDetailGlassTabsShareDockHeightAndBottomSpacing() {
    let detail = GlassTabLayout<AssetCategory>.detail(items: [.models, .mcp, .skills], availableWidth: 900)
    let capabilities = LibraryDockLayout(availableWidth: 900)

    #expect(detail.tabHeight == capabilities.tabHeight)
    #expect(detail.padding == capabilities.padding)
    #expect(detail.bottomMargin == 18)
}

@Test func agentDetailConnectionCountsIncludeDisabledAssignedAssetsOnly() {
    let counts = agentDetailConnectionCounts(
        categories: [.models, .mcp, .skills],
        connections: [(.models, false), (.models, true), (.mcp, nil), (.skills, false)]
    )

    #expect(counts == [.models: 2, .mcp: 0, .skills: 1])
}

@Test func agentDetailGlassTabsFitSixCategoriesAtNineHundredPoints() {
    let items: [AssetCategory] = [.models, .mcp, .skills, .subagents, .hooks, .startup]
    let layout = GlassTabLayout<AssetCategory>.detail(items: items, availableWidth: 900)

    #expect(layout.items == items)
    #expect(layout.width <= 900 - 2 * 32)
    let font = NSFont.systemFont(ofSize: 12, weight: .semibold)
    for item in items {
        let text = (item.title as NSString).size(withAttributes: [.font: font])
        #expect(text.width + 16 + 6 + 16 <= layout.tabWidth)
    }
}

@Test func agentDetailGlassTabsKeepThreeCategoriesCompact() {
    let items: [AssetCategory] = [.models, .mcp, .skills]
    let layout = GlassTabLayout<AssetCategory>.detail(items: items, availableWidth: 900)

    #expect(layout.items == items)
    #expect(layout.width <= 400)
}

@Test func agentDetailGlassSelectionUsesTheSelectedItemsCenter() {
    let items: [AssetCategory] = [.models, .mcp, .skills, .subagents, .hooks, .startup]
    let layout = GlassTabLayout<AssetCategory>.detail(items: items, availableWidth: 900)

    for selection in items {
        let index = items.firstIndex(of: selection)!
        #expect(layout.offset(for: selection) == CGFloat(index) * layout.tabWidth)
    }
    #expect(layout.offset(for: .startup) > layout.offset(for: .models))
}
