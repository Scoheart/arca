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
    @State private var source = ComposerSource.registry
    @State private var chosen: String?

    private var suggestions: [GatewayDirectory.Template] {
        GatewayDirectory.packaged?.plugins(for: plan.host) ?? []
    }

    private var submission: PluginRequest {
        guard plan.item == nil, source == .registry, !suggestions.isEmpty else { return plan }
        var request = plan
        request.file = nil
        request.selector = suggestions.first { $0.id == chosen }?.selector ?? ""
        return request
    }
    @Environment(\.dismiss) private var dismiss
    let submit: (PluginRequest) -> Void

    init(initial: PluginRequest, submit: @escaping (PluginRequest) -> Void) {
        _plan = State(initialValue: initial)
        self.submit = submit
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Label("\(plan.action.rawValue) Plugin", systemImage: "puzzlepiece.extension.fill")
                    .font(.title2.weight(.semibold))
                Spacer()
                if plan.item == nil && !suggestions.isEmpty {
                    ComposerSourcePicker(selection: source) { source = $0 }
                }
            }
            VStack(alignment: .leading, spacing: 12) {
                if plan.pinned { Text(plan.host.rawValue).font(.headline) }
                else {
                    GlassTabStrip(layout: .init(items: PluginHost.allCases, tabWidth: 130, tabHeight: 30, padding: 3),
                                  selection: plan.host, select: { host in
                        guard host != plan.host else { return }
                        plan.host = host
                        plan.file = nil
                        plan.selector = ""
                        chosen = nil
                    }, accessibilityTitle: { $0.rawValue }, hint: { $0.rawValue }) { host, active in
                        Text(host.rawValue).fontWeight(active ? .semibold : .medium)
                    }.accessibilityLabel("Host")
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
                } else if source == .registry && !suggestions.isEmpty {
                    ForEach(suggestions) { item in
                        Button { chosen = item.id } label: {
                            HStack(spacing: 10) {
                                Image(systemName: chosen == item.id ? "checkmark.circle.fill" : "circle")
                                    .foregroundStyle(chosen == item.id ? Color.accentColor : Color.secondary)
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(item.name).font(.headline)
                                    Text(item.selector ?? "").font(.caption.monospaced()).foregroundStyle(.secondary)
                                }
                                Spacer()
                            }.padding(9).contentShape(Rectangle())
                                .background(Color.accentColor.opacity(chosen == item.id ? 0.09 : 0), in: .rect(cornerRadius: 12))
                        }.buttonStyle(.plain).help(item.summary).accessibilityAddTraits(chosen == item.id ? .isSelected : [])
                    }
                } else {
                    if plan.file == nil {
                        Text(plan.host == .opencode ? "npm package" : "Plugin from a registered marketplace").font(.headline)
                        TextField(plan.host == .opencode ? "@scope/package" : "name@marketplace", text: $plan.selector)
                            .textFieldStyle(LiquidInputStyle())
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
                    Button(plan.action.rawValue) { submit(submission) }
                        .buttonStyle(LiquidPrimaryStyle()).disabled(!submission.valid).keyboardShortcut(.defaultAction)
                }
            }
        }.padding(22).frame(width: 528).liquidSheet()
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
