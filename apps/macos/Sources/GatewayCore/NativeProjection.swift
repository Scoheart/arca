import Foundation
import Darwin
import CryptoKit

/// A deliberately small native MCP projection surface. Only codecs whose JSON map
/// layouts are explicitly understood here are writable; all other declarations stay pending.
struct NativeProjection {
    let store: GatewayWorkspaceStore
    private enum MapChange { case set([String: Any]), remove }

    func projectMCP(agentID: String) throws -> [WriteOutcome] {
        guard let declaration = try declarations()[agentID] else {
            return [WriteOutcome(.unsupported, target: agentID + ":mcp", detail: "Agent declaration is unavailable.")]
        }
        guard declaration["format"] as? String == "json", declaration["layout"] as? String == "map",
              let key = declaration["key"] as? String, !key.isEmpty, !key.contains("."),
              let codec = declaration["codec"] as? String,
              ["pi", "standard", "explicit_type", "url_inferred"].contains(codec),
              let rawPath = declaration["global"] as? String, rawPath.hasPrefix("~/"),
              let transports = declaration["transports"] as? [String] else {
            return [WriteOutcome(.unsupported, target: agentID + ":mcp", detail: "No verified user-level JSON map MCP adapter is declared for this Agent.")]
        }
        let home = store.homeOverride ?? ProcessInfo.processInfo.environment["HOME"].map { URL(filePath: $0) } ?? FileManager.default.homeDirectoryForCurrentUser
        let relative = String(rawPath.dropFirst(2))
        guard !relative.isEmpty, !relative.split(separator: "/").contains(where: { $0 == "." || $0 == ".." }) else {
            return [WriteOutcome(.unsupported, target: agentID + ":mcp", detail: "Native MCP path is not a safe user-relative target.")]
        }
        let file = home.appending(path: relative).standardizedFileURL
        let settings = try store.currentSettings()
        let assigned = settings["mcp_consumptions"] as? [String: [String: [String: Any]]]
        let selected = (assigned?[agentID] ?? [:]).sorted { $0.key < $1.key }
        var outcomes: [WriteOutcome] = []
        if selected.isEmpty {
            // Still reconcile only entries previously recorded by this adapter.
            let records = try managementRecords().filter { $0["agent"] as? String == agentID && $0["path"] as? String == file.path }
            if records.isEmpty { return [WriteOutcome(.noOp, target: file.path)] }
        }
        do {
            guard try validateNativePath(file.deletingLastPathComponent(), home: home) else {
                return [WriteOutcome(.unsupported, target: file.path, detail: "The declared Agent Gateway config directory is absent; it will not be created automatically.")]
            }
            let initial = try readNativeJSON(file)
            let root = initial.object
            var table = root[key] as? [String: Any] ?? [:]
            let originalTable = table
            if root[key] != nil && !(root[key] is [String: Any]) {
                return [WriteOutcome(.unsupported, target: file.path, detail: "The declared MCP map is not an object.")]
            }
            var records = try managementRecords()
            for (assetID, consumption) in selected {
                let components = assetID.split(separator: "::", maxSplits: 1).map(String.init)
                guard components.count == 2, let sep = assetID.range(of: "::", options: .backwards) else {
                    outcomes.append(WriteOutcome(.unsupported, target: file.path + ":" + assetID, detail: "MCP identity is ambiguous.")); continue
                }
                let transport = String(assetID[sep.upperBound...])
                let name = String(assetID[..<sep.lowerBound])
                guard validName(name), transports.contains(transport) else {
                    outcomes.append(WriteOutcome(.unsupported, target: file.path + ":" + name, detail: "The native target does not declare this MCP transport.")); continue
                }
                let recordID = managementID(agentID, file.path, name)
                let managed = records.first { $0["id"] as? String == recordID }
                if consumption["enabled"] as? Bool == false {
                    outcomes.append(WriteOutcome(.unsupported, target: file.path + ":" + name, detail: "This Agent has no verified native disabled-MCP state.")); continue
                }
                guard let recipe = try mcpRecipe(assetID: assetID), let native = nativeEntry(recipe, transport: transport, codec: codec) else {
                    outcomes.append(WriteOutcome(.unsupported, target: file.path + ":" + name, detail: "MCP entry is unsupported or contains credential material.")); continue
                }
                if let existing = table[name] {
                    guard let managed, managed["digest"] as? String == digest(existing) else {
                        outcomes.append(WriteOutcome(.unsupported, target: file.path + ":" + name, detail: "An existing unmanaged or user-modified MCP entry will not be replaced.")); continue
                    }
                    if digest(existing) == digest(native) {
                        outcomes.append(WriteOutcome(.noOp, target: file.path + ":" + name)); continue
                    }
                    table[name] = native
                    updateRecord(&records, id: recordID, agent: agentID, path: file.path, name: name, native: native)
                    outcomes.append(WriteOutcome(.applied, target: file.path + ":" + name))
                } else {
                    table[name] = native
                    updateRecord(&records, id: recordID, agent: agentID, path: file.path, name: name, native: native)
                    outcomes.append(WriteOutcome(.applied, target: file.path + ":" + name))
                }
            }
            let selectedIDs = Set(selected.map(\.key))
            let stale = records.filter { $0["agent"] as? String == agentID && $0["path"] as? String == file.path && !selectedIDs.contains("\($0["name"] as? String ?? "")::stdio") && !selectedIDs.contains("\($0["name"] as? String ?? "")::http") }
            for managed in stale {
                guard let name = managed["name"] as? String, let value = table[name] else {
                    records.removeAll { $0["id"] as? String == managed["id"] as? String }; continue
                }
                guard managed["digest"] as? String == digest(value) else {
                    outcomes.append(WriteOutcome(.unsupported, target: file.path + ":" + name, detail: "A user-modified managed MCP entry was left in place.")); continue
                }
                table.removeValue(forKey: name)
                records.removeAll { $0["id"] as? String == managed["id"] as? String }
                outcomes.append(WriteOutcome(.applied, target: file.path + ":" + name))
            }
            var changes: [String: MapChange] = [:]
            for name in Set(originalTable.keys).union(table.keys) {
                if let updated = table[name] {
                    if originalTable[name] == nil || digest(originalTable[name]!) != digest(updated) {
                        guard let object = updated as? [String: Any] else { continue }
                        changes[name] = .set(object)
                    }
                } else if originalTable[name] != nil { changes[name] = .remove }
            }
            let committedBytes = changes.isEmpty ? initial.bytes : try patchNativeMap(file, expected: initial.bytes, mapName: key, changes: changes)
            do {
                if digest(records) != digest(try managementRecords()) { try saveManagementRecords(records) }
            } catch {
                try restoreNativeFile(file, committed: committedBytes, original: initial.bytes)
                throw error
            }
            if outcomes.isEmpty { outcomes = [WriteOutcome(.noOp, target: file.path)] }
        } catch {
            outcomes.removeAll { $0.disposition == .applied }
            outcomes.append(WriteOutcome(.failed, target: file.path, detail: error.localizedDescription))
        }
        return outcomes
    }

