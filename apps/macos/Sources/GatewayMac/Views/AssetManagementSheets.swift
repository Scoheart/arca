import AppKit
import SwiftUI
import GatewayCore

enum MCPTransport: String, CaseIterable, Identifiable {
    case stdio, http
    var id: String { rawValue }
}

func gatewaySuggestedProfileID(providerID: String, modelID: String) -> String {
    let raw = providerID + "-" + modelID
    return String(raw.map { $0.isLetter || $0.isNumber || $0 == "-" || $0 == "_" || $0 == "." ? $0 : "-" })
        .replacingOccurrences(of: "--", with: "-")
}

func gatewaySafeRegistryMCPURL(_ recipe: MCPRecipe) -> String? {
    guard recipe.requiredVariables.isEmpty,
          let row = try? JSONSerialization.jsonObject(with: recipe.rawJSON) as? [String: Any],
          let server = row["server"] as? [String: Any],
          let remotes = server["remotes"] as? [[String: Any]] else { return nil }
    for remote in remotes {
        guard (remote["headers"] as? [String: Any] ?? [:]).isEmpty,
              let value = remote["url"] as? String,
              let components = URLComponents(string: value), components.scheme?.lowercased() == "https",
              components.host != nil, components.user == nil, components.password == nil,
              components.query == nil else { continue }
        return components.url?.absoluteString
    }
    return nil
}

struct AssetComposerSheet: View {
    let store: LibraryStore
    @Environment(\.dismiss) private var dismiss
    let target: Agent?
    let didAdd: () -> Void
    @State private var showProviders = false
    @State private var category: AssetCategory
    @State private var identifier = ""
    @State private var title = ""
    @State private var model = ""
    @State private var vendor = ""
    @State private var provider = ""
    @State private var protocolName = "openai-completions"
    @State private var endpoint = ""
    @State private var command = ""
    @State private var argumentsText = ""
    @State private var transport = MCPTransport.stdio
    @State private var description = ""
    @State private var providerProtocolOptions = [String]()
    @State private var saving = false
    @State private var message: String?
    @State private var registryNote: String?

