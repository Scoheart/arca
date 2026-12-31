import GatewayCore
import SwiftUI

private struct AgentDetailPage: Hashable {
    let agentID: String
    let category: AssetCategory
}

func agentDetailConnectionCounts<S: Sequence>(
    categories: [AssetCategory], connections: S
) -> [AssetCategory: Int] where S.Element == (AssetCategory, Bool?) {
    var counts = Dictionary(uniqueKeysWithValues: categories.map { ($0, 0) })
    for (category, enabled) in connections where enabled != nil {
        if counts[category] != nil { counts[category, default: 0] += 1 }
    }
    return counts
}

extension AssetCategory {
    var addTitle: String {
        switch self {
        case .models: "Add Model"
        case .mcp: "Add MCP Server"
        case .skills: "Add Skill"
        case .subagents: "Add Subagent"
        case .hooks: "Add Hook"
        case .startup: "Add Startup Agent"
        }
    }
}

func agentDetailAssignableAssets(in workspace: Workspace, agentID: String, category: AssetCategory) -> [Asset] {
    return workspace.assets.filter {
        $0.category == category && $0.source == .central &&
        $0.connections[agentID] == nil && !$0.externalAgents.contains(agentID)
    }
}

func agentDetailShowsAssignmentEmpty(category: AssetCategory, connections: [Connection]) -> Bool {
    category.definitionFolder == nil && connections.isEmpty
}

func agentDetailSkillsNeedApply(
    category: AssetCategory, agentID: String, locallyChanged: Bool, connections: [Connection],
    projectionFailed: Bool
) -> Bool {
    category == .skills && (locallyChanged || projectionFailed || connections.contains {
        $0.pending || $0.asset.changed.contains(agentID)
    })
}

func agentDetailApplyNeedsRetry(_ outcomes: [WriteOutcome]) -> Bool {
    outcomes.contains { $0.disposition == .pending || $0.disposition == .failed || $0.disposition == .unsupported }
}

func agentDetailAssignmentNeedsApply(category: AssetCategory, outcome: WriteOutcome?) -> Bool {
    category == .skills && (outcome?.disposition == .applied || outcome?.disposition == .pending)
}

func agentDetailPrepareLibrary(_ browser: inout LibraryBrowser, category: AssetCategory) {
    browser.category = category
    browser.clearFilters()
    browser.selectedID = nil
}

struct AgentDetail: View {
    @Bindable var store: LibraryStore
    @State private var showingPlugins = false
    @State private var pluginID: String?
    @State private var launchAgent: Agent?
    @State private var instructionsAgent: Agent?
    @State private var skillsNeedingApply = Set<String>()
    @State private var skillProjectionOutcomes: [String: [WriteOutcome]] = [:]
    @State private var skillProjectionFailures: [String: String] = [:]
    @State private var skillProjectionGeneration: [String: Int] = [:]
    var motion = WorkspaceMotion()