    func projectPiModels(agentID: String) throws -> [WriteOutcome] {
        let settings = try store.currentSettings()
        let recordsAtStart = try managementRecords()
        guard let modelID = (settings["model_assignments"] as? [String: String])?[agentID] else {
            let prior = recordsAtStart.filter { $0["agent"] as? String == agentID && $0["capability"] as? String == "models" }
            return prior.isEmpty ? [WriteOutcome(.noOp, target: agentID + ":models")] : removePiModels(prior, agentID: agentID)
        }
        let registry = try store.currentJSON("assets/models/registry.json")
        guard let profile = (registry["profiles"] as? [String: [String: Any]])?[modelID],
              let providerID = profile["provider_id"] as? String,
              let provider = (registry["providers"] as? [String: [String: Any]])?[providerID] else {
            return [WriteOutcome(.unsupported, target: agentID + ":" + modelID, detail: "Model profile or Provider is unavailable.")]
        }
        guard provider["credential"] == nil, !containsSensitive(provider),
              let baseURL = provider["base_url"] as? String,
              let endpoint = provider["protocols"] as? [String: [String: Any]],
              let protocolName = profile["protocol"] as? String,
              let endpointPath = endpoint[protocolName]?["endpoint_path"] as? String,
              ["openai-responses", "openai-completions"].contains(protocolName),
              endpointPath == (protocolName == "openai-responses" ? "/responses" : "/chat/completions"),
              (try? ProviderEndpoint(baseURL: baseURL, protocolName: protocolName, endpointPath: endpointPath)) != nil,
              let model = profile["model"] as? String, validName(model),
              let displayName = profile["name"] as? String else {
            return [WriteOutcome(.unsupported, target: agentID + ":" + modelID, detail: "Pi projection requires a credential-free HTTPS Provider with a stock OpenAI Responses or Completions endpoint.")]
        }
        let name = "agent-gateway-" + safeProfileID(modelID)
        var modelRecord: [String: Any] = ["id": model, "name": displayName, "input": ["text"]]
        if let reasoning = profile["reasoning"] as? Bool { modelRecord["reasoning"] = reasoning }
        if let context = profile["context_window"] { modelRecord["contextWindow"] = context }
        if let maximum = profile["max_output_tokens"] { modelRecord["maxTokens"] = maximum }
        let native: [String: Any] = ["baseUrl": baseURL, "api": protocolName, "models": [modelRecord]]
        let home = store.homeOverride ?? ProcessInfo.processInfo.environment["HOME"].map { URL(filePath: $0) } ?? FileManager.default.homeDirectoryForCurrentUser
        let file = home.appending(path: ".pi/agent/models.json")
        let recordID = managementID(agentID, file.path, name)
        do {
            guard try validateNativePath(file.deletingLastPathComponent(), home: home) else {
                return [WriteOutcome(.unsupported, target: file.path, detail: "The declared Pi config directory is absent; it will not be created automatically.")]
            }
            let initial = try readNativeJSON(file)
            let providers = initial.object["providers"] as? [String: Any] ?? [:]
            if initial.object["providers"] != nil && !(initial.object["providers"] is [String: Any]) {
                return [WriteOutcome(.unsupported, target: file.path, detail: "Pi providers is not an object.")]
            }
            if let existing = providers[name] {
                guard let prior = recordsAtStart.first(where: { $0["id"] as? String == recordID }),
                      prior["digest"] as? String == digest(existing) else {
                    return [WriteOutcome(.unsupported, target: file.path + ":" + name, detail: "An existing unmanaged or user-modified Pi provider will not be replaced.")]
                }
                if digest(existing) == digest(native) { return [WriteOutcome(.noOp, target: file.path + ":" + name)] }
            }
            let committedBytes = try patchNativeMap(file, expected: initial.bytes, mapName: "providers", changes: [name: .set(native)])
            var records = recordsAtStart
            updateRecord(&records, id: recordID, agent: agentID, path: file.path, name: name, native: native, capability: "models")
            do { try saveManagementRecords(records) }
            catch { try restoreNativeFile(file, committed: committedBytes, original: initial.bytes); throw error }
            return [WriteOutcome(.applied, target: file.path + ":" + name)]
        } catch { return [WriteOutcome(.failed, target: file.path + ":" + name, detail: error.localizedDescription)] }
    }