    init(store: LibraryStore, category: AssetCategory, registryModel: ModelCatalogEntry? = nil,
         providerID: String? = nil, registryRecipe: MCPRecipe? = nil,
         target: Agent? = nil, didAdd: @escaping () -> Void = {}) {
        self.target = target
        self.didAdd = didAdd
        self.store = store
        _category = State(initialValue: category)
        if let registryModel {
            _identifier = State(initialValue: gatewaySuggestedProfileID(providerID: registryModel.providerID, modelID: registryModel.modelID))
            _title = State(initialValue: registryModel.name)
            _model = State(initialValue: registryModel.modelID)
            _vendor = State(initialValue: registryModel.providerID)
            _provider = State(initialValue: providerID ?? "")
            _registryNote = State(initialValue: "AI Registry · \(registryModel.providerName) · \(registryModel.modelID). This entry is not installed until you add the profile.")
        }
        if let registryRecipe {
            _identifier = State(initialValue: registryRecipe.name)
            _title = State(initialValue: registryRecipe.name)
            if let url = gatewaySafeRegistryMCPURL(registryRecipe) {
                _transport = State(initialValue: .http)
                _endpoint = State(initialValue: url)
                _registryNote = State(initialValue: "AI Registry recipe · review the remote target before adding it. This does not connect or execute the server.")
            } else {
                _registryNote = State(initialValue: "This recipe requires configuration or is not a credential-free HTTPS remote. Configure it manually before adding; missing variables will not be saved.")
            }
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                if let target {
                    AgentGlyph(agent: target, cache: store.marks, size: 38)
                } else {
                    Image(systemName: category.symbol).font(.title2).frame(width: 38, height: 38)
                        .background(.quaternary, in: RoundedRectangle(cornerRadius: 10))
                }
                VStack(alignment: .leading, spacing: 3) {
                    Text(target == nil ? "Add Capability" : category.addTitle)
                        .font(.system(size: 18, weight: .semibold)).tracking(-0.3)
                    Text(target.map { "\($0.name) · \($0.kind)" } ?? "Capability Library")
                        .foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 24).padding(.vertical, 18)
            Divider()
            ViewThatFits(in: .vertical) {
                fields.fixedSize(horizontal: false, vertical: true)
                ScrollView { fields }.frame(height: 350)
            }
            .frame(maxHeight: 350)
            .fixedSize(horizontal: false, vertical: true)
            Divider()
            HStack(spacing: 10) {
                if saving { ProgressView().controlSize(.small) }
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }.disabled(saving)
                    .keyboardShortcut(.cancelAction)
                if category == .skills {
                    Button("Choose Skill Folder…") { chooseSkillFolder() }
                        .buttonStyle(.borderedProminent)
                        .disabled(saving || store.writing)
                } else {
                    Button(target == nil ? "Add Capability" : category.addTitle) { Task { await save() } }
                        .buttonStyle(.borderedProminent)
                        .disabled(!valid || saving || store.writing)
                }
            }
            .controlSize(.large)
            .padding(.horizontal, 24).padding(.vertical, 14)
        }
        .frame(width: 536)
        .interactiveDismissDisabled(saving)
        .navigationTitle(target == nil ? "Add Capability" : category.addTitle)
        .task { await refreshProviderProtocols() }
        .onChange(of: provider) { _, _ in Task { await refreshProviderProtocols() } }
    }

    private var fields: some View {
        VStack(alignment: .leading, spacing: 16) {
            if target == nil {
                Picker("Category", selection: $category) {
                    ForEach([AssetCategory.models, .mcp, .skills]) { item in Text(item.title).tag(item) }
                }.pickerStyle(.segmented).labelsHidden()
            }
            switch category {
            case .models:
                modelFields
            case .mcp:
                serverFields
            case .skills:
                Label("Choose a folder containing SKILL.md. The folder name becomes the Skill ID.", systemImage: "folder")
                    .fixedSize(horizontal: false, vertical: true)
                if target?.hasSkillTarget == false {
                    hint("This Agent has no native Skill target. The assignment stays in Gateway.")
                }
            case .subagents, .startup, .hooks:
                field("Name") { TextField("Name", text: $identifier, prompt: Text("e.g. code-review")) }
                if category == .hooks {
                    field("Event") { TextField("Event", text: $title, prompt: Text("e.g. Stop")) }
                    field("Command") { TextField("Command", text: $command).monospaced() }
                } else {
                    field("Instructions") {
                        TextField("Instructions", text: $description, prompt: Text("Describe the Agent’s role and tasks"), axis: .vertical)
                            .lineLimit(4...8)
                    }
                }
                hint("After saving, choose Apply on the Agent page to review native changes.")
            }
            if let registryNote { hint(registryNote) }
            if let message {
                Label(message, systemImage: "exclamationmark.triangle")
                    .font(.callout).fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.updatesFrequently)
            }
        }
        .textFieldStyle(.roundedBorder).controlSize(.large)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 24).padding(.vertical, 18)
    }

    @ViewBuilder private var serverFields: some View {
        HStack(alignment: .top, spacing: 16) {
            field("Server name") {
                TextField("Server name", text: $identifier, prompt: Text("e.g. filesystem"))
            }
            field("Transport") {
                Picker("Transport", selection: $transport) {
                    Text("Command").tag(MCPTransport.stdio)
                    Text("HTTP").tag(MCPTransport.http)
                }.pickerStyle(.segmented)
            }.frame(width: 196)
        }
        if transport == .http {
            field("Endpoint URL") {
                TextField("Endpoint URL", text: $endpoint, prompt: Text("https://example.com/mcp")).monospaced()
            }
            hint("Use an HTTP or HTTPS address without embedded credentials.")
        } else {
            field("Executable command") {
                TextField("Executable command", text: $command, prompt: Text("e.g. npx or /usr/local/bin/node"))
                    .monospaced()
            }
            field("Arguments", note: "Optional · One per line") {
                TextField("Arguments", text: $argumentsText, prompt: Text("Enter each argument on a separate line"), axis: .vertical)
                    .lineLimit(3...6).monospaced()
            }
            hint("Arguments go directly to the executable without a shell. Keep credentials out of arguments.")
        }
    }

    @ViewBuilder private var modelFields: some View {
        HStack(alignment: .top, spacing: 16) {
            field("Profile ID") { TextField("Profile ID", text: $identifier) }
            field("Display name") { TextField("Display name", text: $title) }
        }
        HStack(alignment: .top, spacing: 16) {
            field("Model ID") { TextField("Model ID", text: $model) }
            field("Vendor") { TextField("Vendor", text: $vendor) }
        }
        HStack(alignment: .top, spacing: 16) {
            field("Provider") {
                Picker("Provider", selection: $provider) {
                    Text("Choose a provider").tag("")
                    ForEach(store.providerChoices) { item in Text(item.name).tag(item.id) }
                }
            }
            field("Protocol") {
                if providerProtocolOptions.isEmpty {
                    TextField("Protocol", text: $protocolName)
                } else {
                    Picker("Protocol", selection: $protocolName) {
                        ForEach(providerProtocolOptions, id: \.self) { Text($0).tag($0) }
                    }
                }
            }
        }
        Button("Manage Providers…") { showProviders = true }
            .buttonStyle(.link).controlSize(.regular)
            .sheet(isPresented: $showProviders) { ProviderManagementSheet(store: store) { provider = $0 } }
        hint("Credentials are managed separately and are never included in registry templates.")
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
        let key = identifier.trimmingCharacters(in: .whitespacesAndNewlines)
        guard gatewayValidAssetID(key), !key.hasPrefix("."), !key.contains("\\") else { return false }
        if category.definitionFolder != nil {
            let fields = category == .hooks ? [title, command] : [description]
            guard key.range(of: #"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"#, options: .regularExpression) != nil else { return false }
            if category == .hooks && title.range(of: #"^[A-Za-z][A-Za-z0-9]+$"#, options: .regularExpression) == nil { return false }
            return target != nil && fields.allSatisfy { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
        }
        if category == .models {
            return gatewayValidModelDefinition(name: title, modelID: model, providerID: provider,
                                               knownProviderIDs: store.providerChoices.map(\.id))
        }
        if category == .mcp {
            if transport == .stdio {
                return !command.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                    && gatewaySafeCommandArguments(argumentsText)
            }
            return gatewayValidHTTPSEndpoint(endpoint)
        }
        return false
    }

    private func refreshProviderProtocols() async {
        guard category == .models, !provider.isEmpty else { providerProtocolOptions = []; return }
        let selectedProvider = provider
        guard let details = try? await store.providerDetails(selectedProvider), provider == selectedProvider else { return }
        providerProtocolOptions = details.protocols.keys.sorted()
        protocolName = details.protocolName
    }

    private func save() async {
        saving = true
        defer { saving = false }
        let key = identifier.trimmingCharacters(in: .whitespacesAndNewlines)
        let record: [String: Any]
        let storageKey: String
        switch category {
        case .models:
            storageKey = key
            record = ["name": title, "model": model, "model_vendor": vendor, "provider_id": provider, "protocol": protocolName]
        case .mcp:
            let base = key
            storageKey = base + (transport == .http ? "::http" : "::stdio")
            let config: [String: Any]
            if transport == .http {
                config = ["url": endpoint.trimmingCharacters(in: .whitespacesAndNewlines)]
            } else {
                let args = argumentsText.split(whereSeparator: \.isNewline).map(String.init)
                config = ["command": command.trimmingCharacters(in: .whitespacesAndNewlines), "args": args]
            }
            record = ["name": base, "config": config]
        case .skills:
            return
        case .subagents, .startup:
            storageKey = key
            record = ["instructions": description]
        case .hooks:
            storageKey = key
            record = ["event": title, "command": command]
        }
        if let target {
            await add(to: target, key: storageKey, record: record)
            return
        }
        let outcome = await store.createAsset(category: category, key: storageKey, record: record)
        guard let outcome else { message = store.operationMessage; return }
        message = gatewayWriteMessage("Add capability", outcome)
        if outcome.disposition == .applied { dismiss() }
    }

    private func add(to target: Agent, key: String, record: [String: Any], folder: URL? = nil) async {
        guard let result = await store.addToAgent(target.id, category: category, key: key,
                                                  record: record, skillFolder: folder) else {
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
            if let target {
                await add(to: target, key: id, record: [:], folder: folder)
                return
            }
            guard let outcome = await store.importSkill(from: folder, id: id) else { message = store.operationMessage; return }
            message = gatewayWriteMessage("Import Skill", outcome)
            if outcome.disposition == .applied { dismiss() }
        }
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
                    .buttonStyle(.borderedProminent)
                    .disabled(saving || store.writing || revisionLoading || expectedRevision == nil)
            }
        }
        .padding(22)
        .frame(width: 430)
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
