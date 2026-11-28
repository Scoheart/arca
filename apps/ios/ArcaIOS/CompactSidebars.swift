import SwiftUI

enum SidePanel: Equatable {
    case history, settings

    var alignment: Alignment { self == .history ? .leading : .trailing }

    func direction(in layout: LayoutDirection) -> CGFloat {
        let leading: CGFloat = layout == .leftToRight ? 1 : -1
        return self == .history ? leading : -leading
    }
}

struct CompactSidebars<Workbench: View, Panel: View>: View {
    let width: CGFloat
    let openPanel: SidePanel?
    let selectPanel: (SidePanel?) -> Void
    let dismissKeyboard: () -> Void
    @ViewBuilder var workbench: () -> Workbench
    @ViewBuilder var panel: (SidePanel) -> Panel

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.layoutDirection) private var layoutDirection
    @Namespace private var viewport
    @GestureState(resetTransaction: Transaction(animation: .spring(response: 0.30, dampingFraction: 0.88)))
    private var swipe = Swipe.idle

    private enum Swipe: Equatable {
        case idle, ignored
        case moving(SidePanel, CGFloat)

        var side: SidePanel? {
            if case .moving(let side, _) = self { return side }
            return nil
        }

        var translation: CGFloat {
            if case .moving(_, let translation) = self { return translation }
            return 0
        }
    }

    private var panelWidth: CGFloat {
        let peekWidth = min(max(width * 0.22, 56), 92)
        return min(ArcaTheme.drawerMax, max(0, width - peekWidth))
    }

    var body: some View {
        let visible = openPanel ?? (reduceMotion ? nil : swipe.side)
        let direction = visible?.direction(in: layoutDirection) ?? 0
        let base = openPanel == nil ? 0 : panelWidth
        let distance = min(max(base + direction * swipe.translation, 0), panelWidth)
        let progress = reduceMotion ? 0 : distance / max(panelWidth, 1)
        let corner = RoundedRectangle(cornerRadius: 32 * progress, style: .continuous)

        ZStack {
            if let visible {
                panel(visible)
                    .frame(width: panelWidth)
                    .frame(maxHeight: .infinity)
                    .background { ArcaTheme.sidebarCanvas.ignoresSafeArea(.container, edges: .vertical) }
                    .frame(maxWidth: .infinity, alignment: visible.alignment)
                    .allowsHitTesting(openPanel != nil)
                    .accessibilityHidden(openPanel == nil)
                    .accessibilitySortPriority(1)
                    .transition(.opacity)
                    .zIndex(reduceMotion ? 2 : 0)
            }

            workbench()
                .frame(width: width)
                .frame(maxHeight: .infinity)
                .allowsHitTesting(openPanel == nil && swipe.side == nil)
                .accessibilityHidden(openPanel != nil)
                .background {
                    corner.fill(ArcaTheme.canvas)
                        .overlay { corner.strokeBorder(ArcaTheme.hairline.opacity(progress), lineWidth: 0.5) }
                        .shadow(color: .black.opacity(0.16 * progress), radius: 16 * progress, x: 0, y: 3)
                        .ignoresSafeArea(.container, edges: .vertical)
                }
                .overlay {
                    if openPanel != nil {
                        Button { selectPanel(nil) } label: {
                            corner.fill(.black.opacity(reduceMotion ? 0.14 : 0.09 * progress))
                                .contentShape(Rectangle())
                                .ignoresSafeArea(.container, edges: .vertical)
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Return to Workbench")
                        .accessibilityHint("Closes the side panel")
                        .accessibilityIdentifier("sidebar.return")
                        .transition(.opacity)
                    }
                }
                .offset(x: reduceMotion ? 0 : direction * distance)
                .zIndex(1)
        }
        .frame(width: width)
        .background { ArcaTheme.sidebarCanvas.ignoresSafeArea(.container) }
        .coordinateSpace(name: viewport)
        .simultaneousGesture(sidebarSwipe)
        .onChange(of: swipe.side) { _, side in
            if side != nil && openPanel == nil { dismissKeyboard() }
        }
        .accessibilityAction(.escape) {
            if openPanel != nil { selectPanel(nil) }
        }
    }

    private var sidebarSwipe: some Gesture {
        DragGesture(minimumDistance: 14, coordinateSpace: .named(viewport))
            .updating($swipe) { value, state, transaction in
                transaction.animation = nil
                switch state {
                case .idle:
                    if let side = swipeSide(for: value) {
                        state = .moving(side, value.translation.width)
                    } else {
                        state = .ignored
                    }
                case .moving(let side, _):
                    state = .moving(side, value.translation.width)
                case .ignored:
                    break
                }
            }
            .onEnded { value in
                let side: SidePanel?
                switch swipe {
                case .moving(let movingSide, _): side = movingSide
                case .idle: side = swipeSide(for: value)
                case .ignored: side = nil
                }
                guard let side else { return }
                let direction = side.direction(in: layoutDirection) * (openPanel == nil ? 1 : -1)
                let travel = value.translation.width * direction
                let projected = value.predictedEndTranslation.width * direction
                if travel > panelWidth * 0.32 || (travel >= 14 && projected > panelWidth * 0.50) {
                    selectPanel(openPanel == nil ? side : nil)
                }
            }
    }

    private func swipeSide(for value: DragGesture.Value) -> SidePanel? {
        let x = value.translation.width
        guard panelWidth > 0, abs(x) > abs(value.translation.height) * 1.4 else { return nil }

        func distanceFromEdge(for side: SidePanel) -> CGFloat {
            side.direction(in: layoutDirection) > 0 ? value.startLocation.x : width - value.startLocation.x
        }

        if let openPanel {
            return distanceFromEdge(for: openPanel) >= panelWidth && x * openPanel.direction(in: layoutDirection) < 0
                ? openPanel : nil
        }

        return [SidePanel.history, .settings].first { side in
            distanceFromEdge(for: side) <= 28 && x * side.direction(in: layoutDirection) > 0
        }
    }
}
