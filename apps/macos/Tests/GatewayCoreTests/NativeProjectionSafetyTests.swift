import Foundation
import Darwin
import Testing
@testable import GatewayCore

private struct ProjectionFixture {
    let root = URL(filePath: "/private/tmp/arca-native-projection-\(UUID().uuidString)")
    var home: URL { root.appending(path: "home") }
    var workspace: URL { root.appending(path: "gateway") }
    var resources: URL { root.appending(path: "resources") }
    func store() -> GatewayWorkspaceStore { GatewayWorkspaceStore(root: workspace, resources: resources, home: home) }
    func clean() { try? FileManager.default.removeItem(at: root) }
    func setup(agent: String, declaration: String) throws {
        try FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(at: resources, withIntermediateDirectories: true)
        try Data("{\"\(agent)\":\(declaration)}".utf8).write(to: resources.appending(path: "agents.json"))
    }
}

@Test func nativeProjectionAddsAndRemovesOnlyItsOwnUnmodifiedPiMCPEntry() throws {
    let fixture = ProjectionFixture(); defer { fixture.clean() }
    try fixture.setup(agent: "pi", declaration: #"{"name":"Pi","global":"~/.pi/agent/mcp.json","format":"json","key":"mcpServers","codec":"pi","layout":"map","transports":["stdio","http"]}"#)
    let file = fixture.home.appending(path: ".pi/agent/mcp.json")
    try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
    let initial = #"{"keep":{"command":"existing"}}"#
    try Data(initial.utf8).write(to: file)
    var inodeInfo = stat()
    #expect(lstat(file.path, &inodeInfo) == 0)
    let inodeBefore = (inodeInfo.st_dev, inodeInfo.st_ino)
    let store = fixture.store()
    _ = try store.createAsset(category: .mcp, key: "local-tool::stdio", record: ["name":"local-tool", "config":["command":"tool", "args":["--safe"]]])
    _ = try store.setAssignment(assetID: "mcp:local-tool::stdio", agentID: "pi", assigned: true)
    let applied = try store.projectNativeTarget(agentID: "pi", capability: .mcp)
    #expect(applied.contains { $0.disposition == .applied && $0.target.contains("local-tool") })
    let written = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as! [String: Any]
    #expect(written["keep"] != nil)
    #expect((written["mcpServers"] as? [String: Any])?["local-tool"] != nil)
    #expect(lstat(file.path, &inodeInfo) == 0)
    #expect(inodeInfo.st_dev == inodeBefore.0 && inodeInfo.st_ino == inodeBefore.1)

    _ = try store.setAssignment(assetID: "mcp:local-tool::stdio", agentID: "pi", assigned: false)
    let removed = try store.projectNativeTarget(agentID: "pi", capability: .mcp)
    #expect(removed.contains { $0.disposition == .applied && $0.target.contains("local-tool") })
    let final = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as! [String: Any]
    #expect((final["mcpServers"] as? [String: Any])?["local-tool"] == nil)
    #expect(final["keep"] != nil)
}

@Test func nativeProjectionRefusesUnmanagedAndUserModifiedMCPEntries() throws {
    let fixture = ProjectionFixture(); defer { fixture.clean() }
    try fixture.setup(agent: "pi", declaration: #"{"name":"Pi","global":"~/.pi/agent/mcp.json","format":"json","key":"mcpServers","codec":"pi","layout":"map","transports":["stdio"]}"#)
    let file = fixture.home.appending(path: ".pi/agent/mcp.json")
    try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
    try Data(#"{"mcpServers":{"local-tool":{"command":"user-owned"}}}"#.utf8).write(to: file)
    _ = try fixture.store().createAsset(category: .mcp, key: "local-tool::stdio", record: ["name":"local-tool", "config":["command":"arca"]])
    _ = try fixture.store().setAssignment(assetID: "mcp:local-tool::stdio", agentID: "pi", assigned: true)
    let outcome = try fixture.store().projectNativeTarget(agentID: "pi", capability: .mcp)
    #expect(outcome.contains { $0.disposition == .unsupported || $0.disposition == .failed })
    let result = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as! [String: Any]
    #expect(((result["mcpServers"] as? [String: Any])?["local-tool"] as? [String: Any])?["command"] as? String == "user-owned")
}

@Test func standardExplicitTypeAndURLInferredMapCodecsProjectOnlyTheirDeclaredShapes() throws {
    let fixture = ProjectionFixture(); defer { fixture.clean() }
    try FileManager.default.createDirectory(at: fixture.home, withIntermediateDirectories: true)
    try FileManager.default.createDirectory(at: fixture.resources, withIntermediateDirectories: true)
    let declarations: [String: Any] = [
        "standard": ["name":"Standard", "global":"~/.standard/mcp.json", "format":"json", "key":"servers", "codec":"standard", "layout":"map", "transports":["stdio"]],
        "explicit": ["name":"Explicit", "global":"~/.explicit/mcp.json", "format":"json", "key":"servers", "codec":"explicit_type", "layout":"map", "transports":["stdio"]],
        "inferred": ["name":"Inferred", "global":"~/.inferred/mcp.json", "format":"json", "key":"servers", "codec":"url_inferred", "layout":"map", "transports":["http"]]
    ]
    try JSONSerialization.data(withJSONObject: declarations).write(to: fixture.resources.appending(path: "agents.json"))
    let store = fixture.store()
    for name in [".standard", ".explicit", ".inferred"] {
        try FileManager.default.createDirectory(at: fixture.home.appending(path: name), withIntermediateDirectories: true)
    }
    _ = try store.createAsset(category: .mcp, key: "local-stdio::stdio", record: ["name":"local-stdio", "config":["command":"tool"]])
    _ = try store.createAsset(category: .mcp, key: "local-http::http", record: ["name":"local-http", "config":["url":"https://example.test/mcp"]])
    _ = try store.setAssignment(assetID: "mcp:local-stdio::stdio", agentID: "standard", assigned: true)
    _ = try store.setAssignment(assetID: "mcp:local-stdio::stdio", agentID: "explicit", assigned: true)
    _ = try store.setAssignment(assetID: "mcp:local-http::http", agentID: "inferred", assigned: true)
    let a = try store.projectNativeTarget(agentID: "standard", capability: .mcp)
    let b = try store.projectNativeTarget(agentID: "explicit", capability: .mcp)
    let c = try store.projectNativeTarget(agentID: "inferred", capability: .mcp)
    #expect(a.contains { $0.disposition == .applied })
    #expect(b.contains { $0.disposition == .applied })
    #expect(c.contains { $0.disposition == .applied })
    let standard = try JSONSerialization.jsonObject(with: Data(contentsOf: fixture.home.appending(path: ".standard/mcp.json"))) as! [String: Any]
    let explicit = try JSONSerialization.jsonObject(with: Data(contentsOf: fixture.home.appending(path: ".explicit/mcp.json"))) as! [String: Any]
    let inferred = try JSONSerialization.jsonObject(with: Data(contentsOf: fixture.home.appending(path: ".inferred/mcp.json"))) as! [String: Any]
    #expect(((standard["servers"] as? [String: Any])?["local-stdio"] as? [String: Any])?["type"] == nil)
    #expect(((explicit["servers"] as? [String: Any])?["local-stdio"] as? [String: Any])?["type"] as? String == "stdio")
    #expect(((inferred["servers"] as? [String: Any])?["local-http"] as? [String: Any])?["url"] as? String == "https://example.test/mcp")
    #expect(((inferred["servers"] as? [String: Any])?["local-http"] as? [String: Any])?["type"] == nil)
}

@Test func nativeProjectionDoesNotCreateAbsentAgentConfigDirectories() throws {
    let fixture = ProjectionFixture(); defer { fixture.clean() }
    try fixture.setup(agent: "pi", declaration: #"{"name":"Pi","global":"~/.missing-pi/agent/mcp.json","format":"json","key":"mcpServers","codec":"pi","layout":"map","transports":["stdio"]}"#)
    _ = try fixture.store().createAsset(category: .mcp, key: "local-tool::stdio", record: ["name":"local-tool", "config":["command":"tool"]])
    _ = try fixture.store().setAssignment(assetID: "mcp:local-tool::stdio", agentID: "pi", assigned: true)
    let outcome = try fixture.store().projectNativeTarget(agentID: "pi", capability: .mcp)
    #expect(outcome.count == 1 && outcome[0].disposition == .unsupported, "\(outcome)")
    #expect(!FileManager.default.fileExists(atPath: fixture.home.appending(path: ".missing-pi").path))
}

@Test func nativeProjectionRemovesAdjacentManagedEntriesWithoutChangingSiblings() throws {
    let fixture = ProjectionFixture(); defer { fixture.clean() }
    try fixture.setup(agent: "pi", declaration: #"{"name":"Pi","global":"~/.pi/agent/mcp.json","format":"json","key":"mcpServers","codec":"pi","layout":"map","transports":["stdio"]}"#)
    let store = fixture.store()
    _ = try store.createAsset(category: .mcp, key: "alpha::stdio", record: ["name":"alpha", "config":["command":"alpha"]])
    _ = try store.createAsset(category: .mcp, key: "beta::stdio", record: ["name":"beta", "config":["command":"beta"]])
    _ = try store.setAssignment(assetID: "mcp:alpha::stdio", agentID: "pi", assigned: true)
    _ = try store.setAssignment(assetID: "mcp:beta::stdio", agentID: "pi", assigned: true)
    let file = fixture.home.appending(path: ".pi/agent/mcp.json")
    try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
    try Data("{\"outside\" : { \"keep\" : true }, \"mcpServers\" : { \"stay\" : { \"command\" : \"manual\" } } }".utf8).write(to: file)
    #expect(try store.projectNativeTarget(agentID: "pi", capability: .mcp).filter { $0.disposition == .applied }.count == 2)
    _ = try store.setAssignment(assetID: "mcp:alpha::stdio", agentID: "pi", assigned: false)
    _ = try store.setAssignment(assetID: "mcp:beta::stdio", agentID: "pi", assigned: false)
    let removed = try store.projectNativeTarget(agentID: "pi", capability: .mcp)
    #expect(removed.filter { $0.disposition == .applied }.count == 2)
    let text = try String(contentsOf: file, encoding: .utf8)
    #expect(text.contains("\"outside\" : { \"keep\" : true }"))
    let result = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as! [String: Any]
    #expect((result["mcpServers"] as? [String: Any])?.keys.sorted() == ["stay"])
}

@Test func nativeProjectionRefusesDuplicateJSONKeysAndHardLinkedTargets() throws {
    let fixture = ProjectionFixture(); defer { fixture.clean() }
    try fixture.setup(agent: "pi", declaration: #"{"name":"Pi","global":"~/.pi/agent/mcp.json","format":"json","key":"mcpServers","codec":"pi","layout":"map","transports":["stdio"]}"#)
    let store = fixture.store()
    _ = try store.createAsset(category: .mcp, key: "local-tool::stdio", record: ["name":"local-tool", "config":["command":"tool"]])
    _ = try store.setAssignment(assetID: "mcp:local-tool::stdio", agentID: "pi", assigned: true)
    let file = fixture.home.appending(path: ".pi/agent/mcp.json")
    try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
    try Data("{}".utf8).write(to: file)
    try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
    let duplicate = #"{"mcpServers":{},"mcpServers":{"user":{"command":"keep"}}}"#
    try Data(duplicate.utf8).write(to: file)
    let refusedDuplicate = try store.projectNativeTarget(agentID: "pi", capability: .mcp)
    #expect(refusedDuplicate.contains { $0.disposition == .failed })
    #expect(try Data(contentsOf: file) == Data(duplicate.utf8))

    try FileManager.default.removeItem(at: file)
    let original = fixture.root.appending(path: "original.json")
    try Data(#"{"mcpServers":{}}"#.utf8).write(to: original)
    try FileManager.default.linkItem(at: original, to: file)
    let refusedHardlink = try store.projectNativeTarget(agentID: "pi", capability: .mcp)
    #expect(refusedHardlink.contains { $0.disposition == .failed })
    #expect(try Data(contentsOf: original) == Data(#"{"mcpServers":{}}"#.utf8))
    try FileManager.default.removeItem(at: file)
    try FileManager.default.createSymbolicLink(at: file, withDestinationURL: original)
    let refusedSymlink = try store.projectNativeTarget(agentID: "pi", capability: .mcp)
    #expect(refusedSymlink.contains { $0.disposition == .failed })
    #expect(try Data(contentsOf: original) == Data(#"{"mcpServers":{}}"#.utf8))
}

@Test func nativeProjectionDoesNotRemoveUserModifiedManagedEntry() throws {
    let fixture = ProjectionFixture(); defer { fixture.clean() }
    try fixture.setup(agent: "pi", declaration: #"{"name":"Pi","global":"~/.pi/agent/mcp.json","format":"json","key":"mcpServers","codec":"pi","layout":"map","transports":["stdio"]}"#)
    let store = fixture.store()
    _ = try store.createAsset(category: .mcp, key: "local-tool::stdio", record: ["name":"local-tool", "config":["command":"tool"]])
    _ = try store.setAssignment(assetID: "mcp:local-tool::stdio", agentID: "pi", assigned: true)
    let file = fixture.home.appending(path: ".pi/agent/mcp.json")
    try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
    try Data("{}".utf8).write(to: file)
    let applied = try store.projectNativeTarget(agentID: "pi", capability: .mcp)
    #expect(applied.contains { $0.disposition == .applied })
    var object = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as! [String: Any]
    var entries = object["mcpServers"] as! [String: Any]
    entries["local-tool"] = ["command":"user-edited"]
    object["mcpServers"] = entries
    try JSONSerialization.data(withJSONObject: object).write(to: file)
    _ = try store.setAssignment(assetID: "mcp:local-tool::stdio", agentID: "pi", assigned: false)
    let refused = try store.projectNativeTarget(agentID: "pi", capability: .mcp)
    #expect(refused.contains { $0.disposition == .unsupported })
    let final = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as! [String: Any]
    #expect(((final["mcpServers"] as? [String: Any])?["local-tool"] as? [String: Any])?["command"] as? String == "user-edited")
}

@Test func modelProjectionWithoutVerifiedAdapterReportsUnsupported() throws {
    let fixture = ProjectionFixture(); defer { fixture.clean() }
    try fixture.setup(agent: "sample", declaration: #"{"name":"Sample"}"#)
    let outcomes = try fixture.store().projectNativeTarget(agentID: "sample", capability: .models)
    #expect(outcomes.count == 1)
    #expect(outcomes[0].disposition == .unsupported)
}

@Test func piProjectsCredentialFreeCurrentModelWithoutTouchingSiblingsAndCanRemoveIt() throws {
    let fixture = ProjectionFixture(); defer { fixture.clean() }
    try fixture.setup(agent: "pi", declaration: #"{"name":"Pi","global":"~/.pi/agent/mcp.json","format":"json","key":"mcpServers","codec":"pi","layout":"map","transports":["stdio"]}"#)
    let store = fixture.store()
    let manager = ProviderManager(workspace: store, vault: InMemoryProviderCredentialVault())
    let endpoint = try ProviderEndpoint(baseURL: "https://api.openai.com/v1", protocolName: "openai-responses", endpointPath: "/responses")
    _ = try manager.create(id: "openai-stock", name: "OpenAI", provider: "openai", endpoint: endpoint)
    _ = try store.createAsset(category: .models, key: "gpt-safe", record: ["name":"GPT Safe", "provider_id":"openai-stock", "model":"gpt-safe", "protocol":"openai-responses"])
    _ = try store.setCurrentModel(modelID: "gpt-safe", agentID: "pi")
    let file = fixture.home.appending(path: ".pi/agent/models.json")
    try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
    let initial = "{\n  \"keepFormatting\" : { \"x\" : 1 },\n  \"providers\" : {\n    \"manual\" : { \"models\" : [{\"id\":\"manual\",\"custom\":true}] }\n  }\n}"
    try Data(initial.utf8).write(to: file)
    var originalInfo = stat(); #expect(lstat(file.path, &originalInfo) == 0)
    let result = try store.projectNativeTarget(agentID: "pi", capability: .models)
    #expect(result.contains { $0.disposition == .applied && $0.target.contains("gpt-safe") })
    let bytes = try Data(contentsOf: file)
    let text = String(decoding: bytes, as: UTF8.self)
    #expect(text.contains("\"keepFormatting\" : { \"x\" : 1 }"))
    let object = try JSONSerialization.jsonObject(with: bytes) as! [String: Any]
    let providers = object["providers"] as! [String: Any]
    #expect((providers["manual"] as? [String: Any])?["models"] != nil)
    let native = providers["agent-gateway-gpt-safe"] as! [String: Any]
    #expect(native["baseUrl"] as? String == "https://api.openai.com/v1")
    #expect(native["api"] as? String == "openai-responses")
    #expect((native["models"] as? [[String: Any]])?.first?["id"] as? String == "gpt-safe")
    var finalInfo = stat(); #expect(lstat(file.path, &finalInfo) == 0)
    #expect(originalInfo.st_ino == finalInfo.st_ino)

    _ = try store.setAssignment(assetID: "models:gpt-safe", agentID: "pi", assigned: false)
    let removed = try store.projectNativeTarget(agentID: "pi", capability: .models)
    #expect(removed.contains { $0.disposition == .applied && $0.target.contains("gpt-safe") })
    let after = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as! [String: Any]
    #expect((after["providers"] as? [String: Any])?["agent-gateway-gpt-safe"] == nil)
    #expect((after["providers"] as? [String: Any])?["manual"] != nil)
}

@Test func piModelProjectionRefusesProviderWithCredentialReference() throws {
    let fixture = ProjectionFixture(); defer { fixture.clean() }
    try fixture.setup(agent: "pi", declaration: #"{"name":"Pi"}"#)
    let store = fixture.store()
    let revision = "00000000-0000-0000-0000-000000000003"
    let reference = ProviderCredentialReference(kind: "keychain", storeID: "keychain", locator: revision, revision: revision, service: "com.scoheart.agent-gateway.provider-credential.\(revision)")
    _ = try store.createProvider(id: "openai-stock", name: "OpenAI", fields: ["provider":"openai", "base_url":"https://api.openai.com/v1", "auth_requirement":"optional"], credential: reference)
    _ = try store.createAsset(category: .models, key: "gpt-safe", record: ["name":"GPT Safe", "provider_id":"openai-stock", "model":"gpt-safe", "protocol":"openai-responses"])
    _ = try store.setCurrentModel(modelID: "gpt-safe", agentID: "pi")
    let outcomes = try store.projectNativeTarget(agentID: "pi", capability: .models)
    #expect(outcomes.contains { $0.disposition == .unsupported })
    #expect(!FileManager.default.fileExists(atPath: fixture.home.appending(path: ".pi/agent/models.json").path))
}

@Test func workspaceIdentifierRejectsDotOnlyAndMutationDetectsDeletedOriginal() throws {
    let fixture = ProjectionFixture(); defer { fixture.clean() }
    try fixture.setup(agent: "sample", declaration: #"{"name":"Sample"}"#)
    let store = fixture.store()
    #expect(throws: GatewayWorkspaceError.invalidIdentifier) { try store.createAsset(category: .mcp, key: ".", record: ["name": "Invalid"]) }
    try FileManager.default.createDirectory(at: fixture.workspace, withIntermediateDirectories: true)
    let file = fixture.workspace.appending(path: "settings.json")
    try Data(#"{"keep":true}"#.utf8).write(to: file)
    #expect(throws: GatewayWorkspaceError.conflict("settings.json")) {
        _ = try store.mutateJSON(at: "settings.json") { object in
            object["changed"] = true
            try FileManager.default.removeItem(at: file)
        }
    }
}

@Test func skillImportPreservesExecutablePermissionBits() throws {
    let fixture = ProjectionFixture(); defer { fixture.clean() }
    let source = fixture.root.appending(path: "source")
    try FileManager.default.createDirectory(at: source, withIntermediateDirectories: true)
    let script = source.appending(path: "run.sh")
    try Data("#!/bin/sh\nexit 0\n".utf8).write(to: script)
    try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: script.path)
    try Data("# Tool\n".utf8).write(to: source.appending(path: "SKILL.md"))
    _ = try fixture.store().importSkill(from: source, id: "tool")
    var info = stat()
    #expect(lstat(fixture.workspace.appending(path: "assets/skills/items/tool/run.sh").path, &info) == 0)
    #expect(info.st_mode & 0o111 == 0o111)
}