    var body: some View {
        if let agent = store.selection {
            let pluginHost = agent.pluginHost
            let pinned = store.pins.contains(agent.id)
            let counts = agentDetailConnectionCounts(
                categories: agent.categories,
                connections: store.snapshot.assets.lazy.map { ($0.category, $0.connections[agent.id]) }
            )
            let category = store.detailCategory
            let brand = store.marks.mark(agent.logo).color()
            VStack(alignment: .leading, spacing: 14) {
                VStack(alignment: .leading, spacing: 8) {
                    HStack(spacing: 16) {
                        HStack(spacing: 16) {
                            AgentGlyph(agent: agent, cache: store.marks, size: 50)
                            VStack(alignment: .leading, spacing: 5) {
                                Text(agent.name).font(.system(size: 22, weight: .semibold)).tracking(-0.55)
                                    .lineLimit(1).minimumScaleFactor(0.8).help(agent.name)
                                Text([agent.kind, agent.version].compactMap { $0 }.joined(separator: " · "))
                                    .foregroundStyle(.secondary)
                            }
                        }
                        .panelSwap(agent.id, x: 8)
                        .layoutPriority(1)
                        Button { store.pin(agent.id) } label: {
                            Image(systemName: pinned ? "pin.fill" : "pin")
                                .font(.system(size: 13, weight: .medium)).frame(width: 30, height: 30)
                        }
                        .buttonStyle(PressFeedback(scale: 0.94))
                        .foregroundStyle(pinned ? brand : Color.secondary)
                        .accessibilityLabel(pinned ? "Unpin \(agent.name)" : "Pin \(agent.name)")
                        .help(pinned ? "Unpin \(agent.name)" : "Pin \(agent.name)")
                        .contentTransition(.symbolEffect(.replace))
                        .animation(motion.feedback, value: pinned)
                        Spacer(minLength: 4)
                        InlineActions {
                            Button("Open in Remote", systemImage: "antenna.radiowaves.left.and.right") {
                                Task { await store.openRemote(for: agent.id) }
                            }.help("Open in Remote")
                            Button("Launch…", systemImage: "arrow.up.right.square") { launchAgent = agent }
                                .help("Launch…")
                            Button("Instructions…", systemImage: "text.alignleft") { instructionsAgent = agent }
                                .help("Instructions…")
                            if !showingPlugins && category == .skills && agent.hasSkillTarget {
                                Button("Apply Skills…", systemImage: "arrow.clockwise") { applySkills(for: agent.id) }
                                    .help("Apply Skills…").disabled(store.writing)
                            }
                        }
                    }
                    if !agent.custom, let resources = GatewayDirectory.packaged?.links[agent.id] {
                        AgentResourceLinks(resources: resources, section: showingPlugins ? "plugins" : category.rawValue)
                            .padding(.leading, 66)
                    }
                }
                .padding(.horizontal, 16).padding(.vertical, 13)
                .background {
                    LinearGradient(colors: [brand.opacity(0.14), brand.opacity(0.035), .clear],
                                   startPoint: .leading, endPoint: .trailing)
                        .clipShape(.rect(cornerRadius: 20))
                }
                .liquidSurface(20)
                if showingPlugins, let pluginHost {
                    PluginsView(store: store, host: pluginHost, selectedID: $pluginID)
                } else {
                    ConfigurationBar(store: store, agent: agent, category: category)
                        .id(agent.id)
                    if let pluginHost {
                        PluginSources(store: store, host: pluginHost, category: category) {
                            pluginID = $0
                            showingPlugins = true
                        }
                    }
                    Connections(
                        store: store, agent: agent, category: category,
                        skillsNeedApply: Binding(
                            get: { skillsNeedingApply.contains(agent.id) },
                            set: { value in
                                if value { skillsNeedingApply.insert(agent.id) }
                                else { skillsNeedingApply.remove(agent.id) }
                            }
                        ),
                        projectionOutcomes: Binding(
                            get: { skillProjectionOutcomes[agent.id, default: []] },
                            set: { skillProjectionOutcomes[agent.id] = $0 }
                        ),
                        projectionFailure: Binding(
                            get: { skillProjectionFailures[agent.id] },
                            set: { skillProjectionFailures[agent.id] = $0 }
                        ),
                        projectionGeneration: Binding(
                            get: { skillProjectionGeneration[agent.id, default: 0] },
                            set: { skillProjectionGeneration[agent.id] = $0 }
                        ),
                        onApplySkills: { applySkills(for: agent.id) }
                    )
                }
            }
            .padding(.horizontal, 32)
            .padding(.top, 22)
            .frame(maxWidth: 1000, maxHeight: .infinity, alignment: .topLeading)
            .safeAreaInset(edge: .bottom, spacing: 0) {
                LibraryDock(selection: $store.detailCategory, counts: counts,
                            layout: .detail(items: agent.categories), showingPlugins: $showingPlugins,
                            pluginCount: pluginHost.map { host in
                                store.plugins.filter { $0.host == host && $0.scope != .cache }.count
                            })
                    .accessibilityLabel("Agent capability categories")
            }
            .onChange(of: agent.id) { showingPlugins = false; pluginID = nil }
            .sheet(item: $launchAgent) { AgentLaunchPreviewSheet(agent: $0) }
            .sheet(item: $instructionsAgent) { AgentInstructionsSheet(agent: $0) }
        }
    }

