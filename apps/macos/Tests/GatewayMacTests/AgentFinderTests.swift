import Testing
@testable import GatewayCore
@testable import GatewayMac

private func catalog() -> Workspace {
    var workspace = Workspace()
    workspace.agents = [
        ("amp", "Amp", "CLI", false),
        ("codex-desktop", "ChatGPT", "Desktop", false),
        ("codex", "Codex CLI", "CLI", false),
        ("my-cli", "Personal", "CLI", true)
    ].map { Agent(id: $0.0, name: $0.1, kind: $0.2, logo: "", custom: $0.3,
                  categories: [.models], version: nil, installed: true) }
    return workspace
}

@Test func finderUnifiesAllSourcesAndShowsPinnedAgentsOnceInTheirSavedOrder() {
    let workspace = catalog()
    let pins = ["my-cli", "codex-desktop"]
    func ids(_ scope: FinderScope) -> [String] {
        scope.matches(in: workspace, query: " ", pins: pins).map(\.id)
    }
    #expect(ids(.all) == ["my-cli", "codex-desktop", "amp", "codex"])
    #expect(ids(.pinned) == pins)
    #expect(ids(.builtIn) == ["codex-desktop", "amp", "codex"])
    #expect(ids(.custom) == ["my-cli"])
}

@Test func finderPreservesExactIDPriorityAndAppliesFiltersWhileTyping() {
    let workspace = catalog()
    func ids(_ scope: FinderScope, _ query: String) -> [String] {
        scope.matches(in: workspace, query: query, pins: ["codex-desktop", "my-cli"]).map(\.id)
    }
    #expect(ids(.all, " CODEX ") == ["codex", "codex-desktop"])
    #expect(ids(.all, "my-cli") == ["my-cli"])
    #expect(ids(.custom, "codex").isEmpty)
    #expect(ids(.pinned, "codex") == ["codex-desktop"])
    #expect(ids(.builtIn, "cli") == ["amp", "codex"])
    #expect(ids(.all, "personal cli") == ["my-cli"])
    #expect(ids(.pinned, "missing").isEmpty)
}
