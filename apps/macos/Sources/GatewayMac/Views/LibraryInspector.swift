import GatewayCore
import SwiftUI

struct LibraryInspector: View {
    let store: LibraryStore
    let asset: Asset
    let close: () -> Void
    @State private var editing = false
    @State private var confirmingRemoval = false
    @State private var removalRevision: String?

    var body: some View {
        let agents = store.ordered.filter { asset.connections[$0.id] != nil }
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                AssetCover(art: store.assetArt, asset: asset)
                    .padding(.top, 2)
                VStack(alignment: .leading, spacing: 15) {
                    details
                    if asset.source == .central {
                        Divider()
                        management
                    } else {
                        Label("Read only · external or catalog source", systemImage: "lock")
                            .font(.system(size: 11.5)).foregroundStyle(.secondary)
                    }
                    Divider()
                    if agents.isEmpty {
                        Label("No linked agents", systemImage: "link")
                            .font(.system(size: 13)).foregroundStyle(.secondary)
                    } else {
                        HStack(spacing: 7) {
                            Text("Linked agents").font(.system(size: 14, weight: .semibold))
                            Text("\(agents.count)").foregroundStyle(.secondary).monospacedDigit()
                        }
                        LazyVStack(spacing: 2) {
                            ForEach(agents) { agent in
                                InspectorAgent(store: store, asset: asset, agent: agent)
                            }
                        }
                        .padding(.top, -8)
                    }
                }
                .padding(.horizontal, 4)
            }
            .padding(.horizontal, 5).padding(.bottom, 16)
        }
        .panelSwap(asset.id, x: 9)
        .sheet(isPresented: $editing) { AssetEditorSheet(store: store, asset: asset) }
        .confirmationDialog("Remove this capability?", isPresented: $confirmingRemoval, titleVisibility: .visible) {
            Button("Remove", role: .destructive) {
                Task {
                    guard let removalRevision else { return }
                    let outcome = await store.removeAsset(asset, expectedRevision: removalRevision)
                    if outcome?.disposition == .applied { close() }
                }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Items with Agent assignments cannot be removed. Removing an unassigned item deletes its central copy.")
        }
        .overlay(alignment: .topTrailing) {
            Button(action: close) {
                Image(systemName: "xmark").font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(Color(white: 0.19))
            }
            .buttonStyle(GlassButtonStyle(width: 24, height: 24))
            .accessibilityLabel("Close details")
            .help("Close details  Esc")
            .keyboardShortcut(.cancelAction)
            .padding(.trailing, 17).padding(.top, 14)
        }
    }

    private var management: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("Central capabilities").font(.system(size: 14, weight: .semibold))
                Spacer()
                Button("Edit", systemImage: "pencil") { editing = true }
                    .labelStyle(.iconOnly).buttonStyle(GlassButtonStyle(width: 30, height: 30))
                    .accessibilityLabel("Edit capability")
                    .disabled(store.writing || asset.category == .hooks || asset.category == .startup || asset.category == .subagents)
                Button("Remove", systemImage: "trash", role: .destructive) { Task { await prepareRemoval() } }
                    .labelStyle(.iconOnly).buttonStyle(GlassButtonStyle(width: 30, height: 30))
                    .accessibilityLabel("Remove capability")
                    .disabled(store.writing || !asset.connections.isEmpty)
            }
            Text("Central assets remain separate from each Agent’s native configuration.")
                .font(.system(size: 11.5)).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if !store.ordered.isEmpty {
                Text("Assigned agents").font(.system(size: 12, weight: .semibold)).foregroundStyle(.secondary)
                ForEach(store.ordered.filter { $0.categories.contains(asset.category) || asset.connections[$0.id] != nil }) { agent in
                    AssignmentRow(store: store, asset: asset, agent: agent)
                }
            }
            if let message = store.operationMessage {
                Text(message).font(.system(size: 11.5)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    @MainActor private func prepareRemoval() async {
        do {
            removalRevision = try await store.assetRevision(asset)
            confirmingRemoval = true
        } catch {
            store.operationMessage = "Not applied: \(error.localizedDescription)"
        }
    }

    @ViewBuilder private var details: some View {
        if let m = asset.modelInfo {
            VStack(spacing: 13) {
                field("Model ID", m.model)
                field("API", m.api)
            }
        } else if asset.category == .mcp {
            let transport = asset.key.components(separatedBy: "::").last ?? ""
            if let info = asset.catalogInfo, !info.summary.isEmpty {
                Text(info.summary).font(.system(size: 13)).lineSpacing(3)
                    .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            }
            if ["stdio", "http"].contains(transport) {
                field("Transport", transport.uppercased())
            }
        } else if !asset.detail.isEmpty && asset.detail != "External" {
            Text(asset.detail).font(.system(size: 13)).lineSpacing(3)
                .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
        }
    }

    @ViewBuilder private func field(_ title: String, _ value: String) -> some View {
        if !value.isEmpty {
            HStack(alignment: .firstTextBaseline, spacing: 15) {
                Text(title).foregroundStyle(.secondary).fixedSize()
                Spacer(minLength: 0)
                Text(value).multilineTextAlignment(.trailing)
                    .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }.font(.system(size: 13))
        }
    }
}

private struct AssignmentRow: View {
    let store: LibraryStore
    let asset: Asset
    let agent: Agent

    var body: some View {
        let desired = asset.connections[agent.id] != nil
        let pending = asset.pendingAgents.contains(agent.id)
        let observed = asset.observedConnections[agent.id]
        HStack(spacing: 8) {
            AgentGlyph(agent: agent, cache: store.marks, size: 25)
            Text(agent.name).font(.system(size: 12.5, weight: .medium)).lineLimit(1)
            Spacer(minLength: 3)
            if asset.externalAgents.contains(agent.id) {
                Text("External").font(.caption).foregroundStyle(.secondary)
            } else if pending || asset.changed.contains(agent.id) {
                Text(pending ? "Pending" : "Changed").font(.caption).foregroundStyle(.secondary)
            } else if let observed {
                Text(observed ? "On" : "Off").font(.caption).foregroundStyle(.secondary)
            }
            if asset.source == .central && !asset.externalAgents.contains(agent.id) && agent.categories.contains(asset.category) {
                Toggle("Assigned to \(agent.name)", isOn: Binding(
                    get: { desired },
                    set: { value in
                        guard value != desired, !store.writing, !store.busy else { return }
                        Task { await store.setAssignment(asset: asset, agentID: agent.id, assigned: value) }
                    }
                ))
                .labelsHidden().toggleStyle(.checkbox)
                .help(desired ? "Unassign from \(agent.name)" : "Assign to \(agent.name)")
                .disabled(store.writing || store.busy)
            } else {
                Image(systemName: "lock").font(.system(size: 11)).foregroundStyle(.tertiary)
                    .accessibilityLabel(asset.externalAgents.contains(agent.id) ? "External native assignment is read only" : "Read only")
            }
        }
        .padding(.vertical, 2)
    }
}

private struct InspectorAgent: View {
    let store: LibraryStore
    let asset: Asset
    let agent: Agent
    @State private var hover = false
    var motion = WorkspaceMotion()

    var body: some View {
        Button { store.open(agent.id, asset.category) } label: {
            HStack(spacing: 10) {
                AgentGlyph(agent: agent, cache: store.marks, size: 29)
                VStack(alignment: .leading, spacing: 3) {
                    Text(agent.name).font(.system(size: 13, weight: .medium)).lineLimit(1)
                    Text(agent.kind).foregroundStyle(.secondary).font(.caption)
                }
                Spacer(minLength: 0)
                Text(asset.linkStatus(for: agent.id))
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(.secondary).lineLimit(1).minimumScaleFactor(0.85)
                Image(systemName: "chevron.right")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(.black.opacity(hover ? 0.62 : 0.28))
                    .offset(x: hover && !motion.reduced ? 2 : 0)
            }
            .padding(.horizontal, 7).frame(height: 49)
            .liquidSurface(11, interactive: true, tint: .primary.opacity(hover ? 0.05 : 0))
            .contentShape(.rect)
        }
        .buttonStyle(PressFeedback(scale: 0.985))
        .onHover { hover = $0 }
        .animation(motion.feedback, value: hover)
        .help("Open " + agent.name)
    }
}

private struct AssetCover: View {
    let art: LibraryArt
    let asset: Asset
    @State private var relief: NSImage?
    var motion = WorkspaceMotion()

    var body: some View {
        let (name, mark) = art.identity(asset)
        let shape = RoundedRectangle(cornerRadius: 17, style: .continuous)
        Color.clear
            .aspectRatio(2.28, contentMode: .fit)
            .overlay {
                GeometryReader { proxy in
                    let w = proxy.size.width
                    let h = proxy.size.height
                    ZStack(alignment: .bottomLeading) {
                        LinearGradient(colors: [mark.color(black: 0.73), mark.color(black: 0.40), mark.color(white: 0.24)],
                                       startPoint: .bottomLeading, endPoint: .topTrailing)
                        ZStack {
                            if let relief = relief ?? mark.relief {
                                ForEach([1.16, 1.0], id: \.self) { factor in
                                    Image(nsImage: relief).resizable().interpolation(.high).scaledToFit()
                                        .scaleEffect(factor).opacity(factor == 1 ? 0.92 : 0.12)
                                }
                            } else if name.isEmpty {
                                LibrarySymbol(asset: asset, size: h * 0.92)
                                    .foregroundStyle(.white.opacity(0.15))
                            }
                        }
                        .frame(width: h * 0.93, height: h * 0.93)
                        .rotationEffect(.degrees(-9))
                        .position(x: w * 0.82, y: h * 0.41)
                        .mask(LinearGradient(colors: [.clear, .clear, .white], startPoint: .leading, endPoint: .trailing))
                        VStack(alignment: .leading, spacing: 6) {
                            HStack(spacing: 9) {
                                AssetIcon(asset: asset, mark: mark, size: 34)
                                if let provider = asset.modelInfo?.providerName, !provider.isEmpty {
                                    Text(provider).font(.system(size: 12.5, weight: .medium))
                                        .foregroundStyle(.white.opacity(0.90)).lineLimit(1)
                                        .textSelection(.enabled).help(provider)
                                }
                            }
                            .padding(.trailing, 31)
                            Spacer(minLength: 4)
                            Text(asset.title).font(.system(size: min(21, w * 0.066), weight: .semibold))
                                .tracking(-0.6).lineLimit(2).minimumScaleFactor(0.78)
                                .foregroundStyle(.white).textSelection(.enabled)
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
                        .padding(15)
                    }
                    .frame(width: w, height: h).clipShape(shape)
                    .overlay(shape.strokeBorder(.white.opacity(0.22), lineWidth: 0.9))
                    .shadow(color: .black.opacity(0.09), radius: 5, y: 3)
                }
            }
            .help(asset.title)
            .task(id: name) {
                relief = mark.relief
                guard !name.isEmpty, relief == nil else { return }
                let image = await art.cache.artwork(name)
                if !Task.isCancelled { withAnimation(motion.feedback) { relief = image } }
            }
    }
}
