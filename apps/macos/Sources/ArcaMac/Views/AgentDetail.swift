import ArcaCore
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

struct AgentDetail: View {
    @Bindable var store: LibraryStore
    private var motion = WorkspaceMotion()

    var body: some View {
        if let agent = store.selection {
            let pinned = store.pins.contains(agent.id)
            let counts = agentDetailConnectionCounts(
                categories: agent.categories,
                connections: store.snapshot.assets.lazy.map { ($0.category, $0.connections[agent.id]) }
            )
            VStack(alignment: .leading, spacing: 16) {
                HStack(spacing: 16) {
                    HStack(spacing: 16) {
                        AgentGlyph(agent: agent, cache: store.marks, size: 50)
                        VStack(alignment: .leading, spacing: 5) {
                            Text(agent.name).font(.system(size: 20, weight: .bold))
                            Text([agent.kind, agent.version].compactMap { $0 }.joined(separator: " · "))
                                .foregroundStyle(.secondary)
                        }
                    }
                    .panelSwap(agent.id, x: 8)
                    Spacer()
                    Button(pinned ? "Unpin" : "Pin", systemImage: pinned ? "pin.slash" : "pin") {
                        store.pin(agent.id)
                    }
                    .buttonStyle(GlassButtonStyle(width: 76))
                    .contentTransition(.opacity)
                    .animation(motion.feedback, value: pinned)
                }
                Connections(store: store, agent: agent, category: store.detailCategory)
            }
            .padding(.horizontal, 32)
            .padding(.top, 22)
            .frame(maxWidth: 1000, maxHeight: .infinity, alignment: .topLeading)
            .safeAreaInset(edge: .bottom, spacing: 0) {
                LibraryDock(selection: $store.detailCategory, counts: counts,
                            layout: .detail(items: agent.categories))
                    .accessibilityLabel("Agent capability categories")
            }
        }
    }
}

private struct Connections: View {
    let store: LibraryStore
    let agent: Agent
    let category: AssetCategory
    @State private var query = ""
    @FocusState private var filterFocused: Bool
    private var motion = WorkspaceMotion()

    var body: some View {
        let allRows = store.snapshot.links(for: agent.id, in: category)
        let rows = allRows.filter {
            query.isEmpty || $0.title.localizedCaseInsensitiveContains(query)
        }
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                HStack(spacing: 8) {
                    Text(category.title).font(.system(size: 16, weight: .semibold)).tracking(-0.25)
                        .contentTransition(.opacity)
                    Text(query.isEmpty ? "\(allRows.count)" : "\(rows.count)/\(allRows.count)")
                        .font(.system(size: 12.5, weight: .medium).monospacedDigit())
                        .foregroundStyle(.secondary)
                        .contentTransition(motion.number)
                }
                .accessibilityElement(children: .combine)
                .accessibilityAddTraits(.isHeader)
                Spacer(minLength: 0)
                HStack(spacing: 9) {
                    Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                    TextField("Filter " + category.title, text: $query).textFieldStyle(.plain)
                        .accessibilityLabel("Filter " + category.title)
                        .focused($filterFocused)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if !query.isEmpty {
                        Button("Clear filter", systemImage: "xmark") {
                            query = ""
                            filterFocused = true
                        }
                        .labelStyle(.iconOnly).buttonStyle(PressFeedback(scale: 0.92))
                        .foregroundStyle(.secondary).accessibilityLabel("Clear filter")
                    }
                }
                .glassSearchFieldSurface()
                .overlay(Capsule().strokeBorder(.black.opacity(filterFocused ? 0.24 : 0), lineWidth: 0.8))
                .frame(width: 282)
                .contentShape(.capsule)
                .onTapGesture { filterFocused = true }
                .animation(motion.feedback, value: filterFocused)
                Button {
                    store.library.category = category
                    store.route = .library
                } label: {
                    HStack(spacing: 6) {
                        Text("View \(Route.library.title)")
                        Image(systemName: "arrow.up.right").font(.system(size: 10, weight: .semibold))
                    }
                }
                .buttonStyle(GlassButtonStyle(height: 31))
                .accessibilityLabel("View \(Route.library.title)")
            }
            ZStack {
                if rows.isEmpty {
                    ContentUnavailableView(
                        allRows.isEmpty ? "No \(category.title.lowercased()) connected" : "No matching \(category.title.lowercased()) found",
                        systemImage: category.symbol,
                        description: Text(allRows.isEmpty ? "This agent has no connected capabilities in this category." : "Try a different filter."))
                        .transition(motion.reveal(y: 5))
                } else {
                    ScrollView {
                        LazyVStack(spacing: 0) {
                            ForEach(rows) { entry in
                                VStack(spacing: 0) {
                                    row(entry)
                                    Divider()
                                }
                                .transition(.opacity)
                            }
                        }
                        .animation(motion.fade, value: rows.map(\.id))
                    }
                    .transition(.opacity)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .panelSwap(AgentDetailPage(agentID: agent.id, category: category), y: 7)
            .animation(motion.feedback, value: rows.isEmpty)
        }
        .onChange(of: category) { query = "" }
        .onChange(of: agent.id) { query = "" }
    }

    private func row(_ entry: Connection) -> some View {
        HStack(spacing: 12) {
            ResourceMark(kind: category)
            VStack(alignment: .leading, spacing: 4) {
                Text(entry.title).font(.headline)
                if !entry.asset.detail.isEmpty && entry.asset.detail != "External" {
                    Text(entry.asset.detail).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            Spacer()
            Group {
                if entry.asset.changed.contains(agent.id) {
                    Text("External change").foregroundStyle(.secondary)
                } else if entry.current {
                    Label("Current", systemImage: "checkmark.circle.fill")
                } else if entry.asset.externalAgents.contains(agent.id) {
                    Text("External").foregroundStyle(.secondary)
                } else {
                    Text(entry.enabled ? "On" : "Off").foregroundStyle(.secondary)
                }
            }
            .contentTransition(.opacity)
            .animation(motion.feedback, value: entry.asset.linkStatus(for: agent.id))
        }
        .padding(.vertical, 13)
    }
}
