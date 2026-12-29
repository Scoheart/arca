import Testing
import Foundation
@testable import GatewayCore

@Suite struct RuntimeConsoleTests {
    @Test func separateCloudFromRemote() throws {
        let snapshot = try JSONDecoder().decode(RemoteJSON.self, from: Data(#"{"bound":true,"connected":true,"allowedAgents":["a","b"],"cloudOnlyAgents":["b"],"hostAccountValidated":true}"#.utf8))
        let cloud = RuntimeSnapshot(raw: snapshot)
        #expect(cloud.route("b") == "Cloud only")
        #expect(cloud.route("a") == "Cloud allowed")
        #expect(cloud.route("c") == nil)
        #expect(cloud.health == "Sync unverified")
        #expect(RemoteGatewayClient.operations.contains("runtime-status"))
        #expect(!RemoteGatewayClient.operations.contains("runtime-unbind"))
    }

    @Test func activeRemoteWinsOverCloudOnlyFallback() {
        let raw = RemoteJSON.object(["allowedAgents": .array([.string("pi"), .string("claude")]),
                                     "cloudOnlyAgents": .array([.string("pi"), .string("claude")])])
        let snapshot = RuntimeSnapshot(raw: raw, remoteIDs: ["pi"])
        #expect(snapshot.exclusive == ["claude"])
        #expect(snapshot.route("pi") == "Cloud allowed")
        #expect(snapshot.route("claude") == "Cloud only")
    }

    @Test func malformedDecisionNeverReachesSocket() {
        let client = RemoteGatewayClient(socketURL: URL(filePath: "/missing"))
        do {
            try client.resolveApproval(.object(["host": .string("test")]), accept: true)
            Issue.record("Missing identifiers accepted")
        } catch RemoteGatewayError.invalidRequest {} catch { Issue.record("Unexpected error") }
    }

    @Test func parseRuntimeTimestamp() {
        let cloud = RuntimeSnapshot(raw: .object(["lastSyncAt": .string("2026-12-29T02:12:03.800Z")]))
        #expect(cloud.lastSync == Date(timeIntervalSince1970: 1798510323.800))
    }

    @Test func syncFailureOverridesLoop() {
        let snapshot = RuntimeSnapshot(raw: .object(["connected": .bool(true), "bound": .bool(true), "hostAccountValidated": .bool(true), "syncFailures": .integer(1)]))
        #expect(snapshot.health == "Retrying")
    }
}
