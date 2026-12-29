import AppKit
import Observation

struct UpdateWaitExpired: Error {}

@MainActor @Observable final class DesktopUpdates {
    nonisolated static let interval = 6 * 60 * 60
    private let defaults: UserDefaults
    private let injectedFetch: (@Sendable (URL, Int) async throws -> Data)?
    private(set) var proxy: DesktopProxy
    private let cache: URL
    private var timer: Task<Void, Never>?
    private var retryDelay: Task<Void, Never>?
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
         fetch: (@Sendable (URL, Int) async throws -> Data)? = nil) {
        self.defaults = defaults
        self.current = current
        self.cache = cache
        injectedFetch = fetch
        if let bytes = defaults.data(forKey: DesktopProxy.key) {
            proxy = (try? JSONDecoder().decode(DesktopProxy.self, from: bytes)) ?? DesktopProxy(mode: .http)
        } else { proxy = .system }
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

    func saveProxy(_ draft: DesktopProxy) throws {
        guard !busy else { throw DesktopProxy.Invalid.busy }
        let value = try draft.validated()
        if value == .system { defaults.removeObject(forKey: DesktopProxy.key) }
        else { defaults.set(try JSONEncoder().encode(value), forKey: DesktopProxy.key) }
        proxy = value
    }

    private func fetch(_ url: URL, _ limit: Int) async throws -> Data {
        if let injectedFetch { return try await injectedFetch(url, limit) }
        return try await Self.download(url, limit: limit, proxy: proxy)
    }

    nonisolated static func testProxy(_ draft: DesktopProxy) async throws {
        let data = try await download(UpdateRelease.manifestURL, limit: 65536, proxy: draft, timeout: 15)
        _ = try UpdateRelease.decode(data)
    }

    nonisolated private static func download(_ url: URL, limit: Int, proxy: DesktopProxy, timeout: TimeInterval = 60) async throws -> Data {
        let session = URLSession(configuration: try proxy.configuration())
        defer { session.finishTasksAndInvalidate() }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        request.setValue("application/octet-stream", forHTTPHeaderField: "Accept")
        let (temp, response) = try await session.download(for: request)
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
        if waiting { request?.cancel(); retryDelay?.cancel() }
    }

    func retryNow() {
        retryDelay?.cancel()
    }

    func delayRetry() async throws {
        let delay = Task<Void, Never> { try? await Task.sleep(for: .seconds(5)) }
        retryDelay = delay
        await delay.value
        retryDelay = nil
        try Task.checkCancellation()
    }

    static func waitForIdle(limit: Int = 61, check: () async -> Bool, pause: () async throws -> Void) async throws {
        let deadline = ContinuousClock.now + .seconds(300)
        var remaining = limit
        while true {
            try Task.checkCancellation()
            let safe = await check()
            try Task.checkCancellation()
            guard ContinuousClock.now < deadline else { throw UpdateWaitExpired() }
            if safe { return }
            remaining -= 1
            guard remaining > 0 else { throw UpdateWaitExpired() }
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
                    let runtime = await Task.detached { UpdateInstaller.runtimeBlocker() }.value
                    let reason: String
                    if store.writing { reason = "Saving changes. Wait for the write to finish." }
                    else if store.remote.operating { reason = "A Remote operation is in progress." }
                    else if NSApp.windows.contains(where: { $0.isDocumentEdited }) {
                        reason = "Save your edits before restarting."
                    } else if NSApp.windows.contains(where: { $0.isVisible && $0.attachedSheet?.isVisible == true }) {
                        reason = "Close the open Agent Gateway dialog to continue."
                    } else if let runtime { reason = runtime }
                    else if store.busy || store.remote.loading { reason = "Refreshing Gateway data." }
                    else { return true }
                    message = reason + " Retrying in 5 seconds."
                    return false
                }, pause: {
                    waiting = true
                    try await delayRetry()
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
            } catch is UpdateWaitExpired {
                message = message.replacingOccurrences(of: " Retrying in 5 seconds.", with: "") + " Installation postponed. The verified download is ready to retry."
            } catch is CancellationError { message = "Installation postponed." }
            catch { message = error.localizedDescription }
        }
    }
}
