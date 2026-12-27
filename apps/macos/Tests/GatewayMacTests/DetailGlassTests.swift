import AppKit
import Foundation
import SwiftUI
@testable import GatewayCore
import Testing
@testable import GatewayMac

@Test func agentDetailGlassTabsPreserveAgentCategoryOrderAndCompactSpacing() {
    let items: [AssetCategory] = [.skills, .models, .startup, .mcp]
    let layout = GlassTabLayout<AssetCategory>.detail(items: items, availableWidth: 900)

    #expect(layout.items == items)
    #expect(layout.tabHeight >= 30)
    #expect(layout.tabHeight + 2 * layout.padding <= 42)
    #expect(layout.width < 900)
    for (index, item) in items.enumerated() {
        #expect(layout.offset(for: item) == CGFloat(index) * layout.tabWidth)
    }
}

@Test func agentDetailGlassTabsShareDockHeightAndBottomSpacing() {
    let detail = GlassTabLayout<AssetCategory>.detail(items: [.models, .mcp, .skills], availableWidth: 900)
    let capabilities = LibraryDockLayout(availableWidth: 900)

    #expect(detail.tabHeight == capabilities.tabHeight)
    #expect(detail.padding == capabilities.padding)
    #expect(detail.bottomMargin == 18)
}

@Test func agentDetailConnectionCountsIncludeDisabledAssignedAssetsOnly() {
    let counts = agentDetailConnectionCounts(
        categories: [.models, .mcp, .skills],
        connections: [(.models, false), (.models, true), (.mcp, nil), (.skills, false)]
    )

    #expect(counts == [.models: 2, .mcp: 0, .skills: 1])
}

@Test func agentDetailGlassTabsFitSixCategoriesAtNineHundredPoints() {
    let items: [AssetCategory] = [.models, .mcp, .skills, .subagents, .hooks, .startup]
    let layout = GlassTabLayout<AssetCategory>.detail(items: items, availableWidth: 900)

    #expect(layout.items == items)
    #expect(layout.width <= 900 - 2 * 32)
    let font = NSFont.systemFont(ofSize: 12, weight: .semibold)
    for item in items {
        let text = (item.title as NSString).size(withAttributes: [.font: font])
        #expect(text.width + 16 + 6 + 16 <= layout.tabWidth)
    }
}

@Test func agentDetailGlassTabsKeepThreeCategoriesCompact() {
    let items: [AssetCategory] = [.models, .mcp, .skills]
    let layout = GlassTabLayout<AssetCategory>.detail(items: items, availableWidth: 900)

    #expect(layout.items == items)
    #expect(layout.width <= 400)
}

@Test func agentDetailGlassSelectionUsesTheSelectedItemsCenter() {
    let items: [AssetCategory] = [.models, .mcp, .skills, .subagents, .hooks, .startup]
    let layout = GlassTabLayout<AssetCategory>.detail(items: items, availableWidth: 900)

    for selection in items {
        let index = items.firstIndex(of: selection)!
        #expect(layout.offset(for: selection) == CGFloat(index) * layout.tabWidth)
    }
    #expect(layout.offset(for: .startup) > layout.offset(for: .models))
}

@Test func agentDetailAssignCandidatesAreCentralUnassignedAndNotExternal() {
    var workspace = Workspace()
    var available = Asset(key: "available", title: "Available Model", detail: "Provider A", category: .models)
    available.source = .central
    var disabled = Asset(key: "disabled", title: "Disabled Model", detail: "Provider B", category: .models)
    disabled.source = .central
    disabled.connections["agent"] = false
    var external = Asset(key: "external", title: "External Model", detail: "External", category: .models)
    external.source = .central
    external.externalAgents.insert("agent")
    var catalog = Asset(key: "catalog", title: "Catalog Model", detail: "Provider C", category: .models)
    catalog.source = .catalog
    workspace.assets = [available, disabled, external, catalog]

    #expect(agentDetailAssignableAssets(in: workspace, agentID: "agent", category: .models).map(\.key) == ["available"])
    #expect(agentDetailAssignableAssets(in: workspace, agentID: "agent", category: .mcp).isEmpty)
}

@Test func agentDetailEmptyAssignmentStateIsLimitedToEditableCategories() {
    #expect(agentDetailShowsAssignmentEmpty(category: .models, connections: []))
    #expect(agentDetailShowsAssignmentEmpty(category: .mcp, connections: []))
    #expect(agentDetailShowsAssignmentEmpty(category: .skills, connections: []))
    #expect(!agentDetailShowsAssignmentEmpty(category: .startup, connections: []))
    #expect(!agentDetailShowsAssignmentEmpty(category: .subagents, connections: []))
    #expect(!agentDetailShowsAssignmentEmpty(category: .hooks, connections: []))
}

@Test func agentDetailBrowseClearsSameCategoryLibraryQueryAndSelection() {
    var browser = LibraryBrowser()
    browser.category = .models
    browser.query = "stale query"
    browser.scope = .linked
    browser.selectedID = "old-selection"

    agentDetailPrepareLibrary(&browser, category: .models)

    #expect(browser.category == .models)
    #expect(browser.query.isEmpty)
    #expect(browser.scope == .all)
    #expect(browser.selectedID == nil)
}

