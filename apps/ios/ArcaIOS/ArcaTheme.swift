import SwiftUI

enum ArcaTheme {
    static let canvas = adaptive(0xF7F5F0, 0x121110)
    static let sidebarCanvas = adaptive(0xEFECE6, 0x0D0C0B)
    static let surface = adaptive(0xFFFFFF, 0x1C1B19)
    static let subtle = adaptive(0xEFECE6, 0x252320)
    static let interactive = adaptive(0xE6E1D6, 0x302D28)
    static let primary = adaptive(0x171614, 0xF2EFE9)
    static let secondary = adaptive(0x5C5852, 0xA8A39B)
    static let tertiary = adaptive(0x69635B, 0x9B948A)
    static let hairline = adaptive(0xDDD8CE, 0x33302B)
    static let accent = adaptive(0xB8502A, 0xE0744B)
    static let accentText = adaptive(0xA24422, 0xEA835E)
    static let onAccent = adaptive(0xFFFFFF, 0x121110)
    static let success = adaptive(0x246A4A, 0x4DA87A)
    static let warning = adaptive(0x865016, 0xE09B45)
    static let error = adaptive(0xB83227, 0xEF7166)

    static let gutter: CGFloat = 16
    static let control: CGFloat = 44
    static let readingMax: CGFloat = 760
    static let drawerMax: CGFloat = 360
    static let historyWidth: CGFloat = 320
    static let settingsWidth: CGFloat = 360
    static let fieldRadius: CGFloat = 10
    static let cardRadius: CGFloat = 14
    static let composerRadius: CGFloat = 14
    static let glassInputRadius: CGFloat = 25

    private static func adaptive(_ light: UInt32, _ dark: UInt32) -> Color {
        Color(uiColor: UIColor { traits in
            let value = traits.userInterfaceStyle == .dark ? dark : light
            return UIColor(red: CGFloat((value >> 16) & 255) / 255,
                           green: CGFloat((value >> 8) & 255) / 255,
                           blue: CGFloat(value & 255) / 255, alpha: 1)
        })
    }
}

enum ArcaTextRole {
    case title, display, section, body, code, telemetry, control, caption

    var size: CGFloat {
        switch self {
        case .title: 17
        case .display: 24
        case .section, .caption: 12
        case .body: 16
        case .code: 13.5
        case .telemetry: 12.5
        case .control: 14
        }
    }

    var relativeTo: Font.TextStyle {
        switch self {
        case .title: .headline
        case .display: .title2
        case .section, .caption, .telemetry: .caption
        case .body: .body
        case .code, .control: .subheadline
        }
    }

    var weight: Font.Weight {
        switch self {
        case .title, .display, .section: .semibold
        case .control, .telemetry: .medium
        default: .regular
        }
    }

    var design: Font.Design {
        switch self {
        case .telemetry, .code: .monospaced
        default: .default
        }
    }
}

private struct ArcaTypeModifier: ViewModifier {
    private let role: ArcaTextRole
    @ScaledMetric private var size: CGFloat

    init(_ role: ArcaTextRole) {
        self.role = role
        _size = ScaledMetric(wrappedValue: role.size, relativeTo: role.relativeTo)
    }

    func body(content: Content) -> some View {
        content.font(.system(size: size, weight: role.weight, design: role.design))
    }
}

extension View {
    func folioType(_ role: ArcaTextRole) -> some View {
        modifier(ArcaTypeModifier(role))
    }

    func folioLedgerRow() -> some View {
        padding(.horizontal, 12)
            .padding(.vertical, 7)
            .frame(maxWidth: .infinity, minHeight: ArcaTheme.control, alignment: .leading)
    }

    @ViewBuilder
    func folioSheet(_ title: String) -> some View {
        let screen = frame(maxWidth: .infinity, maxHeight: .infinity)
            .foregroundStyle(ArcaTheme.primary)
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
        if #available(iOS 26.0, *) {
            screen
        } else {
            screen
                .background(ArcaTheme.canvas.ignoresSafeArea())
                .toolbarBackground(ArcaTheme.canvas, for: .navigationBar)
                .toolbarBackground(.visible, for: .navigationBar)
        }
    }

    @ViewBuilder
    func folioBar<Bar: View>(_ edge: VerticalEdge, @ViewBuilder content: () -> Bar) -> some View {
        if #available(iOS 26.0, *) {
            safeAreaBar(edge: edge, spacing: 0, content: content)
        } else {
            safeAreaInset(edge: edge, spacing: 0) {
                content()
                    .background(ArcaTheme.canvas)
                    .overlay(alignment: edge == .top ? .bottom : .top) { ArcaHairline() }
            }
        }
    }

    @ViewBuilder
    func folioAction(_ kind: ArcaActionStyle.Kind) -> some View {
        if #available(iOS 26.0, *), kind != .quiet {
            let button = folioType(.control)
                .multilineTextAlignment(.center)
                .controlSize(.large)
            if kind == .primary {
                button.buttonStyle(.glassProminent).tint(ArcaTheme.accent)
            } else {
                button.buttonStyle(.glass).tint(ArcaTheme.primary)
            }
        } else {
            buttonStyle(ArcaActionStyle(kind))
        }
    }
}

