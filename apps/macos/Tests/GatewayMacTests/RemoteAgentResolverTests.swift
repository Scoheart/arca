import Foundation
import Testing
@testable import GatewayCore
@testable import GatewayMac

private func remoteAgentCatalog(_ ids: [String]) -> [Agent] {
    ids.map { id in
        Agent(id: id, name: id.uppercased(), kind: "CLI", logo: id, custom: false,
              categories: [.models], version: nil, installed: true)
    }
}

private func remoteHost(_ id: String, backend: String?, name: String? = nil) -> RemoteJSON {
    var fields: [String: RemoteJSON] = ["id": .string(id)]
    if let backend { fields["backend"] = .string(backend) }
    if let name { fields["name"] = .string(name) }
    return .object(fields)
}

private final class ObservationChangeFlag: @unchecked Sendable {
    private let lock = NSLock()
    private var stored = false

    func mark() {
        lock.lock(); defer { lock.unlock() }
        stored = true
    }

    var changed: Bool {
        lock.lock(); defer { lock.unlock() }
        return stored
    }
}

@Test func remoteBackendIDsResolveOnlyThroughTheExplicitAgentIDTable() {
    let mappings: [(String, String)] = [
        ("opencode", "opencode"), ("freehand", "freehand"), ("kimi", "kimi-code"),
        ("claude", "claude-code"), ("qoder", "qoder-cli"), ("codebuddy", "codebuddy-code"),
        ("pi", "pi"), ("gemini", "gemini"), ("antigravity", "antigravity-cli"),
        ("droid", "factory-droid"), ("copilot", "copilot-cli"), ("qwen", "qwen-code"),
        ("kilo", "kilo-code"), ("grok", "grok-build"), ("cursor", "cursor-cli"),
        ("amp", "amp"), ("auggie", "augment"), ("codex", "codex"),
        ("dsh", "deepseek-harness"), ("cline", "cline-cli"), ("zcode", "zcode"),
        ("minimax", "minimax-code"), ("junie", "junie-cli"), ("goose", "goose"),
        ("vibe", "mistral-vibe"), ("kiro", "kiro-cli"), ("devin", "devin")
    ]
    let agents = remoteAgentCatalog(mappings.map(\.1))

    for (backendID, agentID) in mappings {
        let host = remoteHost("profile", backend: backendID)
        let identity = RemoteAgentResolver.identity(for: host, agents: agents, hosts: [host])
        #expect(identity?.agent?.id == agentID)
    }

    let unknown = RemoteAgentResolver.identity(
        backendID: "unknown", profileName: "Qoder CLI", hostID: "test-a", agents: agents, hosts: []
    )
    #expect(unknown.agent?.id == nil)
    #expect(unknown.displayName == "Qoder CLI")
    let echoHost = remoteHost("test-a", backend: "echo", name: "Qoder CLI")
    #expect(RemoteAgentResolver.identity(for: echoHost, agents: agents, hosts: [echoHost])?.agent?.id == nil)
}

@Test func sameBackendInstancesShareAgentIdentityAndKeepDistinctProfileHints() {
    let agents = remoteAgentCatalog(["qoder-cli"])
    let hosts = [
        remoteHost("qoder-work", backend: "qoder", name: "Work profile"),
        remoteHost("qoder-home", backend: "qoder", name: "Home profile")
    ]
    let work = RemoteAgentResolver.identity(backendID: "qoder", profileName: "Work profile",
                                            hostID: "qoder-work", agents: agents, hosts: hosts)
    let home = RemoteAgentResolver.identity(backendID: "qoder", profileName: "Home profile",
                                            hostID: "qoder-home", agents: agents, hosts: hosts)

    #expect(work.agent?.id == "qoder-cli")
    #expect(home.agent?.id == "qoder-cli")
    #expect(work.displayName == "QODER-CLI")
    #expect(work.instanceHint == "Work profile")
    #expect(home.instanceHint == "Home profile")
    #expect(work.originalProfileID == "qoder-work")

    let duplicateNameHosts = [
        remoteHost("qoder-one", backend: "qoder", name: "Same profile"),
        remoteHost("qoder-two", backend: "qoder", name: "Same profile")
    ]
    let first = RemoteAgentResolver.identity(backendID: "qoder", profileName: "Same profile",
                                             hostID: "qoder-one", agents: agents, hosts: duplicateNameHosts)
    let second = RemoteAgentResolver.identity(backendID: "qoder", profileName: "Same profile",
                                              hostID: "qoder-two", agents: agents, hosts: duplicateNameHosts)
    #expect(first.instanceHint == "qoder-one")
    #expect(second.instanceHint == "qoder-two")
}

