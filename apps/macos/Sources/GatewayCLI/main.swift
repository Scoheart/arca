import GatewayCore
import Foundation

let supplied = Array(CommandLine.arguments.dropFirst())
let json = supplied.contains("--json")
let arguments = supplied.filter { $0 != "--json" }
let encoder = JSONEncoder()
encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
func emit<T: Encodable>(_ value: T) throws {
    FileHandle.standardOutput.write(try encoder.encode(value))
    print()
}
func emitJSON(_ value: Any) throws {
    FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: value, options: [.sortedKeys, .withoutEscapingSlashes]))
    print()
}
func usage() {
    print("""
    agent-gateway [--json] workspace | agents [query] | library [category] | status [agent] | --version
    agent-gateway consumption <category:key> <agent-id> <on|off>
    agent-gateway model current <model-id> <agent-id>
    agent-gateway apply <agent-id> <models|mcp|skills|subagents|hooks|startup>
    agent-gateway provider list | show <id> | remove <id>
    agent-gateway provider add <id> <name> <provider> <https-base-url> <protocol> <endpoint-path>
    agent-gateway provider set <id> <name> <provider> <https-base-url> <protocol> <endpoint-path>
    agent-gateway launch preview <agent-id> | start <agent-id>
    agent-gateway instructions list <agent-id>
    agent-gateway instructions show <agent-id> <source-id> <path>
    agent-gateway instructions save <agent-id> <source-id> <path> <sha256-revision>  # content on stdin
    agent-gateway registry status
    agent-gateway registry agents|backends|skills|plugins|subagents|hooks|startup [search]
    agent-gateway registry providers [search]
    agent-gateway registry models [search]
    agent-gateway registry mcps [search]
    """)
}
func versionURL() -> URL {
    let executable = Bundle.main.executableURL ?? URL(filePath: CommandLine.arguments.first ?? "/")
    let bundled = executable.deletingLastPathComponent().deletingLastPathComponent().appending(path: "Resources/version.txt")
    return bundled
}
func resourceRoot() -> URL { versionURL().deletingLastPathComponent() }
do {
    let store = GatewayWorkspaceStore()
    switch arguments.first {
    case "--version", "version":
        let file = versionURL()
        let version = (try? String(contentsOf: file, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "unknown"
        print("agent-gateway \(version)")
    case "workspace": try emit(store.read())
    case "agent", "agents":
        let query = arguments.dropFirst().filter { $0 != "list" }.joined(separator: " ")
        try emit(store.read().search(query))
    case "library":
        let filter = arguments.dropFirst().first
        let rows = try store.read().assets.filter { filter == nil || filter == $0.category.rawValue }
        try emit(rows)
    case "status":
        let workspace = try store.read()
        let id = arguments.dropFirst().last
        try emit(workspace.assets.filter { asset in
            if let id { return asset.connections[id] != nil }
            return !asset.connections.isEmpty
        })
    case "consumption":
        guard arguments.count == 4, ["on", "off"].contains(arguments[3]) else { usage(); exit(64) }
        try emit(store.setConsumption(assetID: arguments[1], agentID: arguments[2], enabled: arguments[3] == "on"))
    case "model" where arguments.count == 4 && arguments[1] == "current":
        try emit(store.setCurrentModel(modelID: arguments[2], agentID: arguments[3]))
    case "provider" where arguments.count == 2 && arguments[1] == "list":
        try emit(ProviderManager(workspace: store).list())
    case "provider" where arguments.count == 3 && arguments[1] == "show":
        try emit(ProviderManager(workspace: store).details(id: arguments[2]))
    case "provider" where arguments.count == 3 && arguments[1] == "remove":
        let path = "assets/models/registry.json"
        try emit(ProviderManager(workspace: store).remove(id: arguments[2], expectedRevision: store.revision(of: path)))
    case "provider" where arguments.count == 8 && ["add", "set"].contains(arguments[1]):
        let manager = ProviderManager(workspace: store)
        let endpoint = try ProviderEndpoint(baseURL: arguments[5], protocolName: arguments[6], endpointPath: arguments[7])
        if arguments[1] == "add" {
            try emit(manager.create(id: arguments[2], name: arguments[3], provider: arguments[4], endpoint: endpoint))
        } else {
            let revision = try store.revision(of: "assets/models/registry.json")
            try emit(manager.update(id: arguments[2], name: arguments[3], provider: arguments[4], endpoint: endpoint,
                                    expectedRevision: revision))
        }
    case "launch" where arguments.count == 3 && ["preview", "start"].contains(arguments[1]):
        let catalog = try GatewayLauncherCatalog(resources: resourceRoot())
        guard let plan = try catalog.preview(agentID: arguments[2]) else { throw AgentLauncherError.unavailable }
        if arguments[1] == "preview" { try emit(plan) }
        else { try SystemAgentLauncherExecutor().launch(plan); print(plan.kind == .cli ? "Terminal launch requested for \(arguments[2])." : "App launch requested for \(arguments[2]).") }
    case "apply" where arguments.count == 3:
        guard let category = AssetCategory(rawValue: arguments[2]) else { usage(); exit(64) }
        try emit(store.projectNativeTarget(agentID: arguments[1], capability: category))
    case "registry" where arguments.count >= 2 && arguments.count <= 3:
        let root = resourceRoot()
        let directory = try GatewayDirectory.load(resources: root)
        let needle = arguments.count == 3 ? arguments[2].lowercased() : ""
        switch arguments[1] {
        case "status":
            try emitJSON(["ref": directory.ref, "gateway_sha256": directory.sha256,
                          "backends": directory.backends.count, "templates": directory.templates.count])
        case "agents":
            func rows(_ file: String) throws -> [String: Any] {
                try AIRegistryCatalog.decodeJSONRow(Data(contentsOf: root.appending(path: file)))
            }
            var clients = try rows("agent-catalog.json").merging(rows("agents.json")) { _, native in native }
            for (id, links) in directory.links {
                guard var row = clients[id] as? [String: Any] else { continue }
                row["links"] = try JSONSerialization.jsonObject(with: encoder.encode(links))
                clients[id] = row
            }
            try emitJSON(clients.filter { key, entry in
                let name = (entry as? [String: Any])?["name"] as? String ?? ""
                return needle.isEmpty || (key + " " + name).lowercased().contains(needle)
            })
        case "backends":
            try emit(directory.backends.filter { key, entry in
                needle.isEmpty || [key, entry.label, entry.agent].joined(separator: " ").lowercased().contains(needle)
            })
        case "skills", "plugins", "subagents", "hooks", "startup":
            try emit(directory.templates.filter { item in
                item.category == arguments[1] && (needle.isEmpty || [item.id, item.name, item.summary, item.host ?? ""]
                    .joined(separator: " ").lowercased().contains(needle))
            })
        default:
            let catalog = try AIRegistryCatalog(resources: root)
            let query = arguments.count == 3 ? arguments[2] : ""
            switch arguments[1] {
            case "providers":
                try emitJSON(catalog.providerTemplates(matching: query, limit: 100, offset: 0)
                    .map { try AIRegistryCatalog.decodeJSONRow($0.rawJSON) })
            case "models":
                try emitJSON(catalog.models(matching: query, limit: 100, offset: 0)
                    .map { try AIRegistryCatalog.decodeJSONRow($0.rawJSON) })
            case "mcps":
                try emitJSON(catalog.mcpRecipes(matching: query, limit: 100, offset: 0, includeGatewayRemotes: true)
                    .map { try AIRegistryCatalog.decodeJSONRow($0.rawJSON) })
            default: usage(); exit(64)
            }
        }
    case "instructions" where arguments.count == 3 && arguments[1] == "list":
        let store = GatewayInstructionsStore(resources: resourceRoot())
        try emit(store.candidates(agentID: arguments[2]))
    case "instructions" where arguments.count == 5 && arguments[1] == "show":
        let store = GatewayInstructionsStore(resources: resourceRoot())
        let document = try store.read(agentID: arguments[2], sourceID: arguments[3], path: arguments[4])
        FileHandle.standardOutput.write(Data(document.content.utf8))
    case "instructions" where arguments.count == 6 && arguments[1] == "save":
        let store = GatewayInstructionsStore(resources: resourceRoot())
        let content = FileHandle.standardInput.readDataToEndOfFile()
        guard let text = String(data: content, encoding: .utf8) else { throw InstructionsStoreError.damaged }
        try store.save(agentID: arguments[2], sourceID: arguments[3], path: arguments[4], content: text, expectedRevision: arguments[5])
        print("Instructions saved.")
    case nil, "--help", "help": usage()
    default: usage(); throw WorkspaceError.unavailable
    }
} catch {
    FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
    exit(1)
}