@Test func agentDetailKeepsSkillProjectionActionAfterLastPendingItemIsRemoved() {
    #expect(agentDetailSkillsNeedApply(category: .skills, agentID: "agent", locallyChanged: true, connections: [], projectionFailed: false))
    #expect(agentDetailSkillsNeedApply(category: .skills, agentID: "agent", locallyChanged: false, connections: [], projectionFailed: true))
    // A failed assignment save has no native projection result to retry.
    #expect(!agentDetailSkillsNeedApply(category: .skills, agentID: "agent", locallyChanged: false, connections: [], projectionFailed: false))
    #expect(!agentDetailSkillsNeedApply(category: .models, agentID: "agent", locallyChanged: true, connections: [], projectionFailed: false))

    let pendingAsset = Asset(key: "removed", title: "Removed Skill", detail: "", category: .skills)
    let removalReceipt = Connection(asset: pendingAsset, enabled: false, current: false,
                                    pending: true, observedEnabled: true)
    #expect(agentDetailSkillsNeedApply(category: .skills, agentID: "agent", locallyChanged: false,
                                       connections: [removalReceipt], projectionFailed: false))

    var externalAsset = Asset(key: "changed", title: "Changed Skill", detail: "", category: .skills)
    externalAsset.changed.insert("agent")
    let externalChange = Connection(asset: externalAsset, enabled: true, current: false,
                                    pending: false, observedEnabled: true)
    #expect(agentDetailSkillsNeedApply(category: .skills, agentID: "agent", locallyChanged: false,
                                       connections: [externalChange], projectionFailed: false))
    #expect(!agentDetailSkillsNeedApply(category: .skills, agentID: "agent", locallyChanged: false,
                                        connections: [Connection(asset: pendingAsset, enabled: true, current: false,
                                                                 pending: false, observedEnabled: true)], projectionFailed: false))
}

@Test func agentDetailSuccessfulSkillApplyClearsPendingAndFailureButPendingReceiptRemains() {
    #expect(!agentDetailApplyNeedsRetry([
        WriteOutcome(.applied, target: "skill-target"), WriteOutcome(.noOp, target: "other-target")
    ]))
    #expect(agentDetailApplyNeedsRetry([WriteOutcome(.pending, target: "skill-target")]))
    #expect(agentDetailApplyNeedsRetry([WriteOutcome(.failed, target: "skill-target", detail: "blocked")]))
    #expect(agentDetailApplyNeedsRetry([WriteOutcome(.unsupported, target: "skill-target")]))
}

@Test func agentDetailSkillSaveFailureDoesNotRequestNativeRetryAndSuccessClearsIt() {
    #expect(!agentDetailAssignmentNeedsApply(category: .skills, outcome: WriteOutcome(.failed, target: "save")))
    #expect(!agentDetailAssignmentNeedsApply(category: .models, outcome: WriteOutcome(.applied, target: "model")))
    #expect(agentDetailAssignmentNeedsApply(category: .skills, outcome: WriteOutcome(.applied, target: "skill")))
    #expect(agentDetailAssignmentNeedsApply(category: .skills, outcome: WriteOutcome(.pending, target: "skill")))
    #expect(!agentDetailApplyNeedsRetry([WriteOutcome(.applied, target: "skill")]))
}

@MainActor
@Test(arguments: [CGSize(width: 900, height: 600), CGSize(width: 1200, height: 820)])
func agentDetailFitsSupportedLayoutsForEmptyCandidateAndAssignedStates(size: CGSize) {
    let suite = "AgentGateway.DetailLayout.\(UUID().uuidString)"
    let defaults = UserDefaults(suiteName: suite)!
    defer { defaults.removePersistentDomain(forName: suite) }
    let agent = Agent(id: "fixture-agent", name: "Fixture Agent", kind: "CLI", logo: "fixture",
                      custom: false, categories: AssetCategory.allCases, version: nil, installed: true)
    let store = LibraryStore(defaults: defaults)
    store.current = agent.id

    for category in [AssetCategory.models, .mcp, .skills] {
        var empty = Workspace()
        empty.agents = [agent]
        store.snapshot = empty
        store.detailCategory = category
        assertDetachedAgentDetailFits(store: store, size: size)

        var withCandidate = empty
        var candidate = Asset(key: "candidate-\(category.rawValue)", title: "Candidate", detail: "Fixture Provider", category: category)
        candidate.source = .central
        withCandidate.assets = [candidate]
        store.snapshot = withCandidate
        assertDetachedAgentDetailFits(store: store, size: size)

        candidate.connections[agent.id] = true
        candidate.pendingAgents.insert(agent.id)
        withCandidate.assets = [candidate]
        store.snapshot = withCandidate
        assertDetachedAgentDetailFits(store: store, size: size)
    }

    var sixCategoryWorkspace = Workspace()
    sixCategoryWorkspace.agents = [agent]
    sixCategoryWorkspace.assets = AssetCategory.allCases.map { category in
        var asset = Asset(key: "assigned-\(category.rawValue)", title: "Assigned \(category.title)",
                          detail: "Fixture", category: category)
        asset.connections[agent.id] = true
        return asset
    }
    store.snapshot = sixCategoryWorkspace
    for category in AssetCategory.allCases {
        store.detailCategory = category
        assertDetachedAgentDetailFits(store: store, size: size)
    }
}

