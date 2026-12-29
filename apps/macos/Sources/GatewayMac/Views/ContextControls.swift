import SwiftUI
import GatewayCore

/// Assignment is membership. Consumption is a separate, reversible Gateway preference.
extension Asset {
    func canToggleConsumption(for agent: Agent) -> Bool {
        guard source == .central, connections[agent.id] != nil, !externalAgents.contains(agent.id),
              agent.categories.contains(category) else { return false }
        switch category {
        case .models: return !active.contains(agent.id)
        case .mcp: return true
        case .skills: return agent.hasSkillTarget
        case .hooks, .subagents, .startup: return false
        }
    }
}

struct RemoteAccessControl {
    private let id: String?
    let enabled: Bool
    let editable: Bool

    init(host: RemoteJSON, exclusive: Bool, busy: Bool) {
        id = host["id"]?.stringValue
        let state = host["enabled"]?.boolValue
        enabled = state == true
        editable = !busy && !exclusive && state != nil && id?.isEmpty == false &&
            (enabled || host["available"]?.boolValue == true)
    }

    // The service remains authoritative until the confirmation and refresh complete.
    func request(_ value: Bool) -> RemoteConfirmation? {
        guard editable, let id, value != enabled else { return nil }
        return value ? .enable(id) : .disable(id)
    }
}

struct LibraryCreation {
    let needsAgent: Bool
    let targets: [Agent]
    var available: Bool { !needsAgent || !targets.isEmpty }

    init(category: AssetCategory, agents: [Agent]) {
        needsAgent = category.definitionFolder != nil
        targets = needsAgent ? agents.filter { $0.categories.contains(category) } : []
    }
}

extension AssetCategory {
    var ink: Color {
        switch self {
        case .models: .indigo
        case .mcp: .teal
        case .skills: .orange
        case .subagents: .purple
        case .hooks: .pink
        case .startup: .blue
        }
    }

    var purpose: String {
        switch self {
        case .models: "Choose a model from AI Registry or enter your own."
        case .mcp: "Choose a server from AI Registry or enter a command or URL."
        case .skills: "Start from AI Registry or import a folder containing SKILL.md."
        case .subagents: "Define instructions for a specialist agent."
        case .hooks: "Choose an event and the command it should run."
        case .startup: "Define instructions to load when an agent starts."
        }
    }
}

/// A small echo of the agent deck. A separate symbol identifies each category without color.
struct CapabilityEmblem: View {
    let category: AssetCategory
    @Environment(\.accessibilityReduceTransparency) private var reduced

    var body: some View {
        ZStack {
            ForEach([-1, 1], id: \.self) { side in
                RoundedRectangle(cornerRadius: 13)
                    .fill(category.ink.opacity(reduced ? 0.32 : 0.18))
                    .frame(width: 42, height: 48)
                    .rotationEffect(.degrees(Double(side) * 16))
                    .offset(x: CGFloat(side) * 23, y: 5)
            }
            ResourceMark(kind: category, size: 28)
                .foregroundStyle(category.ink.gradient)
                .frame(width: 56, height: 56)
                .liquidSurface(16, tint: category.ink.opacity(0.06))
        }
        .frame(width: 108, height: 72)
        .accessibilityHidden(true)
    }
}

/// Secondary commands use a shared surface. Only the pointed-at command lights up.
struct InlineCommandStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        CommandLabel(label: configuration.label, pressed: configuration.isPressed)
            .opacity(enabled ? 1 : 0.45)
    }

    private struct CommandLabel: View {
        let label: ButtonStyleConfiguration.Label
        let pressed: Bool
        @State private var hovering = false

        var body: some View {
            label.font(.system(size: 12, weight: .medium))
                .padding(.horizontal, 9).frame(minWidth: 30, minHeight: 30)
                .contentShape(.rect)
                .background(.primary.opacity(pressed ? 0.12 : hovering ? 0.065 : 0), in: .capsule)
                .onHover { hovering = $0 }
        }
    }
}
