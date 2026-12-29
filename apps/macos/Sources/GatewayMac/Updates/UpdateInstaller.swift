import AppKit
import Darwin
import GatewayCore

enum UpdateInstaller {
    static let installed = URL(fileURLWithPath: "/Applications/Agent Gateway.app", isDirectory: true)
    static let bundleID = "com.scoheart.agent-gateway"

    static func idle(status: RemoteJSON, runtime: RemoteJSON, approvals: RemoteJSON) -> Bool {
        blocker(status: status, runtime: runtime, approvals: approvals) == nil
    }

    static func blocker(status: RemoteJSON, runtime: RemoteJSON, approvals: RemoteJSON) -> String? {
        let invalid = "Gateway returned incomplete activity data. Check the local service."
        guard let active = status["concurrency"]?["active"]?.intValue, active >= 0,
              let approvals = approvals.arrayValue, let cloud = runtime["cloudActive"]?.objectValue,
              cloud.values.allSatisfy({ ($0.intValue ?? -1) >= 0 }) else { return invalid }
        if active > 0 { return "Local requests in progress: \(active)." }
        if !approvals.isEmpty { return "Local approvals waiting: \(approvals.count). Review them in Remote." }
        if cloud.values.contains(where: { ($0.intValue ?? 0) > 0 }) { return "A cloud request is still running." }
        for (key, label) in [("pendingApprovals", "approvals"), ("pendingEvents", "events"), ("pendingReceipts", "receipts")] {
            guard let count = runtime[key]?.intValue, count >= 0 else { return invalid }
            if count > 0 { return "Gateway has \(count) pending \(label)." }
        }
        return nil
    }

    static func runtimeBlocker(client: RemoteGatewayClient = RemoteGatewayClient(timeout: 2)) -> String? {
        // A standalone desktop has no control socket. Existing but unreachable endpoints must not pass.
        let endpoint = client.socketURL
        var entry = stat()
        if lstat(endpoint.deletingLastPathComponent().path, &entry) != 0 {
            if errno == ENOENT { return nil }
        } else if (entry.st_mode & S_IFMT) == S_IFDIR, entry.st_uid == getuid(),
                  lstat(endpoint.path, &entry) != 0, errno == ENOENT { return nil }
        do {
            return try blocker(status: client.request(op: "status"), runtime: client.request(op: "runtime-status"),
                               approvals: client.request(op: "approvals"))
        } catch { return "Cannot verify activity. Check the local Gateway service and its control socket." }
    }

    static func checkLocation(_ app: URL, current: String) throws {
        let parent = app.deletingLastPathComponent()
        guard app.standardizedFileURL.path == installed.path, app.resolvingSymlinksInPath().path == installed.path,
              try parent.resourceValues(forKeys: [.volumeIsReadOnlyKey]).volumeIsReadOnly == false,
              FileManager.default.isWritableFile(atPath: parent.path),
              try info(app)["CFBundleShortVersionString"] as? String == current,
              try info(app)["CFBundleIdentifier"] as? String == bundleID else { throw UpdateFailure.location }
    }

    private static func info(_ url: URL) throws -> [String: Any] {
        let data = try Data(contentsOf: url.appending(path: "Contents/Info.plist"))
        guard let values = try PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any]
        else { throw UpdateFailure.invalidApp }
        return values
    }

    private static func run(_ tool: String, _ args: [String]) throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: tool)
        process.arguments = args
        process.environment = ["PATH": "/usr/bin:/bin", "LC_ALL": "C"]
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { throw UpdateFailure.invalidApp }
    }

    // Stage on the destination volume. Extract only bytes authenticated in this call.
    static func stage(_ release: UpdateRelease, archive: URL, parent: URL) throws -> URL {
        let fm = FileManager.default
        let data = try Data(contentsOf: archive)
        try release.verify(data)
        let folder = parent.appending(path: ".agent-gateway-update-" + UUID().uuidString, directoryHint: .isDirectory)
        try fm.createDirectory(at: folder, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        do {
            let tar = folder.appending(path: "update.tar.gz")
            try data.write(to: tar, options: .withoutOverwriting)
            try run("/usr/bin/tar", ["-xzf", tar.path, "-C", folder.path])
            try fm.removeItem(at: tar)
            let app = folder.appending(path: "Agent Gateway.app", directoryHint: .isDirectory)
            let plist = try info(app)
            guard app.resolvingSymlinksInPath().path == app.standardizedFileURL.path,
                  plist["CFBundleIdentifier"] as? String == bundleID,
                  plist["CFBundleExecutable"] as? String == "GatewayMac",
                  plist["CFBundleShortVersionString"] as? String == release.version,
                  plist["CFBundleVersion"] as? String == release.version,
                  try String(contentsOf: app.appending(path: "Contents/Resources/version.txt"), encoding: .utf8)
                    .trimmingCharacters(in: .whitespacesAndNewlines) == release.version else { throw UpdateFailure.invalidApp }
            try run("/usr/bin/codesign", ["--verify", "--deep", "--strict", app.path])
            for binary in ["GatewayMac", "agent-gateway"] {
                try run("/usr/bin/lipo", [app.appending(path: "Contents/MacOS/" + binary).path, "-verify_arch", "arm64"])
            }
            return app
        } catch {
            try? fm.removeItem(at: folder)
            throw error
        }
    }

    private static func exchange(_ app: URL, _ staged: URL) throws {
        guard renamex_np(app.path, staged.path, UInt32(RENAME_SWAP)) == 0 else {
            throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }
    }

    @MainActor static func swap(_ app: URL, _ staged: URL, launch: () async throws -> Void) async throws {
        try exchange(app, staged)
        do { try await launch() }
        catch {
            do { try exchange(app, staged) }
            catch { throw UpdateFailure.rollback(staged) }
            throw UpdateFailure.launch
        }
    }

    private static let tokenKey = "AGENT_GATEWAY_UPDATE_TOKEN"

    private static func receipt(_ token: UUID) -> URL {
        URL.cachesDirectory.appending(path: "agent-gateway-ready-" + token.uuidString)
    }

    @MainActor static func acknowledgeLaunch() {
        guard let value = ProcessInfo.processInfo.environment[tokenKey], let token = UUID(uuidString: value),
              let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String
        else { return }
        try? Data(version.utf8).write(to: receipt(token), options: .atomic)
    }

    // The original app remains alive until the new window has loaded its workspace.
    @MainActor static func relaunch(version: String) async throws {
        let token = UUID()
        let ready = receipt(token)
        defer { try? FileManager.default.removeItem(at: ready) }
        let config = NSWorkspace.OpenConfiguration()
        config.createsNewApplicationInstance = true
        config.environment = [tokenKey: token.uuidString]
        let next = try await NSWorkspace.shared.openApplication(at: installed, configuration: config)
        guard next.processIdentifier != getpid(), next.bundleIdentifier == bundleID else { throw UpdateFailure.launch }
        for _ in 0..<150 {
            if next.isTerminated { throw UpdateFailure.launch }
            if next.isFinishedLaunching, (try? Data(contentsOf: ready)) == Data(version.utf8) { return }
            try await Task.sleep(for: .milliseconds(200))
        }
        next.terminate()
        throw UpdateFailure.launch
    }
}
