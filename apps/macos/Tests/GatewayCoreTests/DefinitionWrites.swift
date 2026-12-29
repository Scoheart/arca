import Foundation
import Testing
@testable import GatewayCore

struct DefinitionWrites {
    func isolated(_ body: (GatewayWorkspaceStore, URL) throws -> Void) throws {
        let root = URL(filePath: "/private/tmp").appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let resources = root.appending(path: "resources")
        try FileManager.default.createDirectory(at: resources.appending(path: "agents"), withIntermediateDirectories: true)
        let source = URL(filePath: #filePath).deletingLastPathComponent().appending(path: "../../../../packages/data/agents.json").standardizedFileURL
        let bytes = try Data(contentsOf: source)
        try bytes.write(to: resources.appending(path: "agents.json"))
        let catalog = try #require(JSONSerialization.jsonObject(with: bytes) as? [String: Object])
        for (id, item) in catalog where ["hooks","startup_agents","subagents"].contains(where: { item[$0] != nil }) {
            try Data().write(to: resources.appending(path: "agents/\(id).png"))
        }
        try body(GatewayWorkspaceStore(root: root.appending(path: "workspace"), resources: resources, home: root), root)
    }

    @Test func formatsAndOwnership() throws {
        try isolated { store, root in
            for (agent,kind,path,field) in [
                ("antigravity",AssetCategory.subagents,".gemini/config/subagents/review.json","SystemPrompt"),
                ("claude-code",.subagents,".claude/agents/review.md","name:"),
                ("claude-code",.startup,".claude/agents/review.md","description:"),
                ("opencode",.startup,".config/opencode/agents/review.md","mode: primary"),
                ("mistral-vibe",.startup,".vibe/agents/review.toml","system_prompt =")
            ] {
                let file = root.appending(path: path)
                let id = kind.rawValue + ":review"
                if try store.read().assets.contains(where: { $0.id == id }) {
                    _ = try store.setAssignment(assetID: id, agentID: agent, assigned: true)
                } else {
                    _ = try store.addToAgent(agent, category: kind, key: "review", record: ["instructions":"Check \"quotes\"\nnext"])
                }
                #expect(try store.projectNativeTarget(agentID: agent, capability: kind).first?.disposition == .applied)
                let result = try String(contentsOf: file, encoding: .utf8)
                #expect(result.contains(field) && result.contains("Check"))
                #expect(try store.read().links(for: agent, in: kind).contains { $0.asset.key == "review" && !$0.pending && !$0.asset.changed.contains(agent) })
                #expect(try store.projectNativeTarget(agentID: agent, capability: kind).first?.disposition == .noOp)
                _ = try store.setAssignment(assetID: id, agentID: agent, assigned: false)
                _ = try store.projectNativeTarget(agentID: agent, capability: kind)
                #expect(!FileManager.default.fileExists(atPath: file.path))
            }
        }
    }

    @Test func hooksMergeAndRemove() throws {
        try isolated { store, root in
            for (agent,path) in [("codex",".codex/hooks.json"),("claude-code",".claude/settings.json")] {
                let file = root.appending(path: path)
                try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
                let before = #"{"agent" : "keep","hooks":{"Stop":[{"hooks":[{"type":"command","command":"existing"}]}]}}"#
                try Data(before.utf8).write(to: file)
                let name = "audit-" + agent
                _ = try store.addToAgent(agent, category: .hooks, key: name, record: ["event":"Stop","command":"touch " + root.path + "/ran"])
                #expect(try store.projectNativeTarget(agentID: agent, capability: .hooks).first?.disposition == .applied)
                #expect(try store.projectNativeTarget(agentID: agent, capability: .hooks).first?.disposition == .noOp)
                let content = try String(contentsOf: file, encoding: .utf8)
                #expect(content.contains(#""agent" : "keep""#) && content.contains("existing") && content.contains("touch"))
                #expect(!FileManager.default.fileExists(atPath: root.appending(path: "ran").path))
                #expect(try store.read().links(for: agent, in: .hooks).contains { $0.asset.key == name && !$0.pending })
                _ = try store.setAssignment(assetID: "hooks:" + name, agentID: agent, assigned: false)
                _ = try store.projectNativeTarget(agentID: agent, capability: .hooks)
                let after = try String(contentsOf: file, encoding: .utf8)
                #expect(after.contains("existing") && !after.contains("touch"))
            }
        }
    }
}

extension DefinitionWrites {
    @Test func sharedHooksAndStaleReview() throws {
        try isolated { store, root in
            let file = root.appending(path: ".codex/hooks.json")
            _ = try store.addToAgent("codex", category: .hooks, key: "demo", record: ["event":"Stop","command":"one"])
            let plan = try store.reviewDefinitions(agentID: "codex", category: .hooks)
            #expect(plan.sharedWith.contains("codex-desktop"))
            #expect(plan.changes.first?.contains("one") == true)
            #expect(!FileManager.default.fileExists(atPath: file.path))
            _ = try store.setAssignment(assetID: "hooks:demo", agentID: "codex-desktop", assigned: true)
            try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data("{\"keep\":true}\n".utf8).write(to: file)
            #expect(throws: WorkspaceError.stale) { try store.applyDefinitions(plan) }
            _ = try store.projectNativeTarget(agentID: "codex", capability: .hooks)
            _ = try store.setAssignment(assetID: "hooks:demo", agentID: "codex", assigned: false)
            #expect(try store.projectNativeTarget(agentID: "codex", capability: .hooks).first?.disposition == .noOp)
            let edited = try String(contentsOf: file, encoding: .utf8).replacingOccurrences(of: "one", with: "two")
            try Data(edited.utf8).write(to: file)
            _ = try store.setAssignment(assetID: "hooks:demo", agentID: "codex-desktop", assigned: false)
            #expect(throws: (any Error).self) { try store.projectNativeTarget(agentID: "codex-desktop", capability: .hooks) }
            #expect(try Data(contentsOf: file) == Data(edited.utf8))
        }
    }

