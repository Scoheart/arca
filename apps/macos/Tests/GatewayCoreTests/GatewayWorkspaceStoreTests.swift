import Foundation
import Testing
@testable import GatewayCore

struct GatewayWorkspaceStoreFixture {
    let root = URL(filePath: "/private/tmp/gateway-core-store-test-\(UUID().uuidString)")
    var destination: URL { root.appending(path: "gateway") }
    var resources: URL { root.appending(path: "resources") }

    func clean() { try? FileManager.default.removeItem(at: root) }
}

@Test func defaultRootUsesOnlyGatewayHomeOrNewWorkspacePath() {
    let home = URL(filePath: "/tmp/test-home")
    #expect(GatewayWorkspaceStore.defaultRoot(home: home, environment: ["GATEWAY_HOME": "/tmp/override"]) == URL(filePath: "/tmp/override"))
    #expect(GatewayWorkspaceStore.defaultRoot(home: home, environment: ["ARCA_HOME": "/tmp/legacy"]) == home.appending(path: ".agent-gateway/workspace"))
}

@Test func centralWritesPreserveUnknownFieldsUseCASAndReportPendingProjection() throws {
    let fixture = GatewayWorkspaceStoreFixture()
    defer { fixture.clean() }
    try FileManager.default.createDirectory(at: fixture.resources, withIntermediateDirectories: true)
    try Data(#"{"sample-agent":{"name":"Sample","skills":{"target_id":"sample-skills"}}}"#.utf8).write(to: fixture.resources.appending(path: "agents.json"))
    try FileManager.default.createDirectory(at: fixture.destination, withIntermediateDirectories: true)
    try Data(#"{"keep_unknown":{"x":1},"api_key":"never-backup"}"#.utf8).write(to: fixture.destination.appending(path: "settings.json"))
    try FileManager.default.createDirectory(at: fixture.destination.appending(path: "assets/models"), withIntermediateDirectories: true)
    try Data(#"{"providers":{"existing":{"name":"Existing Provider","credential":{"kind":"keychain","store_id":"keychain","locator":"credential-id"}}}}"#.utf8).write(to: fixture.destination.appending(path: "assets/models/registry.json"))

    let store = GatewayWorkspaceStore(root: fixture.destination, resources: fixture.resources)
    #expect(try store.createAsset(category: .models, key: "profile", record: ["name": "Model", "provider_id": "existing"]).disposition == .applied)
    #expect(try store.providers() == [ProviderSummary(id: "existing", name: "Existing Provider")])
    let revision = try store.revision(of: "assets/models/registry.json")
    #expect(try store.updateAsset(category: .models, key: "profile", fields: ["name": "Updated"], expectedRevision: revision).disposition == .applied)
    #expect(throws: GatewayWorkspaceError.conflict("assets/models/registry.json")) {
        try store.updateAsset(category: .models, key: "profile", fields: ["name": "Stale"], expectedRevision: revision)
    }
    #expect(try store.setAssignment(assetID: "models:profile", agentID: "sample-agent", assigned: true).disposition == .pending)
    #expect(try store.setAssignment(assetID: "models:profile", agentID: "missing-agent", assigned: true).disposition == .unsupported)
    let settings = String(decoding: try Data(contentsOf: fixture.destination.appending(path: "settings.json")), as: UTF8.self)
    #expect(settings.contains("keep_unknown"))
    #expect(settings.contains("sample-agent"))
    let backups = try FileManager.default.contentsOfDirectory(at: fixture.destination.appending(path: "backups"), includingPropertiesForKeys: nil)
    #expect(!backups.isEmpty)
    #expect(backups.allSatisfy { !(try! String(contentsOf: $0, encoding: .utf8)).contains("never-backup") })
}

@Test func skillImportPreservesAllRegularPackageBytesAndNeverOverwrites() throws {
    let fixture = GatewayWorkspaceStoreFixture()
    defer { fixture.clean() }
    let folder = fixture.root.appending(path: "skill-source")
    try FileManager.default.createDirectory(at: folder.appending(path: "nested"), withIntermediateDirectories: true)
    try Data("# Review\nExact body\n".utf8).write(to: folder.appending(path: "SKILL.md"))
    try Data([0, 1, 2, 255]).write(to: folder.appending(path: "nested/payload.bin"))
    let store = GatewayWorkspaceStore(root: fixture.destination, resources: fixture.resources)
    #expect(try store.importSkill(from: folder, id: "review").disposition == .applied)
    #expect(try Data(contentsOf: fixture.destination.appending(path: "assets/skills/items/review/SKILL.md")) == Data("# Review\nExact body\n".utf8))
    #expect(try Data(contentsOf: fixture.destination.appending(path: "assets/skills/items/review/nested/payload.bin")) == Data([0, 1, 2, 255]))
    #expect(throws: GatewayWorkspaceError.conflict("assets/skills/items/review")) { try store.importSkill(from: folder, id: "review") }
    #expect(try store.createAsset(category: .skills, key: "metadata-only", record: ["name": "Metadata only"]).disposition == .unsupported)
}

@Test func concurrentSkillImportsNeverDeleteTheWinningPackage() throws {
    let fixture = GatewayWorkspaceStoreFixture()
    defer { fixture.clean() }
    let folder = fixture.root.appending(path: "skill-source")
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    try Data("# Concurrent\n".utf8).write(to: folder.appending(path: "SKILL.md"))
    let store = GatewayWorkspaceStore(root: fixture.destination, resources: fixture.resources)
    let lock = NSLock()
    var dispositions: [WriteDisposition] = []
    DispatchQueue.concurrentPerform(iterations: 2) { _ in
        let result: WriteDisposition
        do { result = try store.importSkill(from: folder, id: "concurrent").disposition }
        catch { result = .unsupported }
        lock.lock(); dispositions.append(result); lock.unlock()
    }
    #expect(dispositions.filter { $0 == .applied }.count == 1)
    #expect(FileManager.default.fileExists(atPath: fixture.destination.appending(path: "assets/skills/items/concurrent/SKILL.md").path))
    #expect(try store.currentJSON("assets/skills/catalog.json").object("skills")["concurrent"] != nil)
}

@Test func skillImportRejectsLinksAndInvalidRemovalIDsWithoutTouchingOtherFiles() throws {
    let fixture = GatewayWorkspaceStoreFixture()
    defer { fixture.clean() }
    let folder = fixture.root.appending(path: "skill-source")
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    try Data("# Review\n".utf8).write(to: folder.appending(path: "SKILL.md"))
    let outside = fixture.root.appending(path: "outside")
    try Data("outside".utf8).write(to: outside)
    try FileManager.default.createSymbolicLink(at: folder.appending(path: "linked"), withDestinationURL: outside)
    let store = GatewayWorkspaceStore(root: fixture.destination, resources: fixture.resources)
    #expect(throws: GatewayWorkspaceError.unsafeSource("linked")) { try store.importSkill(from: folder, id: "review") }
    #expect(!FileManager.default.fileExists(atPath: fixture.destination.appending(path: "assets/skills/items/review").path))
    #expect(throws: GatewayWorkspaceError.invalidIdentifier) { try store.removeAsset(category: .skills, key: "../settings") }
    #expect(String(decoding: try Data(contentsOf: outside), as: UTF8.self) == "outside")
}

@Test func providerCRUDStoresOnlyCredentialReferencesAndProtectsReferencedProviders() throws {
    let fixture = GatewayWorkspaceStoreFixture()
    defer { fixture.clean() }
    try FileManager.default.createDirectory(at: fixture.destination, withIntermediateDirectories: true)
    let store = GatewayWorkspaceStore(root: fixture.destination, resources: fixture.resources)
    let revision = "00000000-0000-0000-0000-000000000002"
    let reference = ProviderCredentialReference(kind: "keychain", storeID: "keychain", locator: revision, revision: revision, service: "com.scoheart.agent-gateway.provider-credential.\(revision)")
    #expect(try store.createProvider(id: "provider", name: "Provider", fields: ["provider": "openai"], credential: reference).disposition == .applied)
    let registry = String(decoding: try Data(contentsOf: fixture.destination.appending(path: "assets/models/registry.json")), as: UTF8.self)
    #expect(registry.contains("provider-credential.\(revision)"))
    #expect(!registry.contains("api_key"))
    #expect(try store.providers().map(\.id) == ["provider"])
    #expect(try store.createAsset(category: .models, key: "profile", record: ["name": "Model", "provider_id": "provider"]).disposition == .applied)
    #expect(throws: GatewayWorkspaceError.conflict("provider is referenced")) { try store.removeProvider(id: "provider") }
    #expect(try store.updateProvider(id: "provider", fields: ["name": "Renamed"]).disposition == .applied)
}
