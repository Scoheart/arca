import Foundation
import Observation
import GatewayCore

enum RemoteConfirmation: Identifiable {
    case enable(String), disable(String), pair(String), revoke(String, String)
    var id: String {
        switch self {
        case .enable(let host): "enable:" + host
        case .disable(let host): "disable:" + host
        case .pair(let host): "pair:" + host
        case .revoke(let host, let client): "revoke:" + host + ":" + client
        }
    }
}

@MainActor @Observable final class RemoteStore {
    private let client: RemoteGatewayClient
    private let defaults: UserDefaults
    private let localNamesKey = "agentGateway.remote.localNames.v1"
    private(set) var localNames: [String: String]
    var snapshot: RemoteJSON?
    var runtime: RuntimeSnapshot?

    func refreshCloud() async {
        let ticket = generation
        let client = client
        let value = await Task.detached { try? client.request(op: "runtime-status") }.value
        guard ticket == generation, !operating else { return }
        let remoteIDs = Set(hosts.compactMap { host in
            host["enabled"]?.boolValue == true ? host["id"]?.stringValue : nil
        })
        runtime = value.map { RuntimeSnapshot(raw: $0, remoteIDs: remoteIDs) }
    }

    var setupMessage: String?
    private var checkedRuntime = false

    func configureRuntime() async {
        guard !checkedRuntime, RuntimeAction.bundled != nil,
              Bundle.main.bundleIdentifier == UpdateInstaller.bundleID,
              Bundle.main.bundleURL.standardizedFileURL.path == UpdateInstaller.installed.path else { return }
        checkedRuntime = true
        while !Task.isCancelled {
            guard let action = RuntimePlan.current().automatic(RuntimePlan.version) else { return }
            if !loading && !operating {
                await performRuntime(action, automatic: true)
                if !retryRuntime { return }
            }
            do { try await Task.sleep(for: .seconds(30)) } catch { return }
        }
    }

    private var retryRuntime = false

    func performRuntime(_ action: RuntimeAction, automatic: Bool = false) async {
        guard !loading, !operating else { return }
        retryRuntime = false
        setupMessage = action.rawValue + "…"
        operating = true
        generation &+= 1
        let client = client
        do {
            try await Task.detached { try action.execute(client) }.value
            operating = false
            setupMessage = nil
            let offline = action == .stop || action == .uninstall
            for _ in 0..<15 {
                await refresh()
                if offline ? !isOnline : isOnline { break }
                try await Task.sleep(for: .seconds(1))
            }
            if offline && !isOnline { error = nil }
        } catch RuntimeAction.Failure.busy where automatic && action == .upgrade {
            operating = false
            retryRuntime = true
            setupMessage = "Waiting for Runtime to be idle. Retrying every 30 seconds."
        } catch {
            setupMessage = error.localizedDescription
            operating = false
            self.error = error.localizedDescription
        }
    }
    var error: String?
    var loading = false
    var operating = false
    var selectedID: String?
    var sessions: RemoteJSON?
    var models: RemoteJSON?
    var clients: RemoteJSON?
    var pairing: RemoteJSON?
    var confirmation: RemoteConfirmation?
    var sessionsError: String?
    var clientsError: String?
    var modelsError: String?
    private var generation: UInt64 = 0

    init(client: RemoteGatewayClient = RemoteGatewayClient(), defaults: UserDefaults = .standard) {
        self.client = client
        self.defaults = defaults
        let stored = defaults.dictionary(forKey: "agentGateway.remote.localNames.v1") as? [String: String] ?? [:]
        self.localNames = stored.reduce(into: [:]) { names, entry in
            let value = entry.value.trimmingCharacters(in: .whitespacesAndNewlines)
            if RemoteGatewayClient.validID(entry.key), !value.isEmpty { names[entry.key] = value }
        }
    }

    var hosts: [RemoteJSON] { snapshot?["agents"]?.arrayValue ?? [] }
    var selected: RemoteJSON? { hosts.first { $0["id"]?.stringValue == selectedID } }
    var isOnline: Bool { snapshot != nil }
    var activeSessions: [RemoteJSON] { sessions?.arrayValue ?? [] }
    var connectedClients: [RemoteJSON] { clients?["clients"]?.arrayValue ?? [] }
    var pairedClientCount: Int64 { clients?["count"]?.intValue ?? Int64(connectedClients.count) }
    var publishedModels: [RemoteJSON] { models?["data"]?.arrayValue ?? [] }
    var validPairing: RemoteJSON? {
        guard let pairing, let expiry = pairing["expiresAt"]?.intValue,
              expiry > Int64(Date().timeIntervalSince1970) else { return nil }
        return pairing
    }

    func localName(for hostID: String) -> String? {
        guard RemoteGatewayClient.validID(hostID) else { return nil }
        return localNames[hostID]
    }

