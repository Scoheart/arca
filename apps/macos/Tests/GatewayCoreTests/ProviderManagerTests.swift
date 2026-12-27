import Foundation
import Testing
@testable import GatewayCore

@Test func providerCredentialVaultBindsSecretToExactProviderRevisionAndDestination() throws {
    let vault = InMemoryProviderCredentialVault()
    let endpoint = try ProviderEndpoint(baseURL: "https://api.example.test/v1", protocolName: "openai-completions", endpointPath: "/chat/completions")
    let reference = try vault.save("test-only-secret", providerID: "demo", destination: endpoint, revision: UUID(uuidString: "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE")!)
    #expect(reference.service == "com.scoheart.agent-gateway.provider-credential.aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    #expect(try vault.read(reference, providerID: "demo", destination: endpoint) == "test-only-secret")
    let changed = try ProviderEndpoint(baseURL: "https://other.example.test/v1", protocolName: "openai-completions", endpointPath: "/chat/completions")
    #expect(throws: ProviderManagerError.credentialPurposeMismatch) {
        _ = try vault.read(reference, providerID: "demo", destination: changed)
    }
    #expect(throws: ProviderManagerError.credentialPurposeMismatch) {
        _ = try vault.read(reference, providerID: "other", destination: endpoint)
    }
}

@Test func providerValidationRejectsUnsafeEndpointAndProtocolLinks() {
    #expect(throws: ProviderManagerError.invalidEndpoint) {
        _ = try ProviderEndpoint(baseURL: "https://user:pass@api.example.test/v1", protocolName: "openai-completions", endpointPath: "/chat")
    }
    #expect(throws: ProviderManagerError.invalidEndpoint) {
        _ = try ProviderEndpoint(baseURL: "https://api.example.test/v1?token=secret", protocolName: "openai-completions", endpointPath: "/chat")
    }
    #expect(throws: ProviderManagerError.invalidProtocolLink) {
        _ = try ProviderEndpoint(baseURL: "https://api.example.test/v1", protocolName: "openai-completions", endpointPath: "https://attacker.test/chat")
    }
    #expect(throws: ProviderManagerError.invalidProtocolLink) {
        _ = try ProviderEndpoint(baseURL: "https://api.example.test/v1", protocolName: "openai-completions", endpointPath: "/../secret")
    }
    #expect(throws: ProviderManagerError.invalidProtocolLink) {
        _ = try ProviderEndpoint(baseURL: "https://api.example.test/v1", protocolName: "openai-completions", endpointPath: "/%2e%2e/secret")
    }
    #expect(throws: ProviderManagerError.invalidProtocolLink) {
        _ = try ProviderEndpoint(baseURL: "https://api.example.test/v1", protocolName: "openai-completions", endpointPath: "/%2f%2fattacker.test")
    }
}

@Test func providerEndpointCompositionPreservesBasePathWithoutDuplicatingIt() throws {
    let basePlusEndpoint = try ProviderEndpoint(baseURL: "https://api.example.test/v1", protocolName: "openai-completions", endpointPath: "/chat/completions")
    #expect(basePlusEndpoint.destination.absoluteString == "https://api.example.test/v1/chat/completions")
    let alreadyComposed = try ProviderEndpoint(baseURL: "https://api.example.test/v1/", protocolName: "openai-completions", endpointPath: "/v1/chat/completions")
    #expect(alreadyComposed.destination.absoluteString == "https://api.example.test/v1/chat/completions")
}

