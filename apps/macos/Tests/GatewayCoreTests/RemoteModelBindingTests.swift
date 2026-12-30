import Foundation
import Testing
@testable import GatewayCore

private func pythonGatewayAssertion(root: URL, expectedBound: Bool, protocolName: String, destination: String) throws {
    guard let python = ProcessInfo.processInfo.environment["AGW_PYTHON"],
          let source = ProcessInfo.processInfo.environment["AGW_SOURCE"] else {
        throw RemoteModelBindingError.invalidHost
    }
    let code = #"""
    import json, subprocess
    from unittest.mock import patch
    import os
    from agw.gateway_model import binding_status, read_gateway_key
    protocol = os.environ["SMOKE_PROTOCOL"]
    destination = os.environ["SMOKE_DESTINATION"]
    status = binding_status("freehand-local", "openai/gpt-6-luna", protocol)
    expected = EXPECTED_BOUND
    assert status["bound"] is expected
    calls = []
    def keychain(args, **kwargs):
        calls.append(args)
        assert args[0:3] == ["/usr/bin/security", "find-generic-password", "-s"]
        assert args[3].startswith("com.scoheart.agent-gateway.provider-credential.")
        assert args[5] == args[3].removeprefix("com.scoheart.agent-gateway.provider-credential.")
        return subprocess.CompletedProcess(args, 0, json.dumps({
            "providerID": "fixture-provider", "protocolName": protocol,
            "destination": destination,
            "secret": "synthetic-cross-contract-secret"
        }).encode())
    with patch("agw.gateway_model.subprocess.run", side_effect=keychain):
        if expected:
            assert read_gateway_key("freehand-local", protocol, "openai/gpt-6-luna",
                "https://ai-gateway.scoheart.com/api/model/v1") == "synthetic-cross-contract-secret"
            assert len(calls) == 1
        else:
            from agw.backend import LoginRequired
            try:
                read_gateway_key("freehand-local", protocol, "openai/gpt-6-luna",
                    "https://ai-gateway.scoheart.com/api/model/v1")
                raise AssertionError("unbound host returned a credential")
            except LoginRequired:
                pass
            assert not calls
    """#.replacingOccurrences(of: "EXPECTED_BOUND", with: expectedBound ? "True" : "False")
    let process = Process()
    process.executableURL = URL(filePath: python)
    process.arguments = ["-B", "-c", code]
    process.environment = ProcessInfo.processInfo.environment.merging([
        "PYTHONPATH": source,
        "GATEWAY_HOME": root.path,
        "SMOKE_PROTOCOL": protocolName,
        "SMOKE_DESTINATION": destination,
    ]) { _, new in new }
    let output = Pipe()
    process.standardOutput = output
    process.standardError = output
    try process.run()
    process.waitUntilExit()
    guard process.terminationStatus == 0 else {
        let detail = String(decoding: output.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        throw NSError(domain: "Python gateway contract", code: Int(process.terminationStatus), userInfo: [NSLocalizedDescriptionKey: detail])
    }
}

private func remoteBindingFixture(_ root: URL, baseURL: String, endpoint: String) throws {
    try FileManager.default.createDirectory(at: root.appending(path: "assets/models"), withIntermediateDirectories: true)
    let registry = """
    {"providers":{"p":{"name":"Gateway Provider","base_url":"\(baseURL)","protocols":{"openai-responses":{"endpoint_path":"\(endpoint)"}},"credential":{"kind":"keychain","store_id":"keychain","locator":"00000000-0000-4000-8000-000000000001","revision":"00000000-0000-4000-8000-000000000001","service":"com.scoheart.agent-gateway.provider-credential.00000000-0000-4000-8000-000000000001"}}},"profiles":{"luna":{"provider_id":"p","protocol":"openai-responses","model":"openai/gpt-6-luna"}}}
    """
    try Data(registry.utf8).write(to: root.appending(path: "assets/models/registry.json"))
}

@Test func remoteBindingAcceptsOnlyExactComposedGatewayDestination() throws {
    for (base, endpoint) in [
        ("https://ai-gateway.scoheart.com", "/api/model/v1/responses"),
        ("https://ai-gateway.scoheart.com/api/model/v1", "/responses"),
    ] {
        let root = URL(filePath: "/private/tmp/remote-model-binding-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        try remoteBindingFixture(root, baseURL: base, endpoint: endpoint)
        #expect(try GatewayWorkspaceStore(root: root).remoteModelProfiles(model: "openai/gpt-6-luna", protocolName: "openai-responses").map(\.id) == ["luna"])
    }
}

@Test func remoteBindingRejectsOtherDestinationsAndModelProtocol() throws {
    let root = URL(filePath: "/private/tmp/remote-model-binding-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    try remoteBindingFixture(root, baseURL: "https://other.example", endpoint: "/api/model/v1/responses")
    let store = GatewayWorkspaceStore(root: root)
    #expect(try store.remoteModelProfiles(model: "openai/gpt-6-luna", protocolName: "openai-responses").isEmpty)
    #expect(try store.remoteModelProfiles(model: "openai/gpt-6-luna", protocolName: "openai-completions").isEmpty)
}

@Test func remoteBindingUsesCASAndPreservesOtherHostMappings() throws {
    let root = URL(filePath: "/private/tmp/remote-model-binding-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    try remoteBindingFixture(root, baseURL: "https://ai-gateway.scoheart.com", endpoint: "/api/model/v1/responses")
    try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
    try Data(#"{"bindings":{"other-freehand":"other-profile"},"keep":true}"#.utf8).write(to: root.appending(path: "remote-bindings.json"))
    let store = GatewayWorkspaceStore(root: root)
    #expect(try store.bindRemoteModel(hostID: "freehand-local", profileID: "luna", model: "openai/gpt-6-luna", protocolName: "openai-responses").disposition == .applied)
    let object = try store.currentJSON("remote-bindings.json")
    let bindings = object["bindings"] as? [String: String]
    #expect(bindings?["other-freehand"] == "other-profile")
    #expect(bindings?["freehand-local"] == "luna")
    #expect(object["keep"] as? Bool == true)
}

@Test(.enabled(if: ProcessInfo.processInfo.environment["AGW_PYTHON"] != nil
                && ProcessInfo.processInfo.environment["AGW_SOURCE"] != nil,
               "Opt-in Runtime integration smoke; set AGW_PYTHON and AGW_SOURCE."))
func swiftCreatedProviderAndBindingAreConsumedByPythonWithoutKeychain() throws {
    let routes = [
        ("openai-completions", "/chat/completions", "https://ai-gateway.scoheart.com/api/model/v1/chat/completions"),
        ("openai-responses", "/api/model/v1/responses", "https://ai-gateway.scoheart.com/api/model/v1/responses"),
    ]
    for (protocolName, endpointPath, destination) in routes {
        let root = URL(filePath: "/private/tmp/remote-model-cross-contract-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        let store = GatewayWorkspaceStore(root: root)
        let endpoint = try ProviderEndpoint(baseURL: "https://ai-gateway.scoheart.com/api/model/v1",
                                            protocolName: protocolName, endpointPath: endpointPath)
        let vault = InMemoryProviderCredentialVault()
        let manager = ProviderManager(workspace: store, vault: vault)
        _ = try manager.create(id: "fixture-provider", name: "Synthetic Gateway", provider: "openai",
                               endpoint: endpoint, credential: "synthetic-cross-contract-secret")
        _ = try store.createAsset(category: .models, key: "fixture-profile",
                                  record: ["name": "Synthetic Luna", "provider_id": "fixture-provider",
                                           "model": "openai/gpt-6-luna", "protocol": protocolName])
        try pythonGatewayAssertion(root: root, expectedBound: false, protocolName: protocolName, destination: destination)
        _ = try store.bindRemoteModel(hostID: "freehand-local", profileID: "fixture-profile",
                                      model: "openai/gpt-6-luna", protocolName: protocolName)
        try pythonGatewayAssertion(root: root, expectedBound: true, protocolName: protocolName, destination: destination)
    }
}
