import Foundation
import Security

public enum ProviderManagerError: Error, LocalizedError, Equatable {
    case invalidEndpoint
    case invalidProtocolLink
    case invalidProvider
    case credentialPurposeMismatch
    case credentialNotFound
    case credentialStoreFailure(OSStatus)

    public var errorDescription: String? {
        switch self {
        case .invalidEndpoint: "Provider base URL must be an HTTPS URL without credentials, query, or fragment."
        case .invalidProtocolLink: "Protocol endpoint must remain on the provider host and use a safe path."
        case .invalidProvider: "Provider details are incomplete or invalid."
        case .credentialPurposeMismatch: "This credential was saved for a different provider destination. Save a new credential for this destination."
        case .credentialNotFound: "The referenced credential is not available in Keychain."
        case .credentialStoreFailure(let status): "Keychain operation failed (\(status))."
        }
    }
}

public struct ProviderEndpoint: Equatable, Sendable {
    public let baseURL: URL
    public let protocolName: String
    public let endpointPath: String
    public let destination: URL

    public init(baseURL: String, protocolName: String, endpointPath: String) throws {
        guard let base = URL(string: baseURL), base.scheme?.lowercased() == "https",
              base.host != nil, base.user == nil, base.password == nil,
              base.query == nil, base.fragment == nil,
              !base.path.split(separator: "/").contains(".."), !base.path.split(separator: "/").contains(".") else { throw ProviderManagerError.invalidEndpoint }
        guard !protocolName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              protocolName.range(of: #"^[a-z][a-z0-9-]{0,63}$"#, options: .regularExpression) != nil,
              endpointPath.hasPrefix("/"), !endpointPath.hasPrefix("//"),
              !endpointPath.contains("?"), !endpointPath.contains("#"), !endpointPath.contains("\\"),
              endpointPath.unicodeScalars.allSatisfy({ !CharacterSet.controlCharacters.contains($0) }),
              !endpointPath.lowercased().contains("%2f"), !endpointPath.lowercased().contains("%5c"),
              let decodedPath = endpointPath.removingPercentEncoding,
              decodedPath.split(separator: "/").allSatisfy({ $0 != ".." && $0 != "." }),
              var components = URLComponents(url: base, resolvingAgainstBaseURL: false) else { throw ProviderManagerError.invalidProtocolLink }
        let basePath = base.path.split(separator: "/").joined(separator: "/")
        let normalizedBase = basePath.isEmpty ? "" : "/" + basePath
        let endpoint = "/" + decodedPath.drop(while: { $0 == "/" })
        let path = !normalizedBase.isEmpty && (endpoint == normalizedBase || endpoint.hasPrefix(normalizedBase + "/"))
            ? endpoint : normalizedBase + endpoint
        components.path = path
        guard let target = components.url,
              target.scheme == base.scheme, target.host?.lowercased() == base.host?.lowercased(),
              target.port == base.port, target.user == nil, target.password == nil,
              target.query == nil, target.fragment == nil else { throw ProviderManagerError.invalidProtocolLink }
        self.baseURL = base
        self.protocolName = protocolName
        self.endpointPath = endpointPath
        self.destination = target
    }
}

public struct ProviderDetails: Codable, Identifiable, Equatable, Sendable {
    public let id: String
    public let name: String
    public let provider: String
    public let baseURL: String
    public let protocolName: String
    public let endpointPath: String
    public let protocols: [String: String]
}

public protocol ProviderCredentialVault: Sendable {
    func save(_ secret: String, providerID: String, destination: ProviderEndpoint, revision: UUID) throws -> ProviderCredentialReference
    func read(_ reference: ProviderCredentialReference, providerID: String, destination: ProviderEndpoint) throws -> String
    func remove(_ reference: ProviderCredentialReference) throws
}

private struct ProviderCredentialEnvelope: Codable, Sendable {
    let providerID: String
    let protocolName: String
    let destination: String
    let secret: String
}

public struct KeychainProviderCredentialVault: ProviderCredentialVault {
    public init() {}

    public func save(_ secret: String, providerID: String, destination: ProviderEndpoint, revision: UUID = UUID()) throws -> ProviderCredentialReference {
        guard !secret.isEmpty else { throw ProviderManagerError.invalidProvider }
        let service = Self.service(revision)
        let envelope = ProviderCredentialEnvelope(providerID: providerID, protocolName: destination.protocolName,
                                                  destination: destination.destination.absoluteString, secret: secret)
        let data = try JSONEncoder().encode(envelope)
        let status = SecItemAdd([kSecClass: kSecClassGenericPassword, kSecAttrService: service,
                                 kSecAttrAccount: revision.uuidString.lowercased(), kSecValueData: data,
                                 kSecAttrAccessible: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly] as CFDictionary, nil)
        guard status == errSecSuccess else { throw ProviderManagerError.credentialStoreFailure(status) }
        let identifier = revision.uuidString.lowercased()
        return ProviderCredentialReference(kind: "keychain", storeID: "keychain", locator: identifier,
                                           revision: identifier, service: service)
    }

