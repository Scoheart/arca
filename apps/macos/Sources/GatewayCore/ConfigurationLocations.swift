import Foundation

public struct ConfigurationLocation: Identifiable, Sendable {
    public let category: AssetCategory?
    public let role: String
    public let displayPath: String
    public let url: URL?
    public let exists: Bool
    public var isPlugin: Bool { role == "Plugins" }
    public var id: String { (category?.rawValue ?? (isPlugin ? "plugins" : "instructions")) + "|" + displayPath }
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
        let models = agent.object("models")
        for template in models["paths"] as? [String] ?? [] {
            guard path(template) != nil else { continue }
            var file = template
            if models.string("root_env") == "DSH_HOME", let root = models.string("root"),
               template.hasPrefix(root + "/"), let override = environment["DSH_HOME"],
               override.hasPrefix("/") || override.hasPrefix("~/") {
                file = override + template.dropFirst(root.count)
            }
            add(.models, "Model configuration", file)
        }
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
        for file in agent.object("plugins")["paths"] as? [String] ?? [] where path(file) != nil {
            add(nil, "Plugins", file)
        }
        let instructions = GatewayInstructionsStore(home: home, resources: resources, environment: environment)
        for file in (try? instructions.declaredLocations(agentID: agentID)) ?? [] {
            add(nil, "Candidate", file.path)
        }
        for file in overrides.object("instruction_paths").values.compactMap({ $0 as? String }).sorted() {
            add(nil, "Saved path", file)
        }
        return result
    }
}
