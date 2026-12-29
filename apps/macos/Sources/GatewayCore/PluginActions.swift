import Foundation

extension PluginManager {
    private func executable(_ host: PluginHost) throws -> URL {
        if let url = executables[host] { return url }
        let paths = [home.appending(path: ".local/bin"), home.appending(path: ".opencode/bin"),
                     URL(filePath: "/opt/homebrew/bin"), URL(filePath: "/usr/local/bin")]
        for dir in paths {
            let url = dir.appending(path: host.tool)
            if FileManager.default.isExecutableFile(atPath: url.path) { return url }
        }
        throw PluginFailure.missing(host.tool)
    }

    /// Use a clean working directory. Native command output can contain tokens
    /// and file contents, so it is never returned to the UI or retained in logs.
    @discardableResult
    func run(_ host: PluginHost, _ arguments: [String], capture: Bool = false, staging: URL? = nil) throws -> String {
        let command = Process()
        command.executableURL = try executable(host)
        command.arguments = arguments
        let cwd = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        try FileManager.default.createDirectory(at: cwd, withIntermediateDirectories: false,
                                               attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: cwd) }
        command.currentDirectoryURL = cwd
        var env = ProcessInfo.processInfo.environment.filter {
            ["LANG", "TMPDIR", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "USER", "LOGNAME"].contains($0.key)
        }
        env["HOME"] = home.path
        env["PATH"] = "\(home.path)/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        env["CODEX_HOME"] = base(.codex).path
        env["CLAUDE_CONFIG_DIR"] = base(.claude).path
        env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
        env["XDG_CONFIG_HOME"] = (staging ?? home.appending(path: ".config")).path
        env["XDG_DATA_HOME"] = home.appending(path: ".local/share").path
        env["XDG_STATE_HOME"] = home.appending(path: ".local/state").path
        env["XDG_CACHE_HOME"] = home.appending(path: ".cache").path
        env["GIT_TERMINAL_PROMPT"] = "0"
        command.environment = env
        command.standardInput = FileHandle.nullDevice
        command.standardError = FileHandle.nullDevice
        let output = cwd.appending(path: "help")
        if capture {
            try Data().write(to: output, options: .withoutOverwriting)
            command.standardOutput = try FileHandle(forWritingTo: output)
        } else { command.standardOutput = FileHandle.nullDevice }
        let done = DispatchSemaphore(value: 0)
        command.terminationHandler = { _ in done.signal() }
        try command.run()
        if done.wait(timeout: .now() + 120) == .timedOut {
            if command.isRunning { command.terminate() }
            throw PluginFailure.timedOut
        }
        guard command.terminationStatus == 0 else { throw PluginFailure.command(host.tool, command.terminationStatus) }
        return capture ? try String(contentsOf: output, encoding: .utf8) : ""
    }

    public func install(_ selector: String, on host: PluginHost) throws {
        guard host.accepts(selector) else { throw PluginFailure.invalid }
        guard try !list(host).contains(where: { matches($0, selector) && $0.scope == .user && !$0.fileBased }) else {
            throw PluginFailure.duplicate
        }
        try preflight(host)
        switch host {
        case .codex: try run(host, ["plugin", "add", selector, "--json"])
        case .claude: try run(host, ["plugin", "install", selector, "--scope", "user"])
        case .opencode: try installPackage(selector, replacing: nil)
        }
        guard try list(host).contains(where: { matches($0, selector) && $0.scope == .user && !$0.fileBased }) else {
            throw PluginFailure.unverified
        }
    }

    private func preflight(_ host: PluginHost) throws {
        let folder = base(host)
        _ = try io.validateNativePath(folder, home: home)
        let files: [String]
        switch host {
        case .claude: files = ["settings.json", "plugins/installed_plugins.json"]
        case .codex: files = ["config.toml"]
        case .opencode: files = ["opencode.json"]
        }
        for file in files {
            let url = folder.appending(path: file)
            if let bytes = try contents(url) { try io.backup(bytes, file: url) }
        }
    }

    private func matches(_ row: NativePlugin, _ selector: String) -> Bool {
        row.host == .opencode && !row.fileBased
            ? Self.npmName(row.selector) == Self.npmName(selector) : row.selector == selector
    }

    public func perform(_ action: PluginAction, item: NativePlugin, replacement: URL? = nil) throws {
        guard item.editable, action != .install else { throw PluginFailure.unsupported }
        let rows = try list(item.host).filter {
            $0.scope == .user && $0.fileBased == item.fileBased && matches($0, item.selector)
        }
        guard rows.count == 1, rows.first == item else { throw WorkspaceError.stale }
        if action == .enable && item.enabled == true || action == .disable && item.enabled == false { return }
        switch item.host {
        case .codex: try performCodex(action, item)
        case .claude:
            try preflight(.claude)
            var args = ["plugin", action.rawValue.lowercased(), item.selector, "--scope", "user"]
            if action == .remove { args.append("--keep-data") }
            try run(.claude, args)
        case .opencode:
            if item.fileBased { try modifyScript(item, action: action, replacement: replacement) }
            else {
                try preflight(.opencode)
                try modifyPackage(item, action: action)
            }
        }
        let after = try list(item.host).first {
            $0.scope == .user && $0.fileBased == item.fileBased && matches($0, item.selector)
        }
        switch action {
        case .enable, .disable:
            guard after?.enabled == (action == .enable) else { throw PluginFailure.unverified }
        case .remove: guard after == nil else { throw PluginFailure.unverified }
        case .update:
            guard let after, after.enabled == item.enabled else { throw PluginFailure.unverified }
        case .install: throw PluginFailure.invalid
        }
    }

    private func performCodex(_ action: PluginAction, _ item: NativePlugin) throws {
        guard let original = try contents(item.config) else { throw WorkspaceError.stale }
        let settings = try CodexPluginSettings(original)
        switch action {
        case .enable, .disable:
            let bytes = try settings.changing(item.selector, to: action == .enable)
            try io.writeNativeBytes(bytes, expected: original, at: item.config)
        case .remove:
            try preflight(.codex)
            try run(.codex, ["plugin", "remove", item.selector, "--json"])
        case .update:
            try preflight(.codex)
            if settings.gitMarkets.contains(item.source) {
                try run(.codex, ["plugin", "marketplace", "upgrade", item.source])
            }
            try run(.codex, ["plugin", "add", item.selector, "--json"])
            if item.enabled == false, let current = try contents(item.config) {
                let parsed = try CodexPluginSettings(current)
                if parsed.value(item.selector) == true {
                    try io.writeNativeBytes(parsed.changing(item.selector, to: false), expected: current, at: item.config)
                }
            }
        case .install: throw PluginFailure.invalid
        }
    }
}
