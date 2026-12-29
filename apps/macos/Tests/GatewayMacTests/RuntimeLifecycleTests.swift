import Testing
import Foundation
@testable import GatewayMac

struct RuntimeLifecycleTests {
    @Test func automaticLifecycleRespectsOwnershipAndUserChoice() {
        let version = "5.12.0"
        #expect(RuntimePlan.missing.automatic(version) == .install)
        #expect(RuntimePlan.removed.automatic(version) == nil)
        #expect(RuntimePlan.external.automatic(version) == nil)
        #expect(RuntimePlan.managed("5.11.0").automatic(version) == .upgrade)
        #expect(RuntimePlan.managed("5.12.0").automatic(version) == nil)
        #expect(RuntimePlan.managed("5.13.0").automatic(version) == nil)
        #expect(RuntimePlan.managed("5.9.0").automatic(version) == .upgrade)
        #expect(RuntimePlan.managed(nil).automatic(version) == .upgrade)
    }
}

extension RuntimeLifecycleTests {
    @Test func filesystemOwnershipAndRemoval() throws {
        let dir = URL(filePath: "/private/tmp/runtime-plan-" + UUID().uuidString)
        let base = dir.appending(path: "Library/Application Support/Agent Gateway")
        let fm = FileManager.default
        try fm.createDirectory(at: base, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: dir) }
        #expect(RuntimePlan.current(home: dir) == .missing)
        try Data().write(to: base.appending(path: "runtime-removed"))
        #expect(RuntimePlan.current(home: dir) == .removed)
        let root = base.appending(path: "runtime")
        try fm.createDirectory(at: root, withIntermediateDirectories: true)
        #expect(RuntimePlan.current(home: dir) == .external)
        try Data("2\n".utf8).write(to: root.appending(path: "managed-v2"))
        try Data("5.11.0\n".utf8).write(to: root.appending(path: "desktop-version"))
        #expect(RuntimePlan.current(home: dir) == .managed("5.11.0"))
        try fm.createSymbolicLink(at: dir.appending(path: ".agent-gateway"), withDestinationURL: root)
        let link = dir.appending(path: "Library/LaunchAgents/dev.scoheart.agent-gateway.plist")
        try fm.createDirectory(at: link.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data("unrelated".utf8).write(to: link)
        #expect(RuntimePlan.current(home: dir) == .external)
    }
}
