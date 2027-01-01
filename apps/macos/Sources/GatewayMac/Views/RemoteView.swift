import SwiftUI
import GatewayCore

struct RemoteView: View {
    @Bindable var store: LibraryStore
    var motion = WorkspaceMotion()
    @State private var bindingTarget: RemoteModelBindingTarget?
    @State private var nameTarget: RemoteAgentNameTarget?

    @State private var showRuntime = false

    var body: some View {
        HStack(spacing: 0) {
            instanceList
                .frame(width: 268)
                .liquidSurface(19).padding(8)
                .sheet(item: $nameTarget) { target in
                    RemoteAgentNameSheet(initialName: target.initialName, hasAlias: target.hasAlias) { value in
                        store.remote.setLocalName(value, for: target.id, defaultName: target.defaultName)
                    }
                }
            // Measure inside the remaining split width, even for a long, unbroken profile name.
            GeometryReader { pane in
                detail.frame(width: pane.size.width, height: pane.size.height)
            }
        }
        .confirmationDialog(confirmationTitle, isPresented: Binding(
            get: { store.remote.confirmation != nil },
            set: { if !$0 { store.remote.confirmation = nil } }
        ), titleVisibility: .visible) {
            if let action = store.remote.confirmation {
                Button(confirmationButton, role: actionRole) { Task { await store.remote.confirm(action) } }
                Button("Cancel", role: .cancel) { store.remote.confirmation = nil }
            }
        } message: { Text(confirmationMessage) }
        .sheet(isPresented: $showRuntime) { RuntimePanel(remote: store.remote) }
        .sheet(item: $bindingTarget) { target in
            RemoteModelBindingSheet(store: store, target: target) {
                Task { await store.remote.refresh() }
            }
        }
    }

