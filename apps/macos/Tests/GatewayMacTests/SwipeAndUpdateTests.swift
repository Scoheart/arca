import Foundation
import Testing
@testable import GatewayCore
@testable import GatewayMac

struct SwipeAndUpdateTests {
    @Test func controlledHorizontalGestures() {
        var swipe = CardSwipe()
        #expect(swipe.input(x: -3, y: 2, phase: .began) == nil)
        #expect(swipe.input(x: -22, y: 0, phase: .changed) == nil)
        #expect(swipe.input(x: -21, y: 1, phase: .changed) == 1)
        #expect(swipe.input(x: -210, y: 1, phase: .changed) == nil)
        #expect(swipe.input(x: 0, y: 0, phase: .ended) == nil)
        #expect(swipe.input(x: -150, y: 0, phase: .changed, momentum: true) == nil)
        #expect(swipe.input(x: 52, y: 3, phase: .began) == -1)
        #expect(swipe.input(x: 1, y: 20, phase: .began) == nil)
        #expect(swipe.input(x: 90, y: 2, phase: .changed) == nil)
        #expect(swipe.input(x: 50, y: 42, phase: .began) == nil)
        #expect(swipe.input(x: 24, y: 0, phase: .began) == nil)
        #expect(swipe.input(x: -24, y: 0, phase: .changed) == nil)
        #expect(swipe.input(x: 80, y: 0, phase: .cancelled) == nil)
        #expect(swipe.input(x: 80, y: 0, phase: .changed) == nil)
    }

    @Test func standaloneDoesNotWaitButBrokenEndpointBlocks() throws {
        let home = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        let client = RemoteGatewayClient(home: home)
        defer { try? FileManager.default.removeItem(at: home) }
        try FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
        #expect(UpdateInstaller.runtimeBlocker(client: client) == nil)
        try FileManager.default.createDirectory(at: client.socketURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        #expect(UpdateInstaller.runtimeBlocker(client: client) == nil)
        try Data().write(to: client.socketURL)
        #expect(UpdateInstaller.runtimeBlocker(client: client) != nil)
    }

    @Test func preciseReasons() {
        let status = RemoteJSON.object(["concurrency": .object(["active": .integer(0)])])
        var fields: [String: RemoteJSON] = ["pendingEvents": .integer(0), "pendingReceipts": .integer(2),
            "pendingApprovals": .integer(0), "cloudActive": .object([:])]
        #expect(UpdateInstaller.blocker(status: status, runtime: .object(fields), approvals: .array([]))?.contains("2 pending receipts") == true)
        fields["pendingReceipts"] = .integer(0)
        #expect(UpdateInstaller.blocker(status: status, runtime: .object(fields), approvals: .array([])) == nil)
        fields["cloudActive"] = .object(["private": .integer(1)])
        #expect(UpdateInstaller.blocker(status: status, runtime: .object(fields), approvals: .array([]))?.contains("cloud") == true)
        fields["cloudActive"] = .null
        #expect(UpdateInstaller.blocker(status: status, runtime: .object(fields), approvals: .array([])) != nil)
    }

    @MainActor @Test func indefiniteWaitPostponesWithoutInstalling() async throws {
        var calls = 0
        do {
            try await DesktopUpdates.waitForIdle(limit: 3, check: { calls += 1; return false }, pause: {})
            Issue.record("Busy checks must not authorize restart")
        } catch is UpdateWaitExpired { #expect(calls == 3) }
    }
}

extension SwipeAndUpdateTests {
    @MainActor @Test func retryNowWakesDelayWithoutApprovingInstallation() async throws {
        let updates = DesktopUpdates()
        var checks = 0
        try await DesktopUpdates.waitForIdle(limit: 3, check: {
            checks += 1
            return checks == 3
        }, pause: {
            let start = ContinuousClock.now
            Task { @MainActor in updates.retryNow() }
            try await updates.delayRetry()
            #expect(start.duration(to: .now) < .seconds(2))
        })
        #expect(checks == 3)
    }

    @Test func missingEndpointUnderSymlinkIsNotStandalone() throws {
        let home = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: home) }
        try FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
        let client = RemoteGatewayClient(home: home)
        try FileManager.default.createSymbolicLink(at: client.socketURL.deletingLastPathComponent(),
                                                    withDestinationURL: home.appending(path: "missing"))
        #expect(UpdateInstaller.runtimeBlocker(client: client) != nil)
    }
}
