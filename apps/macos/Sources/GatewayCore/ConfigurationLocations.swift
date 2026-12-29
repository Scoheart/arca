import Foundation

public struct ConfigurationLocation: Identifiable, Sendable {
    public let category: AssetCategory?
    public let role: String
    public let displayPath: String
    public let url: URL?
    public let exists: Bool
    public var id: String { (category?.rawValue ?? "instructions") + "|" + displayPath }
    public var copyPath: String { url?.path ?? displayPath }
}

extension WorkspaceReader {
    public func configurationLocations(agentID: String, environment: [String: String] = ProcessInfo.processInfo.environment) throws -> [ConfigurationLocation] {
        let catalog = try json(resources.appending(path: "agents.json"), required: true)
        let agent = catalog.object(agentID)
        let settings = try json(data.appending(path: "settings.json"))
        let overrides = settings.object("agent_config_paths").object(agentID)
        var result: [ConfigurationLocation] = []
        var seen = Set<String>()
        func add(_ category: AssetCategory?, _ role: String, _ raw: String?, project: Bool = false) {
            guard let raw, !raw.isEmpty, !raw.split(separator: "/").contains(".."),
                  !raw.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains) else { return }
            let url: URL?
            if project {
                guard !raw.hasPrefix("/"), !raw.hasPrefix("~") else { return }
                url = nil
            } else if raw.hasPrefix("/") {
                url = URL(filePath: raw)
            } else {
                guard let resolved = path(raw) else { return }
                url = resolved
            }
            let label: String
            if let url, let base = [home.path, home.standardizedFileURL.path].first(where: { url.path.hasPrefix($0 + "/") }) {
                label = "~" + url.path.dropFirst(base.count)
            }
            else { label = raw }
            let row = ConfigurationLocation(category: category, role: role, displayPath: label, url: url,
                                            exists: url.map { FileManager.default.fileExists(atPath: $0.path) } ?? false)
            if seen.insert(row.id).inserted { result.append(row) }
        }
        for file in modelLocations(agentID, environment) { add(.models, "Model configuration", file) }
        for file in overrides["model_paths"] as? [String] ?? [] { add(.models, "Saved path", file) }
        add(.mcp, "User", agent.string("global"))
        add(.mcp, "Project relative", agent.string("project"), project: true)
        let skills = agent.object("skills")
        let custom = overrides.string("skills_global_dir").flatMap { path($0) == nil ? nil : $0 }
        add(.skills, custom == nil ? "User" : "Custom", custom ?? skills.string("global_dir"))
        for alias in skills.array("aliases") { add(.skills, "Shared", alias.string("global_dir")) }
        for file in overrides["skills_alias_dirs"] as? [String] ?? [] { add(.skills, "Saved path", file) }
        add(.subagents, "Definitions", agent.object("subagents").string("global_dir"))
        add(.hooks, "Events", agent.object("hooks").string("config_file"))
        let startup = agent.object("startup_agents")
        add(.startup, "Definitions", startup.string("global_dir"))
        add(.startup, "Default selection", startup.string("config_file"))
        let instructions = GatewayInstructionsStore(home: home, resources: resources, environment: environment)
        for file in (try? instructions.declaredLocations(agentID: agentID)) ?? [] {
            add(nil, "Candidate", file.path)
        }
        for file in overrides.object("instruction_paths").values.compactMap({ $0 as? String }).sorted() {
            add(nil, "Saved path", file)
        }
        return result
    }

    // Native model locations are independent of MCP configuration and do not grant write access.
    private func modelLocations(_ id: String, _ environment: [String: String]) -> [String] {
        switch id {
        case "pi": return ["~/.pi/agent/models.json", "~/.pi/agent/settings.json"]
        case "claude-code": return ["~/.claude/settings.json"]
        case "claude-desktop":
            return ["~/Library/Application Support/Claude/claude_desktop_config.json",
                    "~/Library/Application Support/Claude-3p/claude_desktop_config.json",
                    "~/Library/Application Support/Claude-3p/configLibrary/_meta.json",
                    "~/Library/Application Support/Claude-3p/configLibrary/6d757800-0000-4000-8000-000000000001.json"]
        case "codex", "codex-ide", "codex-desktop": return ["~/.codex/config.toml"]
        case "grok-build": return ["~/.grok/config.toml"]
        case "opencode", "opencode-desktop": return ["~/.config/opencode/opencode.json"]
        case "kilo-code": return ["~/.config/kilo/kilo.jsonc"]
        case "kilo-desktop": return ["~/Library/Application Support/Kilo Desktop/plugins/kilo-server/runtime/config/kilo/kilo.jsonc"]
        case "qwen-code": return ["~/.qwen/settings.json"]
        case "qoder-desktop", "qoder-cli": return ["~/.qoder/settings.json"]
        case "zcode": return ["~/.zcode/v2/config.json"]
        case "crush": return ["~/.config/crush/crush.json"]
        case "mistral-vibe": return ["~/.vibe/config.toml"]
        case "hermes": return ["~/.hermes/config.yaml"]
        case "factory-droid": return ["~/.factory/settings.json"]
        case "goose": return ["~/Library/Application Support/Block/goose/config/config.yaml"]
        case "minimax-code": return ["~/.mavis/config.yaml"]
        case "kimi-code", "kimi-code-desktop": return ["~/.kimi-code/config.toml"]
        case "deepseek-harness", "deepseek-harness-desktop":
            let profile = id == "deepseek-harness" ? "web" : "desktop"
            let base = environment["DSH_HOME"].flatMap { $0.hasPrefix("/") || $0.hasPrefix("~/") ? $0 : nil } ?? "~/.dsh"
            return [base + "/profiles/" + profile + "/cordis.patch.yml"]
        default: return []
        }
    }
}