    private func removePiModels(_ prior: [[String: Any]], agentID: String) -> [WriteOutcome] {
        var outcomes: [WriteOutcome] = []
        do {
            var records = try managementRecords()
            for record in prior {
                guard let path = record["path"] as? String, let name = record["name"] as? String, let recordID = record["id"] as? String else { continue }
                let file = URL(filePath: path)
                let initial = try readNativeJSON(file)
                guard let current = (initial.object["providers"] as? [String: Any])?[name] else {
                    records.removeAll { $0["id"] as? String == recordID }; continue
                }
                guard record["digest"] as? String == digest(current) else {
                    outcomes.append(WriteOutcome(.unsupported, target: path + ":" + name, detail: "A user-modified managed Pi provider was left in place.")); continue
                }
                let committedBytes = try patchNativeMap(file, expected: initial.bytes, mapName: "providers", changes: [name: .remove])
                records.removeAll { $0["id"] as? String == recordID }
                do { try saveManagementRecords(records) }
                catch { try restoreNativeFile(file, committed: committedBytes, original: initial.bytes); throw error }
                outcomes.append(WriteOutcome(.applied, target: path + ":" + name))
            }
        } catch { outcomes.append(WriteOutcome(.failed, target: agentID + ":models", detail: error.localizedDescription)) }
        return outcomes.isEmpty ? [WriteOutcome(.noOp, target: agentID + ":models")] : outcomes
    }

    func declarations() throws -> [String: [String: Any]] {
        let file = store.defaultResources().appending(path: "agents.json")
        let bytes = try Data(contentsOf: file)
        guard JSONKeyScanner(bytes).isUnambiguous,
              let value = try JSONSerialization.jsonObject(with: bytes) as? [String: [String: Any]] else {
            throw GatewayWorkspaceError.damaged("agents.json")
        }
        return value
    }

