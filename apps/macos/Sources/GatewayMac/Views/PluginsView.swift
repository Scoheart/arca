import GatewayCore
import SwiftUI

enum PluginFilter: String, CaseIterable {
    static var layout: GlassTabLayout<Self> {
        GlassTabLayout(items: allCases, tabWidth: 96, tabHeight: 30, padding: 3)
    }

    case installed = "Installed", enabled = "Enabled", disabled = "Disabled", cache = "Cache only"
    func includes(_ item: NativePlugin) -> Bool {
        switch self {
        case .installed: item.scope != .cache
        case .enabled: item.enabled == true
        case .disabled: item.enabled == false
        case .cache: item.scope == .cache
        }
    }
}

private extension PluginHost {
    var color: Color {
        switch self { case .codex: .teal; case .claude: .orange; case .opencode: .indigo }
    }
}

private struct PluginFilterBar: View {
    let items: [NativePlugin]
    @Binding var selection: PluginFilter

    var body: some View {
        let counts = Dictionary(uniqueKeysWithValues: PluginFilter.allCases.map { mode in
            (mode, items.count(where: mode.includes))
        })
        GlassTabStrip(
            layout: PluginFilter.layout, selection: selection, select: { selection = $0 },
            accessibilityTitle: { "\($0.rawValue), \(counts[$0, default: 0]) plugins" },
            hint: { "\($0.rawValue) · \(counts[$0, default: 0])" }
        ) { mode, active in
            HStack(spacing: 5) {
                Text(mode.rawValue).font(.system(size: 12, weight: active ? .semibold : .medium))
                Text("\(counts[mode, default: 0])").monospacedDigit().font(.system(size: 11, weight: .medium))
                    .foregroundStyle(.secondary)
            }.lineLimit(1).minimumScaleFactor(0.85).padding(.horizontal, 5)
        }
        .accessibilityLabel("Filter plugins")
    }
}

private struct PluginDescription: View {
    let text: String
    @State private var expanded = false
    @State private var fullHeight: CGFloat = 0
    @State private var visibleHeight: CGFloat = 0

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(verbatim: text)
                .lineLimit(expanded ? nil : 3)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
                .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { visibleHeight = $0 }
                .frame(maxWidth: .infinity, alignment: .leading)
                .background {
                    Text(verbatim: text).fixedSize(horizontal: false, vertical: true)
                        .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { fullHeight = $0 }
                        .hidden().accessibilityHidden(true)
                }
            if expanded || fullHeight > visibleHeight + 1 {
                Button(expanded ? "Show less" : "Show more", systemImage: expanded ? "chevron.up" : "chevron.down") {
                    expanded.toggle()
                }.buttonStyle(.plain).font(.callout.weight(.medium)).foregroundStyle(.secondary)
            }
        }
    }
}

struct PluginsView: View {
    let store: LibraryStore
    let host: PluginHost?
    @Binding var selectedID: String?
    @State private var hostFilter: PluginHost?
    @State private var filter = PluginFilter.installed
    @State private var search = ""
    @State private var request: PluginRequest?
    @FocusState private var searching: Bool

    private var target: PluginHost? { host ?? hostFilter }

