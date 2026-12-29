import GatewayCore
import SwiftUI

private struct LibraryComposer: Identifiable {
    let category: AssetCategory
    let target: Agent?
    var id: String { category.rawValue + ":" + (target?.id ?? "") }
}

private enum RegistryComposer: Identifiable {
    case model(ModelCatalogEntry, String)
    case mcp(MCPRecipe)
    var id: String {
        switch self { case .model(let item, _): "model:" + item.id; case .mcp(let item): "mcp:" + item.id }
    }
}

private enum RegistrySelection {
    case provider(ProviderTemplate, ModelCatalogEntry?)
    case model(ModelCatalogEntry, String)
    case mcp(MCPRecipe)
}

private struct ModelProviderChoice: Identifiable {
    let id: String
    let name: String
}

struct LibraryView: View {
    @Bindable var store: LibraryStore
    @State private var showingPlugins = false
    @State private var pluginID: String?
    @AppStorage("grid") private var grid = false
    @FocusState private var searchFocused: Bool
    @State private var keyboardID: String?
    @State private var composer: LibraryComposer?
    @State private var choosingTarget = false
    @State private var manageProviders = false
    @State private var providerToManage: String?
    @State private var providerTemplateToCreate: ProviderTemplate?
    @State private var pendingRegistryModel: ModelCatalogEntry?
    @State private var createdProviderID: String?
    @State private var browseRegistry = false
    @State private var registryBrowseCategory = AssetCategory.models
    @State private var registrySelection: RegistrySelection?
    @State private var registryComposer: RegistryComposer?
    @State private var modelProviderFilter = ""
    var motion = WorkspaceMotion()

    private struct ResultsKey: Hashable {
        let category: AssetCategory
        let scope: LibraryBrowser.Scope
        let sort: LibraryBrowser.Sort
        let grid: Bool
    }