    private func mcpRecipe(assetID: String) throws -> [String: Any]? {
        let object = try store.currentJSON("assets/mcps/catalog.json")
        guard let rows = object["registry"] as? [[String: Any]] else { return nil }
        let matches = rows.filter { row in
            if row["key"] as? String == assetID { return true }
            guard let name = row["name"] as? String, let split = assetID.range(of: "::", options: .backwards) else { return false }
            let config = row["config"] as? [String: Any] ?? [:]
            let inferred = config["url"] != nil || config["serverUrl"] != nil ? "http" : "stdio"
            return name == String(assetID[..<split.lowerBound]) && inferred == String(assetID[split.upperBound...])
        }
        guard matches.count == 1 else { return nil }
        return matches[0]
    }

    private func nativeEntry(_ row: [String: Any], transport: String, codec: String) -> [String: Any]? {
        let config = row["config"] as? [String: Any] ?? row
        guard config["env"] == nil, config["headers"] == nil, config["http_headers"] == nil,
              !containsSensitive(config), !containsSensitive(row) else { return nil }
        var result: [String: Any] = [:]
        if transport == "stdio" {
            guard let command = config["command"] as? String, !command.isEmpty else { return nil }
            result["command"] = command
            if let args = config["args"] { guard args is [String] else { return nil }; result["args"] = args }
            if let cwd = config["cwd"] { guard cwd is String else { return nil }; result["cwd"] = cwd }
        } else {
            guard let url = (config["url"] ?? config["serverUrl"] ?? config["httpUrl"]) as? String,
                  let parsed = URLComponents(string: url), parsed.scheme == "https" || parsed.scheme == "http",
                  parsed.user == nil, parsed.password == nil, parsed.queryItems?.isEmpty != false else { return nil }
            result["url"] = url
        }
        switch codec {
        case "explicit_type": result["type"] = transport
        case "pi", "standard", "url_inferred": break
        default: return nil
        }
        return result
    }

