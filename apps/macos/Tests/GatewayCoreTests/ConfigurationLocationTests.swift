import Foundation
import Testing
@testable import GatewayCore

struct ConfigurationLocationTests {
    private func fixture(_ check: (WorkspaceReader) throws -> Void) throws {
        let home = URL(filePath: "/private/tmp/\(UUID().uuidString)")
        let resources = URL(filePath: #filePath).deletingLastPathComponent().appending(path: "../../../../packages/data").standardizedFileURL
        try FileManager.default.createDirectory(at: home.appending(path: "workspace"), withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: home) }
        try check(WorkspaceReader(home: home, data: home.appending(path: "workspace"), resources: resources))
    }

    @Test func piShowsAllLocationsWithoutModelsOrRemote() throws {
        try fixture { reader in
            let folder = reader.home.appending(path: ".pi/agent")
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try Data("not valid JSON".utf8).write(to: folder.appending(path: "models.json"))
            let rows = try reader.configurationLocations(agentID: "pi", environment: [:])
            let models = rows.filter { $0.category == .models }
            #expect(models.map(\.displayPath) == ["~/.pi/agent/models.json","~/.pi/agent/settings.json"])
            #expect(models.map(\.exists) == [true,false])
            #expect(rows.filter { $0.category == .mcp }.map(\.displayPath) == ["~/.pi/agent/mcp.json",".pi/mcp.json"])
            #expect(rows.first { $0.displayPath == ".pi/mcp.json" }?.url == nil)
            #expect(rows.filter { $0.category == .skills }.map(\.displayPath) == ["~/.pi/agent/skills","~/.agents/skills"])
            #expect(rows.contains { $0.displayPath == "~/.pi/agent/AGENTS.md" })
            #expect(try FileManager.default.contentsOfDirectory(atPath: folder.path) == ["models.json"])
        }
    }

    @Test func sharedFilesKeepTheirRolesAndOverridesAreScoped() throws {
        try fixture { reader in
            let settings = #"{"agent_config_paths":{"claude-code":{"skills_global_dir":"~/custom/skills"}}}"#
            try Data(settings.utf8).write(to: reader.data.appending(path: "settings.json"))
            let rows = try reader.configurationLocations(agentID: "claude-code", environment: [:])
            #expect(rows.first { $0.category == .skills }?.displayPath == "~/custom/skills")
            for kind in [AssetCategory.models, .hooks, .startup] {
                #expect(rows.contains { $0.category == kind && $0.displayPath == "~/.claude/settings.json" })
            }
            for kind in [AssetCategory.startup, .subagents] {
                #expect(rows.contains { $0.category == kind && $0.displayPath == "~/.claude/agents" })
            }
            #expect(try reader.configurationLocations(agentID: "undeclared", environment: [:]).isEmpty)
        }
    }
}

extension ConfigurationLocationTests {
    @Test func savedLocationsAndProjectPathsRemainDistinct() throws {
        try fixture { reader in
            let settings = #"{"agent_config_paths":{"pi":{"skills_alias_dirs":["~/extra","~/extra","~/../outside"],"instruction_paths":{"global":"~/guidance.md"},"model_paths":["~/custom.json"]}}}"#
            try Data(settings.utf8).write(to: reader.data.appending(path: "settings.json"))
            let rows = try reader.configurationLocations(agentID: "pi", environment: [:])
            #expect(rows.filter { $0.displayPath == "~/extra" }.count == 1)
            #expect(!rows.contains { $0.displayPath.contains("outside") })
            #expect(rows.contains { $0.displayPath == "~/guidance.md" && $0.role == "Saved path" })
            #expect(rows.contains { $0.displayPath == "~/custom.json" && $0.role == "Saved path" })
            #expect(rows.first?.displayPath == "~/.pi/agent/models.json")
        }
    }
}
