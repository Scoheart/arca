import SwiftUI
import GatewayCore

private enum RegistryBrowseKind: String, CaseIterable {
    case providers = "Providers", models = "Models", mcps = "MCPs"
}

struct RegistryBrowserSheet: View {
    let store: LibraryStore
    var onProvider: (ProviderTemplate) -> Void
    var onPick: (AssetCategory, AssetDraft) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var kind: RegistryBrowseKind
    @State private var search = RegistrySearch()

    init(store: LibraryStore, initialKind: AssetCategory, onProvider: @escaping (ProviderTemplate) -> Void,
         onPick: @escaping (AssetCategory, AssetDraft) -> Void) {
        self.store = store
        self.onProvider = onProvider
        self.onPick = onPick
        _kind = State(initialValue: initialKind == .mcp ? .mcps : .models)
    }

    var body: some View {
        let category = kind == .mcps ? AssetCategory.mcp : .models
        VStack(spacing: 16) {
            HStack {
                Text("AI Registry").font(.title2.bold())
                Spacer()
                GlassTabStrip(layout: .init(items: RegistryBrowseKind.allCases, tabWidth: 90, tabHeight: 30, padding: 3),
                              selection: kind, select: { kind = $0; search = RegistrySearch() },
                              accessibilityTitle: { $0.rawValue }, hint: { $0.rawValue }) { item, active in
                    Text(item.rawValue).fontWeight(active ? .semibold : .medium)
                }
                Spacer()
                Button("Close") { dismiss() }.keyboardShortcut(.cancelAction).buttonStyle(InlineCommandStyle())
            }
            RegistryPicker(store: store, category: category, search: $search, providersOnly: kind == .providers,
                           onProvider: { onProvider($0); dismiss() }) { draft in
                onPick(category, draft)
                dismiss()
            }.id(kind)
        }.padding(22).frame(width: 720, height: 510).liquidSheet()
    }
}

struct RegistrySearch: Hashable, Sendable {
    var query = "" { didSet { page = 0 } }
    var provider = "" { didSet { page = 0 } }
    var page = 0
}

private struct RegistryPage: Sendable {
    var providers = [ProviderTemplate]()
    var models = [ModelCatalogEntry]()
    var recipes = [MCPRecipe]()
    var templates = [GatewayDirectory.Template]()
    var total = 0
    static let size = 40

    init() {}

    init(resources: URL, category: AssetCategory, providersOnly: Bool, search: RegistrySearch) throws {
        let query = search.query.trimmingCharacters(in: .whitespacesAndNewlines)
        let offset = search.page * Self.size
        if category == .models || category == .mcp {
            let catalog = try AIRegistryCatalog(resources: resources)
            if providersOnly {
                let all = catalog.providerTemplates(matching: query, limit: 10_000)
                providers = Array(all.dropFirst(offset).prefix(Self.size))
                total = all.count
            } else if category == .models {
                providers = catalog.providerTemplates(limit: 10_000)
                let id = search.provider.isEmpty ? nil : search.provider
                models = catalog.models(matching: query, providerID: id, limit: Self.size, offset: offset)
                total = catalog.modelCount(matching: query, providerID: id)
            } else {
                let all = catalog.mcpRecipes(matching: query, limit: 10_000, includeGatewayRemotes: true)
                recipes = Array(all.dropFirst(offset).prefix(Self.size))
                total = all.count
            }
        } else {
            let directory = try GatewayDirectory.load(resources: resources)
            let matches = directory.templates.filter {
                $0.category == category.rawValue && (query.isEmpty ||
                    "\($0.id) \($0.name) \($0.summary)".localizedCaseInsensitiveContains(query))
            }
            templates = Array(matches.dropFirst(offset).prefix(Self.size))
            total = matches.count
        }
    }
}