    private func containsSensitive(_ value: Any) -> Bool {
        if let object = value as? [String: Any] {
            for (raw, child) in object {
                let key = raw.lowercased().replacingOccurrences(of: "-", with: "_")
                if ["env", "headers", "http_headers", "authorization", "token", "api_key", "apikey", "secret", "password", "credential"].contains(where: key.contains) { return true }
                if let text = child as? String, text.range(of: #"(?i)^(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{12,}|bearer\s+\S+)"#, options: .regularExpression) != nil { return true }
                if containsSensitive(child) { return true }
            }
        } else if let array = value as? [Any] { return array.contains(where: containsSensitive) }
        return false
    }

    private func readNativeJSON(_ file: URL) throws -> (object: [String: Any], bytes: Data?) {
        var info = stat()
        if lstat(file.path, &info) != 0 {
            guard errno == ENOENT else { throw GatewayWorkspaceError.unsafeSource(file.path) }
            return ([:], nil)
        }
        guard (info.st_mode & S_IFMT) == S_IFREG, info.st_nlink == 1,
              info.st_size >= 0, info.st_size < 32_000_000 else { throw GatewayWorkspaceError.unsafeSource(file.path) }
        let bytes = try readNativeBytes(file)
        guard JSONKeyScanner(bytes).isUnambiguous,
              let object = try JSONSerialization.jsonObject(with: bytes) as? [String: Any], !containsSensitive(object) else {
            throw GatewayWorkspaceError.damaged(file.path)
        }
        return (object, bytes)
    }

    private func patchNativeMap(_ file: URL, expected: Data?, mapName: String, changes: [String: MapChange]) throws -> Data {
        var bytes = expected ?? Data("{}".utf8)
        let parser = JSONStructure(bytes)
        guard let root = parser.rootObject() else { throw GatewayWorkspaceError.damaged(file.path) }
        let rootMap = root.members.first { $0.key == mapName }
        var edits: [(Range<Int>, Data)] = []
        if let rootMap {
            guard let object = parser.object(at: rootMap.valueStart), object.end == rootMap.valueEnd else {
                throw GatewayWorkspaceError.damaged(file.path)
            }
            var insertions: [String] = []
            var removals = Set<Int>()
            for (name, change) in changes {
                let member = object.members.first { $0.key == name }
                switch change {
                case .set(let value):
                    let data = try jsonData(value)
                    if let member { edits.append((member.valueStart..<member.valueEnd, data)) }
                    else { insertions.append(try jsonKeyValue(name, value)) }
                case .remove:
                    guard member != nil, let index = object.members.firstIndex(where: { $0.key == name }) else { continue }
                    removals.insert(index)
                }
            }
            var index = 0
            while index < object.members.count {
                guard removals.contains(index) else { index += 1; continue }
                let first = index
                while index + 1 < object.members.count && removals.contains(index + 1) { index += 1 }
                let last = index
                let range: Range<Int>
                if last + 1 < object.members.count {
                    range = object.members[first].keyStart..<object.members[last + 1].keyStart
                } else if first > 0 {
                    range = object.members[first - 1].valueEnd..<object.members[last].valueEnd
                } else {
                    range = object.members[first].keyStart..<object.members[last].valueEnd
                }
                edits.append((range, Data()))
                index += 1
            }
            for (range, replacement) in edits.sorted(by: { $0.0.lowerBound > $1.0.lowerBound }) { bytes.replaceSubrange(range, with: replacement) }
            if !insertions.isEmpty { bytes = try insertMapEntries(bytes, mapName: mapName, additions: insertions, file: file) }
        } else {
            let additions = try changes.compactMap { name, change -> String? in
                guard case .set(let value) = change else { return nil }
                return try jsonKeyValue(name, value)
            }
            guard !additions.isEmpty else { return bytes }
            let offset = root.end - 1
            let prefix = root.members.isEmpty ? "" : ","
            let value = "\(escapeJSON(mapName)):{\(additions.joined(separator: ","))}"
            edits.append((offset..<offset, Data((prefix + value).utf8)))
        }
        if rootMap == nil { for (range, replacement) in edits { bytes.replaceSubrange(range, with: replacement) } }
        // Validate the edited bytes and duplicate-key constraints before touching the target.
        guard JSONKeyScanner(bytes).isUnambiguous,
              (try? JSONSerialization.jsonObject(with: bytes) as? [String: Any]) != nil else { throw GatewayWorkspaceError.damaged(file.path) }
        try writeNativeBytes(bytes, expected: expected, at: file)
        return bytes
    }

    private func insertMapEntries(_ bytes: Data, mapName: String, additions: [String], file: URL) throws -> Data {
        let parser = JSONStructure(bytes)
        guard let root = parser.rootObject(), let field = root.members.first(where: { $0.key == mapName }),
              let map = parser.object(at: field.valueStart) else { throw GatewayWorkspaceError.damaged(file.path) }
        let offset = map.members.last?.valueEnd ?? (map.start + 1)
        let prefix = map.members.isEmpty ? "" : ","
        var result = bytes
        result.replaceSubrange(offset..<offset, with: Data((prefix + additions.joined(separator: ",")).utf8))
        return result
    }

    func restoreNativeFile(_ file: URL, committed: Data?, original: Data?) throws {
        guard let committed else { return }
        if let original { try writeNativeBytes(original, expected: committed, at: file); return }
        let fd = open(file.path, O_RDONLY | O_NOFOLLOW)
        guard fd >= 0 else { throw GatewayWorkspaceError.conflict(file.path) }
        defer { _ = close(fd) }
        var info = stat()
        guard fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG, info.st_nlink == 1,
              try readDescriptor(fd, size: Int(info.st_size)) == committed else { throw GatewayWorkspaceError.conflict(file.path) }
        var pathInfo = stat()
        guard lstat(file.path, &pathInfo) == 0, pathInfo.st_dev == info.st_dev, pathInfo.st_ino == info.st_ino else {
            throw GatewayWorkspaceError.conflict(file.path)
        }
        guard unlink(file.path) == 0 else { throw GatewayWorkspaceError.conflict(file.path) }
    }

    func writeNativeBytes(_ updated: Data, expected: Data?, at file: URL) throws {
        var before = stat()
        let existsCode = lstat(file.path, &before)
        let existed = existsCode == 0
        guard existed || errno == ENOENT else { throw GatewayWorkspaceError.unsafeSource(file.path) }
        if existed {
            guard (before.st_mode & S_IFMT) == S_IFREG, before.st_nlink == 1, let expected else { throw GatewayWorkspaceError.unsafeSource(file.path) }
            let original = try readNativeBytes(file)
            guard original == expected else { throw GatewayWorkspaceError.conflict(file.path) }
            try backup(original, file: file)
            let fd = open(file.path, O_RDWR | O_NOFOLLOW)
            guard fd >= 0 else { throw GatewayWorkspaceError.conflict(file.path) }
            defer { _ = close(fd) }
            var current = stat()
            guard fstat(fd, &current) == 0, current.st_dev == before.st_dev, current.st_ino == before.st_ino,
                  current.st_nlink == 1, flock(fd, LOCK_EX) == 0,
                  try readDescriptor(fd, size: Int(current.st_size)) == original else { throw GatewayWorkspaceError.conflict(file.path) }
            guard ftruncate(fd, 0) == 0 else { throw GatewayWorkspaceError.conflict(file.path) }
            do {
                guard lseek(fd, 0, SEEK_SET) == 0 else { throw GatewayWorkspaceError.conflict(file.path) }
                try writeAll(updated, to: fd)
                guard fsync(fd) == 0, fchmod(fd, 0o600) == 0 else { throw GatewayWorkspaceError.conflict(file.path) }
            } catch {
                _ = ftruncate(fd, 0)
                _ = lseek(fd, 0, SEEK_SET)
                try? writeAll(original, to: fd)
                _ = fsync(fd)
                throw error
            }
            _ = flock(fd, LOCK_UN)
        } else {
            guard expected == nil else { throw GatewayWorkspaceError.conflict(file.path) }
            try store.publishNewFile(updated, at: file)
        }
    }

    func readNativeBytes(_ file: URL) throws -> Data {
        let fd = open(file.path, O_RDONLY | O_NOFOLLOW)
        guard fd >= 0 else { throw GatewayWorkspaceError.unsafeSource(file.path) }
        defer { _ = close(fd) }
        var info = stat()
        guard fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG, info.st_nlink == 1,
              info.st_size >= 0, info.st_size < 32_000_000 else { throw GatewayWorkspaceError.unsafeSource(file.path) }
        return try readDescriptor(fd, size: Int(info.st_size))
    }

    private func readDescriptor(_ fd: Int32, size: Int) throws -> Data {
        var result = Data(count: size)
        var offset = 0
        try result.withUnsafeMutableBytes { buffer in
            while offset < size {
                guard let base = buffer.baseAddress else { throw GatewayWorkspaceError.conflict("read buffer") }
                let count = Darwin.read(fd, base.advanced(by: offset), size - offset)
                if count < 0 && errno == EINTR { continue }
                guard count > 0 else { throw GatewayWorkspaceError.conflict("short native file read") }
                offset += count
            }
        }
        return result
    }

    private func writeAll(_ data: Data, to fd: Int32) throws {
        var offset = 0
        try data.withUnsafeBytes { buffer in
            while offset < buffer.count {
                guard let base = buffer.baseAddress else { throw GatewayWorkspaceError.conflict("write buffer") }
                let count = Darwin.write(fd, base.advanced(by: offset), buffer.count - offset)
                if count < 0 && errno == EINTR { continue }
                guard count > 0 else { throw GatewayWorkspaceError.conflict("short native file write") }
                offset += count
            }
        }
    }

    func jsonData(_ value: Any) throws -> Data {
        try JSONSerialization.data(withJSONObject: value, options: [.sortedKeys, .withoutEscapingSlashes])
    }
    private func jsonKeyValue(_ key: String, _ value: Any) throws -> String {
        let keyData = try JSONSerialization.data(withJSONObject: key, options: [.fragmentsAllowed, .withoutEscapingSlashes])
        guard let keyText = String(data: keyData, encoding: .utf8), let valueText = String(data: try jsonData(value), encoding: .utf8) else {
            throw GatewayWorkspaceError.damaged("JSON map entry")
        }
        return keyText + ":" + valueText
    }
    private func escapeJSON(_ value: String) -> String {
        let data = (try? JSONSerialization.data(withJSONObject: value, options: [.fragmentsAllowed, .withoutEscapingSlashes])) ?? Data("\"\"".utf8)
        return String(data: data, encoding: .utf8) ?? "\"\""
    }

    func backup(_ bytes: Data, file: URL) throws {
        let folder = store.root.appending(path: "backups/native")
        try store.createPrivateDirectory(folder)
        let name = SHA256.hash(data: Data(file.path.utf8) + bytes).map { String(format: "%02x", $0) }.joined()
        let target = folder.appending(path: name + ".json")
        if FileManager.default.fileExists(atPath: target.path) {
            guard (try? Data(contentsOf: target)) == bytes else { throw GatewayWorkspaceError.conflict(target.path) }
            return
        }
        let fd = open(target.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { throw GatewayWorkspaceError.conflict(target.path) }
        defer { _ = close(fd) }
        let wrote = bytes.withUnsafeBytes { buffer in Darwin.write(fd, buffer.baseAddress, buffer.count) }
        guard wrote == bytes.count, fsync(fd) == 0 else { throw GatewayWorkspaceError.conflict(target.path) }
    }

    func validateNativePath(_ directory: URL, home: URL) throws -> Bool {
        func normalized(_ value: String) -> String {
            value == "/private/tmp" ? "/tmp" : value.hasPrefix("/private/tmp/") ? "/tmp" + value.dropFirst("/private/tmp".count) : value
        }
        let base = normalized(home.standardizedFileURL.path)
        let path = normalized(directory.standardizedFileURL.path)
        guard path == base || path.hasPrefix(base + "/") else { throw GatewayWorkspaceError.unsafeSource(path) }
        var cursor = URL(filePath: "/")
        let components = path.split(separator: "/").map(String.init)
        for component in components {
            cursor.append(path: component)
            var info = stat()
            if lstat(cursor.path, &info) != 0 {
                if errno == ENOENT { return false }
                throw GatewayWorkspaceError.unsafeSource(cursor.path)
            }
            if cursor.path == "/tmp", (info.st_mode & S_IFMT) == S_IFLNK,
               (try? FileManager.default.destinationOfSymbolicLink(atPath: cursor.path)) == "private/tmp" { continue }
            guard (info.st_mode & S_IFMT) == S_IFDIR else { throw GatewayWorkspaceError.unsafeSource(cursor.path) }
        }
        return true
    }

    func managementRecords() throws -> [[String: Any]] {
        let object = try store.currentJSON("native-projections.json")
        guard let rows = (object["records"] ?? [Object]()) as? [Object] else {
            throw GatewayWorkspaceError.damaged("native-projections.json")
        }
        return rows
    }

    private func saveManagementRecords(_ records: [[String: Any]]) throws {
        _ = try store.mutateJSON(at: "native-projections.json") { object in object["records"] = records }
    }

    private func updateRecord(_ records: inout [[String: Any]], id: String, agent: String, path: String, name: String, native: [String: Any], capability: String = "mcp") {
        let record: [String: Any] = ["id": id, "agent": agent, "path": path, "name": name, "digest": digest(native), "capability": capability]
        if let index = records.firstIndex(where: { $0["id"] as? String == id }) { records[index] = record }
        else { records.append(record) }
    }

    private func managementID(_ agent: String, _ path: String, _ name: String) -> String { agent + "\n" + path + "\n" + name }
    private func safeProfileID(_ value: String) -> String {
        let safe = value.unicodeScalars.map { CharacterSet.alphanumerics.contains($0) || $0 == "-" || $0 == "_" ? String($0) : "-" }.joined()
        let base = String((safe.isEmpty ? "model" : safe).prefix(88))
        if safe == value { return base }
        let suffix = SHA256.hash(data: Data(value.utf8)).prefix(6).map { String(format: "%02x", $0) }.joined()
        return base + "-" + suffix
    }
    private func digest(_ value: Any) -> String {
        guard let data = try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys, .withoutEscapingSlashes]) else { return "invalid" }
        return SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }
    private func validName(_ value: String) -> Bool { !value.isEmpty && !value.contains("/") && !value.contains("\\") && value != "." && value != ".." }
}

