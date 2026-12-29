import Foundation
import Testing
@testable import GatewayCore
@testable import GatewayMac

@Test func updateVersionAndSchedule() throws {
    #expect(try UpdateRelease.newer("5.10.0", than: "5.9.9"))
    #expect(try !UpdateRelease.newer("5.2.2", than: "5.2.2"))
    #expect(try !UpdateRelease.newer("5.2.1", than: "5.2.2"))
    for invalid in ["5.2", "5.2.3-beta", "5.2.3.4", "05.2.3", "5.2.-1", "../latest"] {
        #expect(throws: UpdateFailure.self) { try UpdateRelease.newer(invalid, than: "5.2.2") }
    }
    #expect(DesktopUpdates.interval == 21600)
}

@Test func updateManifestRejectsUntrustedAndReplayedMetadata() throws {
    let manifest = try fixtureManifest()
    let valid = try UpdateRelease.decode(manifest)
    #expect(valid.version == "5.2.2")
    let source = String(decoding: manifest, as: UTF8.self)
    for (from, to) in [("github.com", "example.org"), ("darwin-aarch64", "linux"), ("5.2.2", "5.3.0"), ("signature", "unsigned")] {
        let changed = Data(source.replacingOccurrences(of: from, with: to).utf8)
        #expect(throws: (any Error).self) { try UpdateRelease.decode(changed) }
    }
    #expect(throws: UpdateFailure.self) { try valid.verify(Data("tampered".utf8)) }
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    let key = try String(contentsOf: root.appending(path: ".github/agent-gateway-updater.pub"), encoding: .utf8)
    #expect(key.split(separator: "\n").last.map(String.init) == UpdateRelease.publicKey)
}

@Test func updateRequiresCompleteIdleSnapshot() {
    let status = RemoteJSON.object(["concurrency": .object(["active": .integer(0)])])
    let idle: [String: RemoteJSON] = ["pendingEvents": .integer(0), "pendingReceipts": .integer(0),
        "pendingApprovals": .integer(0), "cloudActive": .object(["agent": .integer(0)])]
    func allowed(_ runtime: [String: RemoteJSON], _ local: RemoteJSON = .array([])) -> Bool {
        UpdateInstaller.idle(status: status, runtime: .object(runtime), approvals: local)
    }
    #expect(allowed(idle))
    #expect(!allowed(idle, .array([.object([:])])))
    #expect(!allowed(idle, .null))
    #expect(!UpdateInstaller.idle(status: .object(["concurrency": .object(["active": .integer(1)])]),
                                  runtime: .object(idle), approvals: .array([])))
    for key in idle.keys {
        var changed = idle
        changed[key] = nil
        #expect(!allowed(changed))
        changed[key] = key == "cloudActive" ? .object(["agent": .integer(1)]) : .integer(1)
        #expect(!allowed(changed))
    }
}

@MainActor @Test func updateSwapsAtomicallyAndRollsBackFailedLaunch() async throws {
    let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
    defer { try? FileManager.default.removeItem(at: root) }
    let app = root.appending(path: "installed.app"), staged = root.appending(path: "new.app")
    try Data("old".utf8).write(to: app)
    try Data("new".utf8).write(to: staged)
    do {
        try await UpdateInstaller.swap(app, staged) {
            #expect(try Data(contentsOf: app) == Data("new".utf8))
            throw UpdateFailure.launch
        }
        Issue.record("Expected rollback")
    } catch UpdateFailure.launch {}
    #expect(try Data(contentsOf: app) == Data("old".utf8))
    try await UpdateInstaller.swap(app, staged) {}
    #expect(try Data(contentsOf: app) == Data("new".utf8))
    #expect(try Data(contentsOf: staged) == Data("old".utf8))
}