struct RegistryPicker: View {
    let store: LibraryStore
    let category: AssetCategory
    @Binding var search: RegistrySearch
    var providersOnly = false
    var onProvider: ((ProviderTemplate) -> Void)?
    let onPick: (AssetDraft) -> Void
    @State private var result = RegistryPage()
    @State private var loaded: RegistrySearch?
    @State private var error: String?
    @State private var selected: ModelCatalogEntry?
    @State private var showProviders = false
    @State private var providerQuery = ""
    @FocusState private var focused: Bool

    private var title: String { providersOnly ? "Providers" : category.title }

    var body: some View {
        VStack(spacing: 10) {
            HStack(spacing: 10) {
                HStack(spacing: 8) {
                    Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                    TextField("Search \(title.lowercased())", text: $search.query)
                        .textFieldStyle(.plain).focused($focused).accessibilityLabel("Search AI Registry \(title)")
                    if !search.query.isEmpty {
                        Button("Clear", systemImage: "xmark.circle.fill") { search.query = ""; focused = true }
                            .labelStyle(.iconOnly).buttonStyle(.plain).foregroundStyle(.secondary)
                    }
                }.padding(.horizontal, 12).frame(height: 34).liquidSurface(17)
                if category == .models && !providersOnly { providerFilter }
            }
            if let error {
                Label(error, systemImage: "info.circle").foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if loaded != search || selected != nil {
                ProgressView().controlSize(.small).frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if result.total == 0 {
                ContentUnavailableView("No matches", systemImage: "magnifyingglass",
                    description: Text("Try another search or enter the details manually."))
            } else {
                ScrollView {
                    LazyVStack(spacing: 2) {
                        if providersOnly {
                            ForEach(result.providers) { item in
                                row(item.name, item.baseURL ?? item.defaultBaseURL ?? item.id, mark: item.id) { onProvider?(item) }
                            }
                        }
                        ForEach(result.models) { item in
                            row(item.name, "\(item.providerName) · \(item.modelID)", mark: item.providerID,
                                note: item.contextLength.map { "\($0.formatted()) ctx" }, quota: item.quotaLabel) { selected = item }
                        }
                        ForEach(result.recipes) { item in
                            let draft = AssetDraft(recipe: item)
                            let note = draft.endpoint.isEmpty ? (draft.command.isEmpty ? "Setup" : draft.command) : "HTTPS"
                            row(item.name, item.summary.isEmpty ? item.id : item.summary, note: note) { onPick(draft) }
                        }
                        ForEach(result.templates) { item in
                            row(item.name, item.summary) { onPick(AssetDraft(template: item)) }
                        }
                    }
                }.id(search).background(.quaternary.opacity(0.3), in: .rect(cornerRadius: 15))
            }
            HStack {
                Text("Select to review").foregroundStyle(.secondary)
                Spacer()
                if result.total > 0 && loaded == search {
                    let start = search.page * RegistryPage.size
                    let end = min(start + RegistryPage.size, result.total)
                    Text("\(start + 1)–\(end) of \(result.total)").monospacedDigit().foregroundStyle(.secondary)
                    if result.total > RegistryPage.size {
                        Button("Previous", systemImage: "chevron.left") { search.page -= 1 }.disabled(start == 0)
                        Button("Next", systemImage: "chevron.right") { search.page += 1 }.disabled(end == result.total)
                    }
                }
            }.labelStyle(.iconOnly).font(.caption).buttonStyle(.plain).frame(height: 20)
        }
        .onAppear { focused = true }
        .task(id: search) { await load() }
        .task(id: selected?.id) { if let selected { await choose(selected) } }
    }

    private var providerFilter: some View {
        Button {
            providerQuery = ""
            showProviders = true
        } label: {
            HStack {
                Text(result.providers.first { $0.id == search.provider }?.name ?? "All providers").lineLimit(1)
                Image(systemName: "chevron.up.chevron.down").font(.caption)
            }.padding(.horizontal, 12).frame(maxWidth: 166, minHeight: 34).liquidSurface(17, interactive: true)
        }.buttonStyle(.plain).accessibilityLabel("Filter by provider")
            .popover(isPresented: $showProviders) {
                VStack {
                    TextField("Find provider", text: $providerQuery).textFieldStyle(LiquidInputStyle())
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 0) {
                            providerChoice("All providers", id: "")
                            ForEach(result.providers.filter { providerQuery.isEmpty ||
                                "\($0.name) \($0.id)".localizedCaseInsensitiveContains(providerQuery) }) { item in
                                providerChoice(item.name, id: item.id)
                            }
                        }
                    }
                }.padding(12).frame(width: 270, height: 280)
            }
    }