@Test func providerFieldsWhitelistAndProfileProtectionAreEnforcedByStore() throws {
    let root = URL(filePath: "/private/tmp/gateway-provider-test-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    try FileManager.default.createDirectory(at: root.appending(path: "assets/models"), withIntermediateDirectories: true)
    try Data(#"{"providers":{"p":{"name":"Provider","provider":"openai","base_url":"https://api.example.test/v1","protocols":{"openai-completions":{"endpoint_path":"/chat/completions"}}}},"profiles":{"m":{"provider_id":"p"}}}"#.utf8).write(to: root.appending(path: "assets/models/registry.json"))
    let store = GatewayWorkspaceStore(root: root)
    #expect(throws: GatewayWorkspaceError.sensitiveData) {
        _ = try store.updateProvider(id: "p", fields: ["api_key": "should-never-be-written"])
    }
    #expect(throws: GatewayWorkspaceError.conflict("provider is referenced")) { _ = try store.removeProvider(id: "p") }
    #expect(try store.providers() == [ProviderSummary(id: "p", name: "Provider")])
}

@Test func providerDetailsUseDeclaredAnthropicProtocolForModelSetup() throws {
    let root = URL(filePath: "/private/tmp/gateway-provider-protocol-test-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    try FileManager.default.createDirectory(at: root.appending(path: "assets/models"), withIntermediateDirectories: true)
    let registry = #"{"providers":{"anthropic":{"name":"Anthropic","provider":"anthropic","base_url":"https://api.anthropic.com/v1","default_protocol":"anthropic-messages","protocols":{"openai-completions":{"endpoint_path":"/chat/completions"},"anthropic-messages":{"endpoint_path":"/messages"}}}},"profiles":{}}"#
    try Data(registry.utf8).write(to: root.appending(path: "assets/models/registry.json"))
    let details = try ProviderManager(workspace: GatewayWorkspaceStore(root: root)).details(id: "anthropic")
    #expect(details.protocolName == "anthropic-messages")
    #expect(details.endpointPath == "/messages")
    #expect(details.protocols["openai-completions"] == "/chat/completions")
}

@Test func providerManagerPreservesOtherProtocolsAndCleansCredentialOnRegistryFailure() throws {
    let root = URL(filePath: "/private/tmp/gateway-provider-manager-test-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    try FileManager.default.createDirectory(at: root.appending(path: "assets/models"), withIntermediateDirectories: true)
    let original = #"{"providers":{"p":{"name":"Provider","provider":"openai","base_url":"https://api.example.test/v1","protocols":{"openai-completions":{"endpoint_path":"/chat/completions","custom":"keep"},"anthropic-messages":{"endpoint_path":"/messages","custom_protocol":true}},"custom_provider_field":{"keep":true}}},"profiles":{}}"#
    try Data(original.utf8).write(to: root.appending(path: "assets/models/registry.json"))
    let store = GatewayWorkspaceStore(root: root)
    let vault = InMemoryProviderCredentialVault()
    let manager = ProviderManager(workspace: store, vault: vault)
    let endpoint = try ProviderEndpoint(baseURL: "https://api.example.test/v1", protocolName: "openai-completions", endpointPath: "/chat/completions")
    let revision = try store.revision(of: "assets/models/registry.json")
    _ = try manager.update(id: "p", name: "Renamed", provider: "openai", endpoint: endpoint, expectedRevision: revision)
    let registry = try store.currentJSON("assets/models/registry.json")
    let provider = (registry["providers"] as! [String: [String: Any]])["p"]!
    let protocols = provider["protocols"] as! [String: [String: Any]]
    #expect(protocols["anthropic-messages"]? ["custom_protocol"] as? Bool == true)
    #expect(protocols["openai-completions"]? ["custom"] as? String == "keep")
    #expect(provider["custom_provider_field"] != nil)
    #expect(provider["default_protocol"] as? String == "openai-completions")
    #expect(try manager.details(id: "p").protocols["anthropic-messages"] == "/messages")
    #expect(try manager.localProviderIDs(for: "openai") == ["p"])

    #expect(throws: GatewayWorkspaceError.conflict("provider already exists")) {
        _ = try manager.create(id: "p", name: "Duplicate", provider: "openai", endpoint: endpoint, credential: "test-only")
    }
    #expect(vault.storedCredentialCount == 0)
}

@Test func providerUpdateDoesNotSaveCredentialBeforeReadingRegistry() throws {
    let root = URL(filePath: "/private/tmp/gateway-provider-malformed-test-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    try FileManager.default.createDirectory(at: root.appending(path: "assets/models"), withIntermediateDirectories: true)
    try Data("{ malformed".utf8).write(to: root.appending(path: "assets/models/registry.json"))
    let vault = InMemoryProviderCredentialVault()
    let manager = ProviderManager(workspace: GatewayWorkspaceStore(root: root), vault: vault)
    let endpoint = try ProviderEndpoint(baseURL: "https://api.example.test/v1", protocolName: "openai-completions", endpointPath: "/chat/completions")

    #expect(throws: (any Error).self) {
        _ = try manager.update(id: "p", name: "Provider", provider: "openai", endpoint: endpoint, credential: "test-only")
    }
    #expect(vault.storedCredentialCount == 0)
}

@Test func providerProtocolSwitchClearsOldCredentialWithoutNewKey() throws {
    let root = URL(filePath: "/private/tmp/gateway-provider-protocol-switch-test-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    try FileManager.default.createDirectory(at: root.appending(path: "assets/models"), withIntermediateDirectories: true)
    let original = #"{"providers":{"p":{"name":"Provider","provider":"openai","base_url":"https://api.example.test/v1","default_protocol":"openai-completions","protocols":{"openai-completions":{"endpoint_path":"/chat/completions"},"anthropic-messages":{"endpoint_path":"/messages"}}}},"profiles":{}}"#
    try Data(original.utf8).write(to: root.appending(path: "assets/models/registry.json"))
    let store = GatewayWorkspaceStore(root: root)
    let vault = InMemoryProviderCredentialVault()
    let originalEndpoint = try ProviderEndpoint(baseURL: "https://api.example.test/v1", protocolName: "openai-completions", endpointPath: "/chat/completions")
    let credential = try vault.save("old-test-only", providerID: "p", destination: originalEndpoint)
    _ = try store.updateProvider(id: "p", fields: [:], credential: credential)
    let manager = ProviderManager(workspace: store, vault: vault)
    let nextEndpoint = try ProviderEndpoint(baseURL: "https://api.example.test/v1", protocolName: "anthropic-messages", endpointPath: "/messages")

    _ = try manager.update(id: "p", name: "Provider", provider: "openai", endpoint: nextEndpoint)

    let registry = try store.currentJSON("assets/models/registry.json")
    let provider = (registry["providers"] as! [String: [String: Any]])["p"]!
    #expect(provider["default_protocol"] as? String == "anthropic-messages")
    #expect(provider["credential"] == nil)
}