    var body: some View {
        let items = store.plugins.filter { target == nil || target == $0.host }
        let matches = items.filter { item in
            search.isEmpty || item.selector.localizedCaseInsensitiveContains(search)
                || item.host.rawValue.localizedCaseInsensitiveContains(search)
                || item.components.contains { $0.name.localizedCaseInsensitiveContains(search) }
        }
        let rows = matches.filter(filter.includes)
        let selected = rows.first { $0.id == selectedID } ?? rows.first
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                Image(systemName: "puzzlepiece.extension.fill").font(.title2).foregroundStyle(.teal.gradient)
                Text("Plugins").font(.system(size: 22, weight: .semibold)).tracking(-0.55)
                if store.writing { ProgressView().controlSize(.small) }
                Spacer()
                if host == nil {
                    Menu {
                        Picker("Host", selection: $hostFilter) {
                            Text("All hosts").tag(nil as PluginHost?)
                            ForEach(PluginHost.allCases) { Text($0.rawValue).tag(Optional($0)) }
                        }.pickerStyle(.inline)
                    } label: {
                        Label(hostFilter?.rawValue ?? "All hosts", systemImage: "desktopcomputer")
                            .labelStyle(.titleAndIcon)
                    }.menuStyle(.borderlessButton).fixedSize().padding(.horizontal, 12)
                        .frame(height: 32).liquidSurface(16, interactive: true)
                }
                Button("Install Plugin", systemImage: "plus") {
                    request = PluginRequest(host: target ?? .codex, pinned: host != nil)
                }
                .buttonStyle(LiquidPrimaryStyle()).disabled(store.busy || store.writing)
            }
            HStack(spacing: 16) {
                PluginFilterBar(items: matches, selection: $filter)
                HStack {
                    Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                    TextField("Find a plugin or component", text: $search).textFieldStyle(.plain).focused($searching)
                    if !search.isEmpty {
                        Button("Clear", systemImage: "xmark.circle.fill") { search = "" }
                            .labelStyle(.iconOnly).buttonStyle(.plain)
                    }
                }.padding(.horizontal, 12).frame(maxWidth: .infinity, minHeight: 36).liquidSurface(18)
            }
            ForEach(PluginHost.allCases) { key in
                if let error = store.pluginErrors[key], target == nil || target == key {
                    Label("\(key.rawValue) · \(error)", systemImage: "exclamationmark.triangle").font(.callout)
                }
            }
            if let message = store.pluginMessage {
                HStack {
                    Text(message).font(.callout).textSelection(.enabled)
                    Spacer()
                    Button("Dismiss", systemImage: "xmark") { store.pluginMessage = nil }
                        .labelStyle(.iconOnly).buttonStyle(.plain)
                }.accessibilityAddTraits(.updatesFrequently)
            }
            if let selected {
                HStack(alignment: .top, spacing: 16) {
                    ScrollView {
                        LazyVStack(spacing: 4) {
                            ForEach(rows) { item in
                                row(item, active: selected.id == item.id)
                            }
                        }.padding(6)
                    }.frame(width: PluginFilter.layout.width).frame(maxHeight: .infinity)
                        .clipShape(.rect(cornerRadius: 19)).liquidSurface(19)
                    inspector(selected).id(selected.id)
                }
            } else {
                ContentUnavailableView {
                    Label(search.isEmpty ? "No \(filter.rawValue.lowercased()) plugins" : "No matching plugins",
                          systemImage: "puzzlepiece.extension")
                } description: {
                    Text(target?.scopeHint ?? "Choose a host or install a plugin from a trusted source.")
                }.frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .background { Button("Find Plugin") { searching = true }.keyboardShortcut("f").hidden() }
        .sheet(item: $request) { initial in
            PluginReview(initial: initial) { plan in
                request = nil
                Task {
                    if await store.applyPlugin(plan), plan.action == .install {
                        search = ""
                        filter = .installed
                        if host == nil { hostFilter = plan.host }
                        selectedID = store.plugins.first {
                            $0.host == plan.host && $0.scope == .user && $0.selector == plan.name
                        }?.id
                    }
                }
            }
        }
    }