    func setLocalName(_ name: String, for hostID: String, defaultName: String? = nil) {
        guard RemoteGatewayClient.validID(hostID) else { return }
        let value = name.trimmingCharacters(in: .whitespacesAndNewlines)
        var updated = localNames
        if value.isEmpty || value == defaultName {
            updated.removeValue(forKey: hostID)
        } else {
            updated[hostID] = value
        }
        guard updated != localNames else { return }
        localNames = updated
        if updated.isEmpty { defaults.removeObject(forKey: localNamesKey) }
        else { defaults.set(updated, forKey: localNamesKey) }
    }

    func identity(for host: RemoteJSON, agents: [Agent]) -> RemoteAgentIdentity? {
        RemoteAgentResolver.identity(for: host, agents: agents, hosts: hosts)
    }

    func displayName(for identity: RemoteAgentIdentity?) -> String {
        guard let identity else { return "Agent" }
        return localName(for: identity.originalProfileID) ?? identity.displayName
    }

    func refresh() async {
        guard !loading, !operating else { return }
        generation &+= 1
        let ticket = generation
        loading = true
        defer { loading = false }
        do {
            let client = client
            let result = try await Task.detached(priority: .userInitiated) { try client.request(op: "status") }.value
            guard ticket == generation else { return }
            snapshot = result
            await refreshCloud()
            guard ticket == generation else { return }
            error = nil
            if !hosts.contains(where: { $0["id"]?.stringValue == selectedID }) {
                selectedID = hosts.first?["id"]?.stringValue
            }
            await loadSelected(ticket: ticket)
        } catch {
            guard ticket == generation else { return }
            snapshot = nil
            runtime = nil
            sessions = nil
            models = nil
            clients = nil
            self.error = error.localizedDescription
        }
    }

    func select(_ id: String) async {
        guard !loading, !operating, hosts.contains(where: { $0["id"]?.stringValue == id }) else { return }
        generation &+= 1
        let ticket = generation
        selectedID = id
        clearPairing()
        sessions = nil; models = nil; clients = nil
        sessionsError = nil; modelsError = nil; clientsError = nil
        loading = true
        defer { loading = false }
        await loadSelected(ticket: ticket)
    }

    func confirm(_ action: RemoteConfirmation) async {
        confirmation = nil
        operating = true
        let ticket = generation
        let actionHost: String
        switch action {
        case .enable(let host), .disable(let host), .pair(let host), .revoke(let host, _): actionHost = host
        }
        do {
            let client = client
            let result: RemoteJSON
            switch action {
            case .enable(let host): result = try await Task.detached { try client.request(op: "enable", host: host) }.value
            case .disable(let host): result = try await Task.detached { try client.request(op: "disable", host: host) }.value
            case .pair(let host): result = try await Task.detached { try client.request(op: "pairView", host: host) }.value
            case .revoke(let host, let clientID): result = try await Task.detached { try client.request(op: "revoke", host: host, clientID: clientID) }.value
            }
            guard ticket == generation, selectedID == actionHost else { operating = false; return }
            if case .pair = action { pairing = result } else { pairing = nil }
            operating = false
            await refresh()
        } catch {
            if ticket == generation, selectedID == actionHost { self.error = error.localizedDescription }
            operating = false
        }
    }

    func clearPairing() { pairing = nil }
    func leave() {
        generation &+= 1
        clearPairing()
        confirmation = nil
        loading = false
        operating = false
    }

    private func loadSelected(ticket: UInt64) async {
        guard let host = selectedID, selected != nil else {
            sessions = nil; models = nil; clients = nil
            sessionsError = nil; modelsError = nil; clientsError = nil
            return
        }
        let client = client
        let isEnabled = selected?["enabled"]?.boolValue == true
        let isConnected = selected?["status"]?.stringValue == "connected"
        guard isEnabled || runtime?.exclusive.contains(host) == true else {
            sessions = nil; models = nil; clients = nil
            sessionsError = nil; modelsError = nil; clientsError = nil
            return
        }
        typealias ReadResult = Result<RemoteJSON, RemoteGatewayError>
        async let sessionsResult: ReadResult = Task.detached {
            do { return .success(try client.request(op: "sessions", host: host)) }
            catch { return .failure(error as? RemoteGatewayError ?? .unavailable) }
        }.value
        async let clientsResult: ReadResult? = isConnected ? Task.detached {
            do { return .success(try client.request(op: "clients", host: host, detail: true)) }
            catch { return .failure(error as? RemoteGatewayError ?? .unavailable) }
        }.value : nil
        let modelsResult: ReadResult?
        if isConnected {
            modelsResult = await Task.detached {
                do { return .success(try client.request(op: "models", host: host)) }
                catch { return .failure(error as? RemoteGatewayError ?? .unavailable) }
            }.value
        } else {
            modelsResult = nil
        }
        let sessionReply = await sessionsResult
        let clientsReply = await clientsResult
        guard ticket == generation, selectedID == host else { return }
        sessions = try? sessionReply.get()
        sessionsError = sessionReply.failureMessage
        clients = try? clientsReply?.get()
        clientsError = clientsReply?.failureMessage
        models = try? modelsResult?.get()
        modelsError = modelsResult?.failureMessage
    }
}

private extension Result where Failure == RemoteGatewayError {
    var failureMessage: String? {
        if case .failure(let error) = self { error.localizedDescription } else { nil }
    }
}
