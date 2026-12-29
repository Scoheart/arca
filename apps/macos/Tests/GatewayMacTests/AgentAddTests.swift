import Foundation
import Testing
@testable import GatewayCore
@testable import GatewayMac

@Test func addActionsStayInAgentDetail() throws {
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().appending(path: "Sources/GatewayMac/Views")
    let detail = try String(contentsOf: root.appending(path: "AgentDetail.swift"), encoding: .utf8)
    #expect(!detail.contains("browseCategory()"))
    #expect(!detail.contains("store.route = .library"))
    #expect(detail.contains("AssetComposerSheet("))
    #expect(AssetCategory.allCases.map(\.addTitle) == [
        "Add Model", "Add MCP Server", "Add Skill", "Add Subagent", "Add Hook", "Add Startup Agent"
    ])
}

@Test func createAndAssignKeepsEachCategoryOnItsAgent() throws {
    let root = URL(filePath: "/private/tmp").appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let resources = root.appending(path: "resources")
    let folder = resources.appending(path: "agents")
    let skill = root.appending(path: "sample")
    for url in [folder, skill] { try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true) }
    try Data("# Sample".utf8).write(to: skill.appending(path: "SKILL.md"))
    let agent = #"{"name":"Demo","skills":{"target_id":"demo"},"subagents":{},"hooks":{},"startup_agents":{}}"#
    try Data("{\"a\":\(agent),\"b\":{\"name\":\"Other\"}}".utf8).write(to: resources.appending(path: "agents.json"))
    for id in ["a", "b"] { try Data().write(to: folder.appending(path: id + ".png")) }
    let store = GatewayWorkspaceStore(root: root.appending(path: "workspace"), resources: resources, home: root)
    _ = try store.createProvider(id: "provider", name: "Provider")
    for category in AssetCategory.allCases {
        let key = category == .mcp ? "sample::stdio" : "sample"
        let record: [String: Any]
        switch category {
        case .models: record = ["name":"Sample", "provider_id":"provider", "model":"test"]
        case .mcp: record = ["name":"sample", "config":["command":"test"]]
        case .hooks: record = ["event":"Stop", "command":"echo sample"]
        default: record = ["instructions":"Summarize the input."]
        }
        let result = try store.addToAgent("a", category: category, key: key, record: record,
                                          skillFolder: category == .skills ? skill : nil)
        #expect(result.disposition == .pending)
        let snapshot = try store.read()
        let link = try #require(snapshot.links(for: "a", in: category).first)
        #expect(link.asset.key == key && link.pending)
        #expect(snapshot.links(for: "b", in: category).isEmpty)
        #expect(throws: (any Error).self) {
            try store.addToAgent("a", category: category, key: key, record: record, skillFolder: category == .skills ? skill : nil)
        }
        _ = try store.setAssignment(assetID: link.id, agentID: "a", assigned: false)
        let refreshed = try store.read()
        #expect(refreshed.links(for: "a", in: category).isEmpty)
        _ = try store.setAssignment(assetID: link.id, agentID: "a", assigned: true)
        #expect(try store.read().links(for: "a", in: category).count == 1)
    }
    let existing = store.root.appending(path: "assets/hooks/reserved.json")
    try Data("{}".utf8).write(to: existing)
    #expect(throws: (any Error).self) {
        try store.addToAgent("a", category: .hooks, key: "reserved", record: ["event":"Stop", "command":"true"])
    }
    #expect(try Data(contentsOf: existing) == Data("{}".utf8))
    for bad in ["../escape", ".hidden", ""] {
        #expect(throws: (any Error).self) {
            try store.addToAgent("a", category: .subagents, key: bad, record: ["instructions":"test"])
        }
    }
    #expect(throws: (any Error).self) {
        try store.addToAgent("b", category: .hooks, key: "invalid", record: ["event":"Stop", "command":"true"])
    }
}

@Test func catalogOnlyAgentsCanKeepLocalAssignmentsWithoutNativeSkillWrites() throws {
    let root = URL(filePath: "/private/tmp").appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let resources = root.appending(path: "resources")
    let marks = resources.appending(path: "agents")
    let folder = root.appending(path: "review")
    for dir in [marks, folder] { try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true) }
    try Data("# Review".utf8).write(to: folder.appending(path: "SKILL.md"))
    try Data("{}".utf8).write(to: resources.appending(path: "agents.json"))
    try Data(#"{"sample":{"name":"Sample"}}"#.utf8).write(to: resources.appending(path: "agent-catalog.json"))
    try Data().write(to: marks.appending(path: "sample.png"))
    let store = GatewayWorkspaceStore(root: root.appending(path: "workspace"), resources: resources, home: root)
    _ = try store.addToAgent("sample", category: .mcp, key: "demo::stdio", record: ["name":"demo","config":["command":"demo"]])
    _ = try store.addToAgent("sample", category: .skills, key: "review", record: [:], skillFolder: folder)
    let snapshot = try store.read()
    #expect(snapshot.links(for: "sample", in: .skills).first?.pending == true)
    #expect(snapshot.links(for: "sample", in: .mcp).count == 1)
    #expect(try store.projectNativeTarget(agentID: "sample", capability: .skills).first?.disposition == .unsupported)
    _ = try store.setAssignment(assetID: "skills:review", agentID: "sample", assigned: false)
    #expect(try store.read().links(for: "sample", in: .skills).isEmpty)
}
