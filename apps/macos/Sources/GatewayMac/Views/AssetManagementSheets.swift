import AppKit
import SwiftUI
import GatewayCore

struct AssetComposerSheet: View {
    let store: LibraryStore
    @Environment(\.dismiss) private var dismiss
    let target: Agent?
    let didAdd: () -> Void
    @State private var showProviders = false
    let category: AssetCategory
    @State private var editor: ComposerDrafts
    @State private var search = RegistrySearch()
    @State private var providerProtocolOptions = [String]()
    @State private var resolvedProvider: String?
    @State private var saving = false
    @State private var message: String?
    private var draft: AssetDraft { editor.active }

    init(store: LibraryStore, category: AssetCategory, initialDraft: AssetDraft? = nil,
         registryRecipe: MCPRecipe? = nil, target: Agent? = nil, didAdd: @escaping () -> Void = {}) {
        self.target = target
        self.didAdd = didAdd
        self.store = store
        self.category = category
        let source = ComposerSource.initial(category, templates: GatewayDirectory.packaged?.templates ?? [])
        _editor = State(initialValue: ComposerDrafts(source: source, initial: initialDraft ?? registryRecipe.map(AssetDraft.init(recipe:))))
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                if let target {
                    AgentGlyph(agent: target, cache: store.marks, size: 38)
                } else {
                    ResourceMark(kind: category, size: 20).foregroundStyle(category.ink).frame(width: 38, height: 38)
                        .liquidSurface(11)
                }
                VStack(alignment: .leading, spacing: 3) {
                    Text(category.addTitle)
                        .font(.system(size: 18, weight: .semibold)).tracking(-0.3)
                    Text(target.map { "\($0.name) · \($0.kind)" } ?? "Capability Library")
                        .foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                }
                Spacer(minLength: 0)
                ComposerSourcePicker(selection: editor.source) { value in
                    guard !saving else { return }
                    editor.select(value)
                    message = nil
                }.disabled(saving)
            }
            .padding(.horizontal, 22).padding(.vertical, 16)
            Divider()
            if editor.browsing {
                RegistryPicker(store: store, category: category, search: $search) {
                    editor.review($0)
                    message = nil
                }.padding(.horizontal, 22).padding(.vertical, 14).frame(height: 358)
            } else {
                ViewThatFits(in: .vertical) {
                    fields.fixedSize(horizontal: false, vertical: true)
                    ScrollView { fields }.frame(height: 350)
                }
                .frame(maxHeight: 350)
                .fixedSize(horizontal: false, vertical: true)
                .disabled(saving)
            }
            Divider()
            HStack(spacing: 10) {
                if editor.source == .registry && !editor.browsing {
                    Button("Results", systemImage: "chevron.left") { editor.back(); message = nil }
                        .buttonStyle(InlineCommandStyle()).disabled(saving)
                }
                if saving { ProgressView().controlSize(.small) }
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }.disabled(saving)
                    .keyboardShortcut(.cancelAction)
                if category == .skills && editor.source == .manual {
                    Button("Choose Skill Folder…") { chooseSkillFolder() }
                        .buttonStyle(LiquidPrimaryStyle())
                        .disabled(saving || store.writing)
                } else if !editor.browsing {
                    Button(category.addTitle) { Task { await save() } }
                        .buttonStyle(LiquidPrimaryStyle())
                        .disabled(!valid || saving || store.writing)
                }
            }
            .controlSize(.large)
            .padding(.horizontal, 24).padding(.vertical, 14)
        }
        .frame(width: 554).liquidSheet()
        .interactiveDismissDisabled(saving)
        .navigationTitle(category.addTitle)
        .task(id: providerRequest) { await refreshProviderProtocols() }
    }

    private var providerRequest: String? {
        guard category == .models, !editor.browsing, draft.newProvider == nil, !draft.provider.isEmpty else { return nil }
        return editor.source.rawValue + "/" + draft.provider
    }

    private var fields: some View {
        VStack(alignment: .leading, spacing: 16) {
            switch category {
            case .models:
                modelFields
            case .mcp:
                serverFields
            case .skills, .subagents, .startup, .hooks:
                if category == .skills && !draft.isSkillTemplate {
                    Label("Choose a folder containing SKILL.md. The folder name becomes the Skill ID.", systemImage: "folder")
                        .fixedSize(horizontal: false, vertical: true)
                } else {
                    definitionFields
                }
                if category == .skills, target?.hasSkillTarget == false {
                    hint("This Agent has no native Skill target. The assignment stays in Gateway.")
                }
            }
            if let note = draft.registryNote { hint(note) }
            if draft.needsEnvironment && draft.transport == .stdio {
                Toggle("I configured the required environment variables", isOn: $editor.active.environmentReviewed)
                    .toggleStyle(.checkbox).controlSize(.regular)
            }
            if draft.hasPlaceholders && category == .mcp {
                hint("Replace the placeholders with your local values before adding.")
            }
            if let message {
                Label(message, systemImage: "exclamationmark.triangle")
                    .font(.callout).fixedSize(horizontal: false, vertical: true)
            }
        }
        .textFieldStyle(LiquidInputStyle()).controlSize(.large)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 24).padding(.vertical, 16)
    }

    @ViewBuilder private var definitionFields: some View {
        field("Name") { TextField("Name", text: $editor.active.identifier, prompt: Text("e.g. code-review")) }
        if category == .hooks {
            field("Event") { TextField("Event", text: $editor.active.title, prompt: Text("e.g. Stop")) }
            field("Command") { TextField("Command", text: $editor.active.command).monospaced() }
        } else {
            field("Instructions") {
                TextField("Instructions", text: $editor.active.instructions, axis: .vertical).lineLimit(4...8)
            }
        }
        if category != .skills { hint("After saving, choose Apply on the Agent page to review native changes.") }
    }

    @ViewBuilder private var serverFields: some View {
        HStack(alignment: .top, spacing: 16) {
            field("Server name") {
                TextField("Server name", text: $editor.active.identifier, prompt: Text("e.g. filesystem"))
            }
            field("Transport") {
                GlassTabStrip(layout: .init(items: MCPTransport.allCases, tabWidth: 92, tabHeight: 30, padding: 3),
                              selection: draft.transport, select: { editor.active.transport = $0 },
                              accessibilityTitle: { $0 == .stdio ? "Command" : "HTTP" },
                              hint: { $0 == .stdio ? "Local command" : "Remote endpoint" }) { value, active in
                    Text(value == .stdio ? "Command" : "HTTP").fontWeight(active ? .semibold : .medium)
                }
            }.frame(width: 196)
        }
        if draft.transport == .http {
            field("Endpoint URL") {
                TextField("Endpoint URL", text: $editor.active.endpoint, prompt: Text("https://example.com/mcp")).monospaced()
            }
            hint("Use an HTTP or HTTPS address without embedded credentials.")
        } else {
            field("Executable command") {
                TextField("Executable command", text: $editor.active.command, prompt: Text("e.g. npx or /usr/local/bin/node"))
                    .monospaced()
            }
            field("Arguments", note: "Optional · One per line") {
                TextField("Arguments", text: $editor.active.argumentsText, prompt: Text("e.g. --verbose"), axis: .vertical)
                    .lineLimit(3...6).monospaced()
            }
            hint("Arguments go directly to the executable without a shell. Keep credentials out of arguments.")
        }
    }

    @ViewBuilder private var modelFields: some View {
        HStack(alignment: .top, spacing: 16) {
            field("Profile ID") { TextField("Profile ID", text: $editor.active.identifier) }
            field("Display name") { TextField("Display name", text: $editor.active.title) }
        }
        HStack(alignment: .top, spacing: 16) {
            field("Model ID") { TextField("Model ID", text: $editor.active.model) }
            field("Vendor") { TextField("Vendor", text: $editor.active.vendor) }
        }
        HStack(alignment: .top, spacing: 16) {
            field("Provider") {
                Picker("Provider", selection: $editor.active.provider) {
                    Text("Choose a provider").tag("")
                    if let proposed = draft.offeredProvider {
                        Text("\(proposed.name) · New").tag(proposed.id)
                    }
                    ForEach(store.providerChoices.filter { draft.matches.count < 2 || draft.matches.contains($0.id) }) {
                        Text($0.name).tag($0.id)
                    }
                }
            }
            field("Protocol") {
                if let provider = draft.newProvider {
                    Text(provider.endpoint.protocolName).font(.callout).frame(height: 32)
                } else if resolvedProvider == providerRequest && !providerProtocolOptions.isEmpty {
                    Picker("Protocol", selection: $editor.active.protocolName) {
                        ForEach(providerProtocolOptions, id: \.self) { Text($0).tag($0) }
                    }
                } else {
                    Text(draft.provider.isEmpty ? "Choose a provider first" : "Reading provider…")
                        .foregroundStyle(.secondary).font(.callout).frame(height: 32)
                }
            }
        }
        if let proposed = draft.newProvider {
            Label("Also create \(proposed.name) · \(proposed.endpoint.destination.absoluteString)", systemImage: "plus.circle")
                .font(.caption).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
        } else if draft.matches.count > 1 {
            hint("Several accounts match. Choose the provider to use for this model.")
        } else if draft.provider.isEmpty, editor.source == .registry {
            hint("Choose a local provider or configure the endpoint in Manage Providers.")
        }
        HStack {
            Button("Manage Providers…") { showProviders = true }
                .buttonStyle(.link).controlSize(.regular)
                .sheet(isPresented: $showProviders) {
                    ProviderManagementSheet(store: store, initialTemplate: draft.providerTemplate) { id in
                        editor.active.offeredProvider = nil
                        editor.active.providerTemplate = nil
                        editor.active.matches = []
                        editor.active.provider = id
                    }
                }
            Spacer()
            Text("Credentials stay local.").font(.caption).foregroundStyle(.secondary)
        }
    }

    private func field<Content: View>(_ name: String, note: String? = nil,
                                      @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(name).font(.system(size: 12, weight: .medium)).accessibilityHidden(true)
                if let note {
                    Spacer()
                    Text(note).font(.caption).foregroundStyle(.secondary)
                }
            }
            content().labelsHidden().frame(maxWidth: .infinity, alignment: .leading)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    private func hint(_ text: String) -> some View {
        Label(text, systemImage: "info.circle")
            .font(.system(size: 11.5)).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
    }

    private var valid: Bool {
        let key = draft.identifier.trimmingCharacters(in: .whitespacesAndNewlines)
        guard gatewayValidAssetID(key), !key.hasPrefix("."), !key.contains("\\") else { return false }
        if category.definitionFolder != nil {
            let fields = category == .hooks ? [draft.title, draft.command] : [draft.instructions]
            guard key.range(of: #"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"#, options: .regularExpression) != nil else { return false }
            if category == .hooks && draft.title.range(of: #"^[A-Za-z][A-Za-z0-9]+$"#, options: .regularExpression) == nil { return false }
            return target != nil && fields.allSatisfy { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
        }
        if category == .skills {
            return draft.isSkillTemplate && draft.identifier.range(of: #"^[a-z0-9][a-z0-9-]{0,63}$"#, options: .regularExpression) != nil
                && !draft.instructions.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        }
        if category == .models {
            let known = store.providerChoices.map(\.id)
            if let proposed = draft.newProvider {
                guard !known.contains(proposed.id) else { return false }
            } else {
                guard providerRequest != nil, resolvedProvider == providerRequest else { return false }
            }
            return gatewayValidModelDefinition(name: draft.title, modelID: draft.model, providerID: draft.provider,
                                               knownProviderIDs: known + [draft.newProvider?.id].compactMap { $0 })
        }
        guard !draft.hasPlaceholders else { return false }
        if draft.transport == .stdio {
            return !draft.command.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                && gatewaySafeCommandArguments(draft.argumentsText) && (!draft.needsEnvironment || draft.environmentReviewed)
        }
        return gatewayValidHTTPSEndpoint(draft.endpoint)
    }

    private func refreshProviderProtocols() async {
        resolvedProvider = nil
        providerProtocolOptions = []
        if let proposed = draft.newProvider {
            editor.active.protocolName = proposed.endpoint.protocolName
            return
        }
        guard let request = providerRequest else { return }
        let details = try? await store.providerDetails(draft.provider)
        guard !Task.isCancelled, providerRequest == request else { return }
        guard let details else { message = "Could not read the provider. Check Manage Providers."; return }
        providerProtocolOptions = details.protocols.keys.sorted()
        editor.active.resolveProtocols(providerProtocolOptions, preferred: details.protocolName)
        resolvedProvider = request
    }

    private func save() async {
        guard !saving, valid, !editor.browsing else { return }
        saving = true
        defer { saving = false }
        let key = draft.identifier.trimmingCharacters(in: .whitespacesAndNewlines)
        let record: [String: Any]
        let storageKey: String
        switch category {
        case .models:
            storageKey = key
            record = draft.modelRecord
        case .mcp:
            storageKey = key + (draft.transport == .http ? "::http" : "::stdio")
            let config: [String: Any]
            if draft.transport == .http {
                config = ["url": draft.endpoint.trimmingCharacters(in: .whitespacesAndNewlines)]
            } else {
                let args = draft.argumentsText.split(whereSeparator: \.isNewline).map(String.init)
                config = ["command": draft.command.trimmingCharacters(in: .whitespacesAndNewlines), "args": args]
            }
            record = ["name": key, "config": config]
        case .skills:
            do {
                let folder = try draft.stageSkill()
                defer { try? FileManager.default.removeItem(at: folder) }
                await importFolder(folder, id: key)
            } catch { message = error.localizedDescription }
            return
        case .subagents, .startup, .hooks:
            storageKey = key
            record = draft.definitionRecord(category)
        }
        if let target {
            await add(to: target, key: storageKey, record: record)
            return
        }
        let outcome = await store.createAsset(category: category, key: storageKey, record: record, newProvider: draft.newProvider)
        guard let outcome else { message = store.operationMessage; return }
        message = gatewayWriteMessage("Add capability", outcome)
        if outcome.disposition == .applied { dismiss() }
    }

    private func add(to target: Agent, key: String, record: [String: Any], folder: URL? = nil) async {
        guard let result = await store.addToAgent(target.id, category: category, key: key,
                                                  record: record, skillFolder: folder, newProvider: draft.newProvider) else {
            message = store.operationMessage
            return
        }
        guard [.applied, .pending, .noOp].contains(result.disposition) else {
            message = result.detail ?? store.operationMessage
            return
        }
        didAdd()
        dismiss()
    }

    private func chooseSkillFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = "Import Skill"
        guard panel.runModal() == .OK, let folder = panel.url else { return }
        let id = folder.lastPathComponent
        Task {
            saving = true
            defer { saving = false }
            await importFolder(folder, id: id)
        }
    }

    private func importFolder(_ folder: URL, id: String) async {
        if let target {
            await add(to: target, key: id, record: [:], folder: folder)
            return
        }
        guard let outcome = await store.importSkill(from: folder, id: id) else { message = store.operationMessage; return }
        message = gatewayWriteMessage("Import Skill", outcome)
        if outcome.disposition == .applied { dismiss() }
    }
}

struct ComposerSourcePicker: View {
    let selection: ComposerSource
    let select: (ComposerSource) -> Void
    var body: some View {
        GlassTabStrip(layout: .init(items: ComposerSource.allCases, tabWidth: 98, tabHeight: 30, padding: 3),
                      selection: selection, select: select, accessibilityTitle: { $0.rawValue },
                      hint: { $0 == .registry ? "Choose a public template" : "Enter your own details" }) { item, active in
            Text(item.rawValue).font(.system(size: 12, weight: active ? .semibold : .medium))
        }.accessibilityLabel("Source")
    }
}

struct AssetEditorSheet: View {
    let store: LibraryStore
    let asset: Asset
    @Environment(\.dismiss) private var dismiss
    @State private var title: String
    @State private var model: String
    @State private var vendor: String
    @State private var protocolName: String
    @State private var description: String
    @State private var saving = false
    @State private var message: String?
    @State private var expectedRevision: String?
    @State private var revisionLoading = true

    init(store: LibraryStore, asset: Asset) {
        self.store = store
        self.asset = asset
        _title = State(initialValue: asset.title)
        _model = State(initialValue: asset.modelInfo?.model ?? "")
        _vendor = State(initialValue: asset.modelInfo?.vendor ?? "")
        _protocolName = State(initialValue: asset.modelInfo?.api ?? "")
        _description = State(initialValue: asset.detail)
    }

    var body: some View {
        Form {
            Text("ID: \(asset.key)").font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            switch asset.category {
            case .models:
                TextField("Display name", text: $title)
                TextField("Model ID", text: $model)
                TextField("Vendor", text: $vendor)
                TextField("Protocol", text: $protocolName)
            case .mcp:
                TextField("Server name", text: $title)
            case .skills:
                TextField("Description", text: $description, axis: .vertical).lineLimit(2...5)
            default: EmptyView()
            }
            if let message { Text(message).font(.caption).foregroundStyle(.secondary) }
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }
                Button("Save changes") { Task { await save() } }
                    .buttonStyle(LiquidPrimaryStyle())
                    .disabled(saving || store.writing || revisionLoading || expectedRevision == nil)
            }
        }
        .padding(22)
        .frame(width: 430).liquidSheet()
        .navigationTitle("Edit Capability")
        .task { await loadRevision() }
    }

    private func loadRevision() async {
        do { expectedRevision = try await store.assetRevision(asset) }
        catch { message = "Could not lock this version for editing: \(error.localizedDescription)" }
        revisionLoading = false
    }

    private func save() async {
        guard let expectedRevision else { return }
        saving = true
        defer { saving = false }
        let fields: [String: Any]
        switch asset.category {
        case .models: fields = ["name": title, "model": model, "model_vendor": vendor, "protocol": protocolName]
        case .mcp: fields = ["name": title]
        case .skills: fields = ["description": description]
        default: return
        }
        let outcome = await store.updateAsset(asset, fields: fields, expectedRevision: expectedRevision)
        guard let outcome else { message = store.operationMessage; return }
        message = gatewayWriteMessage("Edit capability", outcome)
        if outcome.disposition == .applied { dismiss() }
    }
}
