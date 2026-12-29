import Foundation

extension PluginManager {
    var openConfig: URL { base(.opencode).appending(path: "opencode.json") }
    var openScripts: URL { base(.opencode).appending(path: "plugins") }
    var disabledPackages: URL { io.store.root.appending(path: "plugins/opencode-disabled.json") }

    private struct PausedPackages: Codable {
        var disabled = [String]()
        var order = [String]()

        init(_ data: Data?) throws {
            if let data {
                guard JSONKeyScanner(data).isUnambiguous else { throw PluginFailure.unsupported }
                self = try JSONDecoder().decode(Self.self, from: data)
                guard disabled.allSatisfy(PluginHost.opencode.accepts), Set(order).count == order.count,
                      disabled.allSatisfy(order.contains) else { throw PluginFailure.unsupported }
            }
        }
    }

    func openCodePlugins() throws -> [NativePlugin] {
        var result = [NativePlugin]()
        for file in children(openScripts) {
            let disabled = file.pathExtension == "disabled"
            let original = disabled ? file.deletingPathExtension() : file
            guard ["js", "ts"].contains(original.pathExtension),
                  let data = try? contents(file) else { continue }
            result.append(NativePlugin(host: .opencode, selector: original.lastPathComponent, scope: .user,
                                       enabled: !disabled, path: file, config: file, revision: digest(data), instance: "script"))
        }
        let bytes = try contents(openConfig)
        let held = try contents(disabledPackages)
        let packages = try object(bytes)["plugin"] ?? [String]()
        guard let active = packages as? [Any] else { throw PluginFailure.unsupported }
        let paused = try PausedPackages(held).disabled
        var seen = Set<String>()
        let revision = digest(bytes ?? Data()) + digest(held ?? Data())
        for (i, entry) in (active + paused).enumerated() {
            guard let name = entry as? String, PluginHost.opencode.accepts(name) else { continue }
            guard seen.insert(Self.npmName(name)).inserted else { throw PluginFailure.unsupported }
            result.append(NativePlugin(host: .opencode, selector: name, scope: .user, enabled: i < active.count,
                                       path: nil, config: openConfig, version: Self.npmVersion(name),
                                       revision: revision, instance: "package"))
        }
        return result
    }

    static func npmVersion(_ value: String) -> String? {
        guard let split = value.dropFirst().lastIndex(of: "@") else { return nil }
        return String(value[value.index(after: split)...])
    }
    static func npmName(_ value: String) -> String {
        guard let version = npmVersion(value) else { return value }
        return String(value.dropLast(version.count + 1))
    }

    func sourceBytes(_ file: URL) throws -> Data {
        guard file.isFileURL, ["js", "ts"].contains(file.pathExtension),
              !file.lastPathComponent.hasPrefix("."), file.lastPathComponent.count < 190,
              !file.lastPathComponent.contains(where: { $0.isNewline }) else { throw PluginFailure.invalid }
        let data = try io.readNativeBytes(file)
        guard !data.isEmpty, String(data: data, encoding: .utf8) != nil else { throw PluginFailure.invalid }
        return data
    }

    public func installFile(_ file: URL) throws {
        let data = try sourceBytes(file)
        let target = openScripts.appending(path: file.lastPathComponent)
        _ = try io.validateNativePath(openScripts, home: home)
        guard try contents(target) == nil, try contents(target.appendingPathExtension("disabled")) == nil else {
            throw PluginFailure.duplicate
        }
        try io.writeNativeBytes(data, expected: nil, at: target)
        guard try contents(target) == data else { throw PluginFailure.unverified }
    }

    func modifyScript(_ item: NativePlugin, action: PluginAction, replacement: URL?) throws {
        guard let path = item.path, let data = try contents(path), digest(data) == item.revision else { throw WorkspaceError.stale }
        switch action {
        case .update:
            guard let replacement, replacement.pathExtension == (item.selector as NSString).pathExtension else { throw PluginFailure.invalid }
            let updated = try sourceBytes(replacement)
            try io.writeNativeBytes(updated, expected: data, at: path)
            guard try contents(path) == updated else { throw PluginFailure.unverified }
        case .disable, .enable:
            let target = action == .disable ? path.appendingPathExtension("disabled") : path.deletingPathExtension()
            guard try contents(target) == nil else { throw PluginFailure.duplicate }
            try io.backup(data, file: path)
            guard renameatx_np(AT_FDCWD, path.path, AT_FDCWD, target.path, UInt32(RENAME_EXCL)) == 0 else { throw WorkspaceError.stale }
        case .remove:
            try io.backup(data, file: path)
            try io.restoreNativeFile(path, committed: data, original: nil)
        case .install: throw PluginFailure.invalid
        }
    }

