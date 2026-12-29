import Foundation
import CryptoKit

typealias Object = [String: Any]
extension Dictionary where Key == String, Value == Any {
    func object(_ key: String) -> Object { self[key] as? Object ?? [:] }
    func string(_ key: String) -> String? { self[key] as? String }
    func array(_ key: String) -> [Object] { self[key] as? [Object] ?? [] }
}

public enum WorkspaceError: LocalizedError, Equatable {
    case damaged(String), unavailable, stale
    public var errorDescription: String? {
        switch self {
        case .damaged(let file): "Cannot read \(file). The original file has not been changed."
        case .unavailable: "This setting cannot be safely updated here."
        case .stale: "The file changed. Refresh and review the new value."
        }
    }
}

public struct WorkspaceReader: Sendable {
    public let home, data, resources: URL
    public init(home: URL, data: URL, resources: URL) {
        self.home = home
        self.data = data
        self.resources = resources
    }

    public static func local() -> WorkspaceReader {
        let env = ProcessInfo.processInfo.environment
        let home = env["HOME"].map { URL(filePath: $0) } ?? FileManager.default.homeDirectoryForCurrentUser
        let data = GatewayWorkspaceStore.defaultRoot(home: home, environment: env)
        let root = Bundle.main.executableURL!.deletingLastPathComponent().deletingLastPathComponent()
        return WorkspaceReader(home: home, data: data, resources: root.appending(path: "Resources"))
    }

    func json(_ file: URL, required: Bool = false) throws -> Object {
        if !required && !FileManager.default.fileExists(atPath: file.path) { return [:] }
        guard let size = try? file.resourceValues(forKeys: [.fileSizeKey]).fileSize, size < 32_000_000,
              let bytes = try? Data(contentsOf: file),
              let object = try? JSONSerialization.jsonObject(with: bytes) as? Object
        else { throw WorkspaceError.damaged(file.lastPathComponent) }
        return object
    }

    func path(_ raw: String?) -> URL? {
        guard let raw, raw.hasPrefix("~/"), !raw.split(separator: "/").contains("..") else { return nil }
        return home.appending(path: String(raw.dropFirst(2)))
    }