    public func read(_ reference: ProviderCredentialReference, providerID: String, destination: ProviderEndpoint) throws -> String {
        try Self.validate(reference)
        var result: CFTypeRef?
        let status = SecItemCopyMatching([kSecClass: kSecClassGenericPassword, kSecAttrService: reference.service,
                                          kSecAttrAccount: reference.locator, kSecReturnData: true,
                                          kSecMatchLimit: kSecMatchLimitOne] as CFDictionary, &result)
        guard status == errSecSuccess, let data = result as? Data else {
            if status == errSecItemNotFound { throw ProviderManagerError.credentialNotFound }
            throw ProviderManagerError.credentialStoreFailure(status)
        }
        let envelope = try JSONDecoder().decode(ProviderCredentialEnvelope.self, from: data)
        guard envelope.providerID == providerID, envelope.protocolName == destination.protocolName,
              envelope.destination == destination.destination.absoluteString else { throw ProviderManagerError.credentialPurposeMismatch }
        return envelope.secret
    }

    public func remove(_ reference: ProviderCredentialReference) throws {
        try Self.validate(reference)
        let status = SecItemDelete([kSecClass: kSecClassGenericPassword, kSecAttrService: reference.service,
                                    kSecAttrAccount: reference.locator] as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw ProviderManagerError.credentialStoreFailure(status) }
    }

    fileprivate static func service(_ revision: UUID) -> String {
        "com.scoheart.agent-gateway.provider-credential.\(revision.uuidString.lowercased())"
    }

    fileprivate static func validate(_ reference: ProviderCredentialReference) throws {
        guard reference.kind == "keychain", reference.storeID == "keychain",
              let revision = UUID(uuidString: reference.revision), reference.locator == reference.revision,
              reference.service == service(revision) else { throw ProviderManagerError.credentialPurposeMismatch }
    }
}

/// Test-only vault. It never touches the user's Keychain.
public final class InMemoryProviderCredentialVault: ProviderCredentialVault, @unchecked Sendable {
    private let lock = NSLock()
    private var values: [String: Data] = [:]
    public init() {}
    public var storedCredentialCount: Int { lock.lock(); defer { lock.unlock() }; return values.count }

    public func save(_ secret: String, providerID: String, destination: ProviderEndpoint, revision: UUID = UUID()) throws -> ProviderCredentialReference {
        guard !secret.isEmpty else { throw ProviderManagerError.invalidProvider }
        let id = revision.uuidString.lowercased()
        let service = "com.scoheart.agent-gateway.provider-credential.\(id)"
        let envelope = ProviderCredentialEnvelope(providerID: providerID, protocolName: destination.protocolName,
                                                  destination: destination.destination.absoluteString, secret: secret)
        lock.lock(); defer { lock.unlock() }
        values[service] = try JSONEncoder().encode(envelope)
        return ProviderCredentialReference(kind: "keychain", storeID: "keychain", locator: id,
                                           revision: id, service: service)
    }

    public func read(_ reference: ProviderCredentialReference, providerID: String, destination: ProviderEndpoint) throws -> String {
        try KeychainProviderCredentialVault.validate(reference)
        lock.lock(); let data = values[reference.service]; lock.unlock()
        guard let data else { throw ProviderManagerError.credentialNotFound }
        let envelope = try JSONDecoder().decode(ProviderCredentialEnvelope.self, from: data)
        guard envelope.providerID == providerID, envelope.protocolName == destination.protocolName,
              envelope.destination == destination.destination.absoluteString else { throw ProviderManagerError.credentialPurposeMismatch }
        return envelope.secret
    }

    public func remove(_ reference: ProviderCredentialReference) throws {
        try KeychainProviderCredentialVault.validate(reference)
        lock.lock(); values.removeValue(forKey: reference.service); lock.unlock()
    }
}

/// Thin validated facade over the shared workspace store. It never reads or writes a credential automatically.
public struct ProviderManager: Sendable {
    public let workspace: GatewayWorkspaceStore
    public let vault: any ProviderCredentialVault

    public init(workspace: GatewayWorkspaceStore, vault: any ProviderCredentialVault = KeychainProviderCredentialVault()) {
        self.workspace = workspace
        self.vault = vault
    }