    var body: some View {
        let browser = store.library
        let inventory = Dictionary(grouping: store.snapshot.assets, by: \.category)
        let items = inventory[browser.category] ?? []
        let linked = Set(items.flatMap { $0.connections.keys })
        let searchRows = browser.results(in: store.snapshot)
        let rows = browser.category == .models && !modelProviderFilter.isEmpty
            ? searchRows.filter { $0.modelInfo?.channel == modelProviderFilter } : searchRows
        let selected = browser.selection(in: rows)
        GeometryReader { proxy in
            let gridLayout = LibraryGridLayout(availableWidth: proxy.size.width,
                                               inspectorPresented: selected != nil)
            VStack(spacing: 10) {
                if showingPlugins {
                    PluginsView(store: store, host: nil, selectedID: $pluginID)
                } else {
                    if let message = store.operationMessage {
                        Label(message, systemImage: message.hasPrefix("Pending") ? "clock" :
                                message.hasPrefix("Not applied") || message.hasPrefix("Failed") ? "exclamationmark.circle" : "checkmark.circle")
                            .font(.system(size: 11.5, weight: .medium)).foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 4)
                            .accessibilityAddTraits(.updatesFrequently)
                    }
                    HStack(spacing: 16) {
                        heading(browser.category, total: items.count)
                        Spacer(minLength: 0)
                        if browser.category == .models || browser.category == .mcp {
                            InlineActions {
                                Button("AI Registry…", systemImage: "globe") { openRegistryBrowser(browser.category) }
                                    .help("Browse AI Registry…")
                                if browser.category == .models {
                                    Button("Manage Providers…", systemImage: "key.horizontal") {
                                        providerToManage = nil
                                        providerTemplateToCreate = nil
                                        pendingRegistryModel = nil
                                        createdProviderID = nil
                                        manageProviders = true
                                    }.help("Manage Providers…")
                                }
                            }
                            .disabled(store.writing)
                        }
                        if !items.isEmpty { createAction(browser.category) }
                    }
                    if !items.isEmpty || !browser.query.isEmpty || browser.scope != .all || !modelProviderFilter.isEmpty {
                        HStack(spacing: 11) {
                            tools(agents: store.ordered.filter { linked.contains($0.id) }, count: rows.count)
                            if browser.category == .models {
                                let choices = modelProviderChoices(items)
                                if !choices.isEmpty || !modelProviderFilter.isEmpty {
                                    Menu {
                                        Picker("Filter by provider", selection: $modelProviderFilter) {
                                            Text("All Providers").tag("")
                                            ForEach(choices) { item in Text(item.name).tag(item.id) }
                                        }.pickerStyle(.inline)
                                    } label: {
                                        Label(choices.first { $0.id == modelProviderFilter }?.name ?? "Provider",
                                              systemImage: "key.horizontal")
                                            .lineLimit(1).frame(maxWidth: 125)
                                    }
                                    .menuStyle(.borderlessButton).fixedSize()
                                    .accessibilityLabel("Filter by provider")
                                }
                            }
                        }
                    }
                    PluginSources(store: store, host: nil, category: browser.category) {
                        pluginID = $0
                        showingPlugins = true
                    }
                    ScrollViewReader { scroll in
                        HStack(alignment: .top, spacing: gridLayout.inspectorGap) {
                            if rows.isEmpty {
                                emptyResults(items.isEmpty)
                                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                                    .transition(motion.reveal(y: 6))
                            } else {
                                results(rows, selection: selected?.id, layout: gridLayout, scroll: scroll)
                                    .panelSwap(ResultsKey(category: browser.category, scope: browser.scope,
                                                          sort: browser.sort, grid: grid), y: 7)
                                    .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity,
                                           alignment: .topLeading)
                                    .zIndex(0)
                            }
                            if let selected {
                                LibraryInspector(store: store, asset: selected) { inspect(nil) }
                                    .frame(width: gridLayout.inspectorWidth)
                                    .liquidSurface(20)
                                    .zIndex(1)
                                    .transition(inspectorTransition)
                            }
                        }
                        .animation(motion.panel, value: rows.isEmpty)
                        .animation(layoutAnimation, value: selected != nil)
                    }
                }
                // Reserve a separate row so neither scroll column can move under the dock.
                LibraryDock(selection: $store.library.category, counts: inventory.mapValues(\.count),
                            layout: LibraryDockLayout(availableWidth: proxy.size.width),
                            showingPlugins: $showingPlugins,
                            pluginCount: store.plugins.filter { $0.scope != .cache }.count)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .padding(.horizontal, gridLayout.horizontalPadding / 2)
            .padding(.top, gridLayout.compact ? 12 : 19)
        }
        .frame(maxWidth: 1330)
        .sheet(isPresented: $browseRegistry, onDismiss: handleRegistryBrowserDismiss) {
            RegistryBrowserSheet(store: store, initialKind: registryBrowseCategory,
                                 onProvider: { template, model in registrySelection = .provider(template, model) },
                                 onModel: { model, providerID in
                                     if let providerID { registrySelection = .model(model, providerID) }
                                 },
                                 onMCP: { registrySelection = .mcp($0) })
        }
        .sheet(isPresented: $manageProviders, onDismiss: handleProviderSheetDismiss) {
            ProviderManagementSheet(store: store, selectedProviderID: providerToManage,
                                    initialTemplate: providerTemplateToCreate) { createdProviderID = $0 }
        }
        .onChange(of: rows.map(\.id)) { _, ids in
            if let id = store.library.selectedID, !ids.contains(id) {
                store.library.selectedID = nil
            }
            keyboardID = nil
        }
        .sheet(item: $composer) { selection in
            AssetComposerSheet(store: store, category: selection.category, target: selection.target)
        }
        .sheet(item: $registryComposer) { selection in
            switch selection {
            case .model(let model, let providerID):
                AssetComposerSheet(store: store, category: .models, registryModel: model, providerID: providerID)
            case .mcp(let recipe):
                AssetComposerSheet(store: store, category: .mcp, registryRecipe: recipe)
            }
        }
        .onChange(of: browser.category) { _, category in
            choosingTarget = false
            if category != .models { modelProviderFilter = "" }
        }
        .background {
            Button("Find in \(Route.library.title)") { if !items.isEmpty { searchFocused = true } }
                .keyboardShortcut("f").disabled(showingPlugins).hidden()
        }
    }

    private func heading(_ category: AssetCategory, total: Int) -> some View {
        HStack(spacing: 7) {
            ResourceMark(kind: category, size: 19).foregroundStyle(category.ink)
            Text(category.title)
                .font(.system(size: 22, weight: .semibold))
                .tracking(-0.55)
                .contentTransition(.opacity)
            Text("\(total)")
                .font(.system(size: 14, weight: .medium).monospacedDigit())
                .foregroundStyle(.secondary)
                .contentTransition(motion.number)
                .layoutPriority(1)
        }
        .lineLimit(1)
        .minimumScaleFactor(0.82)
        .fixedSize(horizontal: true, vertical: false)
        .animation(motion.panel, value: category)
        .animation(motion.feedback, value: total)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
    }

    private func tools(agents: [Agent], count: Int) -> some View {
        HStack(spacing: 11) {
            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                TextField("Search " + store.library.category.searchName, text: $store.library.query)
                    .accessibilityLabel("Search " + store.library.category.searchName)
                    .textFieldStyle(.plain)
                    .focused($searchFocused)
                    .onExitCommand {
                        if store.library.query.isEmpty { searchFocused = false }
                        else { store.library.query = "" }
                    }
                if !store.library.query.isEmpty || store.library.scope != .all {
                    Text("\(count)").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                        .contentTransition(motion.number).animation(motion.feedback, value: count)
                }
                if !store.library.query.isEmpty {
                    Button("Clear search", systemImage: "xmark.circle.fill") {
                        store.library.query = ""
                        searchFocused = true
                    }.labelStyle(.iconOnly).buttonStyle(PressFeedback()).foregroundStyle(.secondary)
                } else if store.library.scope == .all {
                    Text("⌘F").font(.system(size: 12, weight: .medium)).foregroundStyle(.secondary)
                }
            }
            .glassSearchFieldSurface()
            .overlay(Capsule().strokeBorder(.black.opacity(searchFocused ? 0.24 : 0), lineWidth: 0.8))
            .animation(motion.feedback, value: searchFocused)
            .animation(motion.feedback, value: store.library.query.isEmpty)
            .contentShape(.capsule).onTapGesture { searchFocused = true }

            HStack(spacing: 8) {
                connectionFilterMenu(agents: agents)
                Rectangle().fill(.black.opacity(0.12)).frame(width: 1, height: 18)
                    .accessibilityHidden(true)

                Menu {
                    Picker("Sort by", selection: $store.library.sort) {
                        Text("Most connected").tag(LibraryBrowser.Sort.connections)
                        Text("Name").tag(LibraryBrowser.Sort.name)
                    }.pickerStyle(.inline)
                } label: {
                    Image(systemName: "arrow.up.arrow.down")
                        .frame(width: 30, height: 34).contentShape(.rect)
                }
                .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
                .frame(width: 34, height: 34).contentShape(.rect)
                .accessibilityLabel("Sort capabilities").help("Sort capabilities")
            }
            .padding(.horizontal, 3)
            .glassEffect(.regular, in: .capsule)

            GlassTabStrip(
                layout: .viewMode, selection: grid, select: { grid = $0 },
                accessibilityTitle: { $0 ? "Grid" : "List" },
                hint: { $0 ? "Grid" : "List" }
            ) { tiles, _ in
                Image(systemName: tiles ? "square.grid.2x2" : "list.bullet")
                    .font(.system(size: 13, weight: .medium))
            }
            .fixedSize().accessibilityLabel("View mode")
        }
    }

    private func connectionFilterMenu(agents: [Agent]) -> some View {
        Menu {
            Picker("Filter by agent", selection: $store.library.scope) {
                Text("All capabilities").tag(LibraryBrowser.Scope.all)
                Text("Linked").tag(LibraryBrowser.Scope.linked)
                Text("Unlinked").tag(LibraryBrowser.Scope.unlinked)
                if !agents.isEmpty { Divider() }
                ForEach(agents) { agent in
                    let title: String = "\(agent.name) · \(agent.kind)"
                    Text(verbatim: title).tag(LibraryBrowser.Scope.agent(agent.id))
                }
            }.pickerStyle(.inline)
        } label: {
            HStack(spacing: 6) {
                Image(systemName: "line.3.horizontal.decrease")
                Text(scopeTitle(agents)).lineLimit(1).truncationMode(.tail)
                    .frame(maxWidth: 120).fixedSize(horizontal: false, vertical: true)
                    .contentTransition(.opacity)
                Image(systemName: "chevron.down").font(.system(size: 9, weight: .semibold))
            }
            .font(.system(size: 12.5, weight: .medium))
            .contentShape(.rect)
            .animation(motion.panel, value: store.library.scope)
        }
        .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
        .padding(.horizontal, 12).frame(height: 34)
        .contentShape(.rect)
        .accessibilityLabel("Filter by connection or agent")
        .accessibilityValue(scopeTitle(agents))
        .help("Filter by connection or agent · " + scopeTitle(agents))
    }

    private func scopeTitle(_ agents: [Agent]) -> String {
        switch store.library.scope {
        case .all: "All capabilities"
        case .linked: "Linked"
        case .unlinked: "Unlinked"
        case .agent(let id): String((agents.first { $0.id == id }?.name ?? "Agent").prefix(18))
        }
    }

    @ViewBuilder private func createAction(_ category: AssetCategory) -> some View {
        let plan = LibraryCreation(category: category, agents: store.ordered)
        if plan.available {
            Button(category.addTitle, systemImage: "plus") {
                if plan.needsAgent {
                    choosingTarget = true
                } else {
                    composer = LibraryComposer(category: category, target: nil)
                }
            }
            .labelStyle(.titleAndIcon).buttonStyle(LiquidPrimaryStyle())
            .disabled(store.writing || store.busy)
            .popover(isPresented: $choosingTarget, attachmentAnchor: .point(.bottomLeading), arrowEdge: .leading) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Choose an agent").font(.headline)
                    Text("Review the definition before applying it to the agent’s files.")
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    ScrollView {
                        LazyVStack(spacing: 2) {
                            ForEach(plan.targets) { agent in
                                Button {
                                    choosingTarget = false
                                    composer = LibraryComposer(category: category, target: agent)
                                } label: {
                                    HStack {
                                        AgentGlyph(agent: agent, cache: store.marks, size: 24)
                                        Text(agent.name).lineLimit(1)
                                        Spacer()
                                        Text(agent.kind).foregroundStyle(.secondary)
                                        Image(systemName: "chevron.right").foregroundStyle(.tertiary)
                                    }
                                }.buttonStyle(InlineCommandStyle())
                            }
                        }
                    }.frame(height: min(238, CGFloat(plan.targets.count) * 34))
                }.padding(16).frame(width: 318)
                    .presentationBackground { LiquidCanvas() }
            }
        } else {
            Label("No compatible agents", systemImage: "info.circle").foregroundStyle(.secondary)
        }
    }

    @ViewBuilder private func emptyResults(_ emptyCategory: Bool) -> some View {
        let category = store.library.category
        if emptyCategory {
            VStack(spacing: 10) {
                CapabilityEmblem(category: category)
                Text("No \(category.searchName) yet").font(.title2.weight(.semibold))
                Text(category.purpose).foregroundStyle(.secondary).multilineTextAlignment(.center)
                    .padding(.bottom, 8)
                createAction(category)
            }
        } else {
            ContentUnavailableView {
                Label("No matching \(category.searchName)", systemImage: "magnifyingglass")
            } description: {
                Text("Try a different name or filter.")
            } actions: {
                Button("Clear filters") {
                    store.library.clearFilters()
                    modelProviderFilter = ""
                    searchFocused = true
                }.buttonStyle(.link)
            }
        }
    }

    private func openRegistryBrowser(_ category: AssetCategory) {
        registryBrowseCategory = category == .mcp ? .mcp : .models
        registrySelection = nil
        browseRegistry = true
    }

    private func modelProviderChoices(_ items: [Asset]) -> [ModelProviderChoice] {
        var names: [String: String] = [:]
        for item in items {
            guard let info = item.modelInfo, !info.channel.isEmpty else { continue }
            names[info.channel] = info.providerName
        }
        return names.keys.sorted {
            (names[$0] ?? $0).localizedCaseInsensitiveCompare(names[$1] ?? $1) == .orderedAscending
        }.map { ModelProviderChoice(id: $0, name: names[$0] ?? $0) }
    }

    private func handleRegistryBrowserDismiss() {
        guard let selection = registrySelection else { return }
        registrySelection = nil
        switch selection {
        case .provider(let template, let model):
            providerTemplateToCreate = template
            pendingRegistryModel = model
            providerToManage = nil
            createdProviderID = nil
            manageProviders = true
        case .model(let model, let providerID):
            registryComposer = .model(model, providerID)
        case .mcp(let recipe):
            registryComposer = .mcp(recipe)
        }
    }

    private func handleProviderSheetDismiss() {
        if let model = pendingRegistryModel, let providerID = createdProviderID {
            registryComposer = .model(model, providerID)
        }
        pendingRegistryModel = nil
        providerTemplateToCreate = nil
        createdProviderID = nil
    }

    private var inspectorTransition: AnyTransition {
        if motion.reduced { return .opacity.animation(.easeOut(duration: 0.10)) }
        return .asymmetric(
            insertion: .opacity.combined(with: .offset(x: 18))
                .animation(.smooth(duration: 0.26).delay(0.075)),
            removal: .opacity.combined(with: .offset(x: 10))
                .animation(.easeOut(duration: 0.125))
        )
    }

    private var slotContentTransition: AnyTransition {
        if motion.reduced { return .opacity.animation(.easeOut(duration: 0.10)) }
        return .asymmetric(
            insertion: .opacity.combined(with: .offset(y: 5))
                .animation(.smooth(duration: 0.24).delay(0.065)),
            removal: .opacity.animation(.easeOut(duration: 0.10))
        )
    }

    private var layoutAnimation: Animation? {
        motion.reduced ? nil : .smooth(duration: 0.33)
    }

    private func inspect(_ requestedID: String?) {
        let previous = store.library.selectedID
        let id = requestedID == previous ? nil : requestedID
        keyboardID = nil
        searchFocused = false
        withAnimation(layoutAnimation) {
            store.library.selectedID = id
        }
    }

    private func results(_ rows: [Asset], selection: String?, layout: LibraryGridLayout,
                         scroll: ScrollViewProxy) -> some View {
        return ScrollView {
            Group {
                if grid {
                    gridResultRows(rows, selection: selection, layout: layout)
                } else {
                    LazyVStack(spacing: 0) {
                        ForEach(rows) { asset in
                            if asset.id != rows.first?.id { Divider().padding(.leading, 61) }
                            LibraryItem(store: store, asset: asset, grid: false,
                                        selected: (selection ?? keyboardID) == asset.id) {
                                inspect(asset.id)
                            }
                            .id(asset.id)
                            .transition(.opacity)
                        }
                    }
                    .padding(4)
                }
            }
            .padding(.trailing, grid ? 5 : 0).padding(.vertical, grid ? 2 : 0)
            .animation(motion.fade, value: rows.map(\.id))
            .animation(layoutAnimation, value: layout.itemWidth)
            .animation(layoutAnimation, value: layout.columnCount)
        }
        .liquidListViewport(enabled: !grid)
        .scrollClipDisabled(false)
        .focusable().focusEffectDisabled()
        .onKeyPress(keys: [.upArrow, .downArrow, .return, .space]) { press in
            guard !searchFocused, !rows.isEmpty else { return .ignored }
            if press.key == .return || press.key == .space {
                guard let target = selection ?? keyboardID else { return .ignored }
                inspect(target)
                return .handled
            }
            let step = press.key == .upArrow ? -1 : 1
            let index = rows.firstIndex { $0.id == (selection ?? keyboardID) }
            let next = index.map { $0 + step } ?? (step == 1 ? 0 : rows.count - 1)
            guard rows.indices.contains(next) else { return .handled }
            let id = rows[next].id
            if selection == nil { keyboardID = id }
            else { store.library.selectedID = id }
            withAnimation(layoutAnimation) {
                if grid { scroll.scrollTo(layout.row(for: next), anchor: nil) }
                else { scroll.scrollTo(id, anchor: nil) }
            }
            return .handled
        }
        .onChange(of: selection) { previous, current in
            guard grid, (previous == nil) != (current == nil), let target = current ?? previous,
                  let index = rows.firstIndex(where: { $0.id == target }) else { return }
            withAnimation(layoutAnimation) { scroll.scrollTo(layout.row(for: index), anchor: nil) }
        }
        .onChange(of: rows.map(\.id)) { _, _ in
            scrollSelectionIntoView(rows, selection: selection, layout: layout, grid: grid, scroll: scroll)
        }
        .onAppear {
            scrollSelectionIntoView(rows, selection: selection, layout: layout, grid: grid, scroll: scroll)
        }
    }

    private func gridResultRows(_ rows: [Asset], selection: String?, layout: LibraryGridLayout) -> some View {
        LazyVStack(alignment: .leading, spacing: layout.spacing) {
            ForEach(0..<layout.rowCount(for: rows.count), id: \.self) { row in
                HStack(alignment: .top, spacing: layout.spacing) {
                    let slots = layout.items(inRow: row, itemCount: rows.count).map { index in
                        (column: layout.column(for: index), index: index)
                    }
                    ForEach(slots, id: \.column) { slot in
                        let asset: Asset = rows[slot.index]
                        let isSelected: Bool = (selection ?? keyboardID) == asset.id
                        LibraryItem(store: store, asset: asset, grid: true,
                                    selected: isSelected) {
                            inspect(asset.id)
                        }
                        .frame(width: layout.itemWidth)
                        .transition(slotContentTransition)
                    }
                }
                .id(row)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    private func scrollSelectionIntoView(_ rows: [Asset], selection: String?, layout: LibraryGridLayout,
                                         grid: Bool, scroll: ScrollViewProxy) {
        guard let selection, let index = rows.firstIndex(where: { $0.id == selection }) else { return }
        var transaction = Transaction(animation: nil)
        transaction.disablesAnimations = true
        withTransaction(transaction) {
            if grid { scroll.scrollTo(layout.row(for: index), anchor: nil) }
            else { scroll.scrollTo(selection, anchor: nil) }
        }
    }
}

private extension AssetCategory {
    var searchName: String { self == .mcp ? "MCP servers" : title.lowercased() }
}
