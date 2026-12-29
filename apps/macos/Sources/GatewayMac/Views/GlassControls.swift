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
            .foregroundStyle(.primary)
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
            HStack(spacing: 2) { content() }.labelStyle(.titleAndIcon).fixedSize()
            HStack(spacing: 2) { content() }.labelStyle(.titleOnly).fixedSize()
            HStack(spacing: 2) { content() }.labelStyle(.iconOnly).fixedSize()
        }
        .buttonStyle(InlineCommandStyle())
        .padding(3)
        .liquidSurface(18)
    }
}

/// A shared, stationary backdrop gives the native material light and color to sample.
struct LiquidCanvas: View {
    @Environment(\.accessibilityReduceTransparency) private var reduced
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        ZStack {
            Color(nsColor: .windowBackgroundColor)
            if !reduced {
                LinearGradient(colors: [.cyan.opacity(0.085), .clear, .indigo.opacity(0.09)],
                               startPoint: .topLeading, endPoint: .bottomTrailing)
                EllipticalGradient(colors: [.white.opacity(scheme == .light ? 0.82 : 0.045), .clear],
                                   center: .init(x: 0.56, y: 0.25), endRadiusFraction: 0.81)
            }
        }
        .ignoresSafeArea().allowsHitTesting(false).accessibilityHidden(true)
    }
}

/// The material belongs to the viewport. A scrolling glass background
/// casts a moving shadow that the rectangular NSScrollView cuts off.
private struct LiquidListViewport: ViewModifier {
    @State private var measured: CGFloat?

    func body(content: Content) -> some View {
        content
            .onScrollGeometryChange(for: CGFloat.self) { ceil($0.contentSize.height) } action: { _, height in
                measured = height > 0 ? height : nil
            }
            .scrollBounceBehavior(.basedOnSize)
            .frame(maxHeight: measured, alignment: .top)
            .clipShape(.rect(cornerRadius: 18, style: .continuous))
            .liquidSurface(18)
    }
}

private struct LiquidSurface: ViewModifier {
    @Environment(\.accessibilityReduceTransparency) private var reduced
    @Environment(\.colorSchemeContrast) private var contrast
    let radius: CGFloat
    let interactive: Bool
    let tint: Color

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .continuous)
        content.background {
            if reduced {
                shape.fill(Color(nsColor: .controlBackgroundColor)).overlay(shape.fill(tint))
            } else {
                let material = Glass.regular.tint(tint)
                Color.clear.glassEffect(interactive ? material.interactive() : material, in: shape)
            }
        }
        .overlay {
            if reduced || contrast == .increased {
                shape.strokeBorder(.primary.opacity(0.28), lineWidth: 1).allowsHitTesting(false)
            }
        }
    }
}

extension View {
    nonisolated func liquidSurface(_ radius: CGFloat = 16, interactive: Bool = false, tint: Color = .clear) -> some View {
        modifier(LiquidSurface(radius: radius, interactive: interactive, tint: tint))
    }

    @ViewBuilder func liquidListViewport(enabled: Bool = true) -> some View {
        if enabled { modifier(LiquidListViewport()) } else { self }
    }

    func liquidGroup() -> some View {
        GlassEffectContainer(spacing: 3) { self }
    }

    func liquidSheet() -> some View {
        self.buttonStyle(.glass)
            .textFieldStyle(LiquidInputStyle())
            .presentationBackground { LiquidCanvas() }
    }
}

struct LiquidInputStyle: TextFieldStyle {
    func _body(configuration: TextField<Self._Label>) -> some View {
        configuration.textFieldStyle(.plain)
            .padding(.horizontal, 11).padding(.vertical, 7)
            .liquidSurface(11)
            .modifier(InputFocusRing())
    }
}

private struct InputFocusRing: ViewModifier {
    @Environment(\.isFocused) private var focused

    func body(content: Content) -> some View {
        content.overlay {
            if focused {
                RoundedRectangle(cornerRadius: 11, style: .continuous)
                    .strokeBorder(Color(nsColor: .keyboardFocusIndicatorColor), lineWidth: 2)
                    .allowsHitTesting(false)
            }
        }
    }
}

struct LiquidBoxStyle: GroupBoxStyle {
    func makeBody(configuration: Configuration) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            configuration.label.font(.headline)
            configuration.content
        }
        .padding(12).frame(maxWidth: .infinity, alignment: .leading)
        .liquidSurface()
    }
}

/// Keep a valid primary action distinct even when the sheet loses key-window status.
struct LiquidPrimaryStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    @Environment(\.accessibilityReduceMotion) private var reducedMotion

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 13, weight: .semibold))
            .foregroundStyle(enabled ? Color.white : Color.secondary)
            .padding(.horizontal, 15)
            .frame(height: 32)
            .background(.black.opacity(enabled ? 0.84 : 0), in: .capsule)
            .liquidSurface(16, interactive: enabled)
            .contentShape(.capsule)
            .scaleEffect(configuration.isPressed && !reducedMotion ? 0.97 : 1)
    }
}
