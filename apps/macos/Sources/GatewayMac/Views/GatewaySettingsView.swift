import SwiftUI

struct GatewaySettingsView: View {
    @Bindable var store: LibraryStore
    @Bindable var updates: DesktopUpdates
    @State private var confirm = false

    var body: some View {
        Form {
            Section {
                HStack {
                    Label("Agent Gateway \(updates.current)", systemImage: "arrow.down.circle")
                        .font(.headline)
                    Spacer()
                    if updates.busy && !updates.waiting { ProgressView().controlSize(.small) }
                    Button("Check Now") { updates.check() }.disabled(updates.busy)
                }
                VStack(alignment: .leading, spacing: 6) {
                    Text(updates.message).fixedSize(horizontal: false, vertical: true)
                        .accessibilityAddTraits(.updatesFrequently)
                    if let checked = updates.checked {
                        Text("Last checked \(checked.formatted())").font(.caption).foregroundStyle(.secondary)
                    }
                    if updates.waiting {
                        HStack {
                            Button("Retry Now") { updates.retryNow() }
                            Button("Postpone") { updates.cancelWait() }
                        }
                    } else if let release = updates.release, !updates.busy {
                        HStack {
                            if updates.ready {
                                Button("Install and Restart…") { confirm = true }
                                    .disabled(Bundle.main.bundleIdentifier != UpdateInstaller.bundleID)
                            } else {
                                Button("Download \(release.version)") { updates.downloadUpdate() }
                            }
                            Link("Release Notes", destination: URL(string: UpdateRelease.channel + "/tag/v" + release.version)!)
                        }
                    }
                }
                Toggle("Automatically check for updates", isOn: $updates.automatic)
                Toggle("Download updates automatically", isOn: $updates.autoDownload)
                    .disabled(!updates.automatic)
            } header: {
                Text("Software Update")
            } footer: {
                Text("Checks at launch and every 6 hours. Installation requires confirmation and waits for Gateway to be idle.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            DesktopProxySection(updates: updates)
            Section("Appearance") {
                Toggle("Animate connection pulses", isOn: Binding(
                    get: { UserDefaults.standard.object(forKey: "pulses") as? Bool ?? true },
                    set: { UserDefaults.standard.set($0, forKey: "pulses") }
                ))
                Text("The system Reduce Motion setting takes priority.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
        .frame(width: 520, height: 620)
        .disabled(updates.restarting)
        .confirmationDialog("Install the update and restart Agent Gateway?", isPresented: $confirm, titleVisibility: .visible) {
            Button("Install and Restart") { updates.install(store: store) }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Only the desktop app will restart. The runtime will keep running.")
        }
    }
}

private struct DesktopProxySection: View {
    let updates: DesktopUpdates
    @State private var draft: DesktopProxy
    @State private var testing = false
    @State private var result: String?

    init(updates: DesktopUpdates) {
        self.updates = updates
        _draft = State(initialValue: updates.proxy)
    }

    var body: some View {
        Section {
            Picker("Mode", selection: $draft.mode) {
                ForEach(DesktopProxy.Mode.allCases, id: \.self) { mode in
                    Text(mode.rawValue).tag(mode)
                }
            }
            if draft.mode.manual {
                TextField("Host", text: $draft.host, prompt: Text("127.0.0.1"))
                TextField("Port", text: $draft.port, prompt: Text("7890"))
            }
            HStack {
                Button("Test Connection") {
                    let route = draft
                    testing = true
                    result = nil
                    Task {
                        defer { testing = false }
                        do {
                            try await DesktopUpdates.testProxy(route)
                            result = "Connected to the update service."
                        } catch { result = error.localizedDescription }
                    }
                }
                if testing { ProgressView().controlSize(.small) }
                Spacer()
                if draft != updates.proxy {
                    Button("Revert") { draft = updates.proxy }
                }
                Button("Save Proxy") {
                    do {
                        try updates.saveProxy(draft)
                        draft = updates.proxy
                        result = "Proxy saved."
                    } catch { result = error.localizedDescription }
                }.disabled(draft == updates.proxy || updates.busy)
            }
            if let result {
                Text(result).font(.callout).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.updatesFrequently)
            }
        } header: {
            Text("Proxy")
        } footer: {
            Text("Applies to update checks and downloads only. Runtime and Agent traffic keep their own network settings.")
                .font(.caption).foregroundStyle(.secondary)
        }
        .disabled(testing)
        .onChange(of: draft) { result = nil }
        .onDisappear { draft = updates.proxy; result = nil }
    }
}
