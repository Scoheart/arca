import CryptoKit
import Darwin
import Foundation

public struct DefinitionReview: Identifiable, Equatable, Sendable {
    public let agentID: String
    public let category: AssetCategory
    public let destination: String
    public let changes: [String]
    public let sharedWith: [String]
    public let id: String
}

extension GatewayWorkspaceStore {
    public func reviewDefinitions(agentID: String, category: AssetCategory) throws -> DefinitionReview {
        try NativeProjection(store: self).definitionPlan(agentID, category).review
    }

    public func applyDefinitions(_ review: DefinitionReview) throws -> [WriteOutcome] {
        try NativeProjection(store: self).projectDefinitions(review.agentID, review.category, expected: review)
    }
}

func definitionHash(_ bytes: Data) -> String {
    SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
}

func hookHash(_ event: String, _ group: Object) throws -> String {
    definitionHash(try JSONSerialization.data(withJSONObject: ["event": event, "group": group], options: [.sortedKeys]))
}

private struct Edit {
    let file: URL
    let before: Data?
    let after: Data?
}

private struct DefinitionPlan {
    let review: DefinitionReview
    let edits: [Edit]
    let records: [Object]
    let revision: String
}

extension NativeProjection {
    fileprivate func definitionPlan(_ agent: String, _ kind: AssetCategory) throws -> DefinitionPlan {
        let catalog = try declarations()
        let key = kind == .startup ? "startup_agents" : kind.rawValue
        let target = catalog[agent]?.object(key) ?? [:]
        let field = kind == .hooks ? "config_file" : "global_dir"
        guard let folder = kind.definitionFolder, let raw = target.string(field), raw.hasPrefix("~/"),
              !raw.dropFirst(2).isEmpty, !raw.split(separator: "/").contains(".."),
              let format = target.string(kind == .startup ? "file_format" : "format"),
              let targetID = target.string("target_id") else { throw GatewayWorkspaceError.unsupportedAssetCategory }
        let home = store.homeOverride ?? ProcessInfo.processInfo.environment["HOME"].map { URL(filePath: $0) } ?? FileManager.default.homeDirectoryForCurrentUser
        let location = home.appending(path: String(raw.dropFirst(2)))
        let directory = kind == .hooks ? location.deletingLastPathComponent() : location
        _ = try validateNativePath(directory, home: home)
        let peers = catalog.keys.filter { id in
            let other = catalog[id]?.object(key)
            return other?.string("target_id") == targetID && other?.string(field) == raw
        }.sorted()
        let revision = try store.revision(of: "native-projections.json")
        let records = try managementRecords()
        let previous = records.filter { $0.string("targetID") == targetID && $0.string("capability") == kind.rawValue }
        guard Set(previous.compactMap { $0.string("name") }).count == previous.count else {
            throw GatewayWorkspaceError.damaged("native-projections.json")
        }
        var retained = records.filter { $0.string("targetID") != targetID || $0.string("capability") != kind.rawValue }
        let names = try store.read().assets.filter { $0.category == kind && $0.source == .central }.map(\.key)
        var edits: [Edit] = []
        var notes: [String] = []
        var hooks = kind == .hooks ? try HookDocument(bytes: existingDefinition(location)) : nil
        for name in Set(names + previous.compactMap { $0.string("name") }).sorted() {
            guard !name.hasPrefix("."), !name.contains("/"), !name.contains("\\"), !name.contains("\0") else {
                throw GatewayWorkspaceError.invalidIdentifier
            }
            let item = try store.currentJSON("assets/\(folder)/\(name).json")
            let prior = previous.first { $0.string("name") == name }
            guard let assignments = item["gateway_assignments"] as? [String], item.string("name") == name else {
                throw GatewayWorkspaceError.conflict(name)
            }
            let wanted = !Set(peers).isDisjoint(with: assignments)
            guard wanted || prior != nil else { continue }
            guard name.range(of: #"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"#, options: .regularExpression) != nil,
                  !target.array("builtins").contains(where: { $0.string("id") == name }) else {
                throw GatewayWorkspaceError.invalidIdentifier
            }
            var record: Object = ["name": name, "targetID": targetID, "capability": kind.rawValue]
            if kind == .hooks {
                guard ["claude","codex"].contains(format), let event = item.string("event"),
                      event.range(of: #"^[A-Za-z][A-Za-z0-9]+$"#, options: .regularExpression) != nil,
                      let command = item.string("command"), !command.isEmpty, !command.contains("\0") else {
                    throw GatewayWorkspaceError.invalidIdentifier
                }
                let group: Object = ["hooks": [["type":"command", "command":command]]]
                let hash = try hookHash(event, group)
                guard prior == nil || prior?.string("path") == location.path else { throw GatewayWorkspaceError.conflict(name) }
                if try hooks?.change(prior: prior, event: event, group: group, wanted: wanted) == true {
                    notes.append(wanted ? "Write \(name) · \(event)\n\(command)" : "Remove \(name) · \(prior?.string("event") ?? event)")
                }
                record["path"] = location.path
                record["event"] = event
                record["digest"] = hash
            } else {
                guard let prompt = item.string("instructions"), !prompt.isEmpty else { throw GatewayWorkspaceError.invalidIdentifier }
                let (suffix, bytes) = try encodeDefinition(kind, format, name, prompt)
                let file = location.appending(path: name + suffix)
                let existing = try existingDefinition(file)
                if let prior {
                    guard prior.string("path") == file.path, let existing, prior.string("digest") == definitionHash(existing) else {
                        throw GatewayWorkspaceError.conflict(file.path)
                    }
                } else if existing != nil { throw GatewayWorkspaceError.conflict(file.path) }
                if !wanted || existing != bytes {
                    edits.append(Edit(file: file, before: existing, after: wanted ? bytes : nil))
                    notes.append((wanted ? "Write " : "Remove ") + file.lastPathComponent)
                }
                record["path"] = file.path
                record["digest"] = definitionHash(bytes)
            }
            if wanted { retained.append(record) }
        }
        if let hooks, !notes.isEmpty {
            edits.append(Edit(file: location, before: hooks.original, after: try hooks.encoded()))
        }
        let fingerprint = edits.map { [$0.file.path, $0.before.map(definitionHash) ?? "-", $0.after.map(definitionHash) ?? "-"] }
        let token = definitionHash(try jsonData(["revision": revision, "edits": fingerprint]))
        let review = DefinitionReview(agentID: agent, category: kind, destination: raw, changes: notes,
                                      sharedWith: peers.filter { $0 != agent }, id: token)
        return DefinitionPlan(review: review, edits: edits, records: retained, revision: revision)
    }

    func projectDefinitions(_ agent: String, _ kind: AssetCategory, expected: DefinitionReview?) throws -> [WriteOutcome] {
        let plan: DefinitionPlan
        do { plan = try definitionPlan(agent, kind) }
        catch GatewayWorkspaceError.unsupportedAssetCategory { return [WriteOutcome(.unsupported, target: agent)] }
        guard expected == nil || expected == plan.review else { throw WorkspaceError.stale }
        let home = store.homeOverride ?? ProcessInfo.processInfo.environment["HOME"].map { URL(filePath: $0) } ?? FileManager.default.homeDirectoryForCurrentUser
        guard !plan.edits.isEmpty else { return [WriteOutcome(.noOp, target: plan.review.destination)] }
        var done: [Edit] = []
        do {
            for edit in plan.edits {
                let directory = edit.file.deletingLastPathComponent()
                _ = try validateNativePath(directory, home: home)
                try store.createPrivateDirectory(directory)
                guard try validateNativePath(directory, home: home) else { throw WorkspaceError.stale }
                if let bytes = edit.after {
                    try writeNativeBytes(bytes, expected: edit.before, at: edit.file)
                } else if let old = edit.before {
                    try backup(old, file: edit.file)
                    try restoreNativeFile(edit.file, committed: old, original: nil)
                }
                done.append(edit)
                guard try existingDefinition(edit.file) == edit.after else { throw WorkspaceError.stale }
            }
            _ = try store.mutateJSON(at: "native-projections.json", expectedRevision: plan.revision) {
                $0["records"] = plan.records
            }
        } catch {
            var failed: [String] = []
            for edit in done.reversed() {
                do {
                    if edit.after == nil, let old = edit.before { try store.publishNewFile(old, at: edit.file) }
                    else { try restoreNativeFile(edit.file, committed: edit.after, original: edit.before) }
                } catch { failed.append(edit.file.path) }
            }
            if !failed.isEmpty { throw GatewayWorkspaceError.conflict(failed.joined(separator: ", ")) }
            throw error
        }
        return done.map { WriteOutcome(.applied, target: $0.file.path) }
    }

    func existingDefinition(_ url: URL) throws -> Data? {
        var info = stat()
        if lstat(url.path, &info) != 0 {
            guard errno == ENOENT else { throw GatewayWorkspaceError.unsafeSource(url.path) }
            return nil
        }
        guard info.st_uid == geteuid(), (info.st_mode & S_IFMT) == S_IFREG, info.st_nlink == 1 else {
            throw GatewayWorkspaceError.unsafeSource(url.path)
        }
        return try readNativeBytes(url)
    }

    private func encodeDefinition(_ kind: AssetCategory, _ format: String, _ name: String, _ prompt: String) throws -> (String, Data) {
        let title = String(prompt.split(whereSeparator: \.isNewline).first?.prefix(120) ?? Substring(name))
        func quote(_ value: String) throws -> String {
            String(decoding: try JSONEncoder().encode(value), as: UTF8.self).replacingOccurrences(of: "\\/", with: "/")
        }
        switch (kind, format) {
        case (.subagents, "json"):
            return (".json", try jsonData(["Name":name, "Description":title, "SystemPrompt":prompt, "Model":"inherit",
                                          "EnableWriteTools":true, "EnableMcpTools":true, "EnableSubagentTools":false]))
        case (.startup, "vibe-toml"):
            let text = try "name = \(quote(name))\ndescription = \(quote(title))\nsystem_prompt = \(quote(prompt))\n"
            return (".toml", Data(text.utf8))
        case (.subagents, "markdown"), (.startup, "claude-markdown"), (.startup, "opencode-markdown"):
            let header = format == "opencode-markdown" ? "mode: primary" : try "name: \(quote(name))"
            return (".md", Data(try "---\n\(header)\ndescription: \(quote(title))\n---\n\n\(prompt)\n".utf8))
        default: throw GatewayWorkspaceError.unsupportedAssetCategory
        }
    }
}

private struct HookDocument {
    let original: Data?
    var events: [String: [Object]]

    init(bytes: Data?) throws {
        original = bytes
        guard let bytes else { events = [:]; return }
        guard JSONKeyScanner(bytes).isUnambiguous,
              let root = try JSONSerialization.jsonObject(with: bytes) as? Object,
              let hooks = (root["hooks"] ?? Object()) as? [String: [Object]],
              hooks.values.joined().allSatisfy({ $0["hooks"] is [Object] }) else {
            throw GatewayWorkspaceError.damaged("hooks")
        }
        events = hooks
    }

    mutating func change(prior: Object?, event: String, group: Object, wanted: Bool) throws -> Bool {
        let newHash = try hookHash(event, group)
        if let prior {
            guard let old = prior.string("event"), let groups = events[old], let hash = prior.string("digest") else {
                throw GatewayWorkspaceError.conflict(event)
            }
            let matches = try groups.indices.filter { try hookHash(old, groups[$0]) == hash }
            guard matches.count == 1 else { throw GatewayWorkspaceError.conflict(old) }
            if wanted && newHash == hash { return false }
            events[old]?.remove(at: matches[0])
            if events[old]?.isEmpty == true { events[old] = nil }
        }
        if wanted {
            guard try !events[event, default: []].contains(where: { try hookHash(event, $0) == newHash }) else {
                throw GatewayWorkspaceError.conflict(event)
            }
            events[event, default: []].append(group)
        }
        return true
    }

    func encoded() throws -> Data {
        var bytes = original ?? Data("{}".utf8)
        guard let root = JSONStructure(bytes).rootObject() else { throw GatewayWorkspaceError.damaged("hooks") }
        let value = try JSONSerialization.data(withJSONObject: events, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
        if let member = root.members.first(where: { $0.key == "hooks" }) {
            bytes.replaceSubrange(member.valueStart..<member.valueEnd, with: value)
        } else {
            let prefix = root.members.isEmpty ? "" : ","
            bytes.insert(contentsOf: Data((prefix + "\n\"hooks\": ").utf8) + value, at: root.end - 1)
        }
        _ = try HookDocument(bytes: bytes)
        return bytes
    }
}