    private func applySkills(for agentID: String) {
        guard !store.writing else { return }
        skillProjectionGeneration[agentID, default: 0] += 1
        skillProjectionFailures[agentID] = nil
        skillProjectionOutcomes[agentID] = []
        Task {
            guard let outcomes = await store.projectNativeTarget(agentID: agentID, capability: .skills) else {
                skillProjectionFailures[agentID] = store.operationMessage ?? "Skill projection failed."
                skillsNeedingApply.insert(agentID)
                return
            }
            skillProjectionOutcomes[agentID] = outcomes
            let failures = outcomes.filter { $0.disposition == .failed || $0.disposition == .unsupported }
            if let failure = failures.first {
                skillProjectionFailures[agentID] = failure.detail ?? store.operationMessage ?? "Skill projection failed."
                skillsNeedingApply.insert(agentID)
            } else if agentDetailApplyNeedsRetry(outcomes) {
                skillsNeedingApply.insert(agentID)
            } else {
                skillProjectionFailures[agentID] = nil
                skillsNeedingApply.remove(agentID)
            }
        }
    }
}

private struct Connections: View {
    let store: LibraryStore
    let agent: Agent
    let category: AssetCategory
    @Binding var skillsNeedApply: Bool
    @Binding var projectionOutcomes: [WriteOutcome]
    @Binding var projectionFailure: String?
    @Binding var projectionGeneration: Int
    let onApplySkills: () -> Void
    @State private var query = ""
    @State private var assignmentQuery = ""
    @State private var filterOpen = false
    @State private var assignerOpen = false
    @State private var adding: AssetCategory?
    @State private var removal: Connection?
    @State private var receiptDetailsOpen = false
    @FocusState private var filterFocused: Bool
    @FocusState private var assignmentFocused: Bool
    @State private var scopedOperationMessage: String?
    var motion = WorkspaceMotion()