    private var instanceList: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Profiles").font(.system(size: 15, weight: .semibold))
                    Text(store.remote.isOnline ? "\(store.remote.hosts.count) on this Mac" : "Agent Gateway")
                        .font(.system(size: 11.5)).foregroundStyle(.secondary)
                }
                Spacer(minLength: 6)
                Button { Task { await store.remote.refresh() } } label: {
                    Image(systemName: "arrow.clockwise")
                        .symbolEffect(.rotate, options: .repeating, isActive: store.remote.loading)
                }
                .buttonStyle(GlassButtonStyle(width: 31, height: 31))
                .help("Retry local Agent Gateway status")
                .disabled(store.remote.loading || store.remote.operating)
            }
            Button { showRuntime = true } label: {
                HStack {
                    Image(systemName: "server.rack")
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Runtime").font(.headline)
                        Text(store.remote.runtime?.health ?? (store.remote.isOnline ? "Local only" : "Service unavailable"))
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Image(systemName: "chevron.right").foregroundStyle(.tertiary)
                }.padding(10).contentShape(.rect)
                    .background(.primary.opacity(0.04), in: .rect(cornerRadius: 12))
            }.buttonStyle(.plain)
            if let error = store.remote.error {
                Label(error, systemImage: "wifi.exclamationmark")
                    .font(.system(size: 11.5)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            ScrollView {
                LazyVStack(spacing: 5) {
                    ForEach(Array(store.remote.hosts.enumerated()), id: \.offset) { _, host in
                        let id = host["id"]?.stringValue ?? ""
                        let picked = id == store.remote.selectedID
                        let identity = store.remote.identity(for: host, agents: store.snapshot.agents)
                        let displayName = store.remote.displayName(for: identity)
                        Button { Task { await store.remote.select(id) } } label: {
                            HStack(spacing: 9) {
                                agentIcon(host, identity: identity, size: 30)
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(displayName)
                                        .font(.system(size: 12.5, weight: picked ? .semibold : .medium))
                                        .lineLimit(1)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                    Text(identity?.instanceHint.map { "\(hostState(host)) · \($0)" } ?? hostState(host))
                                        .font(.system(size: 10.5)).foregroundStyle(.secondary).lineLimit(1)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                }
                                if picked { Image(systemName: "chevron.right").font(.system(size: 10, weight: .semibold)).foregroundStyle(.tertiary) }
                            }
                            .padding(.horizontal, 10).padding(.vertical, 9)
                            .contentShape(.rect(cornerRadius: 11))
                            .background(.blue.opacity(picked ? 0.105 : 0), in: .rect(cornerRadius: 11))
                            .overlay(alignment: .leading) {
                                if picked { Capsule().fill(.blue).frame(width: 3, height: 21) }
                            }
                        }
                        .buttonStyle(.plain)
                        .accessibilityAddTraits(picked ? .isSelected : [])
                        .disabled(store.remote.loading || store.remote.operating)
                        .help(identity?.originalDescription ?? "Remote profile identity unavailable")
                        .contextMenu {
                            Button("Rename…", systemImage: "pencil") { beginRename(host) }
                            if store.remote.localName(for: id) != nil {
                                Button("Restore Default Name", systemImage: "arrow.uturn.backward") {
                                    store.remote.setLocalName("", for: id)
                                }
                            }
                        }
                    }
                }
            }
            if store.remote.hosts.isEmpty && store.remote.error == nil {
                ContentUnavailableView("No instances", systemImage: "server.rack", description: Text("No local profiles were returned."))
                    .font(.system(size: 12))
            }
            Spacer(minLength: 0)
        }
        .padding(16)
        .frame(maxHeight: .infinity, alignment: .topLeading)
    }

    @ViewBuilder private var detail: some View {
        if let host = store.remote.selected {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    hostHeader(host)
                    if let pairing = store.remote.validPairing {
                        pairingCard(pairing, host: host)
                    }
                    if let error = store.remote.error {
                        Label(error, systemImage: "exclamationmark.triangle.fill")
                            .font(.system(size: 12)).foregroundStyle(.secondary)
                    }
                    if let id = host["id"]?.stringValue {
                        ExecutionEnvironmentCard(profileID: id, supported: host["environmentModes"]?.boolValue == true)
                            .id(id)
                    }
                    modelCard
                    modelBindingCard(host)
                    sessionsCard
                    clientsCard(host)
                    if let matchedAgent = agentMatch(host) {
                        Button {
                            store.open(matchedAgent.id)
                        } label: {
                            Label("Open \(matchedAgent.name) details", systemImage: "arrow.up.right.square")
                        }
                        .buttonStyle(.link)
                        .padding(.top, 2)
                    }
                }
                .padding(.horizontal, 24)
                .padding(.top, 20)
                .padding(.bottom, 22)
                .frame(maxWidth: 760, alignment: .leading)
                .frame(maxWidth: .infinity, alignment: .center)
            }
            .transition(motion.reveal(x: 10))
        } else if store.remote.loading {
            ProgressView("Reading local Agent Gateway…")
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            let needsInstall = RuntimeAction.availablePackages.contains(.install)
            ContentUnavailableView {
                Label(needsInstall ? "Set up Runtime" : "Runtime offline", systemImage: "server.rack")
            } description: {
                Text(store.remote.setupMessage ?? (needsInstall
                    ? "Install the local service to use Remote. It runs independently of Desktop."
                    : store.remote.error ?? "Check the local service or start it again."))
            } actions: {
                Button(needsInstall ? "Set Up Runtime…" : "Manage Runtime…") { showRuntime = true }
                    .buttonStyle(.glassProminent)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private func hostHeader(_ host: RemoteJSON) -> some View {
        let identity = store.remote.identity(for: host, agents: store.snapshot.agents)
        let displayName = store.remote.displayName(for: identity)
        let rawProfileName = identity?.originalProfileName?.trimmingCharacters(in: .whitespacesAndNewlines)
        let profileName = rawProfileName.flatMap { $0.isEmpty ? nil : $0 }
            ?? identity?.originalProfileID ?? "Unknown profile"
        let duplicateHint = identity?.instanceHint.flatMap { $0 == profileName ? nil : $0 }
        let profileSummary = ([profileName, hostState(host)] + (duplicateHint.map { [$0] } ?? [])).joined(separator: " · ")
        let exclusive = isExclusive(host)
        let access = RemoteAccessControl(host: host, exclusive: exclusive,
                                         busy: store.remote.operating || store.remote.loading)
        return VStack(alignment: .leading, spacing: 15) {
            HStack(alignment: .top, spacing: 12) {
                agentIcon(host, identity: identity, size: 46)
                VStack(alignment: .leading, spacing: 5) {
                    HStack(spacing: 6) {
                        Text(displayName)
                            .font(.system(size: 20, weight: .bold)).tracking(-0.45).lineLimit(1)
                            .truncationMode(.middle).help(displayName)
                        Button("Rename…", systemImage: "pencil") { beginRename(host) }
                            .labelStyle(.iconOnly)
                            .buttonStyle(InlineCommandStyle())
                            .help("Rename on this Mac")
                        if let id = host["id"]?.stringValue, store.remote.localName(for: id) != nil {
                            Button("Restore Default Name", systemImage: "arrow.uturn.backward") {
                                store.remote.setLocalName("", for: id)
                            }
                            .labelStyle(.iconOnly)
                            .buttonStyle(InlineCommandStyle())
                            .help("Restore Default Name")
                        }
                    }
                    Text(profileSummary)
                        .font(.system(size: 11.5)).foregroundStyle(.secondary).lineLimit(1)
                        .help(identity?.originalDescription ?? "Remote profile identity unavailable")
                }
                Spacer(minLength: 8)
                if exclusive {
                    Label("Cloud only", systemImage: "cloud").foregroundStyle(.secondary)
                } else if host["enabled"]?.boolValue != nil {
                    Toggle("Remote access", isOn: Binding(
                        get: { access.enabled },
                        set: { value in
                            if let request = access.request(value) { store.remote.confirmation = request }
                        }
                    ))
                    .toggleStyle(.switch).tint(.blue).fixedSize()
                    .disabled(!access.editable)
                    .help(access.editable ? "Changes require confirmation" : "Remote access is currently unavailable")
                }
            }
            Divider()
            HStack(spacing: 12) {
                metric("Running", value: String(store.remote.runtime?.raw["cloudActive"]?[host["id"]?.stringValue ?? ""]?.intValue ?? host["active"]?.intValue ?? 0))
                Divider().frame(height: 30)
                metric("Paired", value: "\(host["clients"]?.intValue ?? 0)")
                    .help("Reported by the profile. The device list may be incomplete.")
                Divider().frame(height: 30)
                metric("Availability", value: host["available"]?.boolValue == true ? "Ready" : "Missing")
                if store.remote.loading || store.remote.operating { ProgressView().controlSize(.small) }
            }
            HStack(spacing: 9) {
                if store.remote.validPairing == nil {
                    Button("Pair device", systemImage: "qrcode") {
                        guard let id = host["id"]?.stringValue else { return }
                        store.remote.confirmation = .pair(id)
                    }
                    .labelStyle(.titleAndIcon)
                    .buttonStyle(LiquidPrimaryStyle())
                    .disabled(!access.enabled || host["status"]?.stringValue != "connected" || store.remote.operating || store.remote.loading)
                }
                if store.remote.pairing != nil {
                    Button("Hide pairing code", systemImage: "eye.slash") { store.remote.clearPairing() }
                        .buttonStyle(InlineCommandStyle())
                }
            }
        }
        .padding(18)
        .background {
            LinearGradient(colors: [statusColor(host["status"]?.stringValue).opacity(0.085), .clear],
                           startPoint: .topLeading, endPoint: .bottomTrailing)
                .clipShape(.rect(cornerRadius: 20))
        }
        .liquidSurface(20)
    }

    private func metric(_ name: String, value: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(value).font(.system(size: 18, weight: .semibold, design: .rounded).monospacedDigit())
                .contentTransition(motion.number)
            Text(name).font(.caption).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }

    private func pairingCard(_ pairing: RemoteJSON, host: RemoteJSON) -> some View {
        let rows = (pairing["qr"]?.arrayValue ?? []).map { row in (row.arrayValue ?? []).map { $0.boolValue == true } }
        let name = host["name"]?.stringValue ?? "This instance"
        let expiry = pairing["expiresAt"]?.intValue ?? 0
        return VStack(alignment: .leading, spacing: 9) {
            HStack {
                Label("Pair this Mac", systemImage: "qrcode")
                    .font(.system(size: 13, weight: .semibold))
                Spacer()
                PairExpiryLabel(expiry: expiry)
            }
            if let expiry = pairing["expiresAt"]?.intValue, expiry > Int64(Date().timeIntervalSince1970), !rows.isEmpty {
                HStack(spacing: 16) {
                    QRMatrix(rows: rows).frame(width: 148, height: 148)
                    VStack(alignment: .leading, spacing: 5) {
                        Text(name).font(.system(size: 12, weight: .semibold))
                        Text("Scan with Codex Add Device. Keep this short lived code private.")
                            .font(.system(size: 11.5)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(10).liquidSurface(12)
            } else {
                Text("This pairing code has expired. Generate a new one when you are ready to scan.")
                    .font(.system(size: 11.5)).foregroundStyle(.secondary)
            }
        }
        .padding(14)
        .liquidSurface(16)
        .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(.black.opacity(0.055)))
        .onDisappear { store.remote.clearPairing() }
        .task(id: expiry) {
            let seconds = max(0, Int(expiry - Int64(Date().timeIntervalSince1970)))
            if seconds > 0 { try? await Task.sleep(for: .seconds(seconds)) }
            if store.remote.pairing?["expiresAt"]?.intValue == expiry { store.remote.clearPairing() }
        }
    }

    private var modelCard: some View {
        let model = store.remote.models?["model"]?.stringValue
        let effort = store.remote.models?["effort"]?.stringValue
        return section("Models", symbol: "cube") {
            if let id = store.remote.selectedID, let cloud = store.remote.runtime,
               let models = cloud.raw["cloudModels"]?[id]?.arrayValue?.compactMap(\.stringValue) {
                Text("Cloud policy · " + (models.isEmpty ? "No models" : models.joined(separator: ", ")))
                    .font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
            }
            if let host = store.remote.selected, isExclusive(host) {
                Text("Remote pairing is off for this cloud-only profile.").font(.callout).foregroundStyle(.secondary)
            } else if !store.remote.isOnline || store.remote.selected?["enabled"]?.boolValue != true {
                Text("Enable this instance to view its published models.").font(.system(size: 11.5)).foregroundStyle(.secondary)
            } else if store.remote.models == nil {
                Text(store.remote.selected?["status"]?.stringValue == "connected" ? "Model information is unavailable." : "Connect the local instance to view model details.")
                    .font(.system(size: 11.5)).foregroundStyle(.secondary)
            } else {
                if let model { Text("Default · \(model)").font(.system(size: 11.5, weight: .medium)) }
                if let effort { Text("Reasoning · \(effort)").font(.system(size: 11)).foregroundStyle(.secondary) }
                ForEach(Array(store.remote.publishedModels.prefix(8).enumerated()), id: \.offset) { _, item in
                    let title = item["id"]?.stringValue ?? item["model"]?.stringValue ?? item["name"]?.stringValue ?? "Published model"
                    Text(title).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                }
                if store.remote.publishedModels.count > 8 {
                    Text("and \(store.remote.publishedModels.count - 8) more").font(.system(size: 10.5)).foregroundStyle(.tertiary)
                }
            }
        }
    }

    private var sessionsCard: some View {
        section("Sessions", symbol: "rectangle.stack") {
            if let error = store.remote.sessionsError {
                Text(error).foregroundStyle(.secondary)
            } else if store.remote.selected?["enabled"]?.boolValue != true && store.remote.selected.map(isExclusive) != true {
                Text("Disabled instances have no active session view.").font(.system(size: 11.5)).foregroundStyle(.secondary)
            } else if store.remote.activeSessions.isEmpty {
                Text("No sessions were returned.").font(.system(size: 11.5)).foregroundStyle(.secondary)
            } else {
                ForEach(Array(store.remote.activeSessions.prefix(6).enumerated()), id: \.offset) { _, item in
                    HStack(spacing: 7) {
                        Circle().fill(item["active"]?.boolValue == true ? .green : .gray.opacity(0.5)).frame(width: 6, height: 6)
                        Text(item["id"]?.stringValue ?? "Session").lineLimit(1)
                        Spacer(minLength: 4)
                        Text(item["active"]?.boolValue == true ? "Active" : "Idle")
                            .foregroundStyle(.secondary)
                    }.font(.system(size: 11))
                }
                if store.remote.activeSessions.count > 6 {
                    Text("Showing 6 of \(store.remote.activeSessions.count)").font(.system(size: 10.5)).foregroundStyle(.tertiary)
                }
            }
        }
    }

    private func clientsCard(_ host: RemoteJSON) -> some View {
        section("Paired devices", symbol: "iphone.and.arrow.forward") {
            if store.remote.connectedClients.isEmpty {
                Text(host["clients"]?.intValue == 0 ? "No paired devices were reported." : "Device details are unavailable or no devices are paired.")
                    .font(.system(size: 11.5)).foregroundStyle(.secondary)
            } else {
                Text("\(store.remote.pairedClientCount) registered · detailed list")
                    .font(.system(size: 10.5)).foregroundStyle(.tertiary)
                ForEach(Array(store.remote.connectedClients.prefix(8).enumerated()), id: \.offset) { _, item in
                    let id = item["clientId"]?.stringValue
                    let device = item["deviceType"]?.stringValue ?? "Device"
                    let label = item["displayName"]?.stringValue ?? device
                    HStack(spacing: 8) {
                        Image(systemName: "iphone").foregroundStyle(.secondary)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(label).font(.system(size: 11.5, weight: .medium)).lineLimit(1)
                            Text([device, item["platform"]?.stringValue].compactMap { $0 }.joined(separator: " · "))
                                .font(.system(size: 9.5)).foregroundStyle(.tertiary).lineLimit(1)
                        }
                        Spacer(minLength: 4)
                        if let id {
                            Button("Revoke", role: .destructive) {
                                guard let hostID = host["id"]?.stringValue else { return }
                                store.remote.confirmation = .revoke(hostID, id)
                            }
                            .buttonStyle(.borderless).foregroundStyle(.red)
                            .disabled(store.remote.operating)
                        }
                    }
                }
            }
        }
    }

    @ViewBuilder private func modelBindingCard(_ host: RemoteJSON) -> some View {
        if host["modelBindingRequired"]?.boolValue == true {
            section("Freehand model", symbol: "cpu") {
                let model = host["requiredModel"]?.stringValue ?? "Unknown model"
                let protocolName = host["requiredProtocol"]?.stringValue ?? ""
                let isBound = host["bound"]?.boolValue == true
                HStack(alignment: .top, spacing: 10) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(model).font(.system(size: 12.5, weight: .medium)).textSelection(.enabled)
                        Text(protocolName.isEmpty ? "Protocol unavailable" : protocolName)
                            .font(.system(size: 10.5)).foregroundStyle(.secondary)
                    }
                    Spacer(minLength: 4)
                    Label(isBound ? "Configured" : "Needs setup", systemImage: isBound ? "checkmark.circle.fill" : "exclamationmark.circle.fill")
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundStyle(isBound ? .green : .orange)
                }
                Button("Configure Model", systemImage: "slider.horizontal.3") {
                    guard let hostID = host["id"]?.stringValue else { return }
                    bindingTarget = RemoteModelBindingTarget(id: hostID, model: model, protocolName: protocolName,
                                                             currentProfileID: host["profileId"]?.stringValue)
                }
                .buttonStyle(.link)
                .disabled(protocolName.isEmpty || store.remote.operating || host["bindingTargetValid"]?.boolValue == false)
                Text(isBound
                     ? "The saved binding is checked again when a Freehand worker starts or resumes. Existing workers are not changed."
                     : host["bindingTargetValid"]?.boolValue == false
                        ? "This Freehand configuration does not declare the exact Gateway URL, model and protocol. Fix it in the local Agent Gateway configuration before binding."
                        : "Choose a stored Gateway model profile. If none matches, create a new model and provider in Capabilities → Models → Manage Providers, then return here.")
                    .font(.system(size: 10.5)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        } else if host["backend"]?.stringValue == "freehand" && host["modelBindingRequired"] == nil {
            section("Freehand model", symbol: "cpu") {
                Text("Update the local Agent Gateway service to configure this host's stored model binding. This service did not report a supported model target.")
                    .font(.system(size: 11.5)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private func section<Content: View>(_ title: String, symbol: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            Label(title, systemImage: symbol).font(.system(size: 12.5, weight: .semibold))
            content()
        }
        .padding(13)
        .frame(maxWidth: .infinity, alignment: .leading)
        .liquidSurface(15)
        .overlay(RoundedRectangle(cornerRadius: 15).strokeBorder(.black.opacity(0.055)))
    }

    private func agentMatch(_ host: RemoteJSON) -> Agent? {
        store.remote.identity(for: host, agents: store.snapshot.agents)?.agent
    }

    @ViewBuilder private func agentIcon(_ host: RemoteJSON, identity: RemoteAgentIdentity?, size: CGFloat) -> some View {
        ZStack(alignment: .bottomTrailing) {
            if let agent = identity?.agent {
                AgentGlyph(agent: agent, cache: store.marks, size: size)
            } else {
                RoundedRectangle(cornerRadius: size * 0.245, style: .continuous)
                    .fill(.white)
                    .overlay(Image(systemName: "desktopcomputer")
                        .font(.system(size: size * 0.50, weight: .medium)).foregroundStyle(Color.indigo))
                    .frame(width: size, height: size)
            }
            Circle()
                .fill(statusColor(host["status"]?.stringValue))
                .frame(width: 8.5, height: 8.5)
                .overlay(Circle().strokeBorder(.white, lineWidth: 1.5))
                .offset(x: 1.5, y: 1.5)
        }
        .frame(width: size, height: size)
        .accessibilityLabel("\(identity?.displayName ?? "Agent"), \(hostState(host))")
    }

    private func beginRename(_ host: RemoteJSON) {
        guard let identity = store.remote.identity(for: host, agents: store.snapshot.agents) else { return }
        let defaultName = identity.displayName
        let alias = store.remote.localName(for: identity.originalProfileID)
        nameTarget = RemoteAgentNameTarget(id: identity.originalProfileID, initialName: alias ?? defaultName,
                                           defaultName: defaultName, hasAlias: alias != nil)
    }

    private func isExclusive(_ host: RemoteJSON) -> Bool {
        store.remote.runtime?.exclusive.contains(host["id"]?.stringValue ?? "") == true
    }

    private func hostState(_ host: RemoteJSON) -> String {
        let local = remoteState(host)
        guard let route = store.remote.runtime?.route(host["id"]?.stringValue ?? "") else { return local }
        return isExclusive(host) ? route : local + " · " + route
    }

    private func remoteState(_ host: RemoteJSON) -> String {
        if host["enabled"]?.boolValue != true { return "Disabled" }
        switch host["status"]?.stringValue {
        case "connected": return "Connected"
        case "error": return "Needs attention"
        default: return "Offline"
        }
    }

    private func statusColor(_ value: String?) -> Color {
        switch value {
        case "connected": .green
        case "error": .orange
        default: .gray.opacity(0.45)
        }
    }

    private var confirmationTitle: String {
        switch store.remote.confirmation {
        case .enable: "Enable remote access?"
        case .disable: "Disable remote access?"
        case .pair: "Generate a pairing code?"
        case .revoke: "Revoke this device?"
        case nil: "Confirm action"
        }
    }
    private var confirmationButton: String {
        switch store.remote.confirmation {
        case .enable: "Enable"
        case .disable: "Disable"
        case .pair: "Generate code"
        case .revoke: "Revoke device"
        case nil: "Continue"
        }
    }
    private var actionRole: ButtonRole? {
        if case .disable? = store.remote.confirmation { return .destructive }
        if case .revoke? = store.remote.confirmation { return .destructive }
        return nil
    }
    private var confirmationMessage: String {
        switch store.remote.confirmation {
        case .enable: return "This enables the selected local Agent Gateway profile. It does not connect a phone."
        case .disable: return "This stops the selected local profile and its remote sessions."
        case .pair(let id):
            if let host = store.remote.hosts.first(where: { $0["id"]?.stringValue == id }) {
                let identity = store.remote.identity(for: host, agents: store.snapshot.agents)
                return "A short lived QR code will be requested for \(identity?.originalDescription ?? "Remote profile ID \(id)") and shown only in this window. The local nickname does not change the paired profile."
            } else {
                return "A short lived QR code will be requested and shown only in this window."
            }
        case .revoke: return "The selected paired device will lose access to this profile."
        case nil: return ""
        }
    }
}

private struct RemoteAgentNameTarget: Identifiable {
    let id: String
    let initialName: String
    let defaultName: String
    let hasAlias: Bool
}

private struct RemoteAgentNameSheet: View {
    let hasAlias: Bool
    let save: (String) -> Void
    @Environment(\.dismiss) private var dismiss
    @FocusState private var focused: Bool
    @State private var name: String

    init(initialName: String, hasAlias: Bool, save: @escaping (String) -> Void) {
        self.hasAlias = hasAlias
        self.save = save
        _name = State(initialValue: initialName)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 13) {
            Text("Rename Agent").font(.system(size: 15, weight: .semibold))
            TextField("Agent name", text: $name)
                .textFieldStyle(LiquidInputStyle())
                .focused($focused)
                .onSubmit(commit)
            Text("Only on this Mac. Clear the name to use the default.")
                .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                if hasAlias {
                    Button("Restore Default") {
                        save("")
                        dismiss()
                    }
                }
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }
                    .keyboardShortcut(.cancelAction)
                Button("Save") { commit() }
                    .keyboardShortcut(.defaultAction)
            }
        }
        .padding(18)
        .frame(width: 360).liquidSheet()
        .onAppear { focused = true }
    }

    private func commit() {
        save(name.trimmingCharacters(in: .whitespacesAndNewlines))
        dismiss()
    }
}

private struct QRMatrix: View {
    let rows: [[Bool]]
    var body: some View {
        Canvas { context, size in
            guard !rows.isEmpty else { return }
            let side = min(size.width, size.height)
            let cell = side / CGFloat(rows.count + 8)
            let origin = CGPoint(x: (size.width - side) / 2, y: (size.height - side) / 2)
            for y in rows.indices {
                for x in rows[y].indices where rows[y][x] {
                    let rect = CGRect(x: origin.x + CGFloat(x + 4) * cell, y: origin.y + CGFloat(y + 4) * cell, width: cell + 0.2, height: cell + 0.2)
                    context.fill(Path(rect), with: .color(.black))
                }
            }
        }
        .background(.white, in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(.black.opacity(0.07)))
        .accessibilityLabel("Temporary Codex device pairing QR code")
    }
}

private struct PairExpiryLabel: View {
    let expiry: Int64
    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { context in
            Text(pairExpiryText(expiry, now: context.date))
                .font(.system(size: 11, weight: .medium).monospacedDigit())
                .foregroundStyle(expiry > Int64(context.date.timeIntervalSince1970) ? Color.secondary : Color.orange)
        }
    }
}

private func pairExpiryText(_ expiry: Int64, now: Date) -> String {
    let seconds = max(0, Int(expiry - Int64(now.timeIntervalSince1970)))
    return seconds > 0 ? "Expires in \(seconds)s" : "Expired"
}
