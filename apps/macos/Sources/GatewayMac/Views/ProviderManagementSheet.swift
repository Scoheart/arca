import SwiftUI
import GatewayCore

struct ProviderManagementSheet: View {
    let store: LibraryStore
    let onProviderSaved: (String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var selectedID: String?
    @State private var identifier = ""
    @State private var name = ""
    @State private var provider = "openai"
    @State private var baseURL = "https://api.example.com/v1"
    @State private var protocolName = "openai-completions"
    @State private var endpointPath = "/chat/completions"
    @State private var credential = ""
    @State private var templateQuery = ""
    @State private var templateResults = [ProviderTemplate]()
    @State private var expectedRevision: String?
    @State private var isExisting = false
    @State private var busy = false
    @State private var message: String?
    @State private var catalog: AIRegistryCatalog?
    @State private var catalogMessage: String?
    @State private var catalogLoading = false
    private let initialTemplate: ProviderTemplate?

    init(store: LibraryStore, selectedProviderID: String? = nil, initialTemplate: ProviderTemplate? = nil,
         onProviderSaved: @escaping (String) -> Void = { _ in }) {
        self.store = store
        self.initialTemplate = initialTemplate
        self.onProviderSaved = onProviderSaved
        _selectedID = State(initialValue: selectedProviderID)
        _catalog = State(initialValue: nil)
        if let initialTemplate {
            let protocolName = initialTemplate.defaultProtocol ?? initialTemplate.protocols.keys.sorted().first ?? ""
            _identifier = State(initialValue: initialTemplate.id)
            _name = State(initialValue: initialTemplate.name)
            _provider = State(initialValue: initialTemplate.id)
            _baseURL = State(initialValue: initialTemplate.defaultBaseURL ?? initialTemplate.baseURL ?? "")
            _protocolName = State(initialValue: protocolName)
            _endpointPath = State(initialValue: initialTemplate.protocols[protocolName]?.endpointPath ?? "")
        }
    }

    private var endpoint: ProviderEndpoint? {
        try? ProviderEndpoint(baseURL: baseURL, protocolName: protocolName, endpointPath: endpointPath)
    }
    private var valid: Bool {
        gatewayValidAssetID(identifier) && !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !provider.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && endpoint != nil
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Providers").font(.system(size: 19, weight: .bold))
                Spacer()
                Button("New", systemImage: "plus") { beginNew() }.buttonStyle(GlassButtonStyle(height: 30))
            }
            if !isExisting {
                HStack(spacing: 9) {
                    Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                    TextField("Search AI Registry providers", text: $templateQuery)
                        .textFieldStyle(.plain).accessibilityLabel("Search AI Registry providers")
                    if !templateQuery.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        Menu {
                            ForEach(templateResults) { template in
                                Button("\(template.name) · \(template.catalogID ?? template.id)") { apply(template) }
                            }
                            if templateResults.isEmpty { Text("No matching providers") }
                        } label: {
                            Label("Choose", systemImage: "chevron.down").font(.system(size: 11.5, weight: .medium))
                        }
                        .menuStyle(.borderlessButton).menuIndicator(.hidden)
                    }
                }
                .padding(.horizontal, 11).frame(height: 34)
                .liquidSurface(17)
                Text("Search verified templates or enter provider details manually.")
                    .font(.caption).foregroundStyle(.secondary)
                if let catalogMessage { Text(catalogMessage).font(.caption).foregroundStyle(.secondary) }
            }
            HStack(spacing: 14) {
                List(selection: $selectedID) {
                    ForEach(store.providerChoices) { item in
                        Text(item.name).tag(Optional(item.id))
                    }
                }
                .listStyle(.sidebar).scrollContentBackground(.hidden).frame(width: 160).liquidSurface(16)
                .onChange(of: selectedID) { _, value in if let value { Task { await load(value) } } }

                Form {
                    TextField("Provider ID", text: $identifier).disabled(isExisting)
                    TextField("Display name", text: $name)
                    TextField("Provider key", text: $provider)
                    TextField("HTTPS base URL", text: $baseURL)
                    TextField("Protocol", text: $protocolName)
                    TextField("Endpoint path", text: $endpointPath)
                    if let endpoint {
                        LabeledContent("Full target", value: endpoint.destination.absoluteString)
                            .font(.caption.monospaced()).textSelection(.enabled)
                    }
                    SecureField(isExisting ? "New API key (optional)" : "API key (optional)", text: $credential)
                    Text("Credentials are never loaded automatically. A new key is stored in Keychain for this exact destination.")
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    if let message { Text(message).font(.caption).foregroundStyle(.secondary) }
                    HStack {
                        if isExisting {
                            Button("Remove Provider", systemImage: "trash", role: .destructive) { Task { await remove() } }
                                .disabled(busy || expectedRevision == nil)
                        }
                        Spacer()
                        Button("Cancel", role: .cancel) { dismiss() }
                        Button(isExisting ? "Save Changes" : "Add Provider") { Task { await save() } }
                            .buttonStyle(LiquidPrimaryStyle()).disabled(!valid || busy || store.writing || (isExisting && expectedRevision == nil))
                    }
                }
                .formStyle(.grouped).scrollContentBackground(.hidden)
            }
        }
        .padding(18).frame(width: 650, height: 470).liquidSheet()
        .task {
            if store.providerChoices.isEmpty { await store.refresh() }
            await loadCatalog()
            if let selectedID { await load(selectedID) }
        }
        .onChange(of: templateQuery) { _, value in Task { await searchTemplates(value) } }
    }

    private func beginNew() {
        selectedID = nil; isExisting = false; identifier = ""; name = ""; provider = "openai"
        baseURL = "https://api.example.com/v1"; protocolName = "openai-completions"
        endpointPath = "/chat/completions"; credential = ""; templateResults = []; expectedRevision = nil; message = nil
    }

    private func load(_ id: String) async {
        do {
            let item = try await store.providerDetails(id)
            identifier = item.id; name = item.name; provider = item.provider; baseURL = item.baseURL
            protocolName = item.protocolName; endpointPath = item.endpointPath; credential = ""
            isExisting = true; expectedRevision = try await store.providerRevision(); message = nil
        } catch { message = error.localizedDescription }
    }

    private func apply(_ template: ProviderTemplate) {
        identifier = template.id
        name = template.name
        provider = template.id
        baseURL = template.defaultBaseURL ?? template.baseURL ?? ""
        protocolName = template.defaultProtocol ?? template.protocols.keys.sorted().first ?? ""
        endpointPath = template.protocols[protocolName]?.endpointPath ?? ""
        credential = ""
        message = nil
    }

    private func loadCatalog() async {
        guard let resources = Bundle.main.resourceURL else {
            catalogMessage = "The packaged AI Registry catalog is unavailable; enter provider details manually."
            return
        }
        catalogLoading = true; defer { catalogLoading = false }
        do {
            let loaded = try await Task.detached(priority: .utility) { try AIRegistryCatalog(resources: resources) }.value
            catalog = loaded
            catalogMessage = nil
            await searchTemplates(templateQuery)
        } catch { catalogMessage = "AI Registry search is unavailable: \(error.localizedDescription)" }
    }

    private func searchTemplates(_ query: String) async {
        guard !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, let catalog else {
            templateResults = []; return
        }
        let results = await Task.detached(priority: .utility) {
            catalog.providerTemplates(matching: query, limit: 8, offset: 0)
        }.value
        templateResults = results
    }

    private func save() async {
        guard let endpoint else { return }
        busy = true; defer { busy = false }
        let outcome = await store.saveProvider(id: identifier, name: name, provider: provider, endpoint: endpoint,
                                               credential: credential.isEmpty ? nil : credential,
                                               existing: isExisting, expectedRevision: expectedRevision)
        guard let outcome else { message = store.operationMessage; return }
        message = gatewayWriteMessage(isExisting ? "Update provider" : "Create provider", outcome)
        if outcome.disposition == .applied {
            credential = ""; await store.refresh()
            if !isExisting { onProviderSaved(identifier) }
            dismiss()
        }
    }

    private func remove() async {
        guard let expectedRevision else { return }
        busy = true; defer { busy = false }
        let outcome = await store.removeProvider(identifier, expectedRevision: expectedRevision)
        guard let outcome else { message = store.operationMessage; return }
        message = gatewayWriteMessage("Remove provider", outcome)
        if outcome.disposition == .applied { await store.refresh(); beginNew() }
    }
}
