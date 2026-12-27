import SwiftUI
import GatewayCore

private enum RegistryBrowseKind: String, CaseIterable, Identifiable {
    case providers = "Providers", models = "Models", mcps = "MCPs"
    var id: String { rawValue }
    var symbol: String { self == .providers ? "key.horizontal" : self == .models ? "cube" : "point.3.connected.trianglepath.dotted" }
}

struct RegistryBrowserSheet: View {
    let store: LibraryStore
    var onProvider: (ProviderTemplate, ModelCatalogEntry?) -> Void
    var onModel: (ModelCatalogEntry, String?) -> Void
    var onMCP: (MCPRecipe) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var kind: RegistryBrowseKind
    @State private var query = ""
    @State private var providerFilter = ""
    @State private var catalog: AIRegistryCatalog?
    @State private var providers = [ProviderTemplate]()
    @State private var providerChoices = [ProviderTemplate]()
    @State private var models = [ModelCatalogEntry]()
    @State private var recipes = [MCPRecipe]()
    @State private var requestToken = UUID()
    @State private var total = 0
    @State private var loading = false
    @State private var message: String?
    private let pageSize = 40

    init(store: LibraryStore, initialKind: AssetCategory = .models,
         onProvider: @escaping (ProviderTemplate, ModelCatalogEntry?) -> Void,
         onModel: @escaping (ModelCatalogEntry, String?) -> Void,
         onMCP: @escaping (MCPRecipe) -> Void) {
        self.store = store; self.onProvider = onProvider; self.onModel = onModel; self.onMCP = onMCP
        _kind = State(initialValue: initialKind == .mcp ? .mcps : .models)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                Text("AI Registry").font(.system(size: 20, weight: .bold))
                Picker("Catalog", selection: $kind) {
                    ForEach(RegistryBrowseKind.allCases) { item in Label(item.rawValue, systemImage: item.symbol).tag(item) }
                }
                .pickerStyle(.segmented).frame(width: 330)
                Spacer()
                Button("Close", systemImage: "xmark") { dismiss() }.buttonStyle(GlassButtonStyle(width: 72))
            }
            HStack(spacing: 10) {
                HStack(spacing: 8) {
                    Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                    TextField("Search \(kind.rawValue.lowercased())", text: $query).textFieldStyle(.plain)
                        .accessibilityLabel("Search AI Registry \(kind.rawValue)")
                }
                .padding(.horizontal, 12).frame(height: 34).background(.quaternary.opacity(0.45), in: Capsule())
                if kind == .models {
                    Picker("Provider", selection: $providerFilter) {
                        Text("All providers").tag("")
                        ForEach(providerChoices) { provider in Text(provider.name).tag(provider.id) }
                    }
                    .frame(width: 190)
                    .help("Filter Models by their exact provider ID")
                }
            }
            if let message {
                Label(message, systemImage: "info.circle").font(.caption).foregroundStyle(.secondary)
            }
            if loading && providers.isEmpty && models.isEmpty && recipes.isEmpty {
                ProgressView("Loading AI Registry snapshot…").frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    LazyVStack(spacing: 5) {
                        switch kind {
                        case .providers:
                            ForEach(providers) { provider in providerRow(provider) }
                        case .models:
                            ForEach(models) { model in modelRow(model) }
                        case .mcps:
                            ForEach(recipes) { recipe in mcpRow(recipe) }
                        }
                        if hasMore {
                            Button("Load More") { Task { await loadMore() } }
                                .buttonStyle(GlassButtonStyle(height: 32)).padding(.top, 8)
                        }
                    }
                    .padding(.vertical, 2)
                }
            }
            HStack {
                Text("Public catalog suggestions only. Selecting an item fills an add form; nothing is installed or executed here.")
                    .font(.caption).foregroundStyle(.secondary)
                Spacer()
                Text("\(min(total, currentCount)) of \(total)").font(.caption.monospacedDigit()).foregroundStyle(.tertiary)
            }
        }
        .padding(18).frame(width: 850, height: 590)
        .task { await loadCatalog() }
        .onChange(of: kind) { _, _ in Task { await reload() } }
        .onChange(of: query) { _, _ in Task { await reload() } }
        .onChange(of: providerFilter) { _, _ in Task { await reload() } }
    }

    private var currentCount: Int {
        switch kind { case .providers: providers.count; case .models: models.count; case .mcps: recipes.count }
    }

    private var hasMore: Bool { currentCount < total }

    private func loadCatalog() async {
        guard let resources = Bundle.main.resourceURL else { message = "The AI Registry Resources folder is unavailable."; return }
        loading = true; defer { loading = false }
        do {
            let loaded = try await Task.detached(priority: .utility) { try AIRegistryCatalog(resources: resources) }.value
            catalog = loaded
            providerChoices = await Task.detached(priority: .utility) { loaded.providerTemplates(limit: 200, offset: 0) }.value
            await reload()
        } catch { message = "AI Registry snapshot could not be loaded: \(error.localizedDescription)" }
    }

    private func reload() async {
        guard let catalog else { return }
        let token = UUID(); requestToken = token
        loading = true; defer { if requestToken == token { loading = false } }
        let selectedKind = kind
        let query = self.query
        let providerID = providerFilter.isEmpty ? nil : providerFilter
        do {
            switch selectedKind {
            case .providers:
                let result = await Task.detached(priority: .utility) { catalog.providerTemplates(matching: query, limit: pageSize, offset: 0) }.value
                let count = await Task.detached(priority: .utility) { catalog.providerTemplates(matching: query, limit: 10_000).count }.value
                guard requestToken == token else { return }
                providers = result; total = count
            case .models:
                async let result = Task.detached(priority: .utility) { catalog.models(matching: query, providerID: providerID, limit: pageSize, offset: 0) }.value
                async let count = Task.detached(priority: .utility) { catalog.modelCount(matching: query, providerID: providerID) }.value
                let values = await result; let totalCount = await count
                guard requestToken == token else { return }
                models = values; total = totalCount
            case .mcps:
                let result = await Task.detached(priority: .utility) { catalog.mcpRecipes(matching: query, limit: pageSize, offset: 0) }.value
                let count = await Task.detached(priority: .utility) { catalog.mcpRecipes(matching: query, limit: 10_000).count }.value
                guard requestToken == token else { return }
                recipes = result; total = count
            }
            message = nil
        }
    }

    private func loadMore() async {
        guard let catalog, !loading else { return }
        let token = requestToken
        loading = true; defer { if requestToken == token { loading = false } }
        let next = currentCount
        let query = self.query
        let providerID = providerFilter.isEmpty ? nil : providerFilter
        switch kind {
        case .providers:
            let page = await Task.detached(priority: .utility) { catalog.providerTemplates(matching: query, limit: pageSize, offset: next) }.value
            guard requestToken == token else { return }
            providers += page
        case .models:
            let page = await Task.detached(priority: .utility) { catalog.models(matching: query, providerID: providerID, limit: pageSize, offset: next) }.value
            guard requestToken == token else { return }
            models += page
        case .mcps:
            let page = await Task.detached(priority: .utility) { catalog.mcpRecipes(matching: query, limit: pageSize, offset: next) }.value
            guard requestToken == token else { return }
            recipes += page
        }
    }

    private func providerRow(_ item: ProviderTemplate) -> some View {
        Button {
            dismiss(); onProvider(item, nil)
        } label: {
            HStack(spacing: 10) {
                Image(systemName: "key.horizontal").foregroundStyle(.secondary)
                VStack(alignment: .leading, spacing: 3) {
                    Text(item.name).font(.system(size: 13, weight: .semibold))
                    Text("\(item.id) · \(item.catalogID ?? "No catalog alias") · \(item.defaultBaseURL ?? item.baseURL ?? "No base URL")")
                        .font(.system(size: 10.5, design: .monospaced)).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer()
                Text("Use Template").font(.caption.weight(.medium)).foregroundStyle(.secondary)
            }
            .padding(.horizontal, 11).frame(height: 50)
            .background(.thinMaterial, in: RoundedRectangle(cornerRadius: 12))
        }
        .buttonStyle(.plain)
    }

    private func modelRow(_ item: ModelCatalogEntry) -> some View {
        Button { Task { await choose(item) } } label: {
            HStack(spacing: 10) {
                Image(systemName: "cube").foregroundStyle(.secondary)
                VStack(alignment: .leading, spacing: 3) {
                    Text(item.name).font(.system(size: 13, weight: .semibold)).lineLimit(1)
                    Text("\(item.providerName) · \(item.providerID) · \(item.modelID)")
                        .font(.system(size: 10.5, design: .monospaced)).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer()
                if let contextLength = item.contextLength {
                    Text("\(contextLength.formatted()) context").font(.caption2).foregroundStyle(.tertiary)
                }
                Image(systemName: "arrow.down.to.line").foregroundStyle(.secondary)
            }
            .padding(.horizontal, 11).frame(height: 50)
            .background(.thinMaterial, in: RoundedRectangle(cornerRadius: 12))
        }
        .buttonStyle(.plain)
    }

    private func mcpRow(_ item: MCPRecipe) -> some View {
        let ready = gatewaySafeRegistryMCPURL(item) != nil
        return Button {
            guard ready else { return }
            dismiss(); onMCP(item)
        } label: {
            HStack(spacing: 10) {
                Image(systemName: "point.3.connected.trianglepath.dotted").foregroundStyle(.secondary)
                VStack(alignment: .leading, spacing: 3) {
                    Text(item.name).font(.system(size: 13, weight: .semibold)).lineLimit(1)
                    Text(item.summary.isEmpty ? item.tags.joined(separator: " · ") : item.summary)
                        .font(.system(size: 10.5)).foregroundStyle(.secondary).lineLimit(1)
                    if !item.requiredVariables.isEmpty {
                        Text("Configure variables: " + item.requiredVariables.joined(separator: ", "))
                            .font(.caption2).foregroundStyle(.orange)
                    } else if !ready {
                        Text("No credential-free HTTPS remote recipe is available for prefill.")
                            .font(.caption2).foregroundStyle(.secondary)
                    }
                }
                Spacer()
                Text(ready ? "Review Recipe" : "Configuration Required").font(.caption.weight(.medium)).foregroundStyle(.secondary)
            }
            .padding(.horizontal, 11).frame(minHeight: 50)
            .background(.thinMaterial, in: RoundedRectangle(cornerRadius: 12))
        }
        .buttonStyle(.plain).disabled(!ready)
    }

    private func choose(_ model: ModelCatalogEntry) async {
        let manager = store.providerManager
        let catalogProviderID = model.providerID
        do {
            let matches = try await Task.detached(priority: .utility) { try manager.localProviderIDs(for: catalogProviderID) }.value
            if matches.count == 1 { dismiss(); onModel(model, matches[0]); return }
            if matches.count > 1 {
                message = "More than one local Provider is mapped to \(catalogProviderID). Resolve that ambiguity before adding this Model."
                return
            }
            guard let catalog else { message = "AI Registry catalog is unavailable."; return }
            let templates = await Task.detached(priority: .utility) {
                catalog.providerTemplates(matching: catalogProviderID, limit: 20, offset: 0)
            }.value
            guard let template = templates.first(where: { $0.id == catalogProviderID }) else {
                message = "No configured Provider or matching Provider template exists for \(catalogProviderID)."
                return
            }
            dismiss(); onProvider(template, model)
            message = ""
        } catch { message = "Could not resolve the exact Provider: \(error.localizedDescription)" }
    }
}