    var body: some View {
        let allRows = store.snapshot.links(for: agent.id, in: category)
        let rows = allRows.filter {
            query.isEmpty || $0.title.localizedCaseInsensitiveContains(query) ||
                $0.asset.detail.localizedCaseInsensitiveContains(query)
        }
        let assignable = agentDetailAssignableAssets(in: store.snapshot, agentID: agent.id, category: category)
        let showAssignmentEmpty = agentDetailShowsAssignmentEmpty(category: category, connections: allRows)
        let skillNeedsApply = agent.hasSkillTarget && agentDetailSkillsNeedApply(
            category: category, agentID: agent.id, locallyChanged: skillsNeedApply, connections: allRows,
            projectionFailed: projectionFailure != nil || agentDetailApplyNeedsRetry(projectionOutcomes)
        )

        VStack(alignment: .leading, spacing: 12) {
            if category.definitionFolder != nil && allRows.isEmpty {
                DefinitionActions(store: store, agent: agent, category: category)
                    .id(AgentDetailPage(agentID: agent.id, category: category))
                    .frame(maxWidth: .infinity, alignment: .trailing)
            }
            if showAssignmentEmpty {
                VStack(spacing: 12) {
                    if let scopedOperationMessage, !(category == .skills && projectionFailure != nil) {
                        Text(scopedOperationMessage).font(.system(size: 11.5, weight: .medium)).foregroundStyle(.secondary)
                            .accessibilityAddTraits(.updatesFrequently)
                    }
                    if category == .skills && skillNeedsApply { skillsStatusRow(allRows: allRows, pending: true) }
                    skillReceipts
                    assignmentEmpty(candidates: assignable)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .transition(motion.reveal(y: 5))
            } else if allRows.isEmpty {
                assignmentEmpty(candidates: assignable)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .transition(motion.reveal(y: 5))
            } else {
                toolbar(candidates: assignable, allCount: allRows.count, filteredCount: rows.count)
                if let scopedOperationMessage, !(category == .skills && projectionFailure != nil) {
                    Text(scopedOperationMessage).font(.system(size: 11.5, weight: .medium)).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .accessibilityAddTraits(.updatesFrequently)
                }
                if category == .skills && skillNeedsApply {
                    skillsStatusRow(allRows: allRows, pending: skillNeedsApply)
                }
                skillReceipts
                if rows.isEmpty {
                    VStack(spacing: 8) {
                        Text("No matching \(category.title.lowercased()) found").font(.system(size: 13, weight: .medium))
                        Button("Clear filter", systemImage: "xmark") { query = ""; filterFocused = true }
                            .labelStyle(.titleAndIcon).buttonStyle(PressFeedback(scale: 0.96)).foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .transition(motion.reveal(y: 5))
                } else {
                    ScrollView {
                        LazyVStack(spacing: 0) {
                            ForEach(rows) { entry in
                                if entry.id != rows.first?.id { Divider().padding(.leading, 45) }
                                connectionRow(entry)
                            }
                        }
                        .padding(.horizontal, 14)
                        .animation(motion.fade, value: rows.map(\.id))
                    }
                    .liquidListViewport()
                    .scrollIndicators(.automatic)
                    .transition(.opacity)
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: showAssignmentEmpty ? .center : .topLeading)
        .panelSwap(AgentDetailPage(agentID: agent.id, category: category), y: 7)
        .animation(motion.panel, value: showAssignmentEmpty)
        .sheet(item: $adding) { selected in
            AssetComposerSheet(store: store, category: selected, target: agent) {
                query = ""
                scopedOperationMessage = nil
                if selected == .skills {
                    skillsNeedApply = true
                    projectionOutcomes = []
                    projectionFailure = nil
                }
            }
        }
        .confirmationDialog("Unassign from \(agent.name)?", isPresented: Binding(
            get: { removal != nil }, set: { if !$0 { removal = nil } }
        ), titleVisibility: .visible, presenting: removal) { selected in
            Button("Unassign", role: .destructive) {
                guard let live = allRows.first(where: { $0.id == selected.id }),
                      live.asset.source == .central, !live.asset.externalAgents.contains(agent.id) else { return }
                performAssignment(live.asset, assigned: false)
            }
            Button("Cancel", role: .cancel) {}
        } message: { selected in
            Text(selected.title)
        }
        .onChange(of: category) { resetTransientState() }
        .onChange(of: agent.id) { resetTransientState() }
        .onChange(of: projectionGeneration) { scopedOperationMessage = nil }
        .onExitCommand {
            if assignerOpen { assignerOpen = false; assignmentQuery = ""; assignmentFocused = false }
            else if filterOpen { query = ""; filterOpen = false; filterFocused = false }
        }
    }

    @ViewBuilder private func toolbar(candidates: [Asset], allCount: Int, filteredCount: Int) -> some View {
        HStack(spacing: 9) {
            HStack(spacing: 8) {
                Text(category.title).font(.system(size: 16, weight: .semibold)).tracking(-0.25)
                    .contentTransition(.opacity)
                Text(query.isEmpty ? "\(allCount)" : "\(filteredCount)/\(allCount)")
                    .font(.system(size: 12, weight: .medium).monospacedDigit()).foregroundStyle(.secondary)
                    .contentTransition(motion.number)
            }
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isHeader)
            Spacer(minLength: 0)
            if filterOpen {
                HStack(spacing: 7) {
                    Image(systemName: "magnifyingglass").font(.system(size: 11)).foregroundStyle(.secondary)
                    TextField("Filter \(category.title)", text: $query).textFieldStyle(.plain)
                        .accessibilityLabel("Filter \(category.title)").focused($filterFocused)
                        .onKeyPress(.escape) {
                            query = ""; filterOpen = false; filterFocused = false
                            return .handled
                        }
                    if query.isEmpty {
                        Button("Close filter", systemImage: "xmark") { filterOpen = false; filterFocused = false }
                            .labelStyle(.iconOnly).buttonStyle(PressFeedback(scale: 0.92)).foregroundStyle(.tertiary)
                    } else {
                        Button("Clear filter", systemImage: "xmark.circle.fill") { query = ""; filterFocused = true }
                            .labelStyle(.iconOnly).buttonStyle(PressFeedback(scale: 0.92)).foregroundStyle(.tertiary)
                    }
                }
                .padding(.horizontal, 10).frame(width: 235, height: 31)
                .glassSearchFieldSurface()
                .overlay(Capsule().strokeBorder(.black.opacity(filterFocused ? 0.22 : 0), lineWidth: 0.8))
                .transition(motion.reveal(x: 8))
                .onAppear { filterFocused = true }
                .animation(motion.feedback, value: filterFocused)
            } else {
                Button("Filter \(category.title)", systemImage: "magnifyingglass") {
                    filterOpen = true; filterFocused = true
                }
                .labelStyle(.iconOnly).buttonStyle(PressFeedback(scale: 0.92))
                .foregroundStyle(.secondary).help("Filter \(category.title) (⌘F)")
                .keyboardShortcut("f", modifiers: .command)
                .transition(motion.reveal(x: -8))
            }
            if category.definitionFolder != nil {
                DefinitionActions(store: store, agent: agent, category: category)
                    .id(AgentDetailPage(agentID: agent.id, category: category))
            }
            if !candidates.isEmpty { existingButton(candidates) }
            Button(category.addTitle, systemImage: "plus") { adding = category }
                .labelStyle(.titleAndIcon)
                .buttonStyle(LiquidPrimaryStyle())
                .disabled(store.writing)
        }
        .animation(motion.feedback, value: filterOpen)
    }

    private func existingButton(_ candidates: [Asset]) -> some View {
        Button("Assign Existing", systemImage: "link") { assignmentQuery = ""; assignerOpen = true }
            .labelStyle(.titleAndIcon)
            .buttonStyle(InlineCommandStyle())
            .disabled(store.writing)
            .popover(isPresented: $assignerOpen, arrowEdge: .bottom) { assignmentPopover(candidates: candidates) }
    }

    private func assignmentPopover(candidates: [Asset]) -> some View {
        let matches = candidates.filter {
            assignmentQuery.isEmpty || $0.title.localizedCaseInsensitiveContains(assignmentQuery) ||
                $0.detail.localizedCaseInsensitiveContains(assignmentQuery)
        }
        return VStack(alignment: .leading, spacing: 10) {
            Text("Assign Existing · \(category.title)")
                .font(.system(size: 13, weight: .semibold))
            HStack(spacing: 7) {
                Image(systemName: "magnifyingglass").font(.system(size: 11)).foregroundStyle(.secondary)
                TextField("Search by name or provider", text: $assignmentQuery).textFieldStyle(.plain)
                    .font(.system(size: 12)).focused($assignmentFocused)
                    .onKeyPress(.escape) {
                        assignmentQuery = ""; assignerOpen = false; assignmentFocused = false
                        return .handled
                    }
                if !assignmentQuery.isEmpty {
                    Button("Clear search", systemImage: "xmark.circle.fill") { assignmentQuery = ""; assignmentFocused = true }
                        .labelStyle(.iconOnly).buttonStyle(.plain).foregroundStyle(.tertiary)
                }
            }
            .padding(.horizontal, 9).frame(height: 31)
            .liquidSurface(10)
            if matches.isEmpty {
                ContentUnavailableView("No matching capabilities", systemImage: category.symbol,
                                       description: Text("Try another name or provider."))
                    .frame(width: 320, height: 150)
            } else {
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(matches) { asset in
                            Button { performAssignment(asset, assigned: true) } label: {
                                HStack(spacing: 10) {
                                    AssetIcon(asset: asset, mark: store.assetArt.identity(asset).1, size: 31)
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(asset.title).font(.system(size: 12, weight: .medium)).lineLimit(1).truncationMode(.middle)
                                        if !asset.detail.isEmpty && asset.detail != "External" {
                                            Text(asset.detail).font(.system(size: 10.5)).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                                        }
                                    }
                                    Spacer(minLength: 6)
                                    Image(systemName: "plus").font(.system(size: 11, weight: .medium)).foregroundStyle(.secondary)
                                }
                                .padding(.horizontal, 2).frame(minHeight: 45).contentShape(Rectangle())
                            }
                            .buttonStyle(PressFeedback(scale: 0.985)).disabled(store.writing)
                            Divider()
                        }
                    }
                }
                .frame(width: 320).frame(maxHeight: 285)
                .scrollIndicators(.hidden)
            }
        }
        .padding(14).frame(width: 348).liquidSurface(18)
        .onAppear { assignmentFocused = true }
    }

