import Foundation
import Observation
import Security

@MainActor
@Observable
final class Workspace {
    private(set) var data = WorkspaceData()
    let catalog: ProviderCatalog?
    let startupIssue: String?

    private let location: URL?
    private let writable: Bool

    init() {
        catalog = try? ProviderCatalog.load()
        do {
            let support = try FileManager.default.url(for: .applicationSupportDirectory,
                in: .userDomainMask, appropriateFor: nil, create: true)
            let file = support.appendingPathComponent("ArcaIOS.json")
            if FileManager.default.fileExists(atPath: file.path) {
                data = try JSONDecoder().decode(WorkspaceData.self, from: Data(contentsOf: file))
            }
            location = file
            writable = true
            startupIssue = catalog == nil ? "Could not read the bundled provider catalog." : nil
        } catch {
            location = nil
            writable = false
            startupIssue = "Could not read the local configuration. The file is intact and editing is paused."
        }
    }

    var orderedConnections: [ProviderConnection] {
        ordered(data.connections, name: \.name) { connection in
            let group = connection.providerKind == "custom" ? 0 : 2
            return group + (isConnectionPinned(connection.id) ? 0 : 1)
        }
    }

    var orderedTemplates: [ProviderTemplate] {
        let templates = (catalog?.providers ?? []).filter { $0.id != "custom" }
        return ordered(templates, name: \.name) { isTemplatePinned($0.id) ? 0 : 1 }
    }

    func isTemplatePinned(_ id: String) -> Bool {
        data.pinnedTemplateIDs?.contains(id) == true
    }

    func isConnectionPinned(_ id: UUID) -> Bool {
        data.pinnedConnectionIDs?.contains(id) == true
    }

    func toggleTemplatePin(_ id: String) throws {
        guard id != "custom", catalog?.providers.contains(where: { $0.id == id }) == true else { return }
        var next = data
        next.pinnedTemplateIDs = (next.pinnedTemplateIDs ?? []).symmetricDifference([id])
        try write(next)
    }

    func toggleConnectionPin(_ id: UUID) throws {
        guard data.connections.contains(where: { $0.id == id }) else { return }
        var next = data
        next.pinnedConnectionIDs = (next.pinnedConnectionIDs ?? []).symmetricDifference([id])
        try write(next)
    }

    func save(_ draft: ProviderConnection, key: String, clearKey: Bool) throws -> UUID {
        var connection = try draft.normalized()
        let existing = data.connections.first { $0.id == connection.id }
        let newKey = key.trimmingCharacters(in: .whitespacesAndNewlines)
        let previousCredential = existing?.credentialID

        if !newKey.isEmpty && connection.authentication != .none {
            try Self.validateKey(newKey)
            let credential = UUID()
            try Credentials.add(newKey, id: credential)
            connection.credentialID = credential
        } else if clearKey || connection.authentication == .none {
            connection.credentialID = nil
        } else {
            if let existing, previousCredential != nil, try existing.origin() != connection.origin() {
                throw ArcaError.message("The connection address changed. Enter the key for the new address or remove the saved key.")
            }
            connection.credentialID = previousCredential
        }

        var next = data
        if let index = next.connections.firstIndex(where: { $0.id == connection.id }) {
            next.connections[index] = connection
        } else {
            next.connections.append(connection)
        }
        do {
            try write(next)
        } catch {
            if let added = connection.credentialID, added != previousCredential {
                Credentials.delete(added)
            }
            throw error
        }
        if let retired = previousCredential, retired != connection.credentialID {
            Credentials.delete(retired)
        }
        return connection.id
    }

    func remove(_ connection: ProviderConnection) throws {
        var next = data
        next.connections.removeAll { $0.id == connection.id }
        next.presets.removeAll { $0.connectionID == connection.id }
        next.pinnedConnectionIDs?.remove(connection.id)
        try write(next)
        if let id = connection.credentialID { Credentials.delete(id) }
    }

    func readKey(for connection: ProviderConnection, requiringCredential: Bool = true) throws -> String? {
        guard connection.authentication != .none else { return nil }
        if let id = connection.credentialID, let key = try Credentials.read(id) {
            return key
        }
        if requiringCredential && connection.authentication == .required {
            throw ArcaError.message("Enter an API key for this provider in connection settings.")
        }
        return nil
    }

