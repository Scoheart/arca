import Foundation
import Testing
@testable import GatewayCore

@Test func manualSkillProjectionCanUnlinkOldTargetAfterDesiredAssignmentIsRemoved() throws {
    let root = URL(filePath: "/private/tmp/gateway-projection-test-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    let home = root.appending(path: "home")
    let workspace = root.appending(path: "workspace")
    let resources = root.appending(path: "resources")
    try FileManager.default.createDirectory(at: resources, withIntermediateDirectories: true)
    try Data(#"{"sample":{"name":"Sample","skills":{"target_id":"sample-skills","global_dir":"~/.sample/skills"}}}"#.utf8).write(to: resources.appending(path: "agents.json"))
    let skill = workspace.appending(path: "assets/skills/items/review")
    try FileManager.default.createDirectory(at: skill, withIntermediateDirectories: true)
    try Data("# Review\n".utf8).write(to: skill.appending(path: "SKILL.md"))
    try Data(#"{"skills":{"review":{"name":"Review"}}}"#.utf8).write(to: workspace.appending(path: "assets/skills/catalog.json"))
    try Data(#"{"skill_assignments":{"review":["sample-skills"]}}"#.utf8).write(to: workspace.appending(path: "settings.json"))
    let target = home.appending(path: ".sample/skills/review")
    let store = GatewayWorkspaceStore(root: workspace, resources: resources, home: home)
    let unlinkOutcomes = try store.projectNativeTarget(agentID: "sample", capability: .skills)
    #expect(unlinkOutcomes.map(\.disposition) == [.applied], "\(unlinkOutcomes)")
    #expect(FileManager.default.fileExists(atPath: target.path))
    #expect(try store.setAssignment(assetID: "skills:review", agentID: "sample", assigned: false).disposition == .pending)
    let removed = try store.projectNativeTarget(agentID: "sample", capability: .skills)
    #expect(removed.map(\.disposition) == [.applied], "\(removed)")
    #expect(!FileManager.default.fileExists(atPath: target.path))
    #expect(try store.projectNativeTarget(agentID: "sample", capability: .skills).map(\.disposition) == [.noOp])
}

@Test func unsupportedNativeProjectionKeepsCentralDesiredStateAndReportsUnsupported() throws {
    let root = URL(filePath: "/private/tmp/gateway-projection-unsupported-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    let resources = root.appending(path: "resources")
    let workspace = root.appending(path: "workspace")
    try FileManager.default.createDirectory(at: resources, withIntermediateDirectories: true)
    try FileManager.default.createDirectory(at: workspace.appending(path: "assets/models"), withIntermediateDirectories: true)
    try Data(#"{"sample":{"name":"Sample"}}"#.utf8).write(to: resources.appending(path: "agents.json"))
    try Data(#"{"providers":{"p":{"name":"P"}},"profiles":{"m":{"name":"Model","provider_id":"p"}}}"#.utf8).write(to: workspace.appending(path: "assets/models/registry.json"))
    try Data(#"{"model_assignments":{"sample":"m"},"model_consumptions":{"sample":{"m":{"enabled":true}}}}"#.utf8).write(to: workspace.appending(path: "settings.json"))
    let store = GatewayWorkspaceStore(root: workspace, resources: resources)
    let outcomes = try store.projectNativeTarget(agentID: "sample", capability: .models)
    #expect(outcomes.map(\.disposition) == [.unsupported])
    let settings = try store.currentJSON("settings.json")
    #expect((settings["model_assignments"] as? [String: String])?["sample"] == "m")
}