@Test func reverseRemoteLookupUsesBackendMappingsAndRejectsAmbiguousInstances() {
    let hosts = [
        remoteHost("qoder", backend: "qoder", name: "Qoder profile"),
        remoteHost("qoder-work", backend: "qoder", name: "Work"),
        remoteHost("qoder-home", backend: "qoder", name: "Home"),
        remoteHost("cursor-profile", backend: "cursor", name: "Cursor"),
        remoteHost("test-a", backend: "unknown", name: "Cursor CLI")
    ]

    #expect(RemoteAgentResolver.remoteHostID(forAgentID: "qoder-cli", hosts: hosts, selectedHostID: nil) == nil)
    #expect(RemoteAgentResolver.remoteHostID(forAgentID: "qoder-cli", hosts: hosts, selectedHostID: "qoder-home") == "qoder-home")
    #expect(RemoteAgentResolver.remoteHostID(forAgentID: "cursor-cli", hosts: hosts, selectedHostID: nil) == "cursor-profile")
    #expect(RemoteAgentResolver.remoteHostID(forAgentID: "cursor", hosts: hosts, selectedHostID: "test-a") == nil)
    #expect(RemoteAgentResolver.remoteHostID(forAgentID: "qoder", hosts: hosts, selectedHostID: "qoder-work") == nil)
}

@MainActor @Test func remoteAliasesAreTrimmedLocalAndRestoredByClearing() {
    let suite = "AgentGateway.RemoteAliases.\(UUID().uuidString)"
    let defaults = UserDefaults(suiteName: suite)!
    defer { defaults.removePersistentDomain(forName: suite) }
    let store = RemoteStore(defaults: defaults)
    let agents = remoteAgentCatalog(["qoder-cli"])
    let host = remoteHost("qoder-work", backend: "qoder", name: "Old device label")

    store.setLocalName("  My Work Qoder  ", for: "qoder-work")
    store.setLocalName("Home Qoder", for: "qoder-home")
    #expect(store.localName(for: "qoder-work") == "My Work Qoder")
    let identity = store.identity(for: host, agents: agents)
    #expect(store.displayName(for: identity) == "My Work Qoder")
    #expect(defaults.dictionary(forKey: "agentGateway.remote.localNames.v1")?[
        "qoder-work"] as? String == "My Work Qoder")
    #expect(RemoteAgentResolver.remoteHostID(forAgentID: "qoder-cli",
                                             hosts: [remoteHost("test-a", backend: "unknown", name: "My Work Qoder")],
                                             selectedHostID: nil) == nil)
    let reloaded = RemoteStore(defaults: UserDefaults(suiteName: suite)!)
    #expect(reloaded.localName(for: "qoder-work") == "My Work Qoder")
    #expect(reloaded.localName(for: "qoder-home") == "Home Qoder")
    reloaded.setLocalName("QODER-CLI", for: "qoder-home", defaultName: "QODER-CLI")
    #expect(reloaded.localName(for: "qoder-home") == nil)

    reloaded.setLocalName(" \n ", for: "qoder-work")
    #expect(reloaded.localName(for: "qoder-work") == nil)
    #expect(defaults.dictionary(forKey: "agentGateway.remote.localNames.v1") == nil)
    #expect(reloaded.displayName(for: reloaded.identity(for: host, agents: agents)) == "QODER-CLI")
}

@Test func emptyRemoteProfileNameFallsBackToAgentAndUnknownKeepsOriginalName() {
    let agents = remoteAgentCatalog(["codex"])
    let named = RemoteAgentResolver.identity(backendID: "codex", profileName: "  ", hostID: "codex-work",
                                             agents: agents, hosts: [])
    let unknown = RemoteAgentResolver.identity(backendID: "test", profileName: "Test B", hostID: "test-b",
                                               agents: agents, hosts: [])

    #expect(named.displayName == "CODEX")
    #expect(unknown.displayName == "Test B")
    #expect(unknown.agent?.id == nil)
    #expect(RemoteAgentResolver.identity(backendID: "unknown", profileName: "  ", hostID: "test-b",
                                         agents: agents, hosts: []).displayName == "Agent")
    let noBackend = RemoteAgentResolver.identity(backendID: nil, profileName: "Codex profile", hostID: "codex",
                                                 agents: agents, hosts: [remoteHost("codex", backend: nil)])
    #expect(noBackend.agent?.id == "codex")
    #expect(RemoteAgentResolver.remoteHostID(forAgentID: "codex", hosts: [remoteHost("codex", backend: nil)],
                                             selectedHostID: nil) == "codex")
    #expect(RemoteAgentResolver.identity(backendID: "echo", profileName: "Codex profile", hostID: "codex",
                                         agents: agents, hosts: []).agent?.id == nil)
}

@MainActor @Test func remoteAliasSaveAndClearBothTriggerObservation() {
    let suite = "AgentGateway.RemoteAliasObservation.\(UUID().uuidString)"
    let defaults = UserDefaults(suiteName: suite)!
    defer { defaults.removePersistentDomain(forName: suite) }
    let store = RemoteStore(defaults: defaults)

    let saved = ObservationChangeFlag()
    withObservationTracking { _ = store.localName(for: "qoder-work") } onChange: { saved.mark() }
    store.setLocalName("Work Qoder", for: "qoder-work")
    #expect(saved.changed)

    let cleared = ObservationChangeFlag()
    withObservationTracking { _ = store.localName(for: "qoder-work") } onChange: { cleared.mark() }
    store.setLocalName("", for: "qoder-work")
    #expect(cleared.changed)
}
