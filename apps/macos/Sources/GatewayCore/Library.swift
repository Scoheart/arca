import Foundation

extension Dictionary where Key == String, Value == Asset {
    mutating func connect(_ kind: AssetCategory, _ key: String, _ name: String, _ agent: String,
                          _ enabled: Bool, active: Bool = false, external: Bool = false) {
        let id = kind.rawValue + ":" + key
        if self[id] == nil {
            self[id] = Asset(key: key, title: name, detail: external ? "External" : "", category: kind)
        }
        self[id]?.connections[agent] = enabled
        if !external && self[id]?.observedConnections[agent] == nil { self[id]?.pendingAgents.insert(agent) }
        if external { self[id]?.externalAgents.insert(agent) }
        if active { self[id]?.active.insert(agent) }
    }

    mutating func observe(_ kind: AssetCategory, _ key: String, _ agent: String, enabled: Bool = true, active: Bool = false, verified: Bool = true) {
        let id = kind.rawValue + ":" + key
        if let desired = self[id]?.connections[agent] {
            self[id]?.observedConnections[agent] = enabled
            self[id]?.pendingAgents.remove(agent)
            if desired != enabled || !verified { self[id]?.changed.insert(agent) }
            else { self[id]?.changed.remove(agent) }
            return
        }
        let existed = self[id] != nil
        let existingSource = self[id]?.source
        connect(kind, key, key.components(separatedBy: "::")[0], agent, enabled, active: active, external: true)
        if !existed || existingSource == .catalog { self[id]?.source = .native }
        self[id]?.externalAgents.insert(agent)
        self[id]?.observedConnections[agent] = enabled
    }
}

extension WorkspaceReader {
    func library(settings: Object) throws -> [String: Asset] {
        var result: [String: Asset] = [:]
        func add(_ category: AssetCategory, _ key: String, _ title: String, _ detail: String, source: AssetSource = .catalog) {
            let item = Asset(key: key, title: title, detail: detail, category: category)
            var value = item
            value.source = source
            result[item.id] = value
        }
        let servers = try json(resources.appending(path: "servers.json"))
        for row in servers.array("servers") {
            let server = row.object("server")
            let fields = row.object("_meta").object("com.scoheart/catalog").object("arca")
            guard !fields.isEmpty, let name = fields.string("name") ?? server.string("title") ?? server.string("name") else { continue }
            let transport = fields["remote"] != nil || fields["http"] != nil ? "http" : "stdio"
            let key = name + "::" + transport
            add(.mcp, key, server.string("title") ?? name, transport.uppercased())
            result["mcp:" + key]?.catalogInfo = ServerInfo(summary: server.string("description") ?? "",
                                                           tags: fields["tags"] as? [String] ?? [])
        }
        let sourceDirectory = data.appending(path: "assets/mcps/sources")
        for file in mcpSourceFiles(sourceDirectory) {
            guard let size = try? file.resourceValues(forKeys: [.fileSizeKey]).fileSize, size < 32_000_000,
                  let bytes = try? Data(contentsOf: file), let rows = try? JSONSerialization.jsonObject(with: bytes) as? [Object] else { continue }
            for row in rows {
                guard let name = row.string("name") else { continue }
                let config = row.object("config")
                let transport = config["http"] != nil || config["url"] != nil || config["serverUrl"] != nil ? "http" : "stdio"
                let key = row.string("key") ?? name + "::" + transport
                let assetID = "mcp:" + key
                if result[assetID] == nil { add(.mcp, key, name, transport.uppercased(), source: .catalog) }
            }
        }
        let mcps = try json(data.appending(path: "assets/mcps/catalog.json"))
        for row in settings.array("registry") + mcps.array("registry") {
            guard let name = row.string("name") else { continue }
            let config = row.object("config")
            let transport = config["http"] != nil || config["url"] != nil || config["serverUrl"] != nil ? "http" : "stdio"
            let key = row.string("key") ?? name + "::" + transport
            let catalogInfo = result["mcp:" + key]?.catalogInfo
            add(.mcp, key, name, transport.uppercased(), source: .central)
            result["mcp:" + key]?.catalogInfo = catalogInfo
        }
        let models = try json(data.appending(path: "assets/models/registry.json"))
        for (key, value) in models.object("profiles") {
            guard let profile = value as? Object else { continue }
            let provider = models.object("providers").object(profile.string("provider_id") ?? "")
            let channel = provider.string("provider") ?? profile.string("provider") ?? ""
            let info = ModelIdentity(model: profile.string("model") ?? "", vendor: profile.string("model_vendor") ?? "",
                                     providerName: provider.string("name") ?? channel, channel: channel,
                                     api: profile.string("protocol") ?? "")
            add(.models, key, profile.string("name") ?? key, info.providerName.isEmpty ? info.api : info.providerName, source: .central)
            result["models:" + key]?.modelInfo = info
        }
        let catalog = try json(data.appending(path: "assets/skills/catalog.json"))
        for (name, value) in catalog.object("skills") {
            add(.skills, name, name, (value as? Object)?.string("description") ?? "", source: .central)
        }
        for category in AssetCategory.allCases {
            guard let folder = category.definitionFolder else { continue }
            for file in files(data.appending(path: "assets/" + folder)) where file.pathExtension == "json" {
                let item = try json(file)
                guard let name = item.string("name") else { continue }
                let ids = item["gateway_assignments"] as? [String]
                add(category, name, item.string("display_name") ?? name, item.string("event") ?? item.string("description") ?? "",
                    source: ids == nil ? .catalog : .central)
                for id in ids ?? [] { result.connect(category, name, name, id, true) }
            }
        }
        return result
    }

    private func mcpSourceFiles(_ folder: URL) -> [URL] {
        guard let values = try? folder.resourceValues(forKeys: [.isSymbolicLinkKey, .isDirectoryKey]),
              values.isSymbolicLink != true, values.isDirectory == true,
              let children = try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: [.isSymbolicLinkKey, .isDirectoryKey, .isRegularFileKey], options: []) else { return [] }
        return children.sorted { $0.path < $1.path }.flatMap { child -> [URL] in
            guard let childValues = try? child.resourceValues(forKeys: [.isSymbolicLinkKey, .isDirectoryKey, .isRegularFileKey]),
                  childValues.isSymbolicLink != true else { return [] }
            if childValues.isDirectory == true { return mcpSourceFiles(child) }
            if childValues.isRegularFile == true && child.pathExtension.lowercased() == "json" { return [child] }
            return []
        }
    }
}
