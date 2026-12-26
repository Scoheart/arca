import Foundation

extension Dictionary where Key == String, Value == Asset {
    mutating func connect(_ kind: AssetCategory, _ key: String, _ name: String, _ agent: String,
                          _ enabled: Bool, active: Bool = false, external: Bool = false) {
        let id = kind.rawValue + ":" + key
        if self[id] == nil {
            self[id] = Asset(key: key, title: name, detail: external ? "External" : "", category: kind)
        }
        self[id]?.connections[agent] = enabled
        if external { self[id]?.externalAgents.insert(agent) }
        if active { self[id]?.active.insert(agent) }
    }

    mutating func observe(_ kind: AssetCategory, _ key: String, _ agent: String, enabled: Bool = true, active: Bool = false) {
        let id = kind.rawValue + ":" + key
        if let desired = self[id]?.connections[agent] {
            if desired != enabled { self[id]?.changed.insert(agent) }
            return
        }
        connect(kind, key, key.components(separatedBy: "::")[0], agent, enabled, active: active, external: true)
    }
}

extension WorkspaceReader {
    func library(settings: Object) throws -> [String: Asset] {
        var result: [String: Asset] = [:]
        func add(_ category: AssetCategory, _ key: String, _ title: String, _ detail: String) {
            let item = Asset(key: key, title: title, detail: detail, category: category)
            result[item.id] = item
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
        let mcps = try json(data.appending(path: "assets/mcps/catalog.json"))
        for row in settings.array("registry") + mcps.array("registry") {
            guard let name = row.string("name") else { continue }
            let transport = row.object("config")["url"] == nil ? "stdio" : "http"
            let key = name + "::" + transport
            let catalogInfo = result["mcp:" + key]?.catalogInfo
            add(.mcp, key, name, transport.uppercased())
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
            add(.models, key, profile.string("name") ?? key, info.providerName.isEmpty ? info.api : info.providerName)
            result["models:" + key]?.modelInfo = info
        }
        let catalog = try json(data.appending(path: "assets/skills/catalog.json"))
        for (name, value) in catalog.object("skills") {
            add(.skills, name, name, (value as? Object)?.string("description") ?? "")
        }
        for (category, folder) in [(AssetCategory.subagents,"subagents"), (.hooks,"hooks"), (.startup,"agents")] {
            for file in files(data.appending(path: "assets/" + folder)) where file.pathExtension == "json" {
                let item = try json(file)
                guard let name = item.string("name") else { continue }
                add(category, name, item.string("display_name") ?? name, item.string("event") ?? item.string("description") ?? "")
            }
        }
        return result
    }
}
