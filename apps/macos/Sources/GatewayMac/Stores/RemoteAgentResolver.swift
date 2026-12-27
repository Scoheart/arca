import Foundation
import GatewayCore

struct RemoteAgentIdentity {
    let agent: Agent?
    let displayName: String
    let originalProfileID: String
    let originalProfileName: String?
    let backendID: String?
    let instanceHint: String?

    var originalDescription: String {
        let profile = originalProfileName?.trimmingCharacters(in: .whitespacesAndNewlines)
        let name = profile.flatMap { $0.isEmpty ? nil : $0 } ?? "Unnamed profile"
        let backend = backendID.flatMap { $0.isEmpty ? nil : $0 } ?? "unknown backend"
        return "Remote profile: \(name) · ID \(originalProfileID) · \(backend)"
    }
}

enum RemoteAgentResolver {
    // Values are Agent catalog IDs. Keys are the actual backend IDs reported by
    // Agent Gateway's adapter registry; display names are never used to guess.
    static let agentIDByBackendID: [String: String] = [
        "opencode": "opencode",
        "freehand": "freehand",
        "kimi": "kimi-code",
        "claude": "claude-code",
        "qoder": "qoder-cli",
        "codebuddy": "codebuddy-code",
        "pi": "pi",
        "gemini": "gemini",
        "antigravity": "antigravity-cli",
        "droid": "factory-droid",
        "copilot": "copilot-cli",
        "qwen": "qwen-code",
        "kilo": "kilo-code",
        "grok": "grok-build",
        "cursor": "cursor-cli",
        "amp": "amp",
        "auggie": "augment",
        "codex": "codex",
        "dsh": "deepseek-harness",
        "cline": "cline-cli",
        "zcode": "zcode",
        "minimax": "minimax-code",
        "junie": "junie-cli",
        "goose": "goose",
        "vibe": "mistral-vibe",
        "kiro": "kiro-cli",
        "devin": "devin"
    ]

    private static func resolvedAgentID(backendID: String?, hostID: String) -> String? {
        if let backendID { return agentIDByBackendID[backendID] }
        return hostID
    }

    static func identity(backendID: String?, profileName: String?, hostID: String,
                         agents: [Agent], hosts: [RemoteJSON]) -> RemoteAgentIdentity {
        let mappedAgentID = resolvedAgentID(backendID: backendID, hostID: hostID)
        let agent = mappedAgentID.flatMap { id in agents.first { $0.id == id } }
        let cleanProfileName = profileName?.trimmingCharacters(in: .whitespacesAndNewlines)
        let displayName = agent?.name
            ?? cleanProfileName.flatMap { $0.isEmpty ? nil : $0 }
            ?? "Agent"
        let matchingInstances = mappedAgentID.map { expectedID in
            hosts.filter { host in
                guard let hostID = host["id"]?.stringValue else { return false }
                return resolvedAgentID(backendID: host["backend"]?.stringValue, hostID: hostID) == expectedID
            }.count
        } ?? 0
        let instanceName = cleanProfileName.flatMap { $0.isEmpty ? nil : $0 }
        let duplicateNames = instanceName.map { currentName in
            hosts.filter { host in
                guard let otherID = host["id"]?.stringValue,
                      resolvedAgentID(backendID: host["backend"]?.stringValue, hostID: otherID) == mappedAgentID else {
                    return false
                }
                return host["name"]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines) == currentName
            }.count
        } ?? 0
        let instanceHint = matchingInstances > 1 ? (duplicateNames > 1 ? hostID : instanceName ?? hostID) : nil
        return RemoteAgentIdentity(agent: agent, displayName: displayName,
                                   originalProfileID: hostID, originalProfileName: profileName,
                                   backendID: backendID, instanceHint: instanceHint)
    }

    static func identity(for host: RemoteJSON, agents: [Agent], hosts: [RemoteJSON]) -> RemoteAgentIdentity? {
        guard let hostID = host["id"]?.stringValue, RemoteGatewayClient.validID(hostID) else { return nil }
        return identity(backendID: host["backend"]?.stringValue, profileName: host["name"]?.stringValue,
                        hostID: hostID, agents: agents, hosts: hosts)
    }

    static func remoteHostID(forAgentID agentID: String, hosts: [RemoteJSON], selectedHostID: String?) -> String? {
        let matches = hosts.compactMap { host -> String? in
            guard let hostID = host["id"]?.stringValue, RemoteGatewayClient.validID(hostID) else { return nil }
            guard let backendID = host["backend"]?.stringValue else {
                return hostID == agentID ? hostID : nil
            }
            // A known backend's mapping is authoritative, even when the profile
            // ID happens to equal a different Agent ID (for example qoder).
            guard let mappedAgentID = agentIDByBackendID[backendID] else { return nil }
            return mappedAgentID == agentID ? hostID : nil
        }
        if let selectedHostID, matches.contains(selectedHostID) { return selectedHostID }
        return matches.count == 1 ? matches[0] : nil
    }
}
