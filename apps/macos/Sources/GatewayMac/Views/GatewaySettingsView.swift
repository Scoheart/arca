import SwiftUI

struct GatewaySettingsView: View {
    @Bindable var store: LibraryStore
    @Bindable var updates: DesktopUpdates
    @State private var confirm = false

    private func preference(_ label: String, isOn: Binding<Bool>) -> some View {
        HStack {
            Text(label)
            Spacer()
            Toggle(label, isOn: isOn).labelsHidden().tint(.blue)
        }
        .accessibilityElement(children: .combine)
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                SettingsPanel("Software Update", symbol: "arrow.down.circle") {
                    HStack {
                        Text("Agent Gateway \(updates.current)")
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
                    Divider()
                    preference("Automatically check for updates", isOn: $updates.automatic)
                    preference("Download updates automatically", isOn: $updates.autoDownload)
                        .disabled(!updates.automatic)
                    Text("Checks at launch and every 6 hours. Installation requires confirmation and waits for Gateway to be idle.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                DesktopProxySection(updates: updates)
                SettingsPanel("Appearance", symbol: "circle.lefthalf.filled") {
                    preference("Animate connection pulses", isOn: Binding(
                        get: { UserDefaults.standard.object(forKey: "pulses") as? Bool ?? true },
                        set: { UserDefaults.standard.set($0, forKey: "pulses") }
                    ))
                    Text("The system Reduce Motion setting takes priority.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .padding(20)
        }
        .toggleStyle(.switch)
        .buttonStyle(.glass)
        .textFieldStyle(LiquidInputStyle())
        .background { LiquidCanvas() }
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
        SettingsPanel("Proxy", symbol: "network") {
            HStack {
                Text("Mode")
                Spacer()
                Picker("Mode", selection: $draft.mode) {
                    ForEach(DesktopProxy.Mode.allCases, id: \.self) { mode in
                        Text(mode.rawValue).tag(mode)
                    }
                }.labelsHidden().pickerStyle(.segmented).frame(width: 355)
            }
            if draft.mode.manual {
                HStack(spacing: 12) {
                    TextField("Host", text: $draft.host, prompt: Text("Host · 127.0.0.1"))
                    TextField("Port", text: $draft.port, prompt: Text("Port · 7890")).frame(width: 120)
                }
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
                .buttonStyle(.link)
                if testing { ProgressView().controlSize(.small) }
                Spacer()
                if draft != updates.proxy {
                    Button("Revert") { draft = updates.proxy }
                    Button("Save Proxy") {
                        do {
                            try updates.saveProxy(draft)
                            draft = updates.proxy
                            result = "Proxy saved."
                        } catch { result = error.localizedDescription }
                    }.buttonStyle(LiquidPrimaryStyle()).disabled(updates.busy)
                }
            }
            if let result {
                Text(result).font(.callout).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.updatesFrequently)
            }
            Text("Applies to update checks and downloads only. Runtime and Agent traffic keep their own network settings.")
                .font(.caption).foregroundStyle(.secondary)
        }
        .disabled(testing)
        .onChange(of: draft) { result = nil }
        .onDisappear { draft = updates.proxy; result = nil }
    }
}

private struct SettingsPanel<Content: View>: View {
    let title: String
    let symbol: String
    let content: Content

    init(_ title: String, symbol: String, @ViewBuilder content: () -> Content) {
        self.title = title
        self.symbol = symbol
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 11) {
            HStack(spacing: 8) {
                Image(systemName: symbol).foregroundStyle(.tint).font(.title3).accessibilityHidden(true)
                Text(title).font(.headline).accessibilityAddTraits(.isHeader)
            }
            content
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .liquidSurface(20)
    }
}