    func savePreset(_ preset: RequestPreset) throws {
        guard !preset.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw ArcaError.message("Enter a name for the preset.")
        }
        var next = data
        if let index = next.presets.firstIndex(where: { $0.name == preset.name }) {
            next.presets[index] = preset
        } else {
            next.presets.append(preset)
        }
        try write(next)
    }

    func deletePreset(_ id: UUID) throws {
        var next = data
        next.presets.removeAll { $0.id == id }
        try write(next)
    }

    func importRegistry(from file: URL) throws -> String {
        let allowed = file.startAccessingSecurityScopedResource()
        defer { if allowed { file.stopAccessingSecurityScopedResource() } }
        let handle = try FileHandle(forReadingFrom: file)
        defer { try? handle.close() }
        let limit = 4 * 1024 * 1024
        let content = try handle.read(upToCount: limit + 1) ?? Data()
        guard content.count <= limit else { throw ArcaError.message("The import file must be under 4 MB.") }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        guard let registry = try? decoder.decode(ArcaRegistry.self, from: content),
              let providers = registry.providers, !providers.isEmpty else {
            throw ArcaError.message("Select an Arca registry.json file that contains provider connections.")
        }

        var next = data
        var imported: [String: ProviderConnection] = [:]
        let originalProviders = next.connections.count
        let originalPresets = next.presets.count
        for (id, row) in providers.sorted(by: { $0.key < $1.key }) {
            let draft = ProviderConnection(name: row.name, providerKind: row.provider,
                baseURL: row.baseUrl, routes: row.protocols.mapValues(\.endpointPath),
                authentication: row.authRequirement, importedID: id)
            guard let connection = try? draft.normalized() else { continue }
            if let existing = next.connections.first(where: {
                $0.importedID == id && $0.baseURL == connection.baseURL
                    && $0.providerKind == connection.providerKind && $0.routes == connection.routes
                    && $0.authentication == connection.authentication
            }) {
                imported[id] = existing
            } else {
                next.connections.append(connection)
                imported[id] = connection
            }
        }
        guard !imported.isEmpty else { throw ArcaError.message("This file contains no compatible provider connections.") }

        for (_, profile) in (registry.profiles ?? [:]).sorted(by: { $0.key < $1.key }) {
            guard let id = profile.providerId, let provider = imported[id],
                  provider.availableProtocols.contains(profile.protocolType),
                  !profile.model.isEmpty, !next.presets.contains(where: {
                      $0.connectionID == provider.id && $0.model == profile.model
                          && $0.kind == profile.protocolType && $0.name == profile.name
                  }) else { continue }
            var options = RequestOptions()
            options.maxTokens = profile.maxOutputTokens.flatMap { (1...131_072).contains($0) ? String($0) : nil } ?? ""
            next.presets.append(RequestPreset(name: profile.name, connectionID: provider.id,
                kind: profile.protocolType, model: profile.model, options: options))
        }
        try write(next)
        return "Added \(next.connections.count - originalProviders) connections and \(next.presets.count - originalPresets) model presets. Enter API keys on this device."
    }

    private func ordered<Item>(_ items: [Item], name: KeyPath<Item, String>,
                               group: (Item) -> Int) -> [Item] {
        items.sorted { left, right in
            let firstGroup = group(left)
            let secondGroup = group(right)
            if firstGroup != secondGroup { return firstGroup < secondGroup }
            return left[keyPath: name].localizedStandardCompare(right[keyPath: name]) == .orderedAscending
        }
    }

    private func write(_ next: WorkspaceData) throws {
        guard writable, let location else { throw ArcaError.message("The local configuration is unavailable for editing.") }
        do {
            try JSONEncoder().encode(next).write(to: location, options: [.atomic, .completeFileProtection])
        } catch {
            throw ArcaError.message("Could not save the configuration. Check device storage and try again.")
        }
        data = next
    }

    private static func validateKey(_ key: String) throws {
        guard key.utf8.count <= 4096, key.utf8.allSatisfy({ $0 > 32 && $0 < 127 }) else {
            throw ArcaError.message("Enter a single-line API key.")
        }
    }
}

private enum Credentials {
    private static let service = "com.scoheart.arca.ios.provider"

    private static func query(_ id: UUID) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: id.uuidString
        ]
    }

    static func add(_ key: String, id: UUID) throws {
        var attributes = query(id)
        attributes[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        attributes[kSecValueData as String] = Data(key.utf8)
        let status = SecItemAdd(attributes as CFDictionary, nil)
        guard status == errSecSuccess else { throw ArcaError.keychain(status) }
    }

    static func read(_ id: UUID) throws -> String? {
        var attributes = query(id)
        attributes[kSecMatchLimit as String] = kSecMatchLimitOne
        attributes[kSecReturnData as String] = true
        var result: CFTypeRef?
        let status = SecItemCopyMatching(attributes as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess else { throw ArcaError.keychain(status) }
        return (result as? Data).flatMap { String(data: $0, encoding: .utf8) }
    }

    static func delete(_ id: UUID) {
        SecItemDelete(query(id) as CFDictionary)
    }
}
