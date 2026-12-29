import Foundation
import GatewayCore

enum MCPTransport: String, CaseIterable, Identifiable {
    case stdio, http
    var id: String { rawValue }
}

func gatewaySuggestedProfileID(providerID: String, modelID: String) -> String {
    let raw = providerID + "-" + modelID
    return String(raw.map { $0.isLetter || $0.isNumber || $0 == "-" || $0 == "_" || $0 == "." ? $0 : "-" })
        .replacingOccurrences(of: "--", with: "-")
}

enum ComposerSource: String, CaseIterable {
    case registry = "AI Registry", manual = "Manual"

    static func initial(_ category: AssetCategory, templates: [GatewayDirectory.Template] = []) -> Self {
        category == .models || category == .mcp || templates.contains { $0.category == category.rawValue } ? .registry : .manual
    }
}

/// Editing a suggestion does not touch workspace data or the independent manual draft.
struct AssetDraft {
    var identifier = "", title = "", model = "", vendor = "", provider = ""
    var protocolName = "openai-completions"
    var endpoint = "", command = "", argumentsText = "", instructions = ""
    var transport = MCPTransport.stdio
    var registryNote: String?
    var matches: [String] = []
    var providerTemplate: ProviderTemplate?
    var offeredProvider: RegistryProvider?
    private var originalModel: ModelCatalogEntry?
    private var protocolOwner: String?

    mutating func resolveProtocols(_ options: [String], preferred: String) {
        if protocolOwner != provider || !options.contains(protocolName) { protocolName = preferred }
        protocolOwner = provider
    }

    var newProvider: RegistryProvider? { offeredProvider?.id == provider ? offeredProvider : nil }
    var needsEnvironment = false
    var environmentReviewed = false
    var isSkillTemplate = false

    init() {}

    init(model entry: ModelCatalogEntry, template: ProviderTemplate?, matches: [String]) {
        originalModel = entry
        identifier = gatewaySuggestedProfileID(providerID: entry.providerID, modelID: entry.modelID)
        model = entry.modelID
        title = entry.name
        vendor = entry.providerID
        self.matches = matches
        if matches.count == 1 { provider = matches[0] }
        if matches.isEmpty && template?.id == vendor, let template {
            providerTemplate = template
            offeredProvider = RegistryProvider(template)
            if let offeredProvider {
                provider = offeredProvider.id
                protocolName = offeredProvider.endpoint.protocolName
            }
        }
    }

    var modelRecord: [String: Any] {
        var record: [String: Any] = ["name": title, "model": model, "model_vendor": vendor,
                                     "provider_id": provider, "protocol": protocolName]
        if let originalModel, model == originalModel.modelID, vendor == originalModel.providerID,
           let context = originalModel.contextLength, context > 0 { record["context_window"] = context }
        return record
    }

    init(template: GatewayDirectory.Template) {
        identifier = template.id
        title = template.event ?? template.name
        command = template.command ?? ""
        instructions = template.instructions ?? ""
        isSkillTemplate = template.category == "skills"
        registryNote = template.category == "hooks"
            ? "The host may run this command automatically after you apply the hook."
            : "Review and edit the instructions before adding."
    }

    func definitionRecord(_ category: AssetCategory) -> [String: Any] {
        category == .hooks ? ["event": title, "command": command] : ["instructions": instructions]
    }