    private func assignmentEmpty(candidates: [Asset]) -> some View {
        VStack(spacing: 11) {
            CapabilityEmblem(category: category)
            Text(emptyTitle).font(.system(size: 18, weight: .semibold)).tracking(-0.3)
            Text(category.purpose).font(.callout).foregroundStyle(.secondary)
                .multilineTextAlignment(.center).padding(.bottom, 4)
            Button { adding = category } label: {
                Label(category.addTitle, systemImage: "plus")
                    .labelStyle(.titleAndIcon)
                    .padding(.horizontal, 3)
            }
            .buttonStyle(LiquidPrimaryStyle())
            .disabled(store.writing)
            if !candidates.isEmpty { existingButton(candidates) }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .accessibilityElement(children: .contain)
    }

    private var emptyTitle: String {
        switch category {
        case .models: "No models assigned"
        case .mcp: "No MCP servers assigned"
        case .skills: "No Skills assigned"
        default: "No \(category.title.lowercased()) connected"
        }
    }

    private func skillsStatusRow(allRows: [Connection], pending: Bool) -> some View {
        HStack(spacing: 9) {
            Image(systemName: projectionFailure == nil ? "circle.dashed" : "exclamationmark.circle")
                .font(.system(size: 12)).foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 2) {
                Text(statusMessage(allRows: allRows)).font(.system(size: 11.5, weight: .medium)).foregroundStyle(.secondary)
                if let projectionFailure {
                    Text(projectionFailure).font(.system(size: 10.5)).foregroundStyle(.tertiary).lineLimit(2)
                }
            }
            if !allRows.isEmpty && allRows.contains(where: \.pending) {
                Text("· Pending projection").font(.system(size: 10.5)).foregroundStyle(.tertiary)
            }
            Spacer(minLength: 4)
            Button(projectionFailure == nil ? "Apply" : "Retry", systemImage: "arrow.clockwise") { onApplySkills() }
                .buttonStyle(GlassButtonStyle(height: 28)).disabled(store.writing)
        }
        .padding(.horizontal, 11).frame(minHeight: 36)
        .liquidSurface(12)
        .transition(motion.reveal(y: 3))
        .animation(motion.feedback, value: pending)
    }

