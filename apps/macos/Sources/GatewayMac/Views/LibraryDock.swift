import GatewayCore
import SwiftUI

typealias LibraryDockLayout = GlassTabLayout<AssetCategory>

extension GlassTabLayout where Item == AssetCategory {
    init(availableWidth: CGFloat) {
        let padding: CGFloat = 4
        let items = AssetCategory.allCases
        let usable = max(0, min(776, availableWidth - 44) - 2 * padding)
        self.init(items: items, tabWidth: usable / CGFloat(items.count), tabHeight: 34, padding: padding)
    }

    var bottomMargin: CGFloat { 18 }
    var bottomInset: CGFloat { tabHeight + 2 * padding + bottomMargin + 12 }
}

/// A package owns capabilities and has its own lifecycle. It cannot be
/// assigned, projected or deleted with the asset registry commands.
enum CapabilityTab: Hashable {
    case asset(AssetCategory), plugins

    var title: String {
        switch self { case .asset(let kind): kind.title; case .plugins: "Plugins" }
    }

    static func layout(_ base: LibraryDockLayout, plugins: Bool) -> GlassTabLayout<Self> {
        var tabs = base.items.map(Self.asset)
        var width = base.tabWidth
        if plugins {
            let index = tabs.firstIndex(of: .asset(.skills)).map { $0 + 1 } ?? tabs.endIndex
            tabs.insert(.plugins, at: index)
            width = min(max(106, width), (836 - 2 * base.padding) / CGFloat(tabs.count))
        }
        return GlassTabLayout(items: tabs, tabWidth: width, tabHeight: base.tabHeight, padding: base.padding)
    }
}

struct LibraryDock: View {
    @Binding var selection: AssetCategory
    let counts: [AssetCategory: Int]
    let layout: LibraryDockLayout

    @Binding var showingPlugins: Bool
    let pluginCount: Int?

    private func count(_ item: CapabilityTab) -> Int {
        switch item {
        case .plugins: pluginCount ?? 0
        case .asset(let kind): counts[kind, default: 0]
        }
    }

    var body: some View {
        let tabs = CapabilityTab.layout(layout, plugins: pluginCount != nil)
        GlassTabStrip(
            layout: tabs, selection: showingPlugins && pluginCount != nil ? .plugins : .asset(selection),
            select: { tab in
                showingPlugins = tab == .plugins
                if case .asset(let kind) = tab, selection != kind { selection = kind }
            },
            accessibilityTitle: { "\($0.title), \(count($0)) items" },
            hint: { "\($0.title) · \(count($0))" }
        ) { tab, active in
            HStack(spacing: 5) {
                switch tab {
                case .plugins:
                    Image(systemName: "puzzlepiece.extension.fill")
                        .foregroundStyle(active ? Color.mint : .secondary)
                case .asset(let kind):
                    ResourceMark(kind: kind, size: 16).foregroundStyle(active ? kind.ink : .secondary)
                }
                Text(tab.title)
                    .font(.system(size: 12, weight: active ? .semibold : .medium))
                    .tracking(-0.2)
                    .lineLimit(1).minimumScaleFactor(0.88)
            }
        }
        .accessibilityLabel("Capability categories")
        .padding(.bottom, layout.bottomMargin)
        .frame(maxWidth: .infinity, minHeight: layout.bottomInset, alignment: .bottom)
    }
}
