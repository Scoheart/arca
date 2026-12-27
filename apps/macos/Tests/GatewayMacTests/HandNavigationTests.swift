import Foundation
import Testing
@testable import GatewayCore
@testable import GatewayMac

@MainActor
@Test func shortcutUsesTheDestinationWhileTheHandIsStillMoving() throws {
    let suite = "AgentGateway.HandTests.\(UUID().uuidString)"
    let defaults = try #require(UserDefaults(suiteName: suite))
    defer { defaults.removePersistentDomain(forName: suite) }
    let store = LibraryStore(defaults: defaults)
    store.ordered = ["first", "middle", "last"].map { id in
        Agent(id: id, name: id, kind: "CLI", logo: "", custom: false,
              categories: [.models, .mcp, .skills], version: nil, installed: true)
    }
    store.snapshot.agents = store.ordered
    store.current = "first"
    store.selectHandSlot(-1)
    #expect(store.current == "last")
    store.selectHandSlot(0)
    store.selectHandSlot(1)
    // Command-Return can arrive before even the first display tick.
    store.open(store.current)
    #expect(store.route == .detail)
    #expect(store.selection?.id == "middle")
    #expect(defaults.string(forKey: "selection") == "middle")
}
