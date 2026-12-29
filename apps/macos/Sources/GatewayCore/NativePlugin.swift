import Foundation
import CryptoKit

public enum PluginHost: String, CaseIterable, Sendable, Identifiable {
    case codex = "Codex", claude = "Claude Code", opencode = "OpenCode"
    public var id: String { rawValue }
    public var tool: String { self == .claude ? "claude" : rawValue.lowercased() }
    public var folder: String {
        switch self { case .codex: ".codex"; case .claude: ".claude"; case .opencode: ".config/opencode" }
    }
    public var scopeHint: String {
        switch self {
        case .codex: "Shared by Codex CLI, ChatGPT and the Codex IDE integration on this Mac."
        case .claude: "Claude Code user scope on this Mac. Project and managed installs are read only."
        case .opencode: "Shared by OpenCode CLI and Desktop on this Mac."
        }
    }
    public static func agent(_ id: String) -> Self? {
        switch id {
        case "codex", "codex-desktop", "codex-ide": .codex
        case "claude-code": .claude
        case "opencode", "opencode-desktop": .opencode
        default: nil
        }
    }
    public func accepts(_ input: String) -> Bool {
        let part = #"[a-zA-Z0-9][a-zA-Z0-9._-]*"#
        let pattern = self == .opencode ? "(?:@\(part)/)?\(part)(?:@\(part))?" : "\(part)@\(part)"
        return input.utf8.count <= 200 && !input.contains("..") &&
            input.range(of: "\\A" + pattern + "\\z", options: .regularExpression) != nil
    }
}

public enum PluginAction: String, Sendable, Identifiable {
    case install = "Install", update = "Update", enable = "Enable", disable = "Disable", remove = "Uninstall"
    public var id: String { rawValue }
}

public enum PluginScope: String, Sendable {
    case user = "User", project = "Project", local = "Local", managed = "Managed", cache = "Cache only"
}

public struct PluginComponent: Hashable, Sendable {
    public let kind: AssetCategory
    public let name: String
}

public struct NativePlugin: Identifiable, Sendable, Equatable {
    public let host: PluginHost
    public let selector: String
    public let scope: PluginScope
    public let enabled: Bool?
    public let path: URL?
    public let config: URL
    public var version: String?
    public var summary = ""
    public var components = [PluginComponent]()
    public var dependencies = [String]()
    public var permissions = [String]()
    public var issue: String?
    var revision: String
    var instance = ""
    public var fileBased: Bool { host == .opencode && path != nil }
    public var editable: Bool { scope == .user && (fileBased || host.accepts(selector)) }
    public var id: String { [host.tool, selector, scope.rawValue, instance].joined(separator: ":") }
    public var title: String { host == .opencode ? selector : String(selector.prefix { $0 != "@" }) }
    public var source: String {
        if fileBased { return "Local file" }
        if host == .opencode { return "npm" }
        return selector.split(separator: "@").last.map(String.init) ?? host.rawValue
    }
    public var state: String {
        if scope == .cache { return scope.rawValue }
        if let enabled { return enabled ? "Enabled" : "Disabled" }
        return "Unknown"
    }
}

enum PluginFailure: LocalizedError {
    case invalid, missing(String), command(String, Int32), timedOut, unsupported, unverified, duplicate
    var errorDescription: String? {
        switch self {
        case .invalid: "Invalid plugin name, source or file. Review the host and try again."
        case .missing(let tool): "Install the native \(tool) CLI to manage these plugins."
        case .command(let tool, let code): "\(tool) exited with status \(code). Check the marketplace, version and native sign-in."
        case .timedOut: "The native plugin command timed out. Check the host before retrying."
        case .unsupported: "This configuration cannot be edited safely. Use the native plugin manager."
        case .unverified: "Could not verify the requested state. Refresh and review the native configuration."
        case .duplicate: "This plugin is already installed. Use Update instead."
        }
    }
}

public struct PluginManager: Sendable {
    let home: URL
    let io: NativeProjection
    let executables: [PluginHost: URL]

    public init(home: URL, workspace: URL? = nil) {
        self.init(home: home, workspace: workspace, executables: [:])
    }

    init(home: URL, workspace: URL? = nil, executables: [PluginHost: URL]) {
        self.home = home.standardizedFileURL
        self.executables = executables
        io = NativeProjection(store: GatewayWorkspaceStore(root: workspace ?? home.appending(path: ".agent-gateway/workspace"), home: home))
    }

    func base(_ host: PluginHost) -> URL { home.appending(path: host.folder) }
    func digest(_ data: Data) -> String { SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined() }

    func contents(_ url: URL) throws -> Data? {
        guard try io.validateNativePath(url.deletingLastPathComponent(), home: home) else { return nil }
        var info = stat()
        if lstat(url.path, &info) != 0 {
            if errno == ENOENT { return nil }
            throw PluginFailure.unsupported
        }
        guard info.st_uid == getuid(), info.st_mode & S_IFMT == S_IFREG else { throw PluginFailure.unsupported }
        return try io.readNativeBytes(url)
    }

    func object(_ bytes: Data?) throws -> Object {
        guard let bytes else { return [:] }
        guard JSONKeyScanner(bytes).isUnambiguous,
              let value = try JSONSerialization.jsonObject(with: bytes) as? Object else { throw PluginFailure.unsupported }
        return value
    }

    func children(_ parent: URL) -> [URL] {
        guard (try? io.validateNativePath(parent, home: home)) == true else { return [] }
        return ((try? FileManager.default.contentsOfDirectory(at: parent, includingPropertiesForKeys: nil,
                                                             options: [.skipsHiddenFiles])) ?? [])
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
    }

    public func list(_ host: PluginHost) throws -> [NativePlugin] {
        let rows: [NativePlugin]
        switch host {
        case .codex: rows = try codexPlugins()
        case .claude: rows = try claudePlugins()
        case .opencode: rows = try openCodePlugins()
        }
        return rows.sorted {
            if ($0.scope == .cache) != ($1.scope == .cache) { return $1.scope == .cache }
            return $0.id.localizedStandardCompare($1.id) == .orderedAscending
        }
    }
}