private func fixtureManifest() throws -> Data {
    Data(#"""
{
  "version": "5.2.2",
  "notes": "Agent Gateway v5.2.2 — https://github.com/Scoheart/agent-gateway/releases/tag/v5.2.2",
  "pub_date": "2026-12-29T06:32:04Z",
  "platforms": {
    "darwin-aarch64": {
      "signature": "dW50cnVzdGVkIGNvbW1lbnQ6IHNpZ25hdHVyZSBmcm9tIHRhdXJpIHNlY3JldCBrZXkKUlVUMU9TN1F5ajBCK1dybDZVemhmVEZ0a0c5aXR4eXRqdUJVNDAraTg3ZUF0b2dUdCtKeGpYYU1obmlwV1ZidWs1SnFrMzJBd296TUFZUUtHSFozWGIvNjg0elZOQ3Nub2dNPQp0cnVzdGVkIGNvbW1lbnQ6IHRpbWVzdGFtcDoxNzk4NTI2MDc2CWZpbGU6QWdlbnQtR2F0ZXdheS1BdXRvVXBkYXRlLXY1LjIuMi1tYWNPUy1BcHBsZS1TaWxpY29uLmFwcC50YXIuZ3oJdmVyc2lvbjo1LjIuMgpTRXpqSHJFSHUzd3R4YVZXQUNDWFBiOWhaOFQ5YzFpSC9Ndktpdm03UHYwQ1pCZFY2MTV3UTdXVStkaGFMaG9rd2t6WmJiZlFEVnhDUUdrZkZYMjREUT09Cg==",
      "url": "https://github.com/Scoheart/agent-gateway/releases/download/v5.2.2/Agent-Gateway-AutoUpdate-v5.2.2-macOS-Apple-Silicon.app.tar.gz"
    }
  }
}

"""#.utf8)
}

@MainActor @Test func settingsAndMenuShareOneUpdater() throws {
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().appending(path: "Sources/GatewayMac")
    let app = try String(contentsOf: root.appending(path: "App/GatewayMacApp.swift"), encoding: .utf8)
    let settings = try String(contentsOf: root.appending(path: "Views/GatewaySettingsView.swift"), encoding: .utf8)
    #expect(app.contains("Check for Updates…"))
    #expect(app.contains("updates.schedule()"))
    #expect(app.contains("GatewaySettingsView(store: store, updates: updates)"))
    #expect(settings.contains("$updates.automatic"))
    #expect(settings.contains("$updates.autoDownload"))
    #expect(settings.contains("updates.install(store: store)"))
}

@MainActor @Test func updatePreferencesAndManualDownload() async throws {
    let suite = "Gateway.Updates." + UUID().uuidString
    let defaults = UserDefaults(suiteName: suite)!
    defer { defaults.removePersistentDomain(forName: suite) }
    let cache = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: cache) }
    let updater = DesktopUpdates(defaults: defaults, current: "5.2.1", cache: cache) { url, _ in
        if url == UpdateRelease.manifestURL { return try fixtureManifest() }
        return Data("bad payload".utf8)
    }
    #expect(updater.automatic && !updater.autoDownload)
    updater.automatic = false
    updater.autoDownload = true
    let next = DesktopUpdates(defaults: defaults, current: "5.2.1")
    #expect(!next.automatic && next.autoDownload)
    updater.check()
    while updater.busy { await Task.yield() }
    #expect(updater.release?.version == "5.2.2")
    #expect(updater.message.contains("available"))
    updater.downloadUpdate()
    while updater.busy { await Task.yield() }
    #expect(!updater.ready && updater.message.contains("signature"))
    #expect(!FileManager.default.fileExists(atPath: cache.path))
}

@Test func installRefusesTransientAppLocations() {
    for location in ["/Volumes/Agent Gateway/Agent Gateway.app", "/private/tmp/AppTranslocation/Agent Gateway.app",
                     "/Applications/Agent Gateway Dev.app"] {
        #expect(throws: UpdateFailure.self) {
            try UpdateInstaller.checkLocation(URL(fileURLWithPath: location), current: "5.2.1")
        }
    }
}

@MainActor @Test(.enabled(if: ProcessInfo.processInfo.environment["GATEWAY_TEST_SIGNED_PACKAGE"] != nil))
func signedReleaseDownloadsCachesAndStagesOffline() async throws {
    let path = try #require(ProcessInfo.processInfo.environment["GATEWAY_TEST_SIGNED_PACKAGE"])
    let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
    defer { try? FileManager.default.removeItem(at: root) }
    let suite = "Gateway.Updates." + UUID().uuidString
    let defaults = UserDefaults(suiteName: suite)!
    defer { defaults.removePersistentDomain(forName: suite) }
    let updater = DesktopUpdates(defaults: defaults, current: "5.2.1", cache: root) { url, _ in
        if url == UpdateRelease.manifestURL { return try fixtureManifest() }
        return try Data(contentsOf: URL(fileURLWithPath: path))
    }
    updater.autoDownload = true
    updater.check()
    while updater.busy { try await Task.sleep(for: .milliseconds(10)) }
    try #require(updater.ready, "\(updater.message)")
    let release = try #require(updater.release)
    let staged = try UpdateInstaller.stage(release, archive: root.appending(path: "update.tar.gz"),
                                           parent: root.resolvingSymlinksInPath())
    #expect(FileManager.default.isExecutableFile(atPath: staged.appending(path: "Contents/MacOS/GatewayMac").path))
    let cached = DesktopUpdates(defaults: defaults, current: "5.2.1", cache: root) { url, _ in
        #expect(url == UpdateRelease.manifestURL)
        return try fixtureManifest()
    }
    cached.check()
    while cached.busy { try await Task.sleep(for: .milliseconds(10)) }
    #expect(cached.ready)
}

@MainActor @Test func deferredInstallRetriesUntilIdleAndCanBePostponed() async throws {
    var checks = 0
    var waits = 0
    try await DesktopUpdates.waitForIdle(check: {
        checks += 1
        return checks == 3
    }, pause: { waits += 1 })
    #expect(checks == 3 && waits == 2)
    do {
        try await DesktopUpdates.waitForIdle(check: { false }, pause: { throw CancellationError() })
        Issue.record("Postponement must not authorize installation")
    } catch is CancellationError {}
}

@MainActor @Test func repeatedCheckCoalescesAndDoesNotOfferDowngrade() async throws {
    let suite = "Gateway.Updates." + UUID().uuidString
    let defaults = UserDefaults(suiteName: suite)!
    defer { defaults.removePersistentDomain(forName: suite) }
    actor Counter {
        var count = 0
        func bump() { count += 1 }
    }
    let counter = Counter()
    let folder = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    let updater = DesktopUpdates(defaults: defaults, current: "5.3.0", cache: folder) { _, _ in
        await counter.bump()
        return try fixtureManifest()
    }
    updater.check()
    updater.check()
    while updater.busy { await Task.yield() }
    #expect(await counter.count == 1)
    #expect(updater.release == nil && !updater.ready)
}
