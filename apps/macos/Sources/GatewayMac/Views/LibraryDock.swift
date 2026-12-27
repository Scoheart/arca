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

struct LibraryDock: View {
    @Binding var selection: AssetCategory
    let counts: [AssetCategory: Int]
    let layout: LibraryDockLayout

    var body: some View {
        GlassTabStrip(
            layout: layout, selection: selection,
            select: { if selection != $0 { selection = $0 } },
            accessibilityTitle: { "\($0.title), \(counts[$0, default: 0]) items" },
            hint: { "\($0.title) · \(counts[$0, default: 0])" }
        ) { kind, active in
            HStack(spacing: 6) {
                ResourceMark(kind: kind, size: 16)
                Text(kind.title)
                    .font(.system(size: 12, weight: active ? .semibold : .medium))
                    .tracking(-0.2)
                    .lineLimit(1)
            }
        }
        .accessibilityLabel("Capability categories")
        .padding(.bottom, layout.bottomMargin)
        .frame(maxWidth: .infinity, minHeight: layout.bottomInset, alignment: .bottom)
        .background {
            LinearGradient(colors: [.clear, .white.opacity(0.45), .white.opacity(0.96)],
                           startPoint: .top, endPoint: .bottom)
                .allowsHitTesting(false)
        }
    }
}