    private func statusMessage(allRows: [Connection]) -> String {
        if projectionFailure != nil { return "Skill projection needs attention" }
        if allRows.contains(where: { $0.asset.changed.contains(agent.id) }) { return "External Skill changes need review" }
        return "Skills have unapplied changes"
    }

    @ViewBuilder private var skillReceipts: some View {
        if category == .skills, !projectionOutcomes.isEmpty {
            HStack(spacing: 6) {
                Image(systemName: agentDetailApplyNeedsRetry(projectionOutcomes) ? "info.circle" : "checkmark.circle")
                    .foregroundStyle(.secondary)
                Text("\(projectionOutcomes.count) target \(projectionOutcomes.count == 1 ? "result" : "results")")
                    .foregroundStyle(.secondary)
                Button("Show Details") { receiptDetailsOpen = true }
                    .buttonStyle(.plain).fontWeight(.medium)
                    .popover(isPresented: $receiptDetailsOpen, arrowEdge: .top) {
                        ScrollView {
                            LazyVStack(alignment: .leading, spacing: 10) {
                                ForEach(Array(projectionOutcomes.enumerated()), id: \.offset) { _, outcome in
                                    VStack(alignment: .leading, spacing: 3) {
                                        HStack(alignment: .firstTextBaseline, spacing: 7) {
                                            Text(outcome.disposition.rawValue.capitalized)
                                                .font(.system(size: 10.5, weight: .semibold))
                                            Text(outcome.target).font(.system(size: 10, design: .monospaced))
                                                .lineLimit(1).textSelection(.enabled)
                                        }
                                        if let detail = outcome.detail, !detail.isEmpty {
                                            Text(detail).font(.system(size: 10.5)).foregroundStyle(.secondary)
                                                .fixedSize(horizontal: false, vertical: true)
                                        }
                                    }
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .accessibilityElement(children: .combine)
                                    if outcome != projectionOutcomes.last { Divider() }
                                }
                            }
                            .padding(12)
                        }
                        .frame(width: 340).frame(maxHeight: 250)
                    }
                Spacer(minLength: 0)
            }
            .font(.system(size: 10.5))
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func connectionRow(_ entry: Connection) -> some View {
        HStack(spacing: 12) {
            if category == .startup {
                Image(systemName: entry.current ? "person.crop.circle.fill" : "person.crop.circle")
                    .font(.system(size: 22)).foregroundStyle(entry.current ? category.ink : .secondary)
                    .frame(width: 31, height: 31).accessibilityHidden(true)
            } else {
                AssetIcon(asset: entry.asset, mark: store.assetArt.identity(entry.asset).1, size: 31)
            }
            VStack(alignment: .leading, spacing: 4) {
                Text(entry.title).font(.system(size: 13, weight: .medium)).lineLimit(1).truncationMode(.middle)
                if !entry.asset.detail.isEmpty && entry.asset.detail != "External" {
                    Text(entry.asset.detail).font(.system(size: 11)).foregroundStyle(.secondary)
                        .lineLimit(1).truncationMode(.middle)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if category == .startup && entry.current {
                Label("Default", systemImage: "checkmark.circle.fill")
                    .font(.system(size: 11, weight: .medium)).foregroundStyle(category.ink)
                    .labelStyle(.titleAndIcon)
            }
            connectionStatus(entry)
            if entry.asset.source == .central && !entry.asset.externalAgents.contains(agent.id) {
                HStack(spacing: 8) {
                    if entry.asset.canToggleConsumption(for: agent) {
                        Toggle("Enable \(entry.title) for \(agent.name)", isOn: Binding(
                            get: { entry.enabled },
                            set: { value in
                                guard value != entry.enabled else { return }
                                changeConsumption(entry.asset, enabled: value)
                            }
                        ))
                        .labelsHidden().toggleStyle(.switch).tint(category.ink)
                        .help("Enable in Gateway without changing the assignment. Native configuration may need to be applied.")
                    }
                    if category == .models && !entry.current {
                        Button("Set as current model", systemImage: "checkmark.circle") {
                            performCurrentModel(entry.asset)
                        }.labelStyle(.iconOnly).help("Set as current model")
                    }
                    Button("Unassign", systemImage: "minus.circle", role: .destructive) {
                        removal = entry
                    }.labelStyle(.iconOnly).help("Unassign")
                }
                .buttonStyle(InlineCommandStyle())
                .controlSize(.small)
                .fixedSize()
                .disabled(store.writing || store.busy)
            }
        }
        .padding(.vertical, 12)
        .contentShape(Rectangle())
    }

    private var pendingTitle: String {
        category == .skills && !agent.hasSkillTarget ? "Gateway only" : "Not yet applied"
    }

    private func connectionStatus(_ entry: Connection) -> some View {
        let external = entry.asset.externalAgents.contains(agent.id)
        let source = category == .startup && entry.observedEnabled == nil ? "Built-in" : "External"
        return Group {
            if external {
                Label(source, systemImage: "lock").labelStyle(.titleAndIcon)
            } else if entry.pending {
                Label(pendingTitle, systemImage: "clock").labelStyle(.titleAndIcon)
            } else if entry.asset.changed.contains(agent.id) {
                Text("Native state differs")
            } else if entry.current && category != .startup {
                Label("Current", systemImage: "checkmark.circle.fill")
            } else if !entry.current && !entry.asset.canToggleConsumption(for: agent) {
                Text(entry.observedEnabled == true ? "On" : entry.observedEnabled == false ? "Off" : "Not projected")
            }
        }
        .font(.system(size: 11, weight: entry.current && !external ? .medium : .regular))
        .foregroundStyle(entry.current && !external ? Color.primary : Color.secondary)
        .lineLimit(1).minimumScaleFactor(0.8)
        .accessibilityLabel(external ? "\(source), read only" : statusAccessibilityLabel(entry))
        .contentTransition(.opacity)
        .animation(motion.feedback, value: entry.asset.linkStatus(for: agent.id))
    }

    private func statusAccessibilityLabel(_ entry: Connection) -> String {
        if entry.pending { return pendingTitle }
        if entry.asset.changed.contains(agent.id) { return "Native state differs" }
        if entry.current { return "Current" }
        if let enabled = entry.observedEnabled { return enabled ? "On" : "Off" }
        return "Not projected"
    }

    private func performAssignment(_ asset: Asset, assigned: Bool) {
        guard !store.writing else { return }
        let targetAgentID = agent.id
        let targetCategory = category
        if assigned { assignerOpen = false; assignmentQuery = "" }
        Task {
            let outcome = await store.setAssignment(asset: asset, agentID: targetAgentID, assigned: assigned)
            guard store.selection?.id == targetAgentID, store.detailCategory == targetCategory else { return }
            if outcome?.disposition == .applied || outcome?.disposition == .pending {
                if agentDetailAssignmentNeedsApply(category: targetCategory, outcome: outcome) {
                    skillsNeedApply = true
                    projectionOutcomes = []
                }
                scopedOperationMessage = nil
                return
            }
            scopedOperationMessage = store.operationMessage
        }
    }

    private func changeConsumption(_ asset: Asset, enabled: Bool) {
        guard !store.writing, !store.busy, asset.canToggleConsumption(for: agent) else { return }
        let id = agent.id
        Task {
            guard store.selection?.id == id, store.detailCategory == asset.category else { return }
            let outcome = await store.setConsumption(asset: asset, agentID: id, enabled: enabled)
            guard store.selection?.id == id, store.detailCategory == asset.category else { return }
            if agentDetailAssignmentNeedsApply(category: asset.category, outcome: outcome) {
                skillsNeedApply = true
                projectionOutcomes = []
                scopedOperationMessage = nil
            } else {
                scopedOperationMessage = store.operationMessage
            }
        }
    }

    private func performCurrentModel(_ asset: Asset) {
        guard !store.writing else { return }
        let targetAgentID = agent.id
        let targetCategory = category
        Task {
            _ = await store.setCurrentModel(asset: asset, agentID: targetAgentID)
            guard store.selection?.id == targetAgentID, store.detailCategory == targetCategory else { return }
            scopedOperationMessage = store.operationMessage
        }
    }

    private func resetTransientState() {
        adding = nil
        removal = nil
        query = ""
        assignmentQuery = ""
        filterOpen = false
        assignerOpen = false
        receiptDetailsOpen = false
        filterFocused = false
        assignmentFocused = false
        scopedOperationMessage = nil
    }
}

private struct DefinitionActions: View {
    let store: LibraryStore
    let agent: Agent
    let category: AssetCategory
    @State private var review: DefinitionReview?
    @State private var message: String?
    @State private var reviewing = false

    var body: some View {
        HStack {
            if let message {
                Text(message).font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
            }
            Button("Apply \(category.title)…", systemImage: "arrow.down.doc") {
                reviewing = true
                message = nil
                let gateway = store.gateway, id = agent.id, kind = category
                Task {
                    defer { reviewing = false }
                    do {
                        review = try await Task.detached {
                            try gateway.reviewDefinitions(agentID: id, category: kind)
                        }.value
                    } catch { message = error.localizedDescription }
                }
            }
            .buttonStyle(InlineCommandStyle())
            .disabled(store.writing || reviewing)
        }
        .sheet(item: $review) { plan in
            VStack(alignment: .leading, spacing: 14) {
                Text("Apply \(plan.category.title) to \(agent.name)?").font(.title2.bold())
                Text(plan.destination).font(.system(.body, design: .monospaced)).textSelection(.enabled)
                if !plan.sharedWith.isEmpty {
                    Text("Shared with " + plan.sharedWith.joined(separator: ", ")).foregroundStyle(.secondary)
                }
                if plan.category == .hooks {
                    Text("The Agent can run these commands automatically when each event occurs. Only apply commands you trust.")
                        .foregroundStyle(.orange)
                } else if plan.category == .startup {
                    Text("Your default startup selection stays unchanged.")
                }
                if plan.changes.isEmpty {
                    Text("No native changes to apply.").foregroundStyle(.secondary)
                } else {
                    ScrollView {
                        Text(verbatim: plan.changes.joined(separator: "\n\n"))
                            .font(.system(.body, design: .monospaced)).textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(maxHeight: 220)
                }
                HStack {
                    Spacer()
                    Button(plan.changes.isEmpty ? "Done" : "Cancel", role: .cancel) { review = nil }
                    if !plan.changes.isEmpty {
                        Button("Apply Changes") {
                            review = nil
                            Task {
                                guard !store.writing else { return }
                                store.writing = true
                                defer { store.writing = false }
                                let gateway = store.gateway
                                do {
                                    let outcomes = try await Task.detached { try gateway.applyDefinitions(plan) }.value
                                    message = outcomes.allSatisfy { $0.disposition == .applied } ? "Native changes applied." : "No changes applied."
                                    await store.refresh()
                                } catch { message = error.localizedDescription }
                            }
                        }.buttonStyle(.glassProminent).disabled(store.writing)
                    }
                }
            }.padding(24).frame(width: 480).liquidSheet()
        }
    }
}