    @Test func protectOutsideFilesAndRollback() throws {
        try isolated { store, root in
            let file = root.appending(path: ".claude/agents/demo.md")
            let manager = FileManager.default
            _ = try store.addToAgent("claude-code", category: .startup, key: "demo", record: ["instructions":"Test"])
            try manager.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            try manager.createSymbolicLink(at: file, withDestinationURL: root.appending(path: "outside"))
            #expect(throws: (any Error).self) { try store.projectNativeTarget(agentID: "claude-code", capability: .startup) }
            try manager.removeItem(at: file)
            try Data("external".utf8).write(to: file)
            #expect(throws: (any Error).self) { try store.projectNativeTarget(agentID: "claude-code", capability: .startup) }
            #expect(try String(contentsOf: file, encoding: .utf8) == "external")
            try manager.removeItem(at: file)
            let ledger = store.root.appending(path: "native-projections.json")
            try Data(#"{"records":[]}"#.utf8).write(to: ledger)
            let backup = store.root.appending(path: "backups/native-projections.json.\(try store.revision(of: "native-projections.json")).json")
            try manager.createDirectory(at: backup.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data("conflict".utf8).write(to: backup)
            #expect(throws: (any Error).self) { try store.projectNativeTarget(agentID: "claude-code", capability: .startup) }
            #expect(!manager.fileExists(atPath: file.path))
        }
    }

    @Test func malformedHooksAreNeverReplaced() throws {
        try isolated { store, root in
            let file = root.appending(path: ".claude/settings.json")
            _ = try store.addToAgent("claude-code", category: .hooks, key: "demo", record: ["event":"Stop","command":"one"])
            try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            for text in [#"{"hooks":{},"hooks":{}}"#, #"{"hooks":{"Stop":"invalid"}}"#, "{"] {
                try Data(text.utf8).write(to: file)
                #expect(throws: (any Error).self) { try store.projectNativeTarget(agentID: "claude-code", capability: .hooks) }
                #expect(try Data(contentsOf: file) == Data(text.utf8))
            }
        }
    }
}

extension DefinitionWrites {
    @Test func everyShippedTarget() throws {
        let targets: [(AssetCategory, [String], String)] = [
            (.hooks, ["claude-code"], ".claude/settings.json"),
            (.hooks, ["codex", "codex-desktop", "codex-ide"], ".codex/hooks.json"),
            (.subagents, ["antigravity"], ".gemini/config/subagents/sample.json"),
            (.subagents, ["claude-code"], ".claude/agents/sample.md"),
            (.startup, ["claude-code"], ".claude/agents/sample.md"),
            (.startup, ["codebuddy-code"], ".codebuddy/agents/sample.md"),
            (.startup, ["cortex-code"], ".snowflake/cortex/agents/sample.md"),
            (.startup, ["grok-build"], ".grok/agents/sample.md"),
            (.startup, ["junie-cli"], ".junie/agents/sample.md"),
            (.startup, ["kilo-code","kilo-desktop","kilo-vscode"], ".config/kilo/agents/sample.md"),
            (.startup, ["kimi-code","kimi-code-desktop"], ".kimi-code/agents/sample.md"),
            (.startup, ["mistral-vibe"], ".vibe/agents/sample.toml"),
            (.startup, ["opencode","opencode-desktop"], ".config/opencode/agents/sample.md")
        ]
        for (kind, agents, path) in targets {
            for agent in agents {
                try isolated { store, root in
                    let payload = kind == .hooks ? ["event":"Stop","command":"echo example"] : ["instructions":"Review"]
                    _ = try store.addToAgent(agent, category: kind, key: "sample", record: payload)
                    let plan = try store.reviewDefinitions(agentID: agent, category: kind)
                    #expect(plan.sharedWith == agents.filter { $0 != agent }.sorted())
                    #expect(try store.applyDefinitions(plan).first?.disposition == .applied)
                    #expect(FileManager.default.fileExists(atPath: root.appending(path: path).path))
                    #expect(try store.read().links(for: agent, in: kind).contains { $0.asset.key == "sample" && !$0.pending })
                    #expect(try store.reviewDefinitions(agentID: agent, category: kind).changes.isEmpty)
                }
            }
        }
    }

    @Test func editedHookReportsDrift() throws {
        try isolated { store, root in
            _ = try store.addToAgent("codex", category: .hooks, key: "sample", record: ["event":"Stop","command":"one"])
            _ = try store.projectNativeTarget(agentID: "codex", capability: .hooks)
            let file = root.appending(path: ".codex/hooks.json")
            let edited = try String(contentsOf: file, encoding: .utf8).replacingOccurrences(of: "one", with: "two")
            try Data(edited.utf8).write(to: file)
            let snapshot = try store.read()
            #expect(snapshot.assets.first { $0.id == "hooks:sample" }?.changed.contains("codex") == true)
            #expect(throws: (any Error).self) { try store.projectNativeTarget(agentID: "codex", capability: .hooks) }
        }
    }
}