    /// Older OpenCode versions discover a flat "plugin" array. Retain the exact
    /// disabled spec outside the loader, never pass it to a shell.
    func modifyPackage(_ item: NativePlugin, action: PluginAction) throws {
        if action == .update {
            try installPackage(Self.npmName(item.selector) + "@latest", replacing: item)
            return
        }
        let config = try contents(openConfig)
        let held = try contents(disabledPackages)
        guard digest(config ?? Data()) + digest(held ?? Data()) == item.revision else { throw WorkspaceError.stale }
        var active = try object(config)["plugin"] as? [Any] ?? []
        var state = try PausedPackages(held)
        let name = item.selector
        let before = active.count
        if state.disabled.isEmpty { state.order = active.compactMap { $0 as? String }.filter(PluginHost.opencode.accepts) }
        active.removeAll { ($0 as? String) == name }
        state.disabled.removeAll { $0 == name }
        if action == .enable {
            let later = Set(state.order.drop(while: { $0 != name }).dropFirst())
            let index = active.firstIndex { later.contains($0 as? String ?? "") } ?? active.endIndex
            active.insert(name, at: index)
        }
        if action == .disable {
            if !state.order.contains(name) { state.order.append(name) }
            state.disabled.append(name)
        }
        if action == .remove { state.order.removeAll { $0 == name } }
        if state.disabled.isEmpty { state.order = [] }
        let saved = try JSONEncoder().encode(state)
        let changed = action != .remove || item.enabled == false
        if changed { try io.writeNativeBytes(saved, expected: held, at: disabledPackages) }
        do {
            if before != active.count { try savePackages(active, expected: config) }
        } catch {
            if changed { try io.restoreNativeFile(disabledPackages, committed: saved, original: held) }
            throw error
        }
    }

    private func savePackages(_ active: [Any], expected config: Data?) throws {
        var updated = config ?? Data("{}".utf8)
        guard let root = JSONStructure(updated).rootObject() else { throw PluginFailure.unsupported }
        let bytes = try JSONSerialization.data(withJSONObject: active, options: [.withoutEscapingSlashes])
        if let member = root.members.first(where: { $0.key == "plugin" }) {
            updated.replaceSubrange(member.valueStart..<member.valueEnd, with: bytes)
        } else {
            let field = (root.members.isEmpty ? "" : ",") + "\"plugin\":"
            updated.insert(contentsOf: Data(field.utf8) + bytes, at: root.end - 1)
        }
        _ = try object(updated)
        try io.writeNativeBytes(updated, expected: config, at: openConfig)
    }

    /// OpenCode installs the package and determines its target in an isolated
    /// config directory. Publish only the verified server entry, so a disabled
    /// update never enters the active loader, even briefly.
    func installPackage(_ selector: String, replacing item: NativePlugin?) throws {
        let config = try contents(openConfig)
        let held = try contents(disabledPackages)
        let revision = digest(config ?? Data()) + digest(held ?? Data())
        if let item, item.revision != revision { throw WorkspaceError.stale }
        var state = try PausedPackages(held)
        var active = try object(config)["plugin"] as? [Any] ?? []
        let help = try run(.opencode, ["plugin", "--help"], capture: true)
        guard help.contains("--global"), help.contains("<module>"), help.contains("--pure") else {
            throw PluginFailure.unsupported
        }
        let stage = URL(filePath: "/private/tmp").appending(path: "agent-gateway-plugin-" + UUID().uuidString)
        try FileManager.default.createDirectory(at: stage, withIntermediateDirectories: false,
                                               attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: stage) }
        let options = item == nil ? [] : ["--force"]
        try run(.opencode, ["plugin", selector, "--global", "--pure"] + options, staging: stage)
        let staged = stage.appending(path: "opencode/opencode.json")
        guard try io.validateNativePath(staged.deletingLastPathComponent(), home: stage),
              let installed = try object(io.readNativeBytes(staged))["plugin"] as? [String],
              installed.count == 1, let spec = installed.first, PluginHost.opencode.accepts(spec),
              Self.npmName(selector) == Self.npmName(spec) else { throw PluginFailure.unverified }
        guard try contents(openConfig) == config, try contents(disabledPackages) == held else { throw WorkspaceError.stale }
        if let item {
            state.order = state.order.map { $0 == item.selector ? spec : $0 }
            if item.enabled == false {
                state.disabled = state.disabled.map { $0 == item.selector ? spec : $0 }
                try io.writeNativeBytes(JSONEncoder().encode(state), expected: held, at: disabledPackages)
                return
            }
            guard let index = active.firstIndex(where: { ($0 as? String) == item.selector }) else { throw WorkspaceError.stale }
            active[index] = spec
        } else {
            active.append(spec)
        }
        try savePackages(active, expected: config)
    }
}
