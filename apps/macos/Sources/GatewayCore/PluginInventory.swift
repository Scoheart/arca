import Foundation

/// Only edit a single boolean in a canonical table. Never regenerate the host's TOML.
struct CodexPluginSettings {
    let text: String
    var switches = [String: Range<String.Index>]()
    var gitMarkets = Set<String>()

    init(_ bytes: Data) throws {
        guard let value = String(data: bytes, encoding: .utf8),
              !value.contains("\"\"\""), !value.contains("'''") else { throw PluginFailure.unsupported }
        text = value
        var plugin: String?
        var market: String?
        var seen = Set<String>()
        for range in value.ranges(of: /[^\r\n]+/) {
            let line = value[range].prefix { $0 != "#" }.trimmingCharacters(in: .whitespaces)
            if line.hasPrefix("[") {
                plugin = nil
                market = nil
                if let match = line.wholeMatch(of: /\[plugins\.(?:"([^"]+)"|'([^']+)')\]/),
                   let part = match.1 ?? match.2 {
                    let key = String(part)
                    guard seen.insert(key).inserted else { throw PluginFailure.unsupported }
                    plugin = key
                } else if let match = line.wholeMatch(of: /\[marketplaces\.["']?([a-zA-Z0-9._-]+)["']?\]/) {
                    market = String(match.1)
                }
            } else if let plugin, let match = line.wholeMatch(of: /enabled\s*=\s*(true|false)/),
                      let literal = value[range].range(of: String(match.1)) {
                guard switches[plugin] == nil else { throw PluginFailure.unsupported }
                switches[plugin] = literal
            } else if let market, line.wholeMatch(of: /source_type\s*=\s*["']git["']/) != nil {
                gitMarkets.insert(market)
            }
        }
        guard seen.count == switches.count else { throw PluginFailure.unsupported }
    }

    func value(_ key: String) -> Bool? { switches[key].map { text[$0] == "true" } }

    func changing(_ key: String, to enabled: Bool) throws -> Data {
        guard let span = switches[key] else { throw PluginFailure.unsupported }
        return Data(text.replacingCharacters(in: span, with: enabled ? "true" : "false").utf8)
    }
}

extension PluginManager {
    func codexPlugins() throws -> [NativePlugin] {
        let folder = base(.codex)
        let config = folder.appending(path: "config.toml")
        let bytes = try contents(config) ?? Data()
        let settings = try CodexPluginSettings(bytes)
        let revision = digest(bytes)
        var folders = [String: [URL]]()
        for market in children(folder.appending(path: "plugins/cache")) {
            for package in children(market) {
                let selector = package.lastPathComponent + "@" + market.lastPathComponent
                guard PluginHost.codex.accepts(selector) else { continue }
                let versions = children(package).filter { (try? io.validateNativePath($0, home: home)) == true }
                if !versions.isEmpty { folders[selector] = versions }
            }
        }
        return Set(folders.keys).union(settings.switches.keys).map { key in
            let enabled = settings.value(key)
            let versions = folders[key] ?? []
            let root = versions.max { $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending }
            var item = NativePlugin(host: .codex, selector: key, scope: enabled == nil ? .cache : .user,
                                    enabled: enabled, path: root, config: config, revision: revision)
            if let root { inspect(&item, root: root, manifest: ".codex-plugin/plugin.json") }
            else { item.issue = "No readable local package. Check the native host." }
            if versions.count > 1 { item.issue = "Multiple cached versions. Showing the newest cache, not a verified running version." }
            return item
        }
    }

    func claudePlugins() throws -> [NativePlugin] {
        let base = base(.claude)
        let config = base.appending(path: "settings.json")
        let registry = base.appending(path: "plugins/installed_plugins.json")
        let bytes = try contents(config)
        let index = try contents(registry)
        let revision = digest(bytes ?? Data()) + digest(index ?? Data())
        guard let enabled = try (object(bytes)["enabledPlugins"] ?? Object()) as? Object,
              let plugins = try (object(index)["plugins"] ?? Object()) as? Object else {
            throw PluginFailure.unsupported
        }
        var result = [NativePlugin]()
        for (name, records) in plugins {
            guard let rows = records as? [Object] else { throw PluginFailure.unsupported }
            for (i, row) in rows.enumerated() {
                let scope = PluginScope(rawValue: row.string("scope")?.capitalized ?? "") ?? .managed
                let url = row.string("installPath").flatMap { $0.hasPrefix("/") ? URL(filePath: $0).standardizedFileURL : nil }
                let root = url.flatMap { $0.path.hasPrefix(base.path + "/plugins/") ? $0 : nil }
                var item = NativePlugin(host: .claude, selector: name, scope: scope,
                                        enabled: scope == .user ? enabled[name] as? Bool : nil,
                                        path: root, config: scope == .user ? config : registry,
                                        version: row.string("version"), revision: revision, instance: String(i))
                if let root { inspect(&item, root: root, manifest: ".claude-plugin/plugin.json") }
                else { item.issue = "Package path unavailable or outside the user plugin folder." }
                result.append(item)
            }
        }
        return result
    }

    private func inspect(_ item: inout NativePlugin, root: URL, manifest: String) {
        guard let data = try? contents(root.appending(path: manifest)), let meta = try? object(data) else {
            item.issue = "Missing or unreadable manifest."
            return
        }
        item.revision += digest(data)
        item.version = meta.string("version") ?? item.version ?? root.lastPathComponent
        let description = meta.string("description") ?? ""
        item.summary = String((description.components(separatedBy: "\n\n").first ?? description).prefix(320))
        func names(_ field: String) -> [String] {
            let array = (meta[field] as? [String]) ?? meta.array(field).compactMap { $0.string("name") }
            return Array(Set(array + Array(meta.object(field).keys))).sorted()
        }
        item.dependencies = names("dependencies")
        item.permissions = names("permissions")
        var parts = Set<PluginComponent>()
        func folders(_ key: String, _ fallback: String) -> [URL] {
            let paths = meta[key] as? [String] ?? [meta.string(key) ?? fallback]
            return paths.compactMap { raw in
                guard !raw.hasPrefix("/"), !raw.split(separator: "/").contains("..") else { return nil }
                return root.appending(path: raw).standardizedFileURL
            }
        }
        for skills in folders("skills", "skills") {
            for child in [skills] + children(skills) where (try? contents(child.appending(path: "SKILL.md"))) != nil {
                parts.insert(PluginComponent(kind: .skills, name: child.lastPathComponent))
            }
        }
        for agents in folders("agents", "agents") {
            for file in [agents] + children(agents) where ["md", "toml", "json"].contains(file.pathExtension) {
                parts.insert(PluginComponent(kind: .subagents, name: file.deletingPathExtension().lastPathComponent))
            }
        }
        for (key, fallback, kind) in [("mcpServers", ".mcp.json", AssetCategory.mcp), ("hooks", "hooks/hooks.json", .hooks)] {
            var sources = [meta.object(key)]
            for url in folders(key, fallback) {
                if let bytes = try? contents(url), let record = try? object(bytes) { sources.append(record) }
            }
            for source in sources {
                let map = source[key] as? Object ?? source
                for name in map.keys where name != "description" && name != "$schema" {
                    parts.insert(PluginComponent(kind: kind, name: name))
                }
            }
        }
        item.components = parts.sorted { ($0.kind.rawValue, $0.name) < ($1.kind.rawValue, $1.name) }
    }
}
