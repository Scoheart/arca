import Foundation
import Testing
@testable import GatewayCore
@testable import GatewayMac

struct RegistryAddTests {
    private var resources: URL {
        URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().appending(path: "packages/data")
    }

    @Test func startOnCatalogOnlyWhereAvailable() {
        for category in AssetCategory.allCases {
            #expect(ComposerSource.initial(category) == ([.models, .mcp].contains(category) ? .registry : .manual))
        }
    }

    @Test func modelKeepsIdentityAndNeverGuessesBetweenAccounts() throws {
        let catalog = try AIRegistryCatalog(resources: resources)
        let model = try #require(catalog.models(matching: "gpt-5.4", providerID: "openai").first { $0.modelID == "gpt-5.4" })
        let template = try #require(catalog.provider(id: model.providerID))
        let fresh = AssetDraft(model: model, template: template, matches: [])
        #expect(fresh.model == "gpt-5.4")
        #expect(fresh.title == model.name)
        #expect(fresh.identifier == "openai-gpt-5.4")
        #expect(fresh.provider == "openai")
        #expect(fresh.protocolName == "openai-responses")
        #expect(fresh.newProvider?.endpoint.destination.absoluteString == "https://api.openai.com/v1/responses")
        let existing = AssetDraft(model: model, template: template, matches: ["work"])
        #expect(existing.provider == "work" && existing.newProvider == nil)
        let multiple = AssetDraft(model: model, template: template, matches: ["work", "personal"])
        #expect(multiple.provider.isEmpty && multiple.newProvider == nil)
        #expect(AssetDraft(model: model, template: nil, matches: []).provider.isEmpty)
        #expect(AssetDraft(model: model, template: catalog.provider(id: "google"), matches: []).newProvider == nil)
    }