struct JSONPropertySpan {
    let key: String
    let keyStart: Int
    let valueStart: Int
    let valueEnd: Int
}
struct JSONObjectSpan {
    let start: Int
    let end: Int
    let members: [JSONPropertySpan]
}

/// Locates JSON object value spans without rewriting untouched bytes.
struct JSONStructure {
    let bytes: [UInt8]
    init(_ data: Data) { bytes = Array(data) }
    func rootObject() -> JSONObjectSpan? {
        var parser = Parser(bytes)
        parser.whitespace()
        guard let value = parser.object() else { return nil }
        parser.whitespace()
        return parser.index == bytes.count ? value : nil
    }
    func object(at start: Int) -> JSONObjectSpan? {
        var parser = Parser(bytes, index: start)
        return parser.object()
    }
    private struct Parser {
        let bytes: [UInt8]
        var index: Int
        init(_ bytes: [UInt8], index: Int = 0) { self.bytes = bytes; self.index = index }
        mutating func whitespace() { while index < bytes.count && [9, 10, 13, 32].contains(bytes[index]) { index += 1 } }
        mutating func string() -> String? {
            guard index < bytes.count, bytes[index] == 34 else { return nil }
            let start = index; index += 1; var escaped = false
            while index < bytes.count {
                let byte = bytes[index]; index += 1
                if escaped { escaped = false; continue }
                if byte == 92 { escaped = true; continue }
                if byte == 34 {
                    return try? JSONSerialization.jsonObject(with: Data(bytes[start..<index]), options: [.fragmentsAllowed]) as? String
                }
            }
            return nil
        }
        mutating func object() -> JSONObjectSpan? {
            whitespace(); guard index < bytes.count, bytes[index] == 123 else { return nil }
            let start = index; index += 1; whitespace(); var members: [JSONPropertySpan] = []
            if index < bytes.count, bytes[index] == 125 { index += 1; return JSONObjectSpan(start: start, end: index, members: members) }
            while index < bytes.count {
                whitespace(); let keyStart = index
                guard let key = string() else { return nil }
                whitespace(); guard index < bytes.count, bytes[index] == 58 else { return nil }; index += 1; whitespace()
                let valueStart = index
                guard value() else { return nil }
                let valueEnd = index
                members.append(JSONPropertySpan(key: key, keyStart: keyStart, valueStart: valueStart, valueEnd: valueEnd))
                whitespace(); guard index < bytes.count else { return nil }
                if bytes[index] == 125 { index += 1; return JSONObjectSpan(start: start, end: index, members: members) }
                guard bytes[index] == 44 else { return nil }; index += 1
            }
            return nil
        }
        mutating func value() -> Bool {
            whitespace(); guard index < bytes.count else { return false }
            if bytes[index] == 123 { return object() != nil }
            if bytes[index] == 91 {
                index += 1; whitespace(); if index < bytes.count, bytes[index] == 93 { index += 1; return true }
                while index < bytes.count { guard value() else { return false }; whitespace(); guard index < bytes.count else { return false }; if bytes[index] == 93 { index += 1; return true }; guard bytes[index] == 44 else { return false }; index += 1 }
                return false
            }
            if bytes[index] == 34 { return string() != nil }
            let start = index
            while index < bytes.count && ![44, 93, 125, 9, 10, 13, 32].contains(bytes[index]) { index += 1 }
            return index > start
        }
    }
}

