import Foundation
import Testing
@testable import GatewayCore

@Test func registryCatalogKeepsPersonalWorkspaceSeparateAndCachesSearchableProvidersAndModels() throws {
    let root = URL(filePath: "/private/tmp/gateway-catalog-test-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
    try Data(#"{"sha256":"template-sha","protocols":[],"providers":[{"id":"alpha","catalog_id":"alpha-catalog","name":"Alpha Provider","base_url":"https://alpha.example/v1","default_base_url":"https://alpha.example/v1","default_protocol":"openai-completions","protocols":{"openai-completions":{"endpoint_path":"/chat/completions","x-extra":7}}}]}"#.utf8).write(to: root.appending(path: "provider-templates.json"))
    try Data(#"{"alpha":{"seed":[{"id":"m1","name":"Seed Model"}],"catalog":[{"id":"m1","name":"Model One","context_length":32000,"quota_label":"50 requests/day"},{"id":"m2","name":"Model Two","context_length":64000}]},"beta":{"catalog":[{"id":"m1","name":"Model One"}]}}"#.utf8).write(to: root.appending(path: "provider-models.json"))
    try Data(#"{"servers":[{"server":{"name":"docs","description":"Docs server","remotes":[{"url":"https://docs.example/mcp","headers":{"Authorization":"Bearer {DOCS_TOKEN}"},"variables":{"DOCS_TOKEN":{"isRequired":true,"isSecret":true}}}]},"_meta":{"com.scoheart/catalog":{"arca":{"name":"docs","tags":["docs"],"remote":0}}}},{"server":{"name":"unselected"},"_meta":{"com.scoheart/catalog":{}}}],"metadata":{"count":1}}"#.utf8).write(to: root.appending(path: "servers.json"))

    let catalog = try AIRegistryCatalog(resources: root)
    #expect(catalog.sourceDigests["provider-templates.json"]?.count == 64)
    #expect(catalog.declaredRegistrySHA == "template-sha")
    #expect(catalog.providerTemplates(matching: "alpha").first?.baseURL == "https://alpha.example/v1")
    #expect(catalog.providerTemplates().first?.protocols["openai-completions"]?.endpointPath == "/chat/completions")
    #expect(catalog.models(matching: "model", limit: 1).map(\.modelID) == ["m1"])
    #expect(catalog.models(providerID: "alpha").count == 2)
    #expect(catalog.models(providerID: "alpha").first { $0.modelID == "m1" }?.name == "Model One")
    #expect(catalog.models(providerID: "alpha").first { $0.modelID == "m1" }?.quotaLabel == "50 requests/day")
    #expect(catalog.modelCount() == 3)
    let recipes = catalog.mcpRecipes(matching: "docs")
    #expect(recipes.first?.source == "ai-registry")
    #expect(recipes.first?.requiredVariables == ["DOCS_TOKEN"])
    #expect(recipes.first?.variables.first?.secret == true)
    #expect(catalog.mcpRecipes().count == 1)
    #expect(!FileManager.default.fileExists(atPath: root.appending(path: "assets/models/registry.json").path))
}

@Test func packagedRegistrySnapshotCountsMatchItsPublishedCategories() throws {
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .appending(path: "packages/data")
    let catalog = try AIRegistryCatalog(resources: root)
    func json(_ name: String) throws -> Any {
        try JSONSerialization.jsonObject(with: Data(contentsOf: root.appending(path: name)))
    }
    let templateRows = try #require((json("provider-templates.json") as? [String: Any])?["providers"] as? [[String: Any]])
    let expectedProviders = Set(templateRows.compactMap { $0["id"] as? String })
    let providerRows = catalog.providerTemplates(limit: 10_000)
    #expect(providerRows.count == expectedProviders.count)
    #expect(Set(providerRows.map(\.id)) == expectedProviders)
    #expect(Set(providerRows.map(\.id)).count == providerRows.count)

    let modelRoot = try #require(json("provider-models.json") as? [String: [String: Any]])
    var expectedModelIDs = Set<String>()
    for (providerID, provider) in modelRoot {
        for field in ["seed", "catalog"] {
            for row in provider[field] as? [[String: Any]] ?? [] {
                if let modelID = row["id"] as? String { expectedModelIDs.insert(providerID + "::" + modelID) }
            }
        }
    }
    #expect(catalog.modelCount() == expectedModelIDs.count)
    let firstPage = catalog.models(limit: 10_000, offset: 0)
    let secondPage = catalog.models(limit: 10_000, offset: firstPage.count)
    let modelRows = firstPage + secondPage
    #expect(modelRows.count == expectedModelIDs.count)
    #expect(Set(modelRows.map(\.id)) == expectedModelIDs)
    #expect(Set(modelRows.map(\.id)).count == modelRows.count)

    let serverRows = try #require((json("servers.json") as? [String: Any])?["servers"] as? [[String: Any]])
    let expectedRecipeIDs = Set(serverRows.compactMap { row -> String? in
        guard let arca = ((row["_meta"] as? [String: Any])?["com.scoheart/catalog"] as? [String: Any])?["arca"] as? [String: Any],
              let name = arca["name"] as? String ?? (row["server"] as? [String: Any])?["title"] as? String ?? (row["server"] as? [String: Any])?["name"] as? String else { return nil }
        let transport = arca["remote"] != nil || arca["http"] != nil ? "http" : "stdio"
        return name + "::" + transport
    })
    let recipes = catalog.mcpRecipes(limit: 10_000)
    #expect(Set(recipes.map(\.id)) == expectedRecipeIDs)
    #expect(Set(recipes.map(\.id)).count == recipes.count)
}

@Test func packagedRegistryRowsDecodeToJSONObjectsForCLIOutput() throws {
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .appending(path: "packages/data")
    let catalog = try AIRegistryCatalog(resources: root)
    let provider = try #require(catalog.providerTemplates().first)
    let model = try #require(catalog.models().first)
    let recipe = try #require(catalog.mcpRecipes().first)

    let rows = try [provider.rawJSON, model.rawJSON, recipe.rawJSON].map(AIRegistryCatalog.decodeJSONRow)
    #expect(rows[0]["id"] as? String == provider.id)
    #expect(rows[1]["id"] as? String == model.modelID)
    #expect(rows[2]["server"] as? [String: Any] != nil)
    for row in rows { #expect(try JSONSerialization.data(withJSONObject: row).isEmpty == false) }
    #expect(throws: AIRegistryCatalogError.damaged("registry row")) {
        _ = try AIRegistryCatalog.decodeJSONRow(Data("null".utf8))
    }
}