    @Test func providerAndModelShareOneCommitAndNeverOverwrite() throws {
        let home = URL(filePath: "/private/tmp").appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: home) }
        let store = GatewayWorkspaceStore(root: home, resources: resources, home: home)
        let catalog = try AIRegistryCatalog(resources: resources)
        let model = try #require(catalog.models(providerID: "openai").first)
        let draft = AssetDraft(model: model, template: catalog.provider(id: "openai"), matches: [])
        let newProvider = try #require(draft.newProvider)
        #expect(try store.providers().isEmpty)
        let outcome = try store.createAsset(category: .models, key: draft.identifier, record: draft.modelRecord, newProvider: newProvider)
        #expect(outcome.disposition == .applied)
        let details = try ProviderManager(workspace: store).details(id: "openai")
        #expect(details.protocolName == draft.protocolName)
        #expect(details.baseURL == "https://api.openai.com/v1")
        let file = home.appending(path: "assets/models/registry.json")
        let initial = try Data(contentsOf: file)
        #expect(throws: (any Error).self) {
            try store.createAsset(category: .models, key: "other", record: draft.modelRecord, newProvider: newProvider)
        }
        let second = try #require(catalog.models(providerID: "anthropic").first)
        let other = AssetDraft(model: second, template: catalog.provider(id: second.providerID), matches: [])
        #expect(throws: (any Error).self) {
            try store.createAsset(category: .models, key: draft.identifier, record: other.modelRecord, newProvider: other.newProvider)
        }
        #expect(try Data(contentsOf: file) == initial)
        #expect(try store.providers().map(\.id) == ["openai"])
    }

    @Test func selectionUsesDeclaredRecipeAndDoesNotExecuteOrCopySecrets() throws {
        let catalog = try AIRegistryCatalog(resources: resources)
        func pick(_ id: String) throws -> AssetDraft {
            AssetDraft(recipe: try #require(catalog.mcpRecipes(matching: id).first { $0.name == id }))
        }
        let npx = try pick("chrome-devtools")
        #expect(npx.command == "npx")
        #expect(npx.argumentsText == "-y\nchrome-devtools-mcp@latest")
        let stdio = try pick("serena")
        #expect(stdio.command == "serena")
        #expect(stdio.argumentsText == "start-mcp-server\n--context=desktop-app")
        #expect(try pick("reference-fetch").command == "uvx")
        #expect(try pick("terraform").argumentsText == "run\n-i\n--rm\nhashicorp/terraform-mcp-server")
        let withEnv = try pick("tavily")
        #expect(withEnv.registryNote?.contains("TAVILY_API_KEY") == true)
        #expect(!withEnv.argumentsText.contains("TAVILY_API_KEY"))
        #expect(try pick("browserbase").endpoint.isEmpty)
        #expect(try pick("context7").registryNote?.contains("CONTEXT7_API_KEY") == true)
        #expect(try pick("reference-filesystem").hasPlaceholders)
        let selected = MCPRecipe(id: "test::http", name: "test", summary: "", tags: [],
            rawJSON: Data(#"{"server":{"remotes":[{"url":"https://wrong.example"},{"url":"https://right.example/mcp"}]},"_meta":{"com.scoheart/catalog":{"arca":{"remote":1}}}}"#.utf8),
            variables: [], source: "ai-registry")
        #expect(gatewaySafeRegistryMCPURL(selected) == "https://right.example/mcp")
    }

    @Test func unsupportedAndMalformedRecipesCannotProvideCommands() {
        for stdio in [#"{"command":"sh","args":["-c","echo unexpected"]}"#,
                      #"{"command":"uvx","args":["--api-key=unsafe"]}"#,
                      #"{"command":"npx","args":["a\nb"]}"#] {
            let json = #"{"server":{},"_meta":{"com.scoheart/catalog":{"arca":{"stdio":\#(stdio)}}}}"#
            let recipe = MCPRecipe(id: "test::stdio", name: "test", summary: "", tags: [],
                rawJSON: Data(json.utf8), variables: [], source: "ai-registry")
            let draft = AssetDraft(recipe: recipe)
            #expect(draft.command.isEmpty && draft.argumentsText.isEmpty)
        }
    }
}

extension RegistryAddTests {
    @Test func templatesCoverOtherAddSurfacesAndKeepTargetsIsolated() throws {
        let catalog = try GatewayDirectory.load(resources: resources)
        let root = URL(filePath: "/private/tmp").appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let marks = root.appending(path: "agents")
        try FileManager.default.createDirectory(at: marks, withIntermediateDirectories: true)
        for name in ["a","b","shared"] { try Data().write(to: marks.appending(path: name + ".png")) }
        let demo = #"{"name":"Demo","skills":{"target_id":"a"},"subagents":{},"hooks":{},"startup_agents":{}}"#
        let independent = demo.replacingOccurrences(of: #""target_id":"a""#, with: #""target_id":"b""#)
        try Data("{\"a\":\(demo),\"b\":\(independent),\"shared\":\(demo)}".utf8).write(to: root.appending(path: "agents.json"))
        let store = GatewayWorkspaceStore(root: root.appending(path: "workspace"), resources: root, home: root)
        for category in [AssetCategory.skills, .subagents, .hooks, .startup] {
            let item = try #require(catalog.templates.first { $0.category == category.rawValue })
            let draft = AssetDraft(template: item)
            #expect(draft.identifier == item.id)
            if category == .skills {
                let folder = try draft.stageSkill()
                defer { try? FileManager.default.removeItem(at: folder) }
                let text = try String(contentsOf: folder.appending(path: "SKILL.md"), encoding: .utf8)
                #expect(text.contains("name: " + item.id))
                #expect(text.contains(draft.instructions))
                _ = try store.addToAgent("a", category: category, key: item.id, record: [:], skillFolder: folder)
            } else {
                _ = try store.addToAgent("a", category: category, key: item.id, record: draft.definitionRecord(category))
            }
            let workspace = try store.read()
            #expect(workspace.links(for: "a", in: category).first?.asset.key == item.id)
            #expect(workspace.links(for: "b", in: category).isEmpty)
            let shared = workspace.links(for: "shared", in: category)
            if category == .skills { #expect(shared.first?.asset.key == item.id) }
            else { #expect(shared.isEmpty) }
        }
        let assets = try AIRegistryCatalog(resources: resources)
        let model = try #require(assets.models(providerID: "openai").first)
        let profile = AssetDraft(model: model, template: assets.provider(id: model.providerID), matches: [])
        _ = try store.addToAgent("a", category: .models, key: profile.identifier,
                                 record: profile.modelRecord, newProvider: profile.newProvider)
        let server = AssetDraft(recipe: try #require(assets.mcpRecipes(matching: "chrome-devtools").first))
        let key = server.identifier + "::stdio"
        _ = try store.addToAgent("a", category: .mcp, key: key,
            record: ["name": server.identifier, "config": ["command": server.command, "args": server.argumentsText.components(separatedBy: "\n")]])
        let workspace = try store.read()
        #expect(workspace.links(for: "a", in: .models).first?.asset.key == profile.identifier)
        #expect(workspace.links(for: "a", in: .mcp).first?.asset.key == key)
        #expect(workspace.links(for: "b", in: .models).isEmpty)
        #expect(workspace.links(for: "b", in: .mcp).isEmpty)
        for host in PluginHost.allCases {
            let candidates = catalog.plugins(for: host)
            #expect(!candidates.isEmpty)
            #expect(candidates.allSatisfy { $0.host == host.tool && host.accepts($0.selector ?? "") })
        }
    }
}

extension RegistryAddTests {
    @Test func manualDraftAndEditedSuggestionSurviveSwitches() throws {
        let directory = try GatewayDirectory.load(resources: resources)
        for category in AssetCategory.allCases {
            #expect(ComposerSource.initial(category, templates: directory.templates) == .registry)
        }
        var editor = ComposerDrafts(source: .registry)
        #expect(editor.browsing)
        editor.select(.manual)
        editor.active.identifier = "custom"
        editor.select(.registry)
        #expect(editor.browsing)
        editor.review(AssetDraft(template: try #require(directory.templates.first { $0.category == "skills" })))
        editor.active.instructions = "edited"
        editor.select(.manual)
        #expect(editor.active.identifier == "custom")
        editor.select(.registry)
        #expect(editor.active.instructions == "edited")
        #expect(!editor.browsing)
        editor.back()
        #expect(editor.browsing)
        editor.select(.manual)
        #expect(editor.active.identifier == "custom")
    }
}

extension RegistryAddTests {
    @Test func gatewayOnlyRemotesAreSelectableWhileEmbeddedToolsStayHostOwned() throws {
        let catalog = try AIRegistryCatalog(resources: resources)
        let all = catalog.mcpRecipes(limit: 10_000, includeGatewayRemotes: true)
        #expect(Set(all.map(\.id)).count == all.count)
        let docs = try #require(all.first { $0.name == "mdn-docs" })
        #expect(AssetDraft(recipe: docs).endpoint == "https://mcp.mdn.mozilla.net")
        #expect(all.contains { $0.id == "exa::http" })
        let advanced = try #require(all.first { $0.id == "exa-advanced-search::http" })
        #expect(AssetDraft(recipe: advanced).endpoint.isEmpty)
        #expect(!all.contains { $0.name.contains("codex-desktop-artifact-session") })
        #expect(all.count == catalog.mcpRecipes(limit: 10_000).count + 5)
    }

    @Test func sourceSearchPutsExactIDsBeforePartialNames() throws {
        let catalog = try AIRegistryCatalog(resources: resources)
        #expect(catalog.models(matching: "gpt-5.4", limit: 1).first?.modelID == "gpt-5.4")
        #expect(catalog.models(matching: "gpt-5.4", providerID: "openai", limit: 1).first?.modelID == "gpt-5.4")
        #expect(catalog.mcpRecipes(matching: "notion", limit: 1).first?.name == "notion")
    }
}

extension RegistryAddTests {
    @Test func protocolSelectionSurvivesReopeningTheSameProviderOnly() {
        var draft = AssetDraft()
        draft.provider = "work"
        let choices = ["openai-completions", "openai-responses"]
        draft.resolveProtocols(choices, preferred: choices[1])
        #expect(draft.protocolName == choices[1])
        draft.protocolName = choices[0]
        draft.resolveProtocols(choices, preferred: choices[1])
        #expect(draft.protocolName == choices[0])
        draft.provider = "personal"
        draft.resolveProtocols(choices, preferred: choices[1])
        #expect(draft.protocolName == choices[1])
        draft.resolveProtocols([choices[0]], preferred: choices[0])
        #expect(draft.protocolName == choices[0])
    }
}
