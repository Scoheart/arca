import Testing
@testable import GatewayMac

@Test func composerRequiresValidConnectionAndProviderInputs() {
    #expect(gatewayValidAssetID("office-sonnet"))
    #expect(!gatewayValidAssetID("../profile"))
    #expect(gatewayValidHTTPSEndpoint("https://mcp.example/v1"))
    #expect(!gatewayValidHTTPSEndpoint("ftp://mcp.example/v1"))
    #expect(!gatewayValidHTTPSEndpoint("https://user:secret@mcp.example/v1"))
    #expect(gatewaySafeCommandArguments("--mode\nserve"))
    #expect(!gatewaySafeCommandArguments("--api-key\nsk-test123456789012345"))
    #expect(gatewayValidModelDefinition(name: "Work", modelID: "sonnet", providerID: "provider-a", knownProviderIDs: ["provider-a"]))
    #expect(!gatewayValidModelDefinition(name: "Work", modelID: "sonnet", providerID: "", knownProviderIDs: ["provider-a"]))
}
