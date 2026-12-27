import Foundation
import Testing
@testable import GatewayMac
@testable import GatewayCore

@Test func registryModelProfilesKeepProviderIdentityInTheirSuggestedIDs() {
    #expect(gatewaySuggestedProfileID(providerID: "alpha", modelID: "same-model") == "alpha-same-model")
    #expect(gatewaySuggestedProfileID(providerID: "beta", modelID: "same-model") == "beta-same-model")
}

@Test func registryMCPPrefillAllowsCredentialFreeHTTPSOnly() throws {
    let clean = MCPRecipe(id: "docs::http", name: "docs", summary: "Docs", tags: [],
                          rawJSON: Data(#"{"server":{"remotes":[{"url":"https://docs.example/mcp"}]}}"#.utf8),
                          variables: [], source: "ai-registry")
    #expect(gatewaySafeRegistryMCPURL(clean) == "https://docs.example/mcp")
    let variables = MCPRecipe(id: "private::http", name: "private", summary: "Private", tags: [],
                              rawJSON: Data(#"{"server":{"remotes":[{"url":"https://docs.example/mcp","headers":{"Authorization":"${TOKEN}"}}]}}"#.utf8),
                              variables: [MCPVariableRequirement(name: "TOKEN", required: true, secret: true)], source: "ai-registry")
    #expect(gatewaySafeRegistryMCPURL(variables) == nil)
    let inlineHeader = MCPRecipe(id: "inline::http", name: "inline", summary: "Inline", tags: [],
                                 rawJSON: Data(#"{"server":{"remotes":[{"url":"https://docs.example/mcp","headers":{"Authorization":"literal-value"}}]}}"#.utf8),
                                 variables: [], source: "ai-registry")
    #expect(gatewaySafeRegistryMCPURL(inlineHeader) == nil)
}
