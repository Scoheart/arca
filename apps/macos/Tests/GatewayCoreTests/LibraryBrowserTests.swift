import Foundation
import Testing
@testable import GatewayCore

@Test func libraryReadsPublicModelIdentityAndSearchesProviderAndAgent() throws {
    let fixture = Fixture()
    defer { fixture.clean() }
    try fixture.prepare()
    try fixture.write(#"{"profiles":{"p":{"name":"Work","model":"sonnet-4","model_vendor":"anthropic","provider_id":"p1","protocol":"openai-completions"}},"providers":{"p1":{"name":"Office","provider":"openrouter","base_url":"private-host","credential":{"id":"private-key"}}}}"#, "home/.agent-gateway/workspace/assets/models/registry.json")
    try fixture.write(#"{"model_assignments":{"claude-code":"p"}}"#, "home/.agent-gateway/workspace/settings.json")
    let workspace = try fixture.loader.read()
    let model = try #require(workspace.assets.first { $0.key == "p" })
    #expect(model.modelInfo?.vendor == "anthropic")
    #expect(model.modelInfo?.channel == "openrouter")
    #expect(model.modelInfo?.providerName == "Office")
    #expect(model.modelInfo?.model == "sonnet-4")
    #expect(model.linkStatus(for: "claude-code") == "Pending · On")
    var browser = LibraryBrowser()
    browser.query = " OFFICE  Sonnet claude "
    #expect(browser.results(in: workspace).map(\.key) == ["p"])
    let encoded = String(decoding: try JSONEncoder().encode(workspace), as: UTF8.self)
    #expect(!encoded.contains("private-"))
}

@Test func libraryDistinguishesDisabledFromUnlinkedAndResolvesSelection() throws {
    let fixture = Fixture()
    defer { fixture.clean() }
    try fixture.prepare()
    try fixture.write(#"{"registry":[{"name":"alpha","config":{}},{"name":"zulu","config":{}}]}"#, "home/.agent-gateway/workspace/assets/mcps/catalog.json")
    let workspace = try fixture.loader.read()
    var browser = LibraryBrowser()
    browser.category = .mcp
    let all = browser.results(in: workspace)
    #expect(all.map(\.title) == ["github", "alpha", "zulu"])
    #expect(all.first?.linkStatus(for: "opencode") == "Pending · Off")
    browser.selectedID = all.last?.id
    browser.scope = .agent("opencode")
    let limited = browser.results(in: workspace)
    #expect(limited.map(\.title) == ["github"])
    #expect(browser.selection(in: limited) == nil)
    browser.scope = .unlinked
    #expect(browser.results(in: workspace).map(\.title) == ["alpha", "zulu"])
    #expect(browser.selection(in: browser.results(in: workspace))?.title == "zulu")
    browser.query = "no such asset"
    #expect(browser.selection(in: browser.results(in: workspace)) == nil)
    browser.category = .skills
    #expect(browser.scope == .all && browser.query.isEmpty && browser.selectedID == nil)
    #expect(browser.results(in: workspace).map(\.title) == ["review"])
}

@Test func libraryRetainsObservedStateAndStableSort() {
    var a = Asset(key: "a", title: "Atlas", detail: "", category: .skills)
    a.connections = ["cli": true]
    a.externalAgents = ["cli"]
    var b = Asset(key: "b", title: "Builder", detail: "", category: .skills)
    b.connections = ["cli": false, "editor": true]
    b.changed = ["editor"]
    #expect(a.linkStatus(for: "cli") == "External · On")
    #expect(b.linkStatus(for: "editor") == "External change")
    var workspace = Workspace()
    workspace.assets = [a, b]
    var browser = LibraryBrowser()
    browser.category = .skills
    browser.scope = .linked
    #expect(browser.results(in: workspace).map(\.key) == ["b", "a"])
    browser.sort = .name
    #expect(browser.results(in: workspace).map(\.key) == ["a", "b"])
}

@Test func mcpCatalogInformationSurvivesLocalRegistrationWithoutConfigFields() throws {
    let fixture = Fixture()
    defer { fixture.clean() }
    try fixture.prepare()
    try fixture.write(#"{"servers":[{"server":{"title":"Docs","description":"Find current references","remotes":[{"url":"private-host"}]},"_meta":{"com.scoheart/catalog":{"arca":{"name":"docs","remote":0,"tags":["documentation","official"]}}}}]}"#, "servers.json")
    try fixture.write(#"{"registry":[{"name":"docs","config":{"url":"private-host","token":"private-key"}}]}"#, "home/.agent-gateway/workspace/assets/mcps/catalog.json")
    let workspace = try fixture.loader.read()
    var browser = LibraryBrowser()
    browser.category = .mcp
    browser.query = "documentation references"
    #expect(browser.results(in: workspace).map(\.key) == ["docs::http"])
    browser.query = "private"
    #expect(browser.results(in: workspace).isEmpty)
    #expect(!String(decoding: try JSONEncoder().encode(workspace), as: UTF8.self).contains("private-"))
}

@Test func sortingKeepsTheSelectedRowAndUnsupportedDetailFallsBack() throws {
    let fixture = Fixture()
    defer { fixture.clean() }
    try fixture.prepare()
    let workspace = try fixture.loader.read()
    let agent = try #require(workspace.agents.first { $0.id == "opencode" })
    #expect(agent.availableCategory(.hooks) == .models)
    #expect(agent.availableCategory(.startup) == .startup)

    var assets = Workspace()
    let first = Asset(key: "a", title: "Alpha", detail: "", category: .mcp)
    var last = Asset(key: "z", title: "Zulu", detail: "", category: .mcp)
    last.connections["cli"] = true
    assets.assets = [first, last]
    var browser = LibraryBrowser()
    browser.category = .mcp
    browser.selectedID = browser.results(in: assets).first?.id
    browser.sort = .name
    let rows = browser.results(in: assets)
    #expect(browser.selection(in: rows)?.id == last.id)
    #expect(browser.selection(in: [first]) == nil)
}

@Test func libraryInspectorRequiresExplicitSelectionEvenWithOnlyOneResult() {
    for category in AssetCategory.allCases {
        let a = Asset(key: "a", title: "Alpha", detail: "", category: category)
        let b = Asset(key: "b", title: "Beta", detail: "", category: category)
        var workspace = Workspace()
        workspace.assets = [a, b]
        var browser = LibraryBrowser()
        browser.category = category
        #expect(browser.selection(in: browser.results(in: workspace)) == nil)
        browser.query = "beta"
        let filtered = browser.results(in: workspace)
        #expect(filtered.map(\.id) == [b.id])
        #expect(browser.selection(in: filtered) == nil)
        browser.selectedID = b.id
        #expect(browser.selection(in: filtered)?.id == b.id)
        browser.query = ""
        #expect(browser.selection(in: browser.results(in: workspace))?.id == b.id)
        browser.selectedID = nil
        #expect(browser.selection(in: filtered) == nil)
        browser.selectedID = b.id
        browser.category = category == .models ? .mcp : .models
        #expect(browser.selectedID == nil)
    }
}
