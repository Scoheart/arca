import SwiftUI

struct GlassTabLayout<Item: Hashable> {
    let items: [Item]
    let tabWidth, tabHeight, padding: CGFloat

    var width: CGFloat { tabWidth * CGFloat(items.count) + 2 * padding }

    func offset(for item: Item) -> CGFloat {
        CGFloat(items.firstIndex(of: item) ?? 0) * tabWidth
    }
}

/// A single glass surface and a persistent lens, so a second selection
/// redirects the in-flight spring without creating another highlight.
struct GlassTabStrip<Item: Hashable, Label: View>: View {
    let layout: GlassTabLayout<Item>
    let selection: Item
    let select: (Item) -> Void
    let accessibilityTitle: (Item) -> String
    let hint: (Item) -> String
    @ViewBuilder var label: (Item, Bool) -> Label

    @State private var hovered: Item?
    @FocusState private var focused: Item?
    private var motion = WorkspaceMotion()

    var body: some View {
        ZStack(alignment: .leading) {
            Capsule()
                .fill(LinearGradient(colors: [.white, .white.opacity(0.77)],
                                     startPoint: .top, endPoint: .bottom))
                .overlay(Capsule().strokeBorder(.white.opacity(0.95), lineWidth: 0.85))
                .shadow(color: .black.opacity(0.095), radius: 3, y: 1)
                .frame(width: layout.tabWidth, height: layout.tabHeight)
                .offset(x: layout.offset(for: selection))
                .animation(motion.reduced ? nil : .spring(duration: 0.36, bounce: 0.075), value: selection)
                .allowsHitTesting(false)
                .accessibilityHidden(true)

            HStack(spacing: 0) {
                ForEach(layout.items, id: \.self) { item in
                    tab(item)
                }
            }
        }
        .padding(layout.padding)
        .glassEffect(.regular.tint(.black.opacity(0.055)), in: .capsule)
        .accessibilityElement(children: .contain)
    }

    private func tab(_ item: Item) -> some View {
        let active = selection == item
        let hot = hovered == item
        return Button { select(item) } label: {
            label(item, active)
                .foregroundStyle(Color(white: active || hot ? 0.07 : 0.31))
                .frame(width: layout.tabWidth, height: layout.tabHeight)
                .background(.white.opacity(hot && !active ? 0.42 : 0), in: .capsule)
                .contentShape(.rect)
        }
        .buttonStyle(PressFeedback(scale: 0.965))
        .focused($focused, equals: item)
        .onKeyPress(keys: [.leftArrow, .rightArrow]) { press in
            guard !layout.items.isEmpty, let index = layout.items.firstIndex(of: item) else { return .ignored }
            let step = press.key == .leftArrow ? -1 : 1
            let next = (index + step + layout.items.count) % layout.items.count
            let target = layout.items[next]
            select(target)
            focused = target
            return .handled
        }
        .onHover { inside in
            if inside { hovered = item } else if hovered == item { hovered = nil }
        }
        .animation(motion.feedback, value: hot)
        .animation(motion.feedback, value: active)
        .accessibilityLabel(accessibilityTitle(item))
        .accessibilityAddTraits(active ? .isSelected : [])
        .help(hint(item))
    }
}
