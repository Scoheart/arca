import GatewayCore
import SwiftUI
import UniformTypeIdentifiers

struct PluginRequest: Identifiable, Sendable {
    let id = UUID()
    var host: PluginHost
    var pinned: Bool
    var action = PluginAction.install
    var item: NativePlugin?
    var selector = ""
    var file: URL?
    var name: String { item?.selector ?? file?.lastPathComponent ?? selector.trimmingCharacters(in: .whitespacesAndNewlines) }
    var valid: Bool {
        if item?.fileBased == true && action == .update { return file != nil }
        if let item, action != .install { return item.editable }
        return file != nil ? host == .opencode : host.accepts(name)
    }

    init(host: PluginHost, pinned: Bool) { self.host = host; self.pinned = pinned }
    init(item: NativePlugin, action: PluginAction) {
        host = item.host
        pinned = true
        self.item = item
        self.action = action
    }
}

extension LibraryStore {
    func applyPlugin(_ plan: PluginRequest) async -> Bool {
        guard !busy, !writing, plan.valid else { return false }
        writing = true
        defer { writing = false }
        let manager = pluginManager
        pluginMessage = "\(plan.action.rawValue) · \(plan.name)…"
        do {
            try await Task.detached(priority: .userInitiated) {
                if plan.action == .install {
                    if let file = plan.file { try manager.installFile(file) }
                    else { try manager.install(plan.name, on: plan.host) }
                } else if let item = plan.item {
                    try manager.perform(plan.action, item: item, replacement: plan.file)
                }
            }.value
            await refresh()
            pluginMessage = "\(plan.host.rawValue) · \(plan.name) · \(plan.action.rawValue) verified. Start a new host session to pick up changes."
            return true
        } catch {
            await refresh()
            pluginMessage = "\(plan.host.rawValue) · \(plan.action.rawValue) failed. \(error.localizedDescription)"
            return false
        }
    }
}

struct PluginReview: View {
    @State private var plan: PluginRequest
    @Environment(\.dismiss) private var dismiss
    let submit: (PluginRequest) -> Void

    init(initial: PluginRequest, submit: @escaping (PluginRequest) -> Void) {
        _plan = State(initialValue: initial)
        self.submit = submit
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Label("\(plan.action.rawValue) Plugin", systemImage: "puzzlepiece.extension.fill")
                .font(.title2.weight(.semibold))
            VStack(alignment: .leading, spacing: 12) {
                if plan.pinned { Text(plan.host.rawValue).font(.headline) }
                else {
                    Picker("Host", selection: $plan.host) {
                        ForEach(PluginHost.allCases) { Text($0.rawValue).tag($0) }
                    }.pickerStyle(.segmented).labelsHidden()
                        .onChange(of: plan.host) { plan.file = nil; plan.selector = "" }
                }
                Text(plan.host.scopeHint).font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Divider()
                if let item = plan.item {
                    Text(item.selector).font(.headline).textSelection(.enabled)
                    if item.fileBased && plan.action == .update { chooseFile }
                    if plan.action == .remove {
                        Text("Remove this user installation. The host may retain cached files and plugin data.")
                    }
                    if plan.action == .update && item.host == .opencode && !item.fileBased {
                        Text("Use the latest npm release. This replaces the current version pin and keeps the switch unchanged.")
                    }
                    if plan.action == .update && item.host == .codex {
                        Text("Refresh the configured Git marketplace if applicable and reinstall the selected plugin.")
                    }
                } else {
                    if plan.file == nil {
                        Text(plan.host == .opencode ? "npm package" : "Plugin from a registered marketplace").font(.headline)
                        TextField(plan.host == .opencode ? "@scope/package" : "name@marketplace", text: $plan.selector)
                            .textFieldStyle(.roundedBorder)
                        if !plan.selector.isEmpty && !plan.valid {
                            Text("Check the name and source. Use the format shown above.").foregroundStyle(.secondary)
                        }
                    }
                    if plan.host == .opencode { chooseFile }
                }
            }.padding(16).frame(maxWidth: .infinity, alignment: .leading).liquidSurface(16)
            if [.install, .update, .enable].contains(plan.action) {
                Label("Plugins can run code with your account’s access. Continue only if you trust the source.",
                      systemImage: "shield.lefthalf.filled")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction).buttonStyle(InlineCommandStyle())
                if plan.action == .remove {
                    Button("Uninstall", role: .destructive) { submit(plan) }.buttonStyle(.glassProminent).tint(.red)
                } else {
                    Button(plan.action.rawValue) { submit(plan) }
                        .buttonStyle(LiquidPrimaryStyle()).disabled(!plan.valid).keyboardShortcut(.defaultAction)
                }
            }
        }.padding(22).frame(width: 480).liquidSheet()
    }

    private var chooseFile: some View {
        HStack {
            Button("Choose Local Script…", systemImage: "doc.badge.plus") {
                let panel = NSOpenPanel()
                let types = plan.item.map { [($0.selector as NSString).pathExtension] } ?? ["js", "ts"]
                panel.allowedContentTypes = types.compactMap { UTType(filenameExtension: $0) }
                panel.allowsMultipleSelection = false
                panel.canChooseDirectories = false
                if panel.runModal() == .OK { plan.file = panel.url }
            }.buttonStyle(.borderless)
            if let file = plan.file {
                Text(file.lastPathComponent).lineLimit(1).truncationMode(.middle).help(file.path)
                Button("Clear", systemImage: "xmark.circle") { plan.file = nil }
                    .labelStyle(.iconOnly).buttonStyle(.plain)
            }
        }
    }
}