    func stageSkill() throws -> URL {
        guard isSkillTemplate, identifier.range(of: #"^[a-z0-9][a-z0-9-]{0,63}$"#, options: .regularExpression) != nil,
              !instructions.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw GatewayWorkspaceError.invalidIdentifier
        }
        let root = URL(filePath: "/private/tmp").appending(path: "gateway-skill-" + UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        do {
            let label = String(decoding: try JSONEncoder().encode(title), as: UTF8.self)
            let markdown = "---\nname: \(identifier)\ndescription: \(label)\n---\n\n# \(title)\n\n\(instructions)\n"
            try Data(markdown.utf8).write(to: root.appending(path: "SKILL.md"), options: .withoutOverwriting)
            return root
        } catch {
            try? FileManager.default.removeItem(at: root)
            throw error
        }
    }

    var hasPlaceholders: Bool {
        let text = transport == .stdio ? argumentsText : endpoint
        return text.range(of: #"\{[^}]+\}|/path/to/|/absolute/path/|\bYOUR_[A-Z_]+|%7[Bb]"#, options: .regularExpression) != nil
    }

    init(recipe: MCPRecipe) {
        identifier = recipe.name
        title = recipe.name
        let config = RecipeSelection(recipe)
        let requirements = config.environment.union(recipe.requiredVariables).sorted().joined(separator: ", ")
        if let url = gatewaySafeRegistryMCPURL(recipe) {
            transport = .http
            endpoint = url
            registryNote = "Adding a server does not connect to it."
        } else if let launch = config.launch {
            command = launch.command
            argumentsText = launch.args.joined(separator: "\n")
            needsEnvironment = !requirements.isEmpty
            registryNote = needsEnvironment
                ? "Configure in the host environment: \(requirements). Gateway saves only the command and arguments."
                : "Adding a server does not run this command."
        } else {
            if config.remote != nil || recipe.id.hasSuffix("::http") { transport = .http }
            let names = requirements.isEmpty ? "" : " Required: \(requirements)."
            registryNote = "This recipe needs extra configuration.\(names) Provide your own endpoint or command without credentials."
        }
    }
}

private struct RecipeSelection {
    typealias Row = [String: Any]
    var remote: Row?
    var launch: (command: String, args: [String])?
    var environment = Set<String>()

    init(_ item: MCPRecipe) {
        guard let row = try? AIRegistryCatalog.decodeJSONRow(item.rawJSON),
              let server = row["server"] as? Row else { return }
        let meta = (row["_meta"] as? Row)?["com.scoheart/catalog"] as? Row
        let hint = meta?["arca"] as? Row ?? [:]
        let keys = ["remote", "package", "http", "stdio"].filter { hint[$0] != nil }
        guard keys.count <= 1 else { return }
        if let direct = hint["http"] as? Row { remote = direct; return }
        if let remotes = server["remotes"] as? [Row], keys.isEmpty || keys.first == "remote" {
            let index = hint["remote"] as? Int ?? (keys.isEmpty && remotes.count == 1 ? 0 : -1)
            if remotes.indices.contains(index) { remote = remotes[index] }
            return
        }
        let command: String
        let args: [String]
        if let config = hint["stdio"] as? Row, let executable = config["command"] as? String {
            guard config["args"] == nil || config["args"] is [String],
                  ["serena", "uvx", "docker", "uv", "deepgram-mcp", "daytona-v0", "1password-mcp",
                   "doris-mcp-server", "gk", "snyk", "pipx", "mcp-instana", "php", "markitdown-mcp", "python", "wp"].contains(executable)
            else { return }
            command = executable
            args = config["args"] as? [String] ?? []
            environment = Set((config["env"] as? Row ?? [:]).keys)
        } else if let index = hint["package"] as? Int, let packages = server["packages"] as? [Row],
                  packages.indices.contains(index) {
            let package = packages[index]
            guard let type = package["registryType"] as? String,
                  let runtime = package["runtimeHint"] as? String,
                  ["npm":"npx", "pypi":"uvx", "oci":"docker"][type] == runtime,
                  (package["transport"] as? Row)?["type"] as? String == "stdio",
                  let name = package["identifier"] as? String,
                  name.range(of: #"^[@A-Za-z0-9][@A-Za-z0-9._/:-]*$"#, options: .regularExpression) != nil,
                  !name.contains(".."), !name.contains("://") else { return }
            func values(_ key: String) -> [String]? {
                guard let raw = package[key] else { return [] }
                guard let rows = raw as? [Row], rows.allSatisfy({ $0["type"] as? String == "positional"
                    && $0["value"] is String && $0["isSecret"] as? Bool != true }) else { return nil }
                return rows.compactMap { $0["value"] as? String }
            }
            guard let before = values("runtimeArguments"), let after = values("packageArguments") else { return }
            let latest = hint["latest"] as? Bool == true
            command = runtime
            args = (runtime == "docker" ? ["run"] : []) + before + [name + (latest ? "@latest" : "")] + after
            environment = Set((package["environmentVariables"] as? [Row] ?? []).compactMap { $0["name"] as? String })
        } else { return }
        guard environment.allSatisfy({ $0.range(of: #"^[A-Za-z_][A-Za-z_0-9]*$"#, options: .regularExpression) != nil }),
              args.allSatisfy({ !$0.isEmpty && $0.rangeOfCharacter(from: .controlCharacters) == nil }),
              !args.contains(where: { $0.contains("{") }),
              gatewaySafeCommandArguments(args.joined(separator: "\n")) else { return }
        launch = (command, args)
    }
}

func gatewaySafeRegistryMCPURL(_ recipe: MCPRecipe) -> String? {
    guard recipe.requiredVariables.isEmpty, let remote = RecipeSelection(recipe).remote,
          remote["headers"] == nil || (remote["headers"] as? [Any])?.isEmpty == true ||
              (remote["headers"] as? [String: Any])?.isEmpty == true,
          let value = remote["url"] as? String, !value.contains("{"), !value.contains("}"),
          let parts = URLComponents(string: value), parts.scheme?.lowercased() == "https",
          parts.host?.isEmpty == false, parts.user == nil, parts.password == nil, parts.fragment == nil,
          parts.query == nil else { return nil }
    return parts.url?.absoluteString
}

struct ComposerDrafts {
    private(set) var source: ComposerSource
    private var reviewing: Bool
    private var other = AssetDraft()
    var active: AssetDraft
    var browsing: Bool { source == .registry && !reviewing }

    init(source: ComposerSource, initial: AssetDraft? = nil) {
        self.source = source
        active = initial ?? AssetDraft()
        reviewing = initial != nil
    }

    mutating func select(_ value: ComposerSource) {
        guard source != value else { return }
        swap(&active, &other)
        source = value
    }

    mutating func review(_ draft: AssetDraft) {
        select(.registry)
        active = draft
        reviewing = true
    }

    mutating func back() { reviewing = false }
}