/// Foundation's JSON decoder accepts repeated object keys. Native projection refuses
/// those files because it cannot safely identify which duplicate the client consumes.
struct JSONKeyScanner {
    let bytes: [UInt8]
    init(_ data: Data) { bytes = Array(data) }
    var isUnambiguous: Bool {
        var parser = Parser(bytes)
        guard parser.value() else { return false }
        parser.whitespace()
        return parser.index == bytes.count
    }
    private struct Parser {
        let bytes: [UInt8]
        var index = 0
        init(_ bytes: [UInt8]) { self.bytes = bytes }
        mutating func whitespace() { while index < bytes.count && [9, 10, 13, 32].contains(bytes[index]) { index += 1 } }
        mutating func string() -> String? {
            guard index < bytes.count, bytes[index] == 34 else { return nil }
            let start = index; index += 1; var escaped = false
            while index < bytes.count {
                let byte = bytes[index]; index += 1
                if escaped { escaped = false; continue }
                if byte == 92 { escaped = true; continue }
                if byte == 34 {
                    let data = Data(bytes[start..<index])
                    return try? JSONSerialization.jsonObject(with: data, options: [.fragmentsAllowed]) as? String
                }
            }
            return nil
        }
        mutating func value() -> Bool {
            whitespace(); guard index < bytes.count else { return false }
            if bytes[index] == 123 {
                index += 1; whitespace(); if index < bytes.count && bytes[index] == 125 { index += 1; return true }
                var keys = Set<String>()
                while true {
                    whitespace(); guard let key = string(), keys.insert(key).inserted else { return false }
                    whitespace(); guard index < bytes.count, bytes[index] == 58 else { return false }; index += 1
                    guard value() else { return false }; whitespace()
                    guard index < bytes.count else { return false }
                    if bytes[index] == 125 { index += 1; return true }
                    guard bytes[index] == 44 else { return false }; index += 1
                }
            }
            if bytes[index] == 91 {
                index += 1; whitespace(); if index < bytes.count && bytes[index] == 93 { index += 1; return true }
                while true {
                    guard value() else { return false }; whitespace(); guard index < bytes.count else { return false }
                    if bytes[index] == 93 { index += 1; return true }
                    guard bytes[index] == 44 else { return false }; index += 1
                }
            }
            if bytes[index] == 34 { return string() != nil }
            let start = index
            while index < bytes.count && ![44, 93, 125, 9, 10, 13, 32].contains(bytes[index]) { index += 1 }
            return index > start
        }
    }
}
