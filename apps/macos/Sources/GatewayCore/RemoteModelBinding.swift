import Foundation

public struct RemoteModelProfile: Identifiable, Equatable, Sendable {
    public let id: String
    public let model: String
    public let protocolName: String
    public let providerName: String

    public var title: String { "\(model) · \(providerName)" }
}

public enum RemoteModelBindingError: Error, LocalizedError, Equatable {
    case invalidHost
    case noMatchingProfile
    case staleWorkspace

    public var errorDescription: String? {
        switch self {
        case .invalidHost: "This Freehand host cannot be bound."
        case .noMatchingProfile: "No stored model profile matches this Freehand host's model, protocol, and gateway destination."
        case .staleWorkspace: "The model registry changed. Refresh Capabilities and try again."
        }
    }
}

public extension GatewayWorkspaceStore {
    func remoteModelProfiles(model: String, protocolName: String) throws -> [RemoteModelProfile] {
        guard let endpointPath = Self.remoteEndpoint(protocolName) else { return [] }
        let object = try currentJSON("assets/models/registry.json")
        let profiles = object["profiles"] as? [String: [String: Any]] ?? [:]
        let providers = object["providers"] as? [String: [String: Any]] ?? [:]
        return profiles.keys.sorted().compactMap { profileID in
            guard let profile = profiles[profileID], profile["model"] as? String == model,
                  profile["protocol"] as? String == protocolName,
                  let providerID = profile["provider_id"] as? String,
                  let provider = providers[providerID],
                  let baseURL = provider["base_url"] as? String,
                  !baseURL.contains("%"),
                  let links = provider["protocols"] as? [String: [String: Any]],
                  let endpoint = links[protocolName]?["endpoint_path"] as? String,
                  !endpoint.contains("%"),
                  let destination = try? ProviderEndpoint(baseURL: baseURL, protocolName: protocolName, endpointPath: endpoint),
                  destination.protocolName == protocolName,
                  destination.destination.absoluteString == endpointPath,
                  let credential = provider["credential"] as? [String: Any],
                  Self.validRemoteCredential(credential),
                  let providerName = provider["name"] as? String else { return nil }
            return RemoteModelProfile(id: profileID, model: model, protocolName: protocolName, providerName: providerName)
        }
    }

    @discardableResult
    func bindRemoteModel(hostID: String, profileID: String, model: String, protocolName: String) throws -> WriteOutcome {
        guard RemoteGatewayClient.validID(hostID) else {
            throw RemoteModelBindingError.invalidHost
        }
        guard try remoteModelProfiles(model: model, protocolName: protocolName).contains(where: { $0.id == profileID }) else {
            throw RemoteModelBindingError.noMatchingProfile
        }
        let path = "remote-bindings.json"
        let expected = try revision(of: path)
        do {
            let changed = try mutateJSON(at: path, expectedRevision: expected) { object in
                let currentProfiles = try self.remoteModelProfiles(model: model, protocolName: protocolName)
                guard currentProfiles.contains(where: { $0.id == profileID }) else {
                    throw RemoteModelBindingError.noMatchingProfile
                }
                var bindings: [String: String]
                if let raw = object["bindings"] {
                    guard let parsed = raw as? [String: String] else { throw RemoteModelBindingError.staleWorkspace }
                    bindings = parsed
                } else { bindings = [:] }
                bindings[hostID] = profileID
                object["bindings"] = bindings
            }
            return WriteOutcome(changed ? .applied : .noOp, target: path,
                                detail: "Saved locally. Start or resume a Freehand session to use this model.")
        } catch {
            throw RemoteModelBindingError.staleWorkspace
        }
    }

    private static func remoteEndpoint(_ protocolName: String) -> String? {
        switch protocolName {
        case "openai-responses": "https://ai-gateway.scoheart.com/models/v1/responses"
        case "openai-completions": "https://ai-gateway.scoheart.com/models/v1/chat/completions"
        default: nil
        }
    }

    private static func validRemoteCredential(_ value: [String: Any]) -> Bool {
        guard value["kind"] as? String == "keychain", value["store_id"] as? String == "keychain",
              let revision = value["revision"] as? String, let uuid = UUID(uuidString: revision),
              uuid.uuidString.lowercased() == revision, value["locator"] as? String == revision,
              value["service"] as? String == "com.scoheart.agent-gateway.provider-credential.\(revision)" else { return false }
        return true
    }
}
