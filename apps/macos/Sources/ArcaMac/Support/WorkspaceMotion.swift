import SwiftUI

/// The timing belongs to the surface being changed. Keep the text field,
/// pointer targets and scroll position outside a content replacement.
struct WorkspaceMotion: DynamicProperty {
    @Environment(\.accessibilityReduceMotion) var reduced

    static func frames(active: Bool) -> AnimationTimelineSchedule {
        // Keep the system cadence, including display changes and power saving.
        .animation(paused: !active)
    }

    var page: Animation { reduced ? fade : .smooth(duration: 0.32) }
    var panel: Animation { reduced ? fade : .smooth(duration: 0.24) }
    var feedback: Animation { reduced ? fade : .easeOut(duration: 0.14) }
    var fade: Animation { .easeOut(duration: 0.10) }
    var reflow: Animation? { reduced ? nil : .smooth(duration: 0.22) }
    var number: ContentTransition { reduced ? .opacity : .numericText() }

    func reveal(x: CGFloat = 0, y: CGFloat = 0) -> AnyTransition {
        guard !reduced else { return .opacity }
        return .asymmetric(
            insertion: .opacity.combined(with: .offset(x: x, y: y)),
            removal: .opacity.combined(with: .offset(x: x * 0.35, y: y * 0.35))
                .animation(.easeOut(duration: 0.15))
        )
    }
}

/// Scope identity changes to the content that should actually be reset.
/// The surrounding controls stay live if the user changes their mind.
private struct PanelSwap<Key: Hashable>: ViewModifier {
    let key: Key
    let x, y: CGFloat
    private var motion = WorkspaceMotion()

    func body(content: Content) -> some View {
        ZStack(alignment: .topLeading) {
            content.id(key).transition(motion.reveal(x: x, y: y))
        }
        .animation(motion.panel, value: key)
    }
}

extension View {
    func panelSwap(_ key: some Hashable, x: CGFloat = 0, y: CGFloat = 0) -> some View {
        modifier(PanelSwap(key: key, x: x, y: y))
    }
}

/// For plain, custom-drawn buttons. Native glass buttons supply their own
/// feedback and should not also receive this style.
struct PressFeedback: ButtonStyle {
    var scale: CGFloat = 0.97
    @Environment(\.accessibilityReduceMotion) private var reduced

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed && !reduced ? scale : 1)
            .opacity(configuration.isPressed ? 0.78 : 1)
            .animation(.easeOut(duration: configuration.isPressed ? 0.075 : 0.155),
                       value: configuration.isPressed)
    }
}
