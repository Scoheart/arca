import SwiftUI
import GatewayCore

struct ExecutionEnvironmentCard: View {
    let profileID: String
    let supported: Bool
    private let store = ExecutionEnvironmentStore()
    @State private var saved = ExecutionEnvironment()
    @State private var draft = ExecutionEnvironment()
    @State private var message: String?
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("Execution environment", systemImage: "terminal")
                    .font(.system(size: 14, weight: .semibold))
                Spacer()
                if draft != saved {
                    Button("Cancel") { draft = saved; message = nil }
                    Button("Save") { save() }
                        .buttonStyle(.borderedProminent)
                        .disabled(!draft.isValid)
                }
            }
            Picker("Execution environment", selection: $draft.mode) {
                Text("Native").tag(ExecutionEnvironment.Mode.native)
                Text("Selective sharing").tag(ExecutionEnvironment.Mode.shared)
                Text("Isolated").tag(ExecutionEnvironment.Mode.isolated)
            }
            .labelsHidden()
            .pickerStyle(.segmented)
            .onChange(of: draft.mode) { _, mode in
                draft.tools = mode == .shared ? saved.tools : []
                message = nil
            }
            Text(explanation).font(.callout).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if draft.mode == .shared {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 132), alignment: .leading)], alignment: .leading) {
                    ForEach(ExecutionEnvironment.Tool.allCases, id: \.self) { tool in
                        Toggle(tool.title, isOn: Binding(get: { draft.tools.contains(tool) }, set: { on in
                            if on { draft.tools.insert(tool) } else { draft.tools.remove(tool) }
                            message = nil
                        })).toggleStyle(.checkbox)
                    }
                }
            }
            if let message {
                Label(message, systemImage: failed ? "exclamationmark.triangle" : "checkmark.circle")
                    .foregroundStyle(failed ? Color.orange : Color.secondary).font(.caption)
            }
            if !supported {
                Label("Update Runtime to apply saved environments. This version still uses isolation.",
                      systemImage: "arrow.down.circle").foregroundStyle(.orange).font(.caption)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(16)
        .liquidSurface(18)
        .onAppear {
            do {
                saved = try store.read(profileID)
                draft = saved
            } catch {
                failed = true
                message = "Can’t read the saved environment. Check local file permissions."
            }
        }
    }

    private var explanation: String {
        switch draft.mode {
        case .native:
            "Use this Mac’s home and CLI paths. This agent can access local Grok, Claude and Gemini profiles, including sign-ins. Project permissions still apply."
        case .shared:
            "Keep a private home. Select at least one installed tool to share its local profile and sign-in with this agent."
        case .isolated:
            "Use a private home and system tools. Local CLI sign-ins are not shared."
        }
    }

    private func save() {
        do {
            try store.save(draft, for: profileID)
            saved = draft
            failed = false
            message = supported ? "Saved for the next turn. Running tasks keep their current environment." : "Preference saved."
        } catch {
            failed = true
            message = "Couldn’t save this environment. Check local file permissions."
        }
    }
}

private extension ExecutionEnvironment.Tool {
    var title: String {
        switch self {
        case .grok: "Grok Build"
        case .claude: "Claude Code"
        case .gemini: "Gemini CLI"
        }
    }
}
