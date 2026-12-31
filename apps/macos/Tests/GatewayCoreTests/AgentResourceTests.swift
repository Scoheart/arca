import Foundation
import Testing
@testable import GatewayCore

@Test func agentResourceDestinations() throws {
    let directory = try #require(GatewayDirectory.packaged)
    let desktop = try #require(directory.links["windsurf"])
    #expect(desktop.website.absoluteString == "https://devin.ai/")
    #expect(desktop.access.url.absoluteString == "https://devin.ai/download")
    #expect(desktop.github == nil)
    #expect(desktop.guide(for: "mcp")?.absoluteString == "https://docs.devin.ai/desktop/cascade/mcp")
    #expect(desktop.guide(for: "hooks") == nil)
    #expect(directory.links["devin"]?.github?.absoluteString == "https://github.com/CognitionAI/devin-cli")
    #expect(directory.links["unknown"] == nil)
    for value in ["file:///etc/hosts", "http://example.org", "https://example.org@localhost", "https://127.0.0.1", "https://host.local", "https://example.org/?key=abc"] {
        #expect(!AgentResources.isPublic(value))
    }
}