    private func providerChoice(_ name: String, id: String) -> some View {
        Button { search.provider = id; showProviders = false } label: {
            HStack {
                Text(name).lineLimit(1)
                Spacer()
                if id == search.provider { Image(systemName: "checkmark") }
            }.padding(7).contentShape(Rectangle())
        }.buttonStyle(.plain).help(id.isEmpty ? name : id)
    }

    private func row(_ name: String, _ detail: String, mark: String? = nil, note: String? = nil, quota: String? = nil,
                     action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Group {
                    if let mark, let image = store.assetArt.cache.mark(mark).icon {
                        Image(nsImage: image).resizable().scaledToFit().padding(5)
                    } else {
                        ResourceMark(kind: category, size: 16).foregroundStyle(category.ink)
                    }
                }.frame(width: 30, height: 30).background(category.ink.opacity(0.08), in: .rect(cornerRadius: 9))
                VStack(alignment: .leading, spacing: 3) {
                    Text(name).fontWeight(.semibold).lineLimit(1)
                    Text(detail).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    if let quota {
                        Text(quota).font(.caption).foregroundStyle(.secondary)
                            .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                    }
                }.frame(maxWidth: .infinity, alignment: .leading)
                Spacer(minLength: 4)
                if let note { Text(note).font(.caption).foregroundStyle(.secondary).fixedSize() }
                Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary)
            }.padding(.horizontal, 11).padding(.vertical, 7).frame(minHeight: 50).contentShape(Rectangle())
        }.buttonStyle(RegistryRowStyle()).help(detail)
    }

    private func load() async {
        let request = search, resources = store.reader.resources, category = category, providersOnly = providersOnly
        error = nil
        do {
            if !request.query.isEmpty { try await Task.sleep(for: .milliseconds(120)) }
            let page = try await Task.detached(priority: .userInitiated) {
                try RegistryPage(resources: resources, category: category, providersOnly: providersOnly, search: request)
            }.value
            guard !Task.isCancelled, request == search else { return }
            result = page
            loaded = request
        } catch {
            if !Task.isCancelled { self.error = "Unable to load AI Registry. \(error.localizedDescription)" }
        }
    }

    private func choose(_ model: ModelCatalogEntry) async {
        let manager = store.providerManager, resources = store.reader.resources
        defer { selected = nil }
        do {
            let draft = try await Task.detached(priority: .userInitiated) {
                let matches = try manager.localProviderIDs(for: model.providerID)
                let template = try AIRegistryCatalog(resources: resources).provider(id: model.providerID)
                return AssetDraft(model: model, template: template, matches: matches)
            }.value
            guard !Task.isCancelled else { return }
            var checked = draft
            if let proposed = draft.newProvider, store.providerChoices.contains(where: { $0.id == proposed.id }) {
                checked.offeredProvider = nil
                checked.providerTemplate = nil
                checked.provider = ""
                checked.registryNote = "This provider ID is already in use. Choose a local provider."
            }
            onPick(checked)
        } catch {
            if !Task.isCancelled { self.error = "Unable to read local providers. \(error.localizedDescription)" }
        }
    }
}

private struct RegistryRowStyle: ButtonStyle {
    @State private var hovered = false
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .background(Color.accentColor.opacity(configuration.isPressed ? 0.16 : hovered ? 0.09 : 0),
                        in: .rect(cornerRadius: 12))
            .onHover { hovered = $0 }
    }
}