    public func read() throws -> Workspace {
        var workspace = Workspace()
        let settings = try json(data.appending(path: "settings.json"))
        let aliases = try json(resources.appending(path: "aliases.json"))
        let surfaces = try json(resources.appending(path: "surfaces.json"))
        let launchers = try json(resources.appending(path: "agent-launchers.json"))
        let builtin = try json(resources.appending(path: "agents.json"), required: true)
        var definitions = try json(resources.appending(path: "agent-catalog.json"))
        definitions.merge(builtin) { _, entry in entry }
        let installed = settings.object("agents")
        for (id, item) in installed {
            guard let info = item as? Object else { continue }
            definitions[id] = definitions.object(id).merging(info) { _, override in override }
        }
        let icons = try FileManager.default.contentsOfDirectory(atPath: resources.appending(path: "agents").path)
        let marks = Set(icons.map { ($0 as NSString).deletingPathExtension })
        workspace.pinned = settings.object("ui")["pinned_agents"] as? [String] ?? []
        var assets = try library(settings: settings)
        let native = NativeProjection(store: GatewayWorkspaceStore(root: data, resources: resources, home: home))
        let managedRecords = (try? json(data.appending(path: "native-projections.json")))?.array("records") ?? []
        let skills = settings.object("skill_assignments")
        for id in definitions.keys.sorted() {
            let item = definitions.object(id)
            let custom = installed.object(id)["builtin"] as? Bool == false
            let mark = aliases.string(id) ?? id
            guard (custom || marks.contains(mark)), let name = item.string("name") ?? (custom ? id : nil) else { continue }
            let kind = (surfaces.string(id) ?? item.string("category") ?? "Agent")
            var categories: [AssetCategory] = [.models, .mcp, .skills]
            for (key, category) in [("subagents",AssetCategory.subagents), ("hooks",.hooks), ("startup_agents",.startup)] where item[key] is Object {
                categories.append(category)
            }
            let location = path(item.string("global"))
            let found = location.map { FileManager.default.fileExists(atPath: $0.path) } ?? false
            let metadata = applicationInfo(launchers.object(id))
            let skill = builtin.object(id).object("skills")
            let targets = ([skill] + skill.array("aliases")).compactMap { $0.string("target_id") }
            workspace.agents.append(Agent(id: id, name: name, kind: ["cli","ide"].contains(kind) ? kind.uppercased() : kind.capitalized,
                                          logo: mark, custom: custom, categories: categories, version: metadata.version,
                                          installed: found || metadata.present, hasSkillTarget: !targets.isEmpty,
                                          pluginHostID: builtin.object(id).object("plugins").string("host")))

            for (key, entry) in settings.object("mcp_consumptions").object(id) {
                let name = key.components(separatedBy: "::")[0]
                assets.connect(.mcp, key, name, id, (entry as? Object)?["enabled"] as? Bool ?? true)
            }
            let current = settings.object("model_assignments").string(id)
            for (key, entry) in settings.object("model_consumptions").object(id) {
                assets.connect(.models, key, key, id, (entry as? Object)?["enabled"] as? Bool ?? true)
            }
            if let current {
                assets.connect(.models, current, current, id, true, active: true)
            }
            for name in settings.object("gateway_skill_assignments")[id] as? [String] ?? [] {
                assets.connect(.skills, name, name, id, true)
            }
            for (name, ids) in skills {
                let assigned = (ids as? [String] ?? []).filter(targets.contains)
                guard !assigned.isEmpty else { continue }
                let enabled = assigned.contains { settings.object("skill_consumptions").object(name).object($0)["enabled"] as? Bool != false }
                assets.connect(.skills, name, name, id, enabled)
            }
            guard !custom, builtin[id] != nil else { continue }
            let declaration = builtin.object(id)
            let override = settings.object("agent_config_paths").object(id)
            let nativeSkill = override.string("skills_global_dir") ?? declaration.object("skills").string("global_dir")
            if let folder = path(nativeSkill) {
                for child in files(folder) where FileManager.default.fileExists(atPath: child.appending(path: "SKILL.md").path) {
                    let key = child.lastPathComponent
                    let linkValue = try? child.resourceValues(forKeys: [.isSymbolicLinkKey])
                    let rawTarget = try? FileManager.default.destinationOfSymbolicLink(atPath: child.path)
                    let actualTarget = rawTarget.map { URL(filePath: $0, relativeTo: child.deletingLastPathComponent()).standardizedFileURL }
                    let expectedTarget = data.appending(path: "assets/skills/items/\(key)").standardizedFileURL
                    let verified = linkValue?.isSymbolicLink == true
                        && actualTarget?.standardizedFileURL.path == expectedTarget.standardizedFileURL.path
                    assets.observe(.skills, key, id, verified: verified)
                }
            }
            if declaration.string("format") == "json", let file = path(declaration.string("global")),
               let key = override.string("mcp_key") ?? declaration.string("key"),
               let config = try? json(file) {
                for (server, entry) in config.object(key) {
                    guard let values = entry as? Object else { continue }
                    let transport = values["url"] == nil && values["serverUrl"] == nil ? "stdio" : "http"
                    let physicalPath = file.standardizedFileURL.path
                    let expected = managedRecords.first {
                        $0.string("agent") == id && $0.string("path") == physicalPath && $0.string("name") == server && $0.string("capability") == "mcp"
                    }?.string("digest")
                    let actual: String? = (try? JSONSerialization.data(withJSONObject: values, options: [.sortedKeys, .withoutEscapingSlashes])).map {
                        SHA256.hash(data: $0).map { String(format: "%02x", $0) }.joined()
                    }
                    let verified = expected != nil && expected == actual
                    assets.observe(.mcp, server + "::" + transport, id, enabled: values["enabled"] as? Bool != false, verified: verified)
                }
            }
            let startup = declaration.object("startup_agents")
            let defaultID = startupSelection(startup)
            for entry in startup.array("builtins") {
                guard let key = entry.string("id") else { continue }
                assets.connect(.startup, key, entry.string("name") ?? key, id, true,
                               active: defaultID == key || (defaultID == nil && entry["is_default"] as? Bool == true), external: true)
            }
            let subFolder = path(declaration.object("subagents").string("global_dir"))
            let startupFolder = path(startup.string("global_dir"))
            for (category, folder) in [(AssetCategory.subagents, subFolder), (.startup, startupFolder)] {
                guard let folder else { continue }
                for child in files(folder) where ["md","json","toml"].contains(child.pathExtension) {
                    let name = child.deletingPathExtension().lastPathComponent
                    if category == .startup && folder == subFolder && name != defaultID && assets["startup:"+name] == nil { continue }
                    let record = managedRecords.first { $0.string("path") == child.path && $0.string("capability") == category.rawValue }
                    let verified = record.flatMap { row -> Bool? in
                        guard (try? native.validateNativePath(folder, home: home)) == true,
                              let bytes = try? native.existingDefinition(child) else { return false }
                        return definitionHash(bytes) == row.string("digest")
                    } ?? false
                    assets.observe(category, name, id, active: defaultID == name, verified: verified)
                }
            }
            if let file = path(declaration.object("hooks").string("config_file")), let config = try? json(file) {
                for (event, groups) in config.object("hooks") {
                    var external = false
                    for group in groups as? [Object] ?? [] where !group.array("hooks").isEmpty {
                        if let hash = try? hookHash(event, group), let row = managedRecords.first(where: {
                            $0.string("path") == file.path && $0.string("capability") == "hooks" && $0.string("digest") == hash
                        }), let name = row.string("name") {
                            assets.observe(.hooks, name, id)
                        } else { external = true }
                    }
                    if external {
                        let key = assets["hooks:" + event]?.source == .central ? event + " (external)" : event
                        assets.observe(.hooks, key, id)
                    }
                }
            }
            // A previously managed item that disappeared or no longer matches is drift, not a fresh assignment.
            for row in managedRecords {
                guard let target = row.string("targetID"), let value = row.string("capability"),
                      let kind = AssetCategory(rawValue: value), kind.definitionFolder != nil,
                      declaration.object(kind == .startup ? "startup_agents" : value).string("target_id") == target,
                      let name = row.string("name") else { continue }
                let assetID = value + ":" + name
                if assets[assetID]?.pendingAgents.contains(id) == true {
                    assets[assetID]?.pendingAgents.remove(id)
                    assets[assetID]?.changed.insert(id)
                }
            }
        }
        workspace.assets = assets.values.sorted { ($0.title.localizedLowercase, $0.id) < ($1.title.localizedLowercase, $1.id) }
        let linked = Set(workspace.assets.flatMap { $0.connections.keys })
        let pins = workspace.pinned
        func rank(_ agent: Agent) -> Int {
            pins.firstIndex(of: agent.id) ?? (agent.installed || linked.contains(agent.id) ? 100 : 101)
        }
        workspace.agents.sort { (rank($0), $0.name.localizedLowercase, $0.id) < (rank($1), $1.name.localizedLowercase, $1.id) }
        return workspace
    }

