import GatewayCore
import SwiftUI

enum FinderScope: String, CaseIterable {
    case all = "All Agents"
    case pinned = "Pinned"
    case builtIn = "Built-in"
    case custom = "Custom"

    func matches(in workspace: Workspace, query: String, pins: [String]) -> [Agent] {
        let matches = workspace.search(query).filter { agent in
            switch self {
            case .all: true
            case .pinned: pins.contains(agent.id)
            case .builtIn: !agent.custom
            case .custom: agent.custom
            }
        }
        // Keep exact ID matches first while typing. When browsing, the pinned
        // rows themselves are the shortcuts, in the user's drag order.
        guard query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return matches }
        return matches.sorted {
            (pins.firstIndex(of: $0.id) ?? pins.count) < (pins.firstIndex(of: $1.id) ?? pins.count)
        }
    }
}

struct AgentFinder: View {
    let store: LibraryStore
    @State private var query = ""
    @State private var scope = FinderScope.all
    @State private var cursor = 0
    @State private var hovered: String?
    @FocusState private var search: Bool
    var motion = WorkspaceMotion()

    private func choose(_ agent: Agent) {
        store.finding = false
        switch store.route {
        case .library: store.open(agent.id, store.library.category)
        case .detail: store.open(agent.id, store.detailCategory)
        case .agents: store.select(agent.id)
        case .remote:
            if store.remote.hosts.contains(where: { $0["id"]?.stringValue == agent.id }) {
                Task { await store.remote.select(agent.id) }
            }
        }
    }

    var body: some View {
        let rows = scope.matches(in: store.snapshot, query: query, pins: store.pins)
        let names = Dictionary(grouping: rows, by: \.name)
        ScrollViewReader { proxy in
            VStack(spacing: 0) {
                HStack(spacing: 10) {
                    Image(systemName: "magnifyingglass").font(.system(size: 15)).foregroundStyle(.secondary)
                    TextField("Search Agents", text: $query)
                        .textFieldStyle(.plain).font(.system(size: 16))
                        .focused($search)
                        .onSubmit {
                            if rows.indices.contains(cursor) { choose(rows[cursor]) }
                        }
                        .onKeyPress(keys: [.upArrow, .downArrow]) { key in
                            guard !rows.isEmpty else { return .handled }
                            let step = key.key == .upArrow ? -1 : 1
                            let next = (cursor + step + rows.count) % rows.count
                            let animation = abs(next - cursor) == 1 ? motion.reflow : nil
                            cursor = next
                            withAnimation(animation) { proxy.scrollTo(rows[next].id) }
                            return .handled
                        }
                    scopeMenu
                    Button("Close", systemImage: "xmark") { store.finding = false }
                        .labelStyle(.iconOnly).buttonStyle(GlassButtonStyle(width: 26, height: 26))
                        .foregroundStyle(.secondary).keyboardShortcut(.cancelAction)
                }
                .padding(.leading, 19).padding(.trailing, 14).frame(height: 52)
                Divider()
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(Array(rows.enumerated()), id: \.element.id) { index, agent in
                            row(agent, highlighted: cursor == index, namesakes: names[agent.name] ?? [])
                                .id(agent.id)
                                .onHover { inside in
                                    if inside {
                                        hovered = agent.id
                                        cursor = index
                                    } else if hovered == agent.id {
                                        hovered = nil
                                    }
                                }
                        }
                    }
                    .padding(.horizontal, 8)
                }
                .contentMargins(.vertical, 7, for: .scrollContent)
                .overlay {
                    if rows.isEmpty {
                        Text(emptyMessage).foregroundStyle(.secondary).transition(.opacity)
                    }
                }
                .animation(motion.feedback, value: rows.isEmpty)
                .onChange(of: rows.map(\.id)) {
                    cursor = 0
                    if let first = rows.first { proxy.scrollTo(first.id, anchor: .top) }
                }
            }
        }
        .frame(width: 480, height: 347)
        .onAppear { search = true }
        .onChange(of: scope) { search = true }
    }

    private var emptyMessage: String {
        if query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            if scope == .pinned { return "No pinned agents" }
            if scope == .custom { return "No custom agents" }
        }
        return "No matching agents"
    }

    private var scopeMenu: some View {
        Menu {
            Picker("Filter Agents", selection: $scope) {
                ForEach(FinderScope.allCases, id: \.self) { item in
                    Text(item.rawValue).tag(item)
                }
            }
            .pickerStyle(.inline)
        } label: {
            HStack(spacing: 5) {
                if scope != .all { Text(scope.rawValue).font(.callout) }
                Image(systemName: scope == .all ? "line.3.horizontal.decrease" : "line.3.horizontal.decrease.circle.fill")
                    .font(.system(size: 15))
            }
            .foregroundStyle(scope == .all ? .secondary : Color(white: 0.13))
        }
        .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
        .padding(.horizontal, 10).frame(height: 30)
        .glassEffect(.regular.interactive(), in: .capsule)
        .contentShape(.capsule)
        .help("Filter Agents").accessibilityLabel("Filter Agents").accessibilityValue(scope.rawValue)
    }

    private func row(_ agent: Agent, highlighted: Bool, namesakes: [Agent]) -> some View {
        let pinned = store.pins.contains(agent.id)
        let showPin = pinned || hovered == agent.id
        let duplicate = namesakes.contains { $0.id != agent.id && $0.kind == agent.kind }
        let pinLabel = pinned ? "Unpin" : "Pin"
        let result = Button { choose(agent) } label: {
            HStack(spacing: 10) {
                AgentGlyph(agent: agent, cache: store.marks, size: 25)
                Text(agent.name).font(.system(size: 13.5, weight: .medium))
                    .layoutPriority(1)
                if agent.id == store.current {
                    Image(systemName: "checkmark").font(.caption.bold()).foregroundStyle(.secondary)
                }
                Spacer(minLength: 4)
                if highlighted || namesakes.count > 1 {
                    Text(duplicate ? agent.id : agent.kind).font(.callout).foregroundStyle(.secondary)
                }
            }
            .lineLimit(1).frame(height: 40).contentShape(.rect)
        }
        .buttonStyle(PressFeedback(scale: 0.989))
        .help("\(agent.name) · \(agent.kind) · \(agent.id)")
        .accessibilityLabel("\(agent.name), \(agent.kind), \(agent.id)")
        .accessibilityAddTraits(highlighted ? .isSelected : [])

        return HStack(spacing: 6) {
            if pinned && query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                result.draggable(agent.id)
                    .dropDestination(for: String.self) { items, _ in
                        guard let id = items.first, store.pins.contains(id), id != agent.id else { return false }
                        store.move(id, before: agent.id)
                        return true
                    }
            } else {
                result
            }
            Button(pinLabel, systemImage: pinned ? "pin.fill" : "pin") {
                store.pin(agent.id)
                search = true
            }
            .labelStyle(.iconOnly).buttonStyle(PressFeedback(scale: 0.88))
            .foregroundStyle(.secondary).frame(width: 24, height: 30)
            .background(.black.opacity(showPin ? 0.035 : 0), in: .capsule)
            .opacity(showPin ? 1 : 0).allowsHitTesting(showPin)
            .help(pinLabel)
            .animation(motion.feedback, value: showPin)
        }
        .padding(.leading, 10).padding(.trailing, 6)
        .background(.primary.opacity(highlighted ? 0.055 : 0), in: .rect(cornerRadius: 10))
        .contentShape(.rect)
        .contextMenu { Button(pinLabel) { store.pin(agent.id) } }
        .animation(motion.fade, value: highlighted)
    }
}
