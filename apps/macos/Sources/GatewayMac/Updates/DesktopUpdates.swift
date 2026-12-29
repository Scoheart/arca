import AppKit
import Observation

@MainActor @Observable final class DesktopUpdates {
    nonisolated static let interval = 6 * 60 * 60
    private let defaults: UserDefaults
    private let fetch: @Sendable (URL, Int) async throws -> Data
    private let cache: URL
    private var timer: Task<Void, Never>?
    private var request: Task<Void, Never>?
    private(set) var release: UpdateRelease?
    private(set) var ready = false
    private(set) var waiting = false
    private(set) var restarting = false
    private(set) var message = "Check for a new version of Agent Gateway."
    private(set) var checked: Date?
    var busy: Bool { request != nil }
    let current: String
    var automatic: Bool {
        didSet {
            defaults.set(automatic, forKey: "updates.check")
            if automatic { schedule() } else { timer?.cancel(); timer = nil }
        }
    }
    var autoDownload: Bool {
        didSet { defaults.set(autoDownload, forKey: "updates.download") }
    }

    init(defaults: UserDefaults = .standard,
         current: String = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.0.0",
         cache: URL = URL.cachesDirectory.appending(path: "com.scoheart.agent-gateway/Updates"),
         fetch: @escaping @Sendable (URL, Int) async throws -> Data = DesktopUpdates.download) {
        self.defaults = defaults
        self.current = current
        self.cache = cache
        self.fetch = fetch
        automatic = defaults.object(forKey: "updates.check") as? Bool ?? true
        autoDownload = defaults.bool(forKey: "updates.download")
    }

    func schedule() {
        guard automatic, timer == nil, Bundle.main.bundleIdentifier == UpdateInstaller.bundleID else { return }
        timer = Task { [weak self] in
            while !Task.isCancelled {
                self?.check()
                do { try await Task.sleep(for: .seconds(Self.interval)) } catch { return }
            }
        }
    }

    nonisolated private static func download(_ url: URL, limit: Int) async throws -> Data {
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 60)
        request.setValue("application/octet-stream", forHTTPHeaderField: "Accept")
        let (temp, response) = try await URLSession.shared.download(for: request)
        defer { try? FileManager.default.removeItem(at: temp) }
        guard let http = response as? HTTPURLResponse, http.statusCode == 200,
              http.url?.scheme == "https", let host = http.url?.host(),
              ["github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"].contains(host),
              let size = try temp.resourceValues(forKeys: [.fileSizeKey]).fileSize, size > 0, size <= limit
        else { throw UpdateFailure.network }
        return try Data(contentsOf: temp)
    }

    private var archive: URL { cache.appending(path: "update.tar.gz") }

    func check() {
        guard !busy else { return }
        message = "Checking for updates…"
        request = Task {
            defer { request = nil }
            do {
                let next = try UpdateRelease.decode(await fetch(UpdateRelease.manifestURL, 65536))
                checked = Date()
                release = nil
                ready = false
                guard try UpdateRelease.newer(next.version, than: current) else {
                    message = "Agent Gateway is up to date."
                    try? FileManager.default.removeItem(at: archive)
                    return
                }
                release = next
                let file = archive
                ready = await Task.detached(priority: .utility) {
                    guard let data = try? Data(contentsOf: file) else { return false }
                    return (try? next.verify(data)) != nil
                }.value
                message = ready ? "Version \(next.version) is ready to install." : "Version \(next.version) is available."
                if automatic && autoDownload && !ready { try await save(next) }
            } catch { message = error.localizedDescription }
        }
    }

    func downloadUpdate() {
        guard let release, !busy else { return }
        request = Task {
            defer { request = nil }
            do { try await save(release) } catch { message = error.localizedDescription }
        }
    }

    private func save(_ release: UpdateRelease) async throws {
        message = "Downloading and verifying \(release.version)…"
        let data = try await fetch(release.url, 256 * 1024 * 1024)
        let file = archive
        try await Task.detached(priority: .utility) {
            try release.verify(data)
            try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            try data.write(to: file, options: .atomic)
        }.value
        ready = true
        message = "Version \(release.version) is ready to install."
    }

    func cancelWait() {
        if waiting { request?.cancel() }
    }

    static func waitForIdle(check: () async -> Bool, pause: () async throws -> Void) async throws {
        while true {
            try Task.checkCancellation()
            let safe = await check()
            try Task.checkCancellation()
            if safe { return }
            try await pause()
        }
    }

    func install(store: LibraryStore) {
        guard let release, ready, !busy else { return }
        request = Task {
            defer { request = nil; waiting = false; restarting = false }
            do {
                let app = UpdateInstaller.installed
                try UpdateInstaller.checkLocation(Bundle.main.bundleURL, current: current)
                message = "Verifying the app before restart…"
                let file = archive
                let staged = try await Task.detached(priority: .utility) {
                    try UpdateInstaller.stage(release, archive: file, parent: app.deletingLastPathComponent())
                }.value
                var preserveBackup = false
                defer { if !preserveBackup { try? FileManager.default.removeItem(at: staged.deletingLastPathComponent()) } }
                try await Self.waitForIdle(check: {
                    let idle = await Task.detached { UpdateInstaller.runtimeIdle() }.value
                    return idle && !store.busy && !store.writing && !store.remote.operating && !store.remote.loading &&
                        !NSApp.windows.contains(where: { $0.attachedSheet != nil || $0.isDocumentEdited })
                }, pause: {
                    waiting = true
                    message = "Waiting for Gateway to be idle. Check the local service and close open dialogs. Retrying every 30 seconds."
                    try await Task.sleep(for: .seconds(30))
                })
                waiting = false
                try UpdateInstaller.checkLocation(Bundle.main.bundleURL, current: current)
                restarting = true
                message = "Restarting Agent Gateway…"
                do {
                    try await UpdateInstaller.swap(app, staged) {
                        try await UpdateInstaller.relaunch(version: release.version)
                    }
                } catch UpdateFailure.rollback(let backup) {
                    preserveBackup = true
                    throw UpdateFailure.rollback(backup)
                }
                try? FileManager.default.removeItem(at: file)
                try? FileManager.default.removeItem(at: staged.deletingLastPathComponent())
                NSApp.terminate(nil)
            } catch is CancellationError { message = "Installation postponed." }
            catch { message = error.localizedDescription }
        }
    }
}
