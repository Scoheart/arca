import SwiftUI
import GatewayCore

struct AgentLaunchPreviewSheet: View {
    let agent: Agent
    @Environment(\.dismiss) private var dismiss
    @State private var plan: AgentLaunchPlan?
    @State private var message: String?
    @State private var launching = false

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label("Launch \(agent.name)", systemImage: "arrow.up.right.square")
                .font(.system(size: 18, weight: .bold))
            if let plan {
                LabeledContent("Type", value: plan.kind == .app ? "App" : "CLI")
                LabeledContent("Target", value: plan.displayTarget).textSelection(.enabled)
                if plan.kind == .cli {
                    Text("Arguments").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                    Text(plan.arguments.isEmpty ? "None" : plan.arguments.map(Self.quoted).joined(separator: " "))
                        .font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                }
                Text("The declaration is previewed here. Nothing starts until you select Launch.")
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                ContentUnavailableView("Launcher unavailable", systemImage: "app.dashed",
                                       description: Text(message ?? "No declared launcher was found on this Mac."))
            }
            if let message { Text(message).font(.caption).foregroundStyle(.secondary) }
            HStack {
                Spacer()
                Button("Close", role: .cancel) { dismiss() }
                Button("Launch", systemImage: "play.fill") { launch() }
                    .buttonStyle(LiquidPrimaryStyle()).disabled(plan == nil || launching)
            }
        }
        .padding(22).frame(width: 460).liquidSheet()
        .task { prepare() }
    }

    private func prepare() {
        do {
            guard let resources = Bundle.main.resourceURL else { throw AgentLauncherError.unavailable }
            plan = try GatewayLauncherCatalog(resources: resources).preview(agentID: agent.id)
            if plan == nil { message = "No matching declared app or CLI was found." }
        } catch { message = error.localizedDescription }
    }

    private func launch() {
        guard let plan else { return }
        launching = true
        do { try SystemAgentLauncherExecutor().launch(plan); message = "Launch requested." }
        catch { message = error.localizedDescription }
        launching = false
    }

    private static func quoted(_ value: String) -> String {
        "'" + value.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }
}

struct AgentInstructionsSheet: View {
    let agent: Agent
    @Environment(\.dismiss) private var dismiss
    @State private var candidates = [InstructionCandidate]()
    @State private var selectedID: String?
    @State private var content = ""
    @State private var revision: String?
    @State private var message: String?
    @State private var busy = false

    private var instructions: GatewayInstructionsStore? {
        guard let home = ProcessInfo.processInfo.environment["HOME"], let resources = Bundle.main.resourceURL else { return nil }
        return GatewayInstructionsStore(home: URL(filePath: home), resources: resources)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("Global Instructions", systemImage: "text.alignleft").font(.system(size: 18, weight: .bold))
                Spacer()
                Picker("Declared file", selection: $selectedID) {
                    Text("Choose existing file").tag(String?.none)
                    ForEach(candidates) { candidate in Text(candidate.path).tag(Optional(candidate.id)) }
                }
                .frame(maxWidth: 330)
                .onChange(of: selectedID) { _, _ in loadSelected() }
            }
            if let selected = candidates.first(where: { $0.id == selectedID }) {
                Text(selected.path).font(.caption.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
                TextEditor(text: $content).font(.system(.body, design: .monospaced))
                    .scrollContentBackground(.hidden).padding(10).frame(minHeight: 250).liquidSurface(14)
                Text("Only this existing declared file can be saved. Its path and inode are preserved; no file is created or removed.")
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                ContentUnavailableView("No existing declared file", systemImage: "doc.text.magnifyingglass",
                                       description: Text(message ?? "This Agent has no current global instruction candidate."))
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            if let message { Text(message).font(.caption).foregroundStyle(.secondary) }
            HStack {
                Spacer()
                Button("Close", role: .cancel) { dismiss() }
                Button("Save Instructions", systemImage: "square.and.arrow.down") { save() }
                    .buttonStyle(LiquidPrimaryStyle()).disabled(selectedID == nil || revision == nil || busy)
            }
        }
        .padding(20).frame(width: 720, height: 470).liquidSheet()
        .task { refreshCandidates() }
    }

    private func refreshCandidates() {
        do {
            candidates = try instructions?.candidates(agentID: agent.id) ?? []
            selectedID = candidates.first?.id
            loadSelected()
            if candidates.isEmpty { message = "No existing editable file is declared for \(agent.name)." }
        } catch { message = error.localizedDescription }
    }

    private func loadSelected() {
        guard let candidate = candidates.first(where: { $0.id == selectedID }) else { content = ""; revision = nil; return }
        do {
            let document = try instructions?.read(agentID: agent.id, sourceID: candidate.sourceID, path: candidate.path)
            content = document?.content ?? ""; revision = document?.revision; message = nil
        } catch { message = error.localizedDescription; revision = nil }
    }

    private func save() {
        guard let candidate = candidates.first(where: { $0.id == selectedID }), let revision, let instructions else { return }
        busy = true; defer { busy = false }
        do {
            try instructions.save(agentID: agent.id, sourceID: candidate.sourceID, path: candidate.path,
                                  content: content, expectedRevision: revision)
            let document = try instructions.read(agentID: agent.id, sourceID: candidate.sourceID, path: candidate.path)
            self.revision = document.revision; message = "Instructions saved."
        } catch { message = error.localizedDescription; self.revision = nil }
    }
}