struct ArcaGlassGroup<Content: View>: View {
    @ViewBuilder let content: Content

    init(@ViewBuilder content: () -> Content) {
        self.content = content()
    }

    var body: some View {
        if #available(iOS 26.0, *) {
            GlassEffectContainer(spacing: 6) { content }
        } else {
            content
        }
    }
}

struct ArcaHairline: View {
    var body: some View {
        Rectangle().fill(ArcaTheme.hairline).frame(height: 0.5)
            .accessibilityHidden(true)
    }
}

struct ArcaIconButton: View {
    let symbol: String
    let label: String
    var size: CGFloat = 17
    var active = false
    var glass = false
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            let icon = Image(systemName: symbol)
                .font(.system(size: size, weight: .medium))
                .frame(width: ArcaTheme.control, height: ArcaTheme.control)
            if #available(iOS 26.0, *), glass {
                icon
                    .glassEffect(.regular.tint(active ? ArcaTheme.accent.opacity(0.28) : nil).interactive(), in: .circle)
                    .contentShape(Circle())
            } else {
                icon
                    .background(active ? ArcaTheme.interactive : .clear,
                                in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
                    .contentShape(Rectangle())
            }
        }
        .buttonStyle(.plain)
        .foregroundStyle(active ? ArcaTheme.accentText : ArcaTheme.secondary)
        .accessibilityLabel(label)
    }
}

struct ArcaSettingsLabel: View {
    let text: String

    var body: some View {
        Text(text)
            .folioType(.section)
            .textCase(.uppercase)
            .tracking(0.6)
            .foregroundStyle(ArcaTheme.secondary)
            .accessibilityAddTraits(.isHeader)
    }
}

struct ArcaLedgerSection<Content: View>: View {
    let title: String
    @ViewBuilder let content: Content

    init(_ title: String, @ViewBuilder content: () -> Content) {
        self.title = title
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ArcaSettingsLabel(text: title)
            VStack(alignment: .leading, spacing: 0) { content }
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(ArcaTheme.surface, in: RoundedRectangle(cornerRadius: ArcaTheme.cardRadius))
                .overlay {
                    RoundedRectangle(cornerRadius: ArcaTheme.cardRadius).strokeBorder(ArcaTheme.hairline, lineWidth: 0.5)
                        .allowsHitTesting(false)
                }
        }
    }
}

struct ArcaSearchField: View {
    let placeholder: String
    @Binding var text: String
    var identifier: String?

    init(_ placeholder: String, text: Binding<String>, identifier: String? = nil) {
        self.placeholder = placeholder
        _text = text
        self.identifier = identifier
    }

    var body: some View {
        Group {
            if #available(iOS 26.0, *) {
                field.glassEffect(.regular, in: .capsule)
            } else {
                field
                    .background(ArcaTheme.surface, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
                    .overlay {
                        RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius)
                            .strokeBorder(ArcaTheme.hairline, lineWidth: 0.5)
                            .allowsHitTesting(false)
                    }
            }
        }
    }

    private var field: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass").foregroundStyle(ArcaTheme.tertiary).accessibilityHidden(true)
            TextField(placeholder, text: $text, prompt: Text(placeholder).foregroundStyle(ArcaTheme.tertiary))
                .folioType(.control)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .submitLabel(.search)
                .accessibilityIdentifier(identifier ?? "folio.search")
            if !text.isEmpty {
                ArcaIconButton(symbol: "xmark.circle.fill", label: "Clear Search", size: 13) { text = "" }
            }
        }
        .padding(.leading, 12)
        .padding(.trailing, text.isEmpty ? 12 : 0)
        .frame(minHeight: ArcaTheme.control)
    }
}

struct ArcaEmptyState: View {
    let title: String
    var detail: String? = nil
    var actionTitle: String? = nil
    var action: (() -> Void)? = nil

    var body: some View {
        VStack(spacing: 10) {
            Text(title).folioType(.title).accessibilityAddTraits(.isHeader)
            if let detail {
                Text(detail).folioType(.body).foregroundStyle(ArcaTheme.secondary)
            }
            if let actionTitle, let action {
                Button(actionTitle, action: action).folioAction(.secondary)
            }
        }
        .multilineTextAlignment(.center)
        .frame(maxWidth: .infinity)
        .padding(.horizontal, ArcaTheme.gutter).padding(.vertical, 24)
    }
}