    public func list() throws -> [ProviderSummary] { try workspace.providers() }

    /// Returns a local registry ID only when exactly one configured provider declares this catalog ID.
    public func localProviderID(for catalogID: String) throws -> String? {
        let matches = try localProviderIDs(for: catalogID)
        return matches.count == 1 ? matches[0] : nil
    }

    public func localProviderIDs(for catalogID: String) throws -> [String] {
        let registry = try workspace.currentJSON("assets/models/registry.json")
        let providers = registry["providers"] as? [String: [String: Any]] ?? [:]
        let matches = providers.compactMap { id, record in record["provider"] as? String == catalogID ? id : nil }
        return matches.sorted()
    }

    public func create(id: String, name: String, provider: String, endpoint: ProviderEndpoint,
                       credential: String? = nil) throws -> WriteOutcome {
        let reference = try credential.map { try vault.save($0, providerID: id, destination: endpoint, revision: UUID()) }
        do {
            return try workspace.createProvider(id: id, name: name,
                                                fields: ["provider": provider, "base_url": endpoint.baseURL.absoluteString,
                                                         "default_protocol": endpoint.protocolName,
                                                         "protocols": [endpoint.protocolName: ["endpoint_path": endpoint.endpointPath]]],
                                                credential: reference)
        } catch {
            if let reference { try? vault.remove(reference) }
            throw error
        }
    }

    public func details(id: String) throws -> ProviderDetails {
        let raw = try workspace.currentJSON("assets/models/registry.json")
        guard let providers = raw["providers"] as? [String: [String: Any]],
              let record = providers[id], let name = record["name"] as? String,
              let provider = record["provider"] as? String, let baseURL = record["base_url"] as? String,
              let records = record["protocols"] as? [String: [String: Any]] else {
            throw ProviderManagerError.invalidProvider
        }
        let protocolPaths = records.reduce(into: [String: String]()) { result, pair in
            if let path = pair.value["endpoint_path"] as? String { result[pair.key] = path }
        }
        guard let protocolName = (record["default_protocol"] as? String).flatMap({ protocolPaths[$0] == nil ? nil : $0 }) ?? protocolPaths.keys.sorted().first,
              let endpointPath = protocolPaths[protocolName] else {
            throw ProviderManagerError.invalidProvider
        }
        _ = try ProviderEndpoint(baseURL: baseURL, protocolName: protocolName, endpointPath: endpointPath)
        return ProviderDetails(id: id, name: name, provider: provider, baseURL: baseURL,
                               protocolName: protocolName, endpointPath: endpointPath, protocols: protocolPaths)
    }

    public func update(id: String, name: String, provider: String, endpoint: ProviderEndpoint,
                       credential: String? = nil, expectedRevision: String? = nil) throws -> WriteOutcome {
        let registry = try workspace.currentJSON("assets/models/registry.json")
        let existingProviders = registry["providers"] as? [String: [String: Any]] ?? [:]
        let existing = existingProviders[id]
        let existingProtocols = existing?["protocols"] as? [String: [String: Any]] ?? [:]
        let existingPath = existingProtocols[endpoint.protocolName]? ["endpoint_path"] as? String
        let targetChanged = existing != nil && (existing?["base_url"] as? String != endpoint.baseURL.absoluteString
            || existingPath != endpoint.endpointPath
            || existing?["default_protocol"] as? String != endpoint.protocolName)
        let reference = try credential.map { try vault.save($0, providerID: id, destination: endpoint, revision: UUID()) }
        var protocols: [String: [String: Any]] = [:]
        if let current = existing?["protocols"] as? [String: [String: Any]] { protocols = current }
        var selected = protocols[endpoint.protocolName] ?? [:]
        selected["endpoint_path"] = endpoint.endpointPath
        protocols[endpoint.protocolName] = selected
        do {
            return try workspace.updateProvider(id: id,
                                                fields: ["name": name, "provider": provider, "base_url": endpoint.baseURL.absoluteString,
                                                         "default_protocol": endpoint.protocolName,
                                                         "protocols": protocols],
                                                credential: reference, clearCredential: targetChanged && reference == nil,
                                                expectedRevision: expectedRevision)
        } catch {
            if let reference { try? vault.remove(reference) }
            throw error
        }
    }

    public func validateCredential(_ reference: ProviderCredentialReference, providerID: String, endpoint: ProviderEndpoint) throws {
        _ = try vault.read(reference, providerID: providerID, destination: endpoint)
    }

    public func remove(id: String, expectedRevision: String? = nil) throws -> WriteOutcome {
        try workspace.removeProvider(id: id, expectedRevision: expectedRevision)
    }
}
