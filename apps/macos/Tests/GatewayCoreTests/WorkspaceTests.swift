import Foundation
import Testing
@testable import GatewayCore

struct Fixture {
    let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    var home: URL { root.appending(path: "home") }
    var data: URL { home.appending(path: ".agent-gateway/workspace") }
    var loader: WorkspaceReader { WorkspaceReader(home: home, data: data, resources: root) }
    func write(_ body: String, _ path: String) throws {
        let file = root.appending(path: path)
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data(body.utf8).write(to: file)
    }
    func prepare() throws {
        try write(#"{"claude-code":{"name":"Claude Code","category":"cli","subagents":{},"hooks":{},"startup_agents":{},"skills":{"target_id":"cc"}},"opencode":{"name":"OpenCode","category":"cli","startup_agents":{}}}"#, "agents.json")
        try write("{}", "agent-catalog.json")
        try write(#"{"claude-code":"claude"}"#, "aliases.json")
        try write("", "agents/claude.svg")
        try write("", "agents/opencode.png")
        try write(#"{"ui":{"pinned_agents":["opencode"]},"mcp_consumptions":{"opencode":{"github::http":{"enabled":false}}},"skill_assignments":{"review":["cc"]},"model_assignments":{"claude-code":"p"}}"#, "home/.agent-gateway/workspace/settings.json")
        try write(#"{"profiles":{"p":{"name":"Sonnet"}}}"#, "home/.agent-gateway/workspace/assets/models/registry.json")
        try write(#"{"skills":{"review":{"description":"Check a diff"}}}"#, "home/.agent-gateway/workspace/assets/skills/catalog.json")
    }
    func clean() { try? FileManager.default.removeItem(at: root) }
}

@Test func workspaceReadsOnlyPresentationData() throws {
    let fixture = Fixture()
    defer { fixture.clean() }
    try fixture.prepare()
    let workspace = try fixture.loader.read()
    #expect(workspace.agents.map(\.id) == ["opencode", "claude-code"])
    let claude = try #require(workspace.agents.last)
    #expect(claude.categories == [.models, .mcp, .skills, .subagents, .hooks, .startup])
    #expect(workspace.agents[0].categories == [.models, .mcp, .skills, .startup])
    #expect(workspace.links(for: "claude-code", in: .models).first?.title == "Sonnet")
    #expect(workspace.links(for: "opencode", in: .mcp).first?.enabled == false)
    #expect(workspace.links(for: "claude-code", in: .skills).count == 1)
    #expect(workspace.links(for: "opencode", in: .skills).isEmpty)
    #expect(workspace.search("claude cli").map(\.id) == ["claude-code"])
    #expect(!String(decoding: try JSONEncoder().encode(workspace), as: UTF8.self).contains("test-omit-me"))
}

@Test func corruptedSettingsFailClosed() throws {
    let fixture = Fixture()
    defer { fixture.clean() }
    try fixture.prepare()
    try fixture.write("{", "home/.agent-gateway/workspace/settings.json")
    #expect(throws: (any Error).self) { try fixture.loader.read() }
}

@Test func nativeGeometryKeepsSlotsAndLabelsInBounds() {
    for width: Double in [900, 1200, 1600] {
        for count in 3...6 {
            let hand = HandLayout(width: width, height: 510, progress: 1)
            #expect(hand.cardWidth / hand.cardHeight > 1.63)
            #expect(hand.joint + hand.drop + 100 < 510)
            for index in 0..<count {
                let end = hand.node(index, count: count)
                let mirror = hand.node(count-1-index, count: count)
                #expect(abs(end.x + mirror.x) < 0.01)
                #expect(abs(end.x) + 69 < width/2)
            }
        }
    }
}

@Test func registryRecipesAndAliases() throws {
    let fixture = Fixture()
    defer { fixture.clean() }
    try fixture.prepare()
    try fixture.write(#"{"servers":[{"server":{"title":"Example","name":"org/eg"},"_meta":{"com.scoheart/catalog":{"arca":{"remote":0}}}},{"server":{"name":"skip","title":"Unlisted"},"_meta":{"com.scoheart/catalog":{}}}]}"#, "servers.json")
    let result = try fixture.loader.read()
    #expect(result.assets.filter { $0.key == "Example::http" }.count == 1)
    #expect(result.assets.allSatisfy { $0.title != "Unlisted" })
}

@Test func mcpSourceCachesDeduplicateAcrossEnumTransportShapes() throws {
    let fixture = Fixture()
    defer { fixture.clean() }
    try fixture.prepare()
    try fixture.write(#"[{"name":"shared","config":{"http":{"url":"https://example.test/mcp"}}},{"name":"local","config":{"stdio":{"command":"server"}}}]"#, "home/.agent-gateway/workspace/assets/mcps/sources/one.json")
    try fixture.write(#"[{"name":"shared","config":{"http":{"url":"https://other.test/mcp"}}},{"name":"local","config":{"stdio":{"command":"different"}}}]"#, "home/.agent-gateway/workspace/assets/mcps/sources/two.json")
    let workspace = try fixture.loader.read()
    let sources = workspace.assets.filter { ["shared::http", "local::stdio"].contains($0.key) }
    #expect(sources.count == 2)
    #expect(sources.allSatisfy { $0.source == .catalog })
}

@Test func managedAndExternalConnectionsAreSeparate() throws {
    let fixture = Fixture()
    defer { fixture.clean() }
    try fixture.prepare()
    try fixture.write(#"{"opencode":{"name":"OpenCode","global":"~/open.json","format":"json","key":"mcp"}}"#, "agents.json")
    try fixture.write(#"{"mcp":{"github":{"url":"https://example.org","enabled":true},"external":{"command":["example"]}}}"#, "home/open.json")
    let state = try fixture.loader.read()
    #expect(state.label(.mcp, agent:"opencode") == "External change")
    #expect(state.links(for:"opencode",in:.mcp).count == 2)
}