struct ArcaActionStyle: ButtonStyle {
    enum Kind { case primary, secondary, quiet }

    let kind: Kind
    @Environment(\.isEnabled) private var enabled

    init(_ kind: Kind) { self.kind = kind }

    func makeBody(configuration: Configuration) -> some View {
        configuration.label.folioType(.control)
            .foregroundStyle(kind == .primary ? ArcaTheme.onAccent : ArcaTheme.accentText)
            .multilineTextAlignment(.center)
            .padding(.horizontal, 12)
            .padding(.vertical, 6)
            .frame(minWidth: ArcaTheme.control, minHeight: ArcaTheme.control)
            .background(background, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
            .overlay {
                if kind == .secondary {
                    RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius)
                        .strokeBorder(ArcaTheme.hairline, lineWidth: 0.5)
                        .allowsHitTesting(false)
                }
            }
            .contentShape(Rectangle())
            .opacity(enabled ? (configuration.isPressed ? 0.68 : 1) : 0.5)
    }

    private var background: Color {
        switch kind {
        case .primary: ArcaTheme.accent
        case .secondary: ArcaTheme.surface
        case .quiet: .clear
        }
    }
}

enum ArcaSignal {
    case idle, active, complete, warning, error

    var color: Color {
        switch self {
        case .idle: ArcaTheme.tertiary
        case .active: ArcaTheme.accent
        case .complete: ArcaTheme.success
        case .warning: ArcaTheme.warning
        case .error: ArcaTheme.error
        }
    }

    var icon: String {
        switch self {
        case .idle: "circle"
        case .active: "ellipsis.circle"
        case .complete: "checkmark.circle"
        case .warning: "exclamationmark.triangle"
        case .error: "exclamationmark.circle"
        }
    }
}

struct ArcaStatusDot: View {
    let status: ArcaSignal
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let shape = Circle().fill(status == .idle ? .clear : status.color)
            .overlay { Circle().strokeBorder(status.color, lineWidth: 1) }
            .frame(width: 6, height: 6)
        Group {
            if status == .active && !reduceMotion {
                shape.phaseAnimator([1.0, 0.4]) { dot, opacity in
                    dot.opacity(opacity)
                } animation: { _ in
                    .easeInOut(duration: 0.6)
                }
            } else {
                shape
            }
        }
        .accessibilityHidden(true)
    }
}

struct ArcaTelemetryPill: View {
    let model: String
    var protocolName: String? = nil
    var providerKind: String? = nil
    var status: ArcaSignal = .idle
    var providerName: String? = nil
    var selectable = false
    @Environment(\.dynamicTypeSize) private var textSize

    var body: some View {
        Group {
            if #available(iOS 26.0, *), selectable {
                contents.glassEffect(.regular.interactive(), in: .capsule)
            } else {
                contents
                    .background(ArcaTheme.surface, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
                    .overlay {
                        RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius)
                            .strokeBorder(ArcaTheme.hairline, lineWidth: 0.5)
                            .allowsHitTesting(false)
                    }
            }
        }
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }

    private var contents: some View {
        HStack(spacing: 8) {
            ArcaStatusDot(status: status)
            if let providerKind {
                ProviderIcon(id: providerKind, size: 22)
            }
            VStack(alignment: .leading, spacing: 3) {
                Text(model).folioType(.telemetry)
                    .lineLimit(textSize.isAccessibilitySize ? 2 : 1)
                    .truncationMode(.middle)
                    .foregroundStyle(ArcaTheme.primary)
                let descriptor = [providerName, protocolName].compactMap { $0 }.joined(separator: " · ")
                if !descriptor.isEmpty {
                    Text(descriptor).folioType(.caption).foregroundStyle(ArcaTheme.tertiary)
                        .lineLimit(textSize.isAccessibilitySize ? 2 : 1)
                }
            }
            Spacer(minLength: 0)
            if selectable {
                Image(systemName: "chevron.down").font(.system(size: 9, weight: .semibold))
                    .foregroundStyle(ArcaTheme.tertiary).accessibilityHidden(true)
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 6)
        .frame(minHeight: ArcaTheme.control)
    }
}

struct ArcaNotice: View {
    let message: String
    let tone: ArcaSignal

    init(_ message: String, tone: ArcaSignal) {
        self.message = message
        self.tone = tone
    }

    var body: some View {
        Label(message, systemImage: tone.icon)
            .folioType(.control)
            .foregroundStyle(tone.color)
            .folioLedgerRow()
            .background(ArcaTheme.subtle, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
            .overlay {
                RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius)
                    .strokeBorder(tone.color.opacity(0.35), lineWidth: 0.5)
                    .allowsHitTesting(false)
            }
    }
}
