import Foundation
import Testing
@testable import GatewayCore

@Test func launcherPreviewResolvesDeclaredAppAndCliWithoutShellExpansion() throws {
    let root = URL(filePath: "/private/tmp/gateway-launcher-test-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    let apps = root.appending(path: "Applications")
    let bin = root.appending(path: "bin")
    let resources = root.appending(path: "resources")
    try FileManager.default.createDirectory(at: apps.appending(path: "Demo.app/Contents/MacOS"), withIntermediateDirectories: true)
    try FileManager.default.createDirectory(at: bin, withIntermediateDirectories: true)
    try FileManager.default.createDirectory(at: resources, withIntermediateDirectories: true)
    let executable = bin.appending(path: "demo-cli")
    try Data("#!/bin/sh\nexit 0\n".utf8).write(to: executable)
    try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: executable.path)
    let file = resources.appending(path: "agent-launchers.json")
    try Data(#"{"demo-app":{"kind":"app","candidates":["Demo"]},"demo-cli":{"kind":"cli","candidates":["demo-cli"],"args":["--safe", "two words; echo bad"]},"bad":{"kind":"cli","candidates":["/bin/sh"],"args":["-c", "echo unsafe"]}}"#.utf8).write(to: file)
    let catalog = try GatewayLauncherCatalog(resources: resources, applications: [apps], searchPaths: [bin])
    let app = try #require(try catalog.preview(agentID: "demo-app"))
    #expect(app.kind == .app)
    #expect(app.displayTarget == apps.appending(path: "Demo.app").path)
    let cli = try #require(try catalog.preview(agentID: "demo-cli"))
    #expect(cli.arguments == ["--safe", "two words; echo bad"])
    #expect(throws: AgentLauncherError.unsafeDeclaration) { _ = try catalog.preview(agentID: "bad") }
}

@Test func launcherRunsOnlyAfterExplicitExecutorCallAndUsesArgumentArray() throws {
    let root = URL(filePath: "/private/tmp/gateway-launcher-run-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    let bin = root.appending(path: "bin")
    let resources = root.appending(path: "resources")
    try FileManager.default.createDirectory(at: bin, withIntermediateDirectories: true)
    try FileManager.default.createDirectory(at: resources, withIntermediateDirectories: true)
    let executable = bin.appending(path: "demo-cli")
    try Data("#!/bin/sh\nexit 0\n".utf8).write(to: executable)
    try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: executable.path)
    try Data(#"{"demo-cli":{"kind":"cli","candidates":["demo-cli"],"args":["; echo injected"]}}"#.utf8).write(to: resources.appending(path: "agent-launchers.json"))
    let catalog = try GatewayLauncherCatalog(resources: resources, applications: [], searchPaths: [bin])
    let executor = RecordingAgentLauncherExecutor()
    let plan = try #require(try catalog.preview(agentID: "demo-cli"))
    #expect(executor.launches.isEmpty)
    try executor.launch(plan)
    #expect(executor.launches.count == 1)
    #expect(executor.launches[0].arguments == ["; echo injected"])
}

@Test func terminalPreviewQuotesExecutableAndArgumentsWithoutExecutingShellText() throws {
    let plan = AgentLaunchPlan(agentID: "safe", kind: .cli, executable: URL(filePath: "/tmp/agent name"),
                               arguments: ["two words; echo injected", "apostrophe'argument"])
    let script = String(decoding: try AgentLauncherCommand.terminalScript(for: plan), as: UTF8.self)
    #expect(script == "#!/bin/sh\nexec '/tmp/agent name' 'two words; echo injected' 'apostrophe'\\''argument'\n")
}
