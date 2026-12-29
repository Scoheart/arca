import AppKit
import GatewayCore
import SwiftUI

/// One capsule button treatment for text, icon and icon-only actions.
/// Equal width and height naturally produce a circular control.
struct GlassButtonStyle: ButtonStyle {
    var width: CGFloat?
    var height: CGFloat = 32

    init(width: CGFloat? = nil, height: CGFloat = 32) {
        self.width = width
        self.height = height
    }

    func makeBody(configuration: Configuration) -> some View {
        GlassButton(label: configuration.label, width: width, height: height, pressed: configuration.isPressed)
    }
}

private struct GlassButton: View {
    let label: ButtonStyleConfiguration.Label
    let width: CGFloat?
    let height: CGFloat
    let pressed: Bool
    @State private var hovering = false
    var motion = WorkspaceMotion()

    var body: some View {
        label
            .font(.system(size: 12.5, weight: .medium))
            .foregroundStyle(Color(white: 0.15))
            .padding(.horizontal, width == nil ? 11 : 0)
            .frame(width: width, height: height)
            .background(.black.opacity(pressed ? 0.045 : hovering ? 0.025 : 0), in: .capsule)
            .glassEffect(.regular.interactive(), in: .capsule)
            .scaleEffect(pressed && !motion.reduced ? 0.965 : 1)
            .contentShape(.capsule)
            .onHover { hovering = $0 }
            .animation(motion.feedback, value: hovering)
            .animation(motion.feedback, value: pressed)
    }
}

/// Hover and press feedback for icons inside a shared toolbar glass surface.
struct GlassGroupedIconButtonStyle: ButtonStyle {
    var size: CGFloat = 31

    func makeBody(configuration: Configuration) -> some View {
        GlassGroupedIconButton(label: configuration.label, size: size, pressed: configuration.isPressed)
    }
}

private struct GlassGroupedIconButton: View {
    let label: ButtonStyleConfiguration.Label
    let size: CGFloat
    let pressed: Bool
    @State private var hovering = false
    var motion = WorkspaceMotion()

    var body: some View {
        label
            .font(.system(size: 14, weight: .medium))
            .frame(width: size, height: size)
            .background(.black.opacity(pressed ? 0.07 : hovering ? 0.035 : 0), in: .circle)
            .scaleEffect(pressed && !motion.reduced ? 0.93 : 1)
            .contentShape(.circle)
            .onHover { hovering = $0 }
            .animation(motion.feedback, value: hovering)
            .animation(motion.feedback, value: pressed)
    }
}

struct GlassSearchFieldSurface: ViewModifier {
    func body(content: Content) -> some View {
        content
            .padding(.horizontal, 13)
            .frame(height: 35)
            .glassEffect(.regular, in: .capsule)
            .overlay(Capsule().strokeBorder(.black.opacity(0.055), lineWidth: 0.8))
    }
}

extension View {
    func glassSearchFieldSurface() -> some View { modifier(GlassSearchFieldSurface()) }
}

extension GlassTabLayout where Item == AssetCategory {
    static func detail(items: [AssetCategory], availableWidth: CGFloat = 836) -> Self {
        let padding: CGFloat = 4
        let font = NSFont.systemFont(ofSize: 12, weight: .semibold)
        let labelWidth = items.map { category in
            (category.title as NSString).size(withAttributes: [.font: font]).width + 16 + 6 + 16
        }.max() ?? 0
        let naturalWidth = max(72, labelWidth)
        let maxTabWidth = max(1, (availableWidth - 2 * padding) / CGFloat(max(1, items.count)))
        return Self(items: items, tabWidth: min(naturalWidth, maxTabWidth), tabHeight: 34, padding: padding)
    }
}

extension GlassTabLayout where Item == Bool {
    static var viewMode: Self {
        Self(items: [false, true], tabWidth: 33, tabHeight: 28, padding: 3)
    }
}

/// Keep every command reachable when the title or window leaves little room.
struct InlineActions<Content: View>: View {
    @ViewBuilder var content: () -> Content

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 8) { content() }
                .labelStyle(.titleAndIcon)
                .buttonStyle(GlassButtonStyle(height: 32))
                .fixedSize()
            HStack(spacing: 6) { content() }
                .labelStyle(.titleOnly)
                .buttonStyle(GlassButtonStyle(height: 32))
                .fixedSize()
            HStack(spacing: 8) { content() }
                .labelStyle(.iconOnly)
                .buttonStyle(GlassButtonStyle(width: 32, height: 32))
                .fixedSize()
        }
    }
}
