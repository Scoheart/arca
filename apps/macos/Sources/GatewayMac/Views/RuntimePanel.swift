import SwiftUI
import WebKit
import GatewayCore

struct RuntimePanel: View {
    @Bindable var remote: RemoteStore
    @State private var workspace: URL?
    @State private var tab = "Overview"
    @State private var action: RuntimeAction?
    @Environment(\.dismiss) private var dismiss

    private var busy: Bool { remote.operating || remote.loading }
    private var active: Int64? { remote.snapshot?["concurrency"]?["active"]?.intValue }
    private var supportsDrain: Bool { remote.runtime?.raw["protocolVersion"]?.intValue == 2 }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Label("Runtime", systemImage: "server.rack").font(.title2.bold())
                Spacer()
                Button("Refresh", systemImage: "arrow.clockwise") { Task { await remote.refresh() } }
                    .labelStyle(.iconOnly).buttonStyle(InlineCommandStyle()).help("Refresh").disabled(busy)
                Button("Done") { dismiss() }.keyboardShortcut(.defaultAction)
            }.padding(18)
            Divider()
            if supportsDrain {
                GlassTabStrip(layout: .init(items: ["Overview", "Sessions", "Approvals"],
                                              tabWidth: 108, tabHeight: 30, padding: 3),
                              selection: tab, select: { tab = $0 },
                              accessibilityTitle: { $0 }, hint: { $0 }) { item, active in
                    Text(item).fontWeight(active ? .semibold : .medium)
                }.padding(.top, 12)
            }
            if supportsDrain && tab != "Overview" {
                RuntimeActivity(approvals: tab == "Approvals").id(tab)
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        service
                        if let runtime = remote.runtime {
                            cloud(runtime)
                            if let url = runtime.console { console(url) }
                        } else if remote.isOnline {
                            Text("Cloud status unavailable. Local controls remain available.")
                        }
                        if let error = remote.error { Text(error).foregroundStyle(.secondary) }
                    }.padding(18)
                }
            }
        }
        .groupBoxStyle(LiquidBoxStyle())
        .labeledContentStyle(RuntimeFieldStyle())
        .frame(minWidth: 490, idealWidth: 580, minHeight: 390, idealHeight: 490).liquidSheet()
        .sheet(isPresented: Binding(get: { workspace != nil }, set: { if !$0 { workspace = nil } })) {
            if let workspace {
                VStack(spacing: 0) {
                    HStack {
                        Label(workspace.host ?? "Workspace", systemImage: "globe")
                        Spacer()
                        Link("Open in browser", destination: workspace)
                        Button("Done") { self.workspace = nil }
                    }.padding(12)
                    Divider()
                    WebView(url: workspace)
                }.frame(minWidth: 680, idealWidth: 1000, minHeight: 430, idealHeight: 680).liquidSheet()
            }
        }
        .confirmationDialog(action?.rawValue ?? "Runtime", isPresented: Binding(
            get: { action != nil }, set: { if !$0 { action = nil } }
        ), titleVisibility: .visible, presenting: action) { selected in
            Button(selected.rawValue, role: selected == .uninstall ? .destructive : nil) { Task { await remote.performRuntime(selected) } }
            Button("Cancel", role: .cancel) {}
        } message: { selected in
            switch selected {
            case .disconnect: Text("Cloud commands and event delivery will pause. The device stays paired.")
            case .connect: Text("Resume tasks and event delivery using this device’s existing sharing settings.")
            case .install: Text("Install the bundled service for this user and start it at login. No device is paired automatically.")
            case .upgrade, .repair: Text("Restart the managed service when idle. Settings, devices and sessions stay on this Mac.")
            case .uninstall: Text("Remove the service, login item and agrctl. Keep your configuration and history. Automatic installation stays off until you reinstall.")
            case .start: Text("Start the installed service and its configured connections.")
            default: Text("This affects all remote connections on this Mac. Active turns block shutdown.")
            }
        }
        .task {
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(10))
                guard !Task.isCancelled else { break }
                if !busy && action == nil && workspace == nil { await remote.refreshCloud() }
            }
        }
    }

    private func control(_ value: RuntimeAction) -> some View {
        Button(value.rawValue) { action = value }.buttonStyle(InlineCommandStyle())
            .foregroundStyle(value == .uninstall ? Color.red : Color.primary).disabled(busy)
    }

    private var service: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 10) {
                LabeledContent("Local service", value: remote.isOnline ? "Running" : "Unavailable")
                    .font(.headline)
                if let message = remote.setupMessage {
                    Label(message, systemImage: "info.circle").font(.callout).foregroundStyle(.secondary)
                }
                if remote.isOnline {
                    LabeledContent("Codex transport", value: remote.snapshot?["transport"]?.boolValue == true ? "Running" : "Offline")
                    LabeledContent("Active turns", value: active.map(String.init) ?? "Unknown")
                    LabeledContent("Remote profiles", value: String(remote.hosts.filter { $0["enabled"]?.boolValue == true }.count))
                    if !supportsDrain { Text("Update the service to enable safe stop and restart.").foregroundStyle(.secondary) }
                    Divider()
                    HStack(spacing: 15) {
                        control(.restart)
                        control(.stop).foregroundStyle(.red)
                    }.disabled(!supportsDrain || active != 0)
                } else {
                    if !RuntimeAction.availablePackages.contains(.install) { control(.start) }
                }
                if !RuntimeAction.availablePackages.isEmpty {
                    Divider()
                    if case let .managed(version) = RuntimePlan.current() {
                        LabeledContent("Installed version", value: version ?? "Unversioned")
                    }
                    LabeledContent("Included with Desktop", value: RuntimePlan.version)
                    HStack(spacing: 10) {
                        ForEach(RuntimeAction.availablePackages) { action in control(action) }
                    }.disabled(remote.isOnline && (!supportsDrain || active != 0))
                }
            }.padding(8)
        }
    }

    private func cloud(_ runtime: RuntimeSnapshot) -> some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("AI Gateway").font(.headline)
                    Spacer()
                    Text(runtime.health).font(.callout).foregroundStyle(.secondary)
                }
                if runtime.bound {
                    if runtime.raw["connected"]?.boolValue != nil {
                        Toggle(isOn: Binding(
                            get: { runtime.running },
                            set: { value in
                                guard value != runtime.running, !busy, value || active == 0 else { return }
                                action = value ? .connect : .disconnect
                            }
                        )) {
                            HStack { Text("Cloud sync"); Spacer() }
                        }
                        .toggleStyle(.switch).tint(.blue)
                        .disabled(busy || (runtime.running && active != 0))
                        .help("Changes require confirmation. Sync can only be paused when idle.")
                    }
                    if let device = runtime.raw["deviceId"]?.stringValue {
                        LabeledContent("Device", value: device).textSelection(.enabled)
                    }
                    if let last = runtime.lastSync {
                        LabeledContent("Last successful sync", value: last.formatted())
                    }
                    LabeledContent("Cloud access", value: "\(runtime.allowed.count) allowed · \(runtime.exclusive.count) cloud only")
                    LabeledContent("Share message content", value: runtime.raw["shareContent"]?.boolValue == true ? "On" : "Off")
                    LabeledContent("Delivery backlog", value: "\(runtime.raw["pendingEvents"]?.intValue ?? 0) events · \(runtime.raw["pendingReceipts"]?.intValue ?? 0) receipts")
                    if let n = runtime.raw["pendingApprovals"]?.intValue { LabeledContent("Pending cloud approvals", value: String(n)) }
                } else { Text("Pair this Mac with agrctl runtime bind to enable cloud tasks.").foregroundStyle(.secondary) }
            }.padding(8)
        }
    }

    private func console(_ url: URL) -> some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 10) {
                Label(url.host ?? "Workspace", systemImage: "arrow.up.right.square").font(.headline)
                Text("Sign in to manage devices, schedule tasks and review usage.").foregroundStyle(.secondary)
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 120), alignment: .leading)], alignment: .leading, spacing: 10) {
                    ForEach(["overview", "devices", "instances", "policies", "tasks", "sessions", "approvals"], id: \.self) { page in
                        Button(page.capitalized) { workspace = url.appending(path: page) }.buttonStyle(.link)
                    }
                }
            }.padding(8)
        }
    }
}

private struct RuntimeFieldStyle: LabeledContentStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            configuration.label.foregroundStyle(.secondary)
            Spacer(minLength: 0)
            configuration.content.multilineTextAlignment(.trailing).monospacedDigit()
        }
    }
}