    private func startupSelection(_ target: Object) -> String? {
        guard let file = path(target.string("config_file")), let key = target.string("config_key") else { return nil }
        switch target.string("config_format") {
        case "json": return (try? json(file))?.string(key)
        case "jsonc":
            guard let bytes = try? Data(contentsOf: file), bytes.count < 4_000_000,
                  let config = try? JSONSerialization.jsonObject(with: bytes, options: .json5Allowed) as? Object else { return nil }
            return config.string(key)
        case "toml":
            guard let text = try? String(contentsOf: file, encoding: .utf8), text.utf8.count < 4_000_000 else { return nil }
            var table = ""
            for raw in text.split(whereSeparator: \.isNewline) {
                let line = raw.prefix { $0 != "#" }.trimmingCharacters(in: .whitespaces)
                if line.hasPrefix("[") { table = String(line.dropFirst().dropLast()) }
                else if let match = line.wholeMatch(of: /([\w.-]+)\s*=\s*["']([\w.-]+)["']/),
                        (table.isEmpty ? "" : table + ".") + String(match.1) == key {
                    return String(match.2)
                }
            }
            return nil
        default: return nil
        }
    }

    func files(_ url: URL) -> [URL] {
        (try? FileManager.default.contentsOfDirectory(at: url, includingPropertiesForKeys: nil, options: .skipsHiddenFiles)) ?? []
    }

    private func applicationInfo(_ launcher: Object) -> (present: Bool, version: String?) {
        let names = launcher["candidates"] as? [String] ?? []
        if launcher.string("kind") == "app" {
            for name in names where !name.contains("/") {
                for base in [URL(filePath: "/Applications"), home.appending(path: "Applications")] {
                    if let app = Bundle(url: base.appending(path: name + ".app")) {
                        return (true, app.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String)
                    }
                }
            }
        }
        if launcher.string("kind") == "cli" {
            for name in names where !name.contains("/") {
                for base in [home.appending(path: ".local/bin"), URL(filePath: "/opt/homebrew/bin"), URL(filePath: "/usr/local/bin")] {
                    let executable = base.appending(path: name)
                    guard FileManager.default.isExecutableFile(atPath: executable.path) else { continue }
                    let target = executable.resolvingSymlinksInPath()
                    let parent = target.deletingLastPathComponent()
                    for url in [parent, parent.deletingLastPathComponent()] {
                        if let version = try? json(url.appending(path: "package.json")).string("version") { return (true, version) }
                    }
                    let version = target.lastPathComponent
                    return (true, version.wholeMatch(of: /\d+\.\d+\.\d+([\-+][\w.]+)?/) == nil ? nil : version)
                }
            }
        }
        return (false, nil)
    }
}