@MainActor
private func assertDetachedAgentDetailFits(store: LibraryStore, size: CGSize, sourceLocation: SourceLocation = #_sourceLocation) {
    let host = NSHostingView(rootView: AgentDetail(store: store))
    host.frame = CGRect(origin: .zero, size: size)
    host.layoutSubtreeIfNeeded()
    let measured = host.fittingSize
    #expect(measured.width <= size.width + 0.5, "Width \(measured.width) exceeds \(size.width)", sourceLocation: sourceLocation)
    #expect(measured.height <= size.height + 0.5, "Height \(measured.height) exceeds \(size.height)", sourceLocation: sourceLocation)
}

@Test func agentDetailCandidatesAndAssignmentsUpdateThroughIsolatedWorkspaceStore() throws {
    let root = URL(filePath: "/tmp").appending(path: "AgentGateway.DetailStore.\(UUID().uuidString)")
    let resources = root.appending(path: "resources")
    let workspace = root.appending(path: "workspace")
    defer { try? FileManager.default.removeItem(at: root) }
    try FileManager.default.createDirectory(at: resources.appending(path: "agents"), withIntermediateDirectories: true)
    try FileManager.default.createDirectory(at: workspace.appending(path: "assets/models"), withIntermediateDirectories: true)
    try FileManager.default.createDirectory(at: workspace.appending(path: "assets/mcps"), withIntermediateDirectories: true)
    try FileManager.default.createDirectory(at: workspace.appending(path: "assets/skills"), withIntermediateDirectories: true)
    try Data().write(to: resources.appending(path: "agents/fixture-agent.png"))
    try writeFixtureJSON(["fixture-agent": ["name": "Fixture Agent", "category": "cli"]], to: resources.appending(path: "agents.json"))
    try writeFixtureJSON(["profiles": [
        "available-a": ["name": "Available A", "provider": "Fixture"],
        "available-b": ["name": "Available B", "provider": "Fixture"],
        "assigned-disabled": ["name": "Assigned Disabled", "provider": "Fixture"],
        "external-model": ["name": "External Model", "provider": "Fixture"]
    ]], to: workspace.appending(path: "assets/models/registry.json"))
    try writeFixtureJSON(["registry": []], to: workspace.appending(path: "assets/mcps/catalog.json"))
    try writeFixtureJSON(["skills": [:]], to: workspace.appending(path: "assets/skills/catalog.json"))
    try writeFixtureJSON(["model_consumptions": ["fixture-agent": ["assigned-disabled": ["enabled": false]]]],
                         to: workspace.appending(path: "settings.json"))

    let gateway = GatewayWorkspaceStore(root: workspace, resources: resources, home: root)
    var snapshot = try gateway.read()
    var external = try #require(snapshot.assets.first { $0.key == "external-model" })
    external.externalAgents.insert("fixture-agent")
    snapshot.assets.removeAll { $0.key == external.key }
    snapshot.assets.append(external)
    #expect(agentDetailAssignableAssets(in: snapshot, agentID: "fixture-agent", category: .models).map(\.key).sorted()
            == ["available-a", "available-b"])

    let assigned = try gateway.setAssignment(assetID: "models:available-a", agentID: "fixture-agent", assigned: true)
    #expect(assigned.disposition == .pending)
    snapshot = try gateway.read()
    #expect(snapshot.links(for: "fixture-agent", in: .models).contains { $0.asset.key == "available-a" })
    var externalAfterAssign = try #require(snapshot.assets.first { $0.key == "external-model" })
    externalAfterAssign.externalAgents.insert("fixture-agent")
    snapshot.assets.removeAll { $0.key == externalAfterAssign.key }
    snapshot.assets.append(externalAfterAssign)
    #expect(agentDetailAssignableAssets(in: snapshot, agentID: "fixture-agent", category: .models).map(\.key) == ["available-b"])

    let unassigned = try gateway.setAssignment(assetID: "models:available-a", agentID: "fixture-agent", assigned: false)
    #expect(unassigned.disposition == .pending)
    snapshot = try gateway.read()
    #expect(!snapshot.links(for: "fixture-agent", in: .models).contains { $0.asset.key == "available-a" })
    var externalAfterRemove = try #require(snapshot.assets.first { $0.key == "external-model" })
    externalAfterRemove.externalAgents.insert("fixture-agent")
    snapshot.assets.removeAll { $0.key == externalAfterRemove.key }
    snapshot.assets.append(externalAfterRemove)
    #expect(agentDetailAssignableAssets(in: snapshot, agentID: "fixture-agent", category: .models).map(\.key).sorted()
            == ["available-a", "available-b"])
}

private func writeFixtureJSON(_ value: Any, to url: URL) throws {
    let data = try JSONSerialization.data(withJSONObject: value, options: [.prettyPrinted, .sortedKeys])
    try data.write(to: url)
}