    private func row(_ item: NativePlugin, active: Bool) -> some View {
        Button {
            selectedID = item.id
        } label: {
            HStack(spacing: 11) {
                Image(systemName: item.fileBased ? "chevron.left.forwardslash.chevron.right" : "puzzlepiece.extension.fill")
                    .font(.system(size: 16, weight: .medium)).foregroundStyle(item.host.color.gradient)
                    .frame(width: 36, height: 36).background(item.host.color.opacity(0.1), in: .rect(cornerRadius: 11))
                VStack(alignment: .leading, spacing: 4) {
                    Text(item.title).font(.headline).lineLimit(1)
                    Text([item.host.rawValue, item.version].compactMap { $0 }.joined(separator: " · "))
                        .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer(minLength: 0)
                if item.issue != nil { Image(systemName: "exclamationmark.triangle").help(item.issue ?? "") }
                HStack(spacing: 5) {
                    Circle().fill(item.enabled == true ? item.host.color : Color.secondary.opacity(0.4))
                        .frame(width: 6, height: 6)
                    Text(item.state).font(.caption.weight(.medium)).foregroundStyle(.secondary)
                }
            }.padding(10).contentShape(.rect)
                .background(active ? item.host.color.opacity(0.12) : .clear, in: .rect(cornerRadius: 14))
        }.buttonStyle(.plain).accessibilityAddTraits(active ? .isSelected : []).help(item.selector)
    }

    private func inspector(_ item: NativePlugin) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    VStack(alignment: .leading, spacing: 5) {
                        Text(item.title).font(.title2.bold()).textSelection(.enabled)
                        Text("\(item.host.rawValue) · \(item.scope.rawValue) · \(item.source)")
                            .font(.callout).foregroundStyle(.secondary)
                    }
                    Spacer()
                    if item.editable, let enabled = item.enabled {
                        Toggle(item.state, isOn: Binding(get: { enabled }, set: { value in
                            request = PluginRequest(item: item, action: value ? .enable : .disable)
                        })).toggleStyle(.switch).tint(item.host.color).fixedSize().disabled(store.writing || store.busy)
                    }
                }
                if !item.summary.isEmpty { PluginDescription(text: item.summary) }
                Text(item.host.scopeHint).font(.callout).foregroundStyle(.secondary)
                if let issue = item.issue { Label(issue, systemImage: "exclamationmark.triangle").font(.callout) }
                commands(item).disabled(store.writing || store.busy)
                Divider()
                if let version = item.version { LabeledContent("Version", value: version) }
                if let path = item.path, path != item.config { location("Package", path) }
                location(item.fileBased ? "Script" : "Configuration", item.config)
                ForEach(AssetCategory.allCases, id: \.self) { kind in
                    let names = item.components.filter { $0.kind == kind }.map(\.name)
                    if !names.isEmpty { group(kind.title, names) }
                }
                if !item.dependencies.isEmpty { group("Dependencies", item.dependencies) }
                group("Declared permissions", item.permissions.isEmpty ? ["Not specified"] : item.permissions)
            }.frame(maxWidth: .infinity, alignment: .leading).padding(20)
        }.frame(minWidth: 360, maxWidth: .infinity, maxHeight: .infinity)
            .clipShape(.rect(cornerRadius: 19)).liquidSurface(19)
    }

    @ViewBuilder private func commands(_ item: NativePlugin) -> some View {
        if item.scope == .cache {
            Button("Install", systemImage: "plus") { request = PluginRequest(item: item, action: .install) }
                .buttonStyle(LiquidPrimaryStyle()).disabled(!item.host.accepts(item.selector))
        } else if item.editable {
            HStack {
                if item.enabled == nil {
                    Button("Enable") { request = PluginRequest(item: item, action: .enable) }
                }
                Button("Update…", systemImage: "arrow.triangle.2.circlepath") {
                    request = PluginRequest(item: item, action: .update)
                }
                Spacer()
                Button("Uninstall…", systemImage: "trash", role: .destructive) {
                    request = PluginRequest(item: item, action: .remove)
                }.foregroundStyle(.red)
            }.buttonStyle(InlineCommandStyle())
        } else { Label("Read only", systemImage: "lock").foregroundStyle(.secondary) }
    }

    private func location(_ title: String, _ url: URL) -> some View {
        HStack {
            group(title, [(url.path as NSString).abbreviatingWithTildeInPath])
            Spacer()
            Button("Reveal in Finder", systemImage: "folder") {
                NSWorkspace.shared.activateFileViewerSelecting([url])
            }.labelStyle(.iconOnly).buttonStyle(.borderless).help("Reveal in Finder")
                .disabled(!FileManager.default.fileExists(atPath: url.path))
        }
    }

    private func group(_ title: String, _ names: [String]) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.callout.weight(.medium)).foregroundStyle(.secondary)
            Text(names.joined(separator: " · ")).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
        }
    }
}

struct PluginSources: View {
    let store: LibraryStore
    let host: PluginHost?
    let category: AssetCategory
    let open: (String) -> Void
    @State private var presented = false

    var body: some View {
        let sources = store.plugins.filter { item in
            item.enabled == true && (host == nil || item.host == host) && item.components.contains { $0.kind == category }
        }
        if !sources.isEmpty {
            Button("From plugins · \(sources.count)", systemImage: "puzzlepiece.extension.fill") {
                presented = true
            }.buttonStyle(.borderless).frame(maxWidth: .infinity, alignment: .leading)
                .popover(isPresented: $presented) {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 14) {
                            ForEach(sources) { source in
                                Button {
                                    presented = false
                                    open(source.id)
                                } label: {
                                    VStack(alignment: .leading, spacing: 4) {
                                        Label("\(source.title) · \(source.host.rawValue)", systemImage: "arrow.up.forward")
                                            .font(.headline)
                                        Text(source.components.filter { $0.kind == category }.map(\.name).joined(separator: " · "))
                                            .foregroundStyle(.secondary)
                                    }
                                }.buttonStyle(.plain)
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading).padding(16)
                    }.frame(width: 350, height: min(320, 50 + CGFloat(sources.count) * 64))
                }
        }
    }
}
