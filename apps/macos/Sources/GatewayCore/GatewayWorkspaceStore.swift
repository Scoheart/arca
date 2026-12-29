import Foundation
import Darwin
import CryptoKit

public enum GatewayWorkspaceError: Error, LocalizedError, Equatable {
    case unsafeSource(String)
    case unsupportedAssetCategory
    case invalidIdentifier
    case sensitiveData
    case conflict(String)
    case damaged(String)

    public var errorDescription: String? {
        switch self {
        case .unsafeSource(let path): "The source item at \(path) is not a regular file or safe directory."
        case .unsupportedAssetCategory: "This asset category has no native storage mapping."
        case .invalidIdentifier: "The asset or agent identifier is invalid."
        case .sensitiveData: "Credential material cannot be written into the workspace registry."
        case .conflict(let path): "The target changed while it was being updated: \(path)"
        case .damaged(let path): "The JSON file is damaged: \(path)"
        }
    }
}

public enum WriteDisposition: String, Codable, Sendable { case applied, pending, noOp, unsupported, failed }
public struct WriteOutcome: Codable, Equatable, Sendable {
    public let disposition: WriteDisposition
    public let target: String
    public let detail: String?
    public init(_ disposition: WriteDisposition, target: String, detail: String? = nil) {
        self.disposition = disposition; self.target = target; self.detail = detail
    }
}

public struct ProviderSummary: Codable, Identifiable, Equatable, Sendable {
    public let id: String
    public let name: String
}

public struct ProviderCredentialReference: Codable, Equatable, Sendable {
    public let kind: String
    public let storeID: String
    public let locator: String
    public let revision: String
    public let service: String

    public init(kind: String, storeID: String, locator: String, revision: String, service: String) {
        self.kind = kind; self.storeID = storeID; self.locator = locator; self.revision = revision; self.service = service
    }
}

/// Owns the independent Agent Gateway workspace. It never searches legacy locations.
public struct GatewayWorkspaceStore: Sendable {
    public let root: URL
    let resourceOverride: URL?
    let homeOverride: URL?

    public init(root: URL = GatewayWorkspaceStore.defaultRoot(), resources: URL? = nil, home: URL? = nil) {
        self.root = root.standardizedFileURL
        self.resourceOverride = resources
        self.homeOverride = home
    }

    public static func defaultRoot(home: URL? = nil, environment: [String: String] = ProcessInfo.processInfo.environment) -> URL {
        if let override = environment["GATEWAY_HOME"], !override.isEmpty { return URL(filePath: override).standardizedFileURL }
        let base = home ?? FileManager.default.homeDirectoryForCurrentUser
        return base.appending(path: ".agent-gateway/workspace")
    }

    public func read(resources: URL? = nil) throws -> Workspace {
        let base = resources ?? defaultResources()
        let home = homeOverride ?? ProcessInfo.processInfo.environment["HOME"].map { URL(filePath: $0) } ?? FileManager.default.homeDirectoryForCurrentUser
        return try WorkspaceReader(home: home, data: root, resources: base).read()
    }

    /// Returns only provider identity fields. Credential and connection payloads never leave the registry reader.
    public func providers() throws -> [ProviderSummary] {
        let object = try currentJSON("assets/models/registry.json")
        let providers = object["providers"] as? [String: [String: Any]] ?? [:]
        return providers.keys.sorted().compactMap { id in
            guard let provider = providers[id], let name = provider["name"] as? String else { return nil }
            return ProviderSummary(id: id, name: name)
        }
    }

    public func createProvider(id: String, name: String, fields: [String: Any] = [:], credential: ProviderCredentialReference? = nil) throws -> WriteOutcome {
        guard valid(id), !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !containsSensitiveKey(fields), fields["credential"] == nil else { throw GatewayWorkspaceError.sensitiveData }
        if let credential { try validateCredentialReference(credential) }
        let changed = try mutateJSON(at: "assets/models/registry.json") { object in
            var providers = object["providers"] as? [String: Any] ?? [:]
            guard providers[id] == nil else { throw GatewayWorkspaceError.conflict("provider already exists") }
            var record = fields; record["name"] = name
            if let credential { record["credential"] = try self.credentialObject(credential) }
            providers[id] = record; object["providers"] = providers
        }
        return WriteOutcome(changed ? .applied : .noOp, target: "assets/models/registry.json")
    }

    public func updateProvider(id: String, fields: [String: Any], credential: ProviderCredentialReference? = nil, clearCredential: Bool = false, expectedRevision: String? = nil) throws -> WriteOutcome {
        guard valid(id), !containsSensitiveKey(fields), fields["credential"] == nil else { throw GatewayWorkspaceError.sensitiveData }
        if let credential { try validateCredentialReference(credential) }
        let changed = try mutateJSON(at: "assets/models/registry.json", expectedRevision: expectedRevision) { object in
            var providers = object["providers"] as? [String: Any] ?? [:]
            guard var record = providers[id] as? [String: Any] else { throw GatewayWorkspaceError.invalidIdentifier }
            record.merge(fields) { _, new in new }
            if let credential { record["credential"] = try self.credentialObject(credential) }
            if clearCredential { record.removeValue(forKey: "credential") }
            providers[id] = record; object["providers"] = providers
        }
        return WriteOutcome(changed ? .applied : .noOp, target: "assets/models/registry.json")
    }

    public func removeProvider(id: String, expectedRevision: String? = nil) throws -> WriteOutcome {
        guard valid(id) else { throw GatewayWorkspaceError.invalidIdentifier }
        let changed = try mutateJSON(at: "assets/models/registry.json", expectedRevision: expectedRevision) { object in
            var providers = object["providers"] as? [String: Any] ?? [:]
            guard providers[id] != nil else { throw GatewayWorkspaceError.invalidIdentifier }
            let profiles = object["profiles"] as? [String: [String: Any]] ?? [:]
            guard !profiles.values.contains(where: { $0["provider_id"] as? String == id }) else {
                throw GatewayWorkspaceError.conflict("provider is referenced")
            }
            providers.removeValue(forKey: id); object["providers"] = providers
        }
        return WriteOutcome(changed ? .applied : .noOp, target: "assets/models/registry.json")
    }

    public func createAsset(category: AssetCategory, key: String, record: [String: Any],
                            newProvider: RegistryProvider? = nil) throws -> WriteOutcome {
        guard valid(key), !key.contains("/") else { throw GatewayWorkspaceError.invalidIdentifier }
        guard !containsSensitiveKey(record) else { throw GatewayWorkspaceError.sensitiveData }
        let relative: String
        switch category {
        case .models: relative = "assets/models/registry.json"
        case .mcp: relative = "assets/mcps/catalog.json"
        case .skills: return WriteOutcome(.unsupported, target: "skills", detail: "Skills must be imported from a complete package containing SKILL.md.")
        default: return WriteOutcome(.unsupported, target: category.rawValue, detail: "No native storage adapter is available for this category.")
        }
        if let newProvider {
            guard category == .models, valid(newProvider.id), !newProvider.name.isEmpty,
                  !containsSensitiveKey(newProvider.record), record["provider_id"] as? String == newProvider.id,
                  record["protocol"] as? String == newProvider.endpoint.protocolName else {
                throw GatewayWorkspaceError.invalidIdentifier
            }
        }
        _ = try mutateJSON(at: relative) { object in
            switch category {
            case .models, .skills:
                let field = category == .models ? "profiles" : "skills"
                var values = object[field] as? [String: Any] ?? [:]
                guard values[key] == nil else { throw GatewayWorkspaceError.conflict(relative) }
                if category == .models {
                    // Create both rows within the same checked write, or neither of them.
                    guard object["providers"] == nil || object["providers"] is [String: Any],
                          object["profiles"] == nil || object["profiles"] is [String: Any] else {
                        throw GatewayWorkspaceError.damaged(relative)
                    }
                    var providers = object.object("providers")
                    if let newProvider {
                        guard providers[newProvider.id] == nil else { throw GatewayWorkspaceError.conflict("provider already exists") }
                        providers[newProvider.id] = newProvider.record
                        object["providers"] = providers
                    }
                    guard let providerID = record["provider_id"] as? String,
                          providers.object(providerID).string("name") != nil else { throw GatewayWorkspaceError.invalidIdentifier }
                }
                values[key] = record; object[field] = values
            case .mcp:
                var rows = object["registry"] as? [[String: Any]] ?? []
                guard !rows.contains(where: { mcpAssetKey($0) == key }) else { throw GatewayWorkspaceError.conflict(relative) }
                var row = record
                if row["name"] == nil { row["name"] = key.components(separatedBy: "::").first }
                row["key"] = key; rows.append(row); object["registry"] = rows
            default: throw GatewayWorkspaceError.unsupportedAssetCategory
            }
        }
        return WriteOutcome(.applied, target: relative)
    }

    /// Imports one complete Skill package into the central library without changing the source folder.
    public func importSkill(from source: URL, id: String) throws -> WriteOutcome {
        guard valid(id) else { throw GatewayWorkspaceError.invalidIdentifier }
        let source = source.standardizedFileURL
        var sourceInfo = stat()
        guard lstat(source.path, &sourceInfo) == 0, (sourceInfo.st_mode & S_IFMT) == S_IFDIR else {
            throw GatewayWorkspaceError.unsafeSource(source.path)
        }
        let manifest = source.appending(path: "SKILL.md")
        guard try fileExistsNoFollow(manifest), !(try readRegularFileWithoutFollowingLinks(manifest, beneath: source)).isEmpty else {
            throw GatewayWorkspaceError.unsafeSource("SKILL.md")
        }
        let items = root.appending(path: "assets/skills/items")
        let destination = items.appending(path: id)
        try validateWorkspacePath(items, allowMissingTail: true)
        if try fileExistsNoFollow(destination) { throw GatewayWorkspaceError.conflict("assets/skills/items/\(id)") }
        try createPrivateDirectory(items)
        let staging = items.appending(path: ".skill-import-\(UUID().uuidString)")
        try createPrivateDirectory(staging)
        var publishedIdentity: (device: dev_t, inode: ino_t)?
        do {
            try copySkillDirectory(source, to: staging, sourceRoot: source)
            var stagedInfo = stat()
            guard lstat(staging.path, &stagedInfo) == 0, (stagedInfo.st_mode & S_IFMT) == S_IFDIR else {
                throw GatewayWorkspaceError.unsafeSource(staging.path)
            }
            guard renameatx_np(AT_FDCWD, staging.path, AT_FDCWD, destination.path, UInt32(RENAME_EXCL)) == 0 else {
                throw GatewayWorkspaceError.conflict("assets/skills/items/\(id)")
            }
            var publishedInfo = stat()
            guard lstat(destination.path, &publishedInfo) == 0,
                  publishedInfo.st_dev == stagedInfo.st_dev, publishedInfo.st_ino == stagedInfo.st_ino else {
                throw GatewayWorkspaceError.conflict("assets/skills/items/\(id)")
            }
            publishedIdentity = (publishedInfo.st_dev, publishedInfo.st_ino)
            let markdown = try String(contentsOf: destination.appending(path: "SKILL.md"), encoding: .utf8)
            let description = markdown.split(separator: "\n").first(where: { $0.hasPrefix("# ") }).map { String($0.dropFirst(2)) } ?? ""
            _ = try mutateJSON(at: "assets/skills/catalog.json") { object in
                var skills = object["skills"] as? [String: Any] ?? [:]
                guard skills[id] == nil else { throw GatewayWorkspaceError.conflict("Skill already indexed") }
                skills[id] = ["name": id, "description": description]; object["skills"] = skills
            }
            return WriteOutcome(.applied, target: "assets/skills/items/\(id)")
        } catch {
            try? FileManager.default.removeItem(at: staging)
            if let publishedIdentity {
                var current = stat()
                if lstat(destination.path, &current) == 0, current.st_dev == publishedIdentity.device, current.st_ino == publishedIdentity.inode {
                    try? FileManager.default.removeItem(at: destination)
                }
            }
            throw error
        }
    }

    public func updateAsset(category: AssetCategory, key: String, fields: [String: Any], expectedRevision: String? = nil) throws -> WriteOutcome {
        guard valid(key), !containsSensitiveKey(fields) else { throw GatewayWorkspaceError.sensitiveData }
        let (relative, field) = try assetLocation(category)
        let changed = try mutateJSON(at: relative, expectedRevision: expectedRevision) { object in
            if category == .mcp {
                guard var rows = object[field] as? [[String: Any]], let index = rows.firstIndex(where: { mcpAssetKey($0) == key }) else {
                    throw GatewayWorkspaceError.invalidIdentifier
                }
                rows[index].merge(fields) { _, new in new }; object[field] = rows
            } else {
                var values = object[field] as? [String: Any] ?? [:]
                guard var current = values[key] as? [String: Any] else { throw GatewayWorkspaceError.invalidIdentifier }
                current.merge(fields) { _, new in new }; values[key] = current; object[field] = values
            }
        }
        return WriteOutcome(changed ? .applied : .noOp, target: relative)
    }

    public func removeAsset(category: AssetCategory, key: String, expectedRevision: String? = nil) throws -> WriteOutcome {
        guard valid(key) else { throw GatewayWorkspaceError.invalidIdentifier }
        let (relative, field) = try assetLocation(category)
        let skillFolder = root.appending(path: "assets/skills/items/\(key)")
        var archivedSkill: URL?
        do {
            _ = try mutateJSON(at: relative, expectedRevision: expectedRevision) { object in
                let settings = try self.currentSettings()
                guard !self.hasConsumption(category: category, key: key, settings: settings) else {
                    throw GatewayWorkspaceError.conflict("asset is assigned: \(category.rawValue):\(key)")
                }
                if category == .mcp {
                    var rows = object[field] as? [[String: Any]] ?? []
                    let before = rows.count
                    rows.removeAll { mcpAssetKey($0) == key }
                    guard rows.count != before else { throw GatewayWorkspaceError.invalidIdentifier }
                    object[field] = rows
                } else {
                    var values = object[field] as? [String: Any] ?? [:]
                    guard values[key] != nil else { throw GatewayWorkspaceError.invalidIdentifier }
                    if category == .skills, try self.fileExistsNoFollow(skillFolder) {
                        try self.validateWorkspacePath(skillFolder, allowMissingTail: false)
                        var info = stat()
                        guard lstat(skillFolder.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR else { throw GatewayWorkspaceError.unsafeSource(skillFolder.path) }
                        let archiveFolder = self.root.appending(path: "backups/skills")
                        try self.validateWorkspacePath(archiveFolder, allowMissingTail: true)
                        try self.createPrivateDirectory(archiveFolder)
                        let archive = archiveFolder.appending(path: "\(key).\(UUID().uuidString)")
                        guard renameatx_np(AT_FDCWD, skillFolder.path, AT_FDCWD, archive.path, UInt32(RENAME_EXCL)) == 0 else {
                            throw GatewayWorkspaceError.conflict(skillFolder.path)
                        }
                        archivedSkill = archive
                    }
                    values.removeValue(forKey: key)
                    object[field] = values
                }
            }
        } catch {
            if let archivedSkill { _ = renameatx_np(AT_FDCWD, archivedSkill.path, AT_FDCWD, skillFolder.path, UInt32(RENAME_EXCL)) }
            throw error
        }
        return WriteOutcome(.applied, target: relative)
    }

    public func setConsumption(assetID: String, agentID: String, enabled: Bool) throws -> WriteOutcome {
        let parts = assetID.split(separator: ":", maxSplits: 1).map(String.init)
        guard parts.count == 2, valid(parts[1]), valid(agentID) else { throw GatewayWorkspaceError.invalidIdentifier }
        guard let category = AssetCategory(rawValue: parts[0]), [.models, .mcp, .skills].contains(category) else {
            return WriteOutcome(.unsupported, target: assetID, detail: "No native consumption adapter is available.")
        }
        let relative = "settings.json"
        let field: String
        switch category { case .models: field = "model_consumptions"; case .mcp: field = "mcp_consumptions"; case .skills: field = "skill_consumptions"; default: fatalError() }
        if category == .skills {
            let targetIDs = skillTargetIDs(for: agentID)
            guard !targetIDs.isEmpty else { return WriteOutcome(.unsupported, target: assetID, detail: "No native global Skill target is declared for this Agent.") }
            guard assetExists(category: category, key: parts[1]), agentExists(agentID), targetIDs.contains(where: { (try? currentSettings()["skill_assignments"] as? [String: [String]])?[parts[1]]?.contains($0) == true }) else {
                return WriteOutcome(.unsupported, target: assetID, detail: "The Skill is not assigned to this Agent.")
            }
            let changed = try mutateJSON(at: relative) { settings in
                guard self.assetExists(category: category, key: parts[1]), self.agentExists(agentID),
                      ((settings["skill_assignments"] as? [String: [String]])?[parts[1]] ?? []).contains(where: targetIDs.contains) else {
                    throw GatewayWorkspaceError.conflict("Skill assignment changed during update")
                }
                var bySkill = settings["skill_consumptions"] as? [String: Any] ?? [:]
                var byTarget = bySkill[parts[1]] as? [String: Any] ?? [:]
                let assignedTargets = (settings["skill_assignments"] as? [String: [String]])?[parts[1]] ?? []
                for targetID in targetIDs where assignedTargets.contains(targetID) {
                    var record = byTarget[targetID] as? [String: Any] ?? [:]
                    record["enabled"] = enabled; byTarget[targetID] = record
                }
                bySkill[parts[1]] = byTarget; settings["skill_consumptions"] = bySkill
            }
            return WriteOutcome(changed ? .pending : .noOp, target: relative)
        }
        guard assetExists(category: category, key: parts[1]), agentExists(agentID) else { return WriteOutcome(.unsupported, target: assetID, detail: "The asset or Agent is not declared in this workspace.") }
        guard ((try? currentSettings()[field] as? [String: [String: Any]])?[agentID]?[parts[1]]) != nil else {
            return WriteOutcome(.unsupported, target: assetID, detail: "The asset is not assigned to this Agent.")
        }
        let changed = try mutateJSON(at: relative) { settings in
            guard self.assetExists(category: category, key: parts[1]), self.agentExists(agentID) else {
                throw GatewayWorkspaceError.conflict("asset or Agent changed during update")
            }
            var byAgent = settings[field] as? [String: Any] ?? [:]
            var records = byAgent[agentID] as? [String: Any] ?? [:]
            guard let previous = records[parts[1]] as? [String: Any] else { throw GatewayWorkspaceError.conflict("asset is no longer assigned") }
            if previous["enabled"] as? Bool == enabled { return }
            records[parts[1]] = previous.merging(["enabled": enabled]) { _, new in new }
            byAgent[agentID] = records; settings[field] = byAgent
        }
        return WriteOutcome(changed ? .pending : .noOp, target: relative)
    }

    /// Save a definition and its intended target without running commands or changing native files.
    public func addToAgent(_ agentID: String, category: AssetCategory, key: String,
                           record: [String: Any], skillFolder: URL? = nil, newProvider: RegistryProvider? = nil) throws -> WriteOutcome {
        guard valid(key), !key.hasPrefix("."), valid(agentID) else { throw GatewayWorkspaceError.invalidIdentifier }
        let workspace = try read()
        guard workspace.agents.contains(where: { $0.id == agentID && $0.categories.contains(category) }) else {
            throw GatewayWorkspaceError.unsupportedAssetCategory
        }
        let id = category.rawValue + ":" + key
        guard !workspace.assets.contains(where: { $0.id == id && ($0.source == .central || $0.connections[agentID] != nil) })
        else { throw GatewayWorkspaceError.conflict(id) }
        if let folder = category.definitionFolder {
            let fields = category == .hooks ? ["event", "command"] : ["instructions"]
            guard !containsSensitiveKey(record), Set(record.keys) == Set(fields),
                  fields.allSatisfy({ record.string($0)?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == false })
            else { throw GatewayWorkspaceError.invalidIdentifier }
            let path = "assets/\(folder)/\(key).json"
            _ = try mutateJSON(at: path, createOnly: true) { item in
                item = record
                item["name"] = key
                item["gateway_assignments"] = [agentID]
            }
            return WriteOutcome(.pending, target: path, detail: "Saved in Gateway. Review and apply to update native files.")
        }
        guard agentExists(agentID) else { throw GatewayWorkspaceError.invalidIdentifier }
        if category == .skills {
            guard let skillFolder else {
                throw GatewayWorkspaceError.unsupportedAssetCategory
            }
            _ = try importSkill(from: skillFolder, id: key)
        } else {
            _ = try createAsset(category: category, key: key, record: record, newProvider: newProvider)
        }
        do {
            let result = try setAssignment(assetID: id, agentID: agentID, assigned: true)
            if [.pending, .applied, .noOp].contains(result.disposition) { return result }
        } catch {
            // Creation succeeded. Never delete a shared item another Agent may already be using.
        }
        return WriteOutcome(.failed, target: id, detail: "Saved to the library. Close this form and use Assign Existing to retry.")
    }

    public func setAssignment(assetID: String, agentID: String, assigned: Bool, enabled: Bool = true) throws -> WriteOutcome {
        let parts = assetID.split(separator: ":", maxSplits: 1).map(String.init)
        guard parts.count == 2, valid(parts[1]), valid(agentID) else { throw GatewayWorkspaceError.invalidIdentifier }
        guard let category = AssetCategory(rawValue: parts[0]) else {
            return WriteOutcome(.unsupported, target: assetID, detail: "No native assignment adapter is available.")
        }
        if let folder = category.definitionFolder {
            let path = "assets/\(folder)/\(parts[1]).json"
            let workspace = try read()
            guard workspace.agents.contains(where: { $0.id == agentID && $0.categories.contains(category) }),
                  let asset = workspace.assets.first(where: { $0.id == assetID }), asset.source == .central,
                  !asset.externalAgents.contains(agentID) else { throw GatewayWorkspaceError.unsupportedAssetCategory }
            let changed = try mutateJSON(at: path) { item in
                guard item.string("name") == parts[1], var ids = item["gateway_assignments"] as? [String] else {
                    throw GatewayWorkspaceError.conflict(path)
                }
                if assigned && !ids.contains(agentID) { ids.append(agentID) }
                if !assigned { ids.removeAll { $0 == agentID } }
                item["gateway_assignments"] = ids
            }
            return WriteOutcome(changed ? .pending : .noOp, target: path, detail: "Saved in Gateway. Review and apply to update native files.")
        }
        guard assetExists(category: category, key: parts[1]), agentExists(agentID) else {
            return WriteOutcome(.unsupported, target: assetID, detail: "The asset or Agent is not declared in this workspace.")
        }
        let field = category == .models ? "model_consumptions" : category == .mcp ? "mcp_consumptions" : "skill_assignments"
        let changed = try mutateJSON(at: "settings.json") { settings in
            guard self.assetExists(category: category, key: parts[1]), self.agentExists(agentID) else {
                throw GatewayWorkspaceError.conflict("asset or Agent changed during assignment")
            }
            var table = settings[field] as? [String: Any] ?? [:]
            if category == .skills {
                let targets = self.skillTargetIDs(for: agentID)
                if targets.isEmpty {
                    var local = settings.object("gateway_skill_assignments")
                    var names = local[agentID] as? [String] ?? []
                    if assigned && !names.contains(parts[1]) { names.append(parts[1]) }
                    if !assigned { names.removeAll { $0 == parts[1] } }
                    if names.isEmpty { local.removeValue(forKey: agentID) } else { local[agentID] = names }
                    settings["gateway_skill_assignments"] = local
                    return
                }
                var assignments = table[parts[1]] as? [String] ?? []
                for target in targets {
                    if assigned && !assignments.contains(target) { assignments.append(target) }
                    if !assigned { assignments.removeAll { $0 == target } }
                }
                if assignments.isEmpty { table.removeValue(forKey: parts[1]) } else { table[parts[1]] = assignments }
                settings[field] = table
                var enabledTable = settings["skill_consumptions"] as? [String: Any] ?? [:]
                var byTarget = enabledTable[parts[1]] as? [String: Any] ?? [:]
                for target in targets {
                    if assigned { byTarget[target] = ["enabled": enabled] } else { byTarget.removeValue(forKey: target) }
                }
                if byTarget.isEmpty { enabledTable.removeValue(forKey: parts[1]) } else { enabledTable[parts[1]] = byTarget }
                settings["skill_consumptions"] = enabledTable
            } else {
                var byAgent = table[agentID] as? [String: Any] ?? [:]
                if assigned { byAgent[parts[1]] = ["enabled": enabled] } else { byAgent.removeValue(forKey: parts[1]) }
                if byAgent.isEmpty { table.removeValue(forKey: agentID) } else { table[agentID] = byAgent }
                settings[field] = table
                if category == .models, !assigned, (settings["model_assignments"] as? [String: String])?[agentID] == parts[1] {
                    var current = settings["model_assignments"] as? [String: String] ?? [:]
                    current.removeValue(forKey: agentID); settings["model_assignments"] = current
                }
            }
        }
        return WriteOutcome(changed ? .pending : .noOp, target: "settings.json", detail: changed ? "Desired assignment is saved; no native target adapter has confirmed projection." : nil)
    }

    public func setCurrentModel(modelID: String, agentID: String) throws -> WriteOutcome {
        guard valid(modelID), valid(agentID) else { throw GatewayWorkspaceError.invalidIdentifier }
        guard assetExists(category: .models, key: modelID), agentExists(agentID) else { return WriteOutcome(.unsupported, target: modelID, detail: "The model profile or Agent is not declared in this workspace.") }
        let changed = try mutateJSON(at: "settings.json") { settings in
            guard self.assetExists(category: .models, key: modelID), self.agentExists(agentID) else {
                throw GatewayWorkspaceError.conflict("model or Agent changed during assignment")
            }
            var assignments = settings["model_assignments"] as? [String: String] ?? [:]
            if assignments[agentID] == modelID { return }
            var consumptions = settings["model_consumptions"] as? [String: Any] ?? [:]
            var byAgent = consumptions[agentID] as? [String: Any] ?? [:]
            var record = byAgent[modelID] as? [String: Any] ?? [:]
            record["enabled"] = true; byAgent[modelID] = record
            consumptions[agentID] = byAgent; settings["model_consumptions"] = consumptions
            assignments[agentID] = modelID; settings["model_assignments"] = assignments
        }
        return WriteOutcome(changed ? .pending : .noOp, target: "settings.json", detail: changed ? "Desired current model is saved; no native target adapter has confirmed projection." : nil)
    }

    /// Projects supported native targets independently. Unsupported capabilities remain pending in central desired state.
    public func projectNativeTarget(agentID: String, capability: AssetCategory) throws -> [WriteOutcome] {
        guard agentExists(agentID) else { return [WriteOutcome(.unsupported, target: agentID, detail: "Agent declaration is unavailable.")] }
        if capability.definitionFolder != nil {
            return try NativeProjection(store: self).projectDefinitions(agentID, capability, expected: nil)
        }
        if capability == .mcp { return try NativeProjection(store: self).projectMCP(agentID: agentID) }
        if capability == .models && agentID == "pi" { return try NativeProjection(store: self).projectPiModels(agentID: agentID) }
        guard capability == .skills else {
            return [WriteOutcome(.unsupported, target: agentID + ":" + capability.rawValue, detail: "No native projection adapter is available for this capability.")]
        }
        let targets = try skillTargetDirectories(for: agentID)
        guard !targets.isEmpty else { return [WriteOutcome(.unsupported, target: agentID + ":skills", detail: "No declared user-level Skill target is available.")] }
        let settings = try currentSettings()
        let assignments = settings["skill_assignments"] as? [String: [String]] ?? [:]
        let consumptions = settings["skill_consumptions"] as? [String: [String: [String: Any]]] ?? [:]
        var outcomes: [WriteOutcome] = []
        for target in targets {
            do {
                try validateWorkspacePath(target.directory, allowMissingTail: true)
                let desired = Set(assignments.compactMap { skillID, targetIDs in targetIDs.contains(target.id) ? skillID : nil })
                var ids = desired
                ids.formUnion(try centralSkillLinkNames(in: target.directory))
                guard !ids.isEmpty else {
                    outcomes.append(WriteOutcome(.noOp, target: target.id))
                    continue
                }
                for skillID in ids.sorted() {
                    guard valid(skillID) else { continue }
                    let assigned = (assignments[skillID] ?? []).contains(target.id)
                    let enabled = consumptions[skillID]?[target.id]?["enabled"] as? Bool ?? true
                    if assigned && enabled && !isSkillPackage(skillID) {
                        outcomes.append(WriteOutcome(.unsupported, target: target.id + ":" + skillID, detail: "Central Skill package is missing or unsafe."))
                    } else if assigned && !enabled {
                        outcomes.append(WriteOutcome(.unsupported, target: target.id + ":" + skillID, detail: "This Agent has no verified native disabled-Skill state."))
                    } else {
                        if assigned { try createPrivateDirectory(target.directory) }
                        outcomes.append(try projectSkillLink(skillID, in: target.directory, linked: assigned))
                    }
                }
            } catch {
                outcomes.append(WriteOutcome(.failed, target: target.id, detail: error.localizedDescription))
            }
        }
        return outcomes
    }

    func defaultResources() -> URL {
        if let resourceOverride { return resourceOverride }
        let executable = Bundle.main.executableURL ?? URL(filePath: CommandLine.arguments.first ?? "/")
        return executable.deletingLastPathComponent().deletingLastPathComponent().appending(path: "Resources")
    }

    private func valid(_ value: String) -> Bool {
        !value.isEmpty && value != "." && value != ".." && !value.contains("/") && !value.contains("\\") && !value.contains("..")
            && value.unicodeScalars.allSatisfy { !CharacterSet.controlCharacters.contains($0) }
    }

    private func validateCredentialReference(_ reference: ProviderCredentialReference) throws {
        guard reference.kind == "keychain", reference.storeID == "keychain",
              reference.locator == reference.revision, let uuid = UUID(uuidString: reference.revision),
              reference.service == "com.scoheart.agent-gateway.provider-credential.\(uuid.uuidString.lowercased())" else {
            throw GatewayWorkspaceError.invalidIdentifier
        }
    }

    private func credentialObject(_ reference: ProviderCredentialReference) throws -> [String: String] {
        try validateCredentialReference(reference)
        return ["kind": reference.kind, "store_id": reference.storeID, "locator": reference.locator,
                "revision": reference.revision, "service": reference.service]
    }

    private func assetLocation(_ category: AssetCategory) throws -> (String, String) {
        switch category {
        case .models: ("assets/models/registry.json", "profiles")
        case .mcp: ("assets/mcps/catalog.json", "registry")
        case .skills: ("assets/skills/catalog.json", "skills")
        default: throw GatewayWorkspaceError.unsupportedAssetCategory
        }
    }

    private func assetExists(category: AssetCategory, key: String) -> Bool {
        guard let (relative, field) = try? assetLocation(category), let object = try? currentJSON(relative) else { return false }
        if category == .mcp { return (object[field] as? [[String: Any]])?.contains { mcpAssetKey($0) == key } == true }
        return (object[field] as? [String: Any])?[key] != nil
    }

    private func mcpAssetKey(_ row: [String: Any]) -> String? {
        if let key = row["key"] as? String { return key }
        guard let name = row["name"] as? String else { return nil }
        let config = row["config"] as? [String: Any] ?? [:]
        let transport = config["http"] != nil || config["url"] != nil || config["serverUrl"] != nil ? "http" : "stdio"
        return name + "::" + transport
    }

    private func agentExists(_ id: String) -> Bool {
        let resources = defaultResources()
        guard let bytes = try? Data(contentsOf: resources.appending(path: "agents.json")),
              let agents = try? JSONSerialization.jsonObject(with: bytes) as? [String: Any] else { return false }
        if agents[id] != nil { return true }
        if let catalog = try? Data(contentsOf: resources.appending(path: "agent-catalog.json")),
           let entries = try? JSONSerialization.jsonObject(with: catalog) as? Object,
           entries[id] is Object { return true }
        guard let settings = try? currentJSON("settings.json"), let custom = settings["agents"] as? [String: Any] else { return false }
        return (custom[id] as? [String: Any])?["builtin"] as? Bool == false
    }

    private func hasConsumption(category: AssetCategory, key: String) -> Bool {
        guard let settings = try? currentJSON("settings.json") else { return false }
        return hasConsumption(category: category, key: key, settings: settings)
    }

    private func hasConsumption(category: AssetCategory, key: String, settings: [String: Any]) -> Bool {
        switch category {
        case .models, .mcp:
            let field = category == .models ? "model_consumptions" : "mcp_consumptions"
            let assigned = (settings[field] as? [String: [String: Any]])?.values.contains { $0[key] != nil } == true
            return assigned || (category == .models && (settings["model_assignments"] as? [String: String])?.values.contains(key) == true)
        case .skills:
            return (settings["skill_assignments"] as? [String: [String]])?[key]?.isEmpty == false ||
                settings.object("gateway_skill_assignments").values.contains { ($0 as? [String])?.contains(key) == true }
        default: return false
        }
    }

    private func containsSensitiveKey(_ value: Any) -> Bool {
        if let object = value as? [String: Any] {
            for (key, child) in object {
                let name = key.lowercased().replacingOccurrences(of: "-", with: "_")
                if isSensitiveName(name) { return true }
                if name == "headers" || name == "env" { return true }
                if let text = child as? String, (name == "url" && containsURLSecret(text) || looksLikeCredential(text)) { return true }
                if containsSensitiveKey(child) { return true }
            }
        } else if let array = value as? [Any] { return array.contains(where: containsSensitiveKey) }
        return false
    }

    private func isSensitiveName(_ name: String) -> Bool {
        name.contains("secret") || name.contains("password") || name.contains("authorization") || name.contains("token")
            || name.contains("credential") || name.contains("session") || name.contains("api_key") || name == "apikey" || name == "private_key"
    }

    private func containsURLSecret(_ value: String) -> Bool {
        guard let components = URLComponents(string: value) else { return true }
        return components.user != nil || components.password != nil || components.queryItems?.contains {
            isSensitiveName($0.name.lowercased().replacingOccurrences(of: "-", with: "_"))
        } == true
    }

    private func looksLikeCredential(_ value: String) -> Bool {
        value.range(of: #"(?i)^(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{12,}|xox[baprs]-[A-Za-z0-9-]{12,}|bearer\s+\S+)"#, options: .regularExpression) != nil
    }

    func currentSettings() throws -> [String: Any] { try currentJSON("settings.json") }

    func currentJSON(_ relative: String) throws -> [String: Any] {
        let file = root.appending(path: relative)
        guard try fileExistsWithoutFollowingLinks(file) else { return [:] }
        let bytes = try readRegularFileWithoutFollowingLinks(file, beneath: root)
        guard let object = try JSONSerialization.jsonObject(with: bytes) as? [String: Any] else { throw GatewayWorkspaceError.damaged(relative) }
        return object
    }

    public func revision(of relativePath: String) throws -> String {
        guard !relativePath.hasPrefix("/"), !relativePath.split(separator: "/").contains("..") else { throw GatewayWorkspaceError.invalidIdentifier }
        let file = root.appending(path: relativePath)
        let data = try fileExistsWithoutFollowingLinks(file) ? readRegularFileWithoutFollowingLinks(file, beneath: root) : Data()
        return SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    func mutateJSON(at relative: String, expectedRevision: String? = nil, createOnly: Bool = false, mutation: (inout [String: Any]) throws -> Void) throws -> Bool {
        guard !relative.hasPrefix("/"), !relative.split(separator: "/").contains("..") else { throw GatewayWorkspaceError.invalidIdentifier }
        try validateWorkspacePath(root, allowMissingTail: true)
        try createPrivateDirectory(root)
        let lockPath = root.appending(path: ".store.lock").path
        let lockFD = open(lockPath, O_CREAT | O_RDWR | O_NOFOLLOW, 0o600)
        guard lockFD >= 0, flock(lockFD, LOCK_EX) == 0 else { if lockFD >= 0 { _ = close(lockFD) }; throw GatewayWorkspaceError.conflict(relative) }
        defer { _ = flock(lockFD, LOCK_UN); _ = close(lockFD) }

        let file = root.appending(path: relative)
        let original = try fileExistsWithoutFollowingLinks(file) ? readRegularFileWithoutFollowingLinks(file, beneath: root) : nil
        if createOnly && original != nil { throw GatewayWorkspaceError.conflict(relative) }
        let originalRevision = original.map { SHA256.hash(data: $0).map { String(format: "%02x", $0) }.joined() }
        if let expectedRevision, expectedRevision != (originalRevision ?? SHA256.hash(data: Data()).map { String(format: "%02x", $0) }.joined()) {
            throw GatewayWorkspaceError.conflict(relative)
        }
        var object: [String: Any]
        if let original {
            guard let parsed = try JSONSerialization.jsonObject(with: original) as? [String: Any] else { throw GatewayWorkspaceError.damaged(relative) }
            object = parsed
        } else { object = [:] }
        let prior = try JSONSerialization.data(withJSONObject: object, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
        try mutation(&object)
        let updated = try JSONSerialization.data(withJSONObject: object, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
        guard updated != prior else { return false }
        if let original {
            let backup = try redactedBackupJSON(original, path: relative)
            let revision = originalRevision ?? UUID().uuidString
            let backupPath = root.appending(path: "backups/\(URL(filePath: relative).lastPathComponent).\(revision).json")
            if try fileExistsWithoutFollowingLinks(backupPath) {
                guard try readRegularFileWithoutFollowingLinks(backupPath, beneath: root) == backup else {
                    throw GatewayWorkspaceError.conflict("backup for \(relative)")
                }
            } else { try publishNewFile(backup, at: backupPath) }
        }
        let fileStillExists = try fileExistsWithoutFollowingLinks(file)
        guard fileStillExists == (original != nil) else { throw GatewayWorkspaceError.conflict(relative) }
        if let original, (try readRegularFileWithoutFollowingLinks(file, beneath: root)) != original {
            throw GatewayWorkspaceError.conflict(relative)
        }
        try replaceFile(updated, at: file)
        return true
    }

    private func replaceFile(_ data: Data, at file: URL) throws {
        try validateWorkspacePath(file.deletingLastPathComponent(), allowMissingTail: true)
        try createPrivateDirectory(file.deletingLastPathComponent())
        let temporary = file.deletingLastPathComponent().appending(path: ".gateway-write-\(UUID().uuidString).tmp")
        let fd = open(temporary.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { throw GatewayWorkspaceError.conflict(file.path) }
        defer { _ = close(fd); try? FileManager.default.removeItem(at: temporary) }
        let wrote = data.withUnsafeBytes { Darwin.write(fd, $0.baseAddress, $0.count) }
        guard wrote == data.count, fsync(fd) == 0, rename(temporary.path, file.path) == 0 else { throw GatewayWorkspaceError.conflict(file.path) }
        _ = chmod(file.path, 0o600)
    }

    private func fileExistsWithoutFollowingLinks(_ file: URL) throws -> Bool {
        var info = stat()
        if lstat(file.path, &info) == 0 { return true }
        if errno == ENOENT { return false }
        throw GatewayWorkspaceError.unsafeSource(file.path)
    }

    private func fileExistsNoFollow(_ file: URL) throws -> Bool {
        try fileExistsWithoutFollowingLinks(file)
    }

    private func isSkillPackage(_ id: String) -> Bool {
        let folder = root.appending(path: "assets/skills/items/\(id)")
        var info = stat()
        guard lstat(folder.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR,
              let exists = try? fileExistsNoFollow(folder.appending(path: "SKILL.md")), exists,
              let data = try? readRegularFileWithoutFollowingLinks(folder.appending(path: "SKILL.md"), beneath: root) else { return false }
        return !data.isEmpty
    }

    private func copySkillDirectory(_ source: URL, to destination: URL, sourceRoot: URL, totalBytes: inout Int, fileCount: inout Int) throws {
        var info = stat()
        guard lstat(source.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR else { throw GatewayWorkspaceError.unsafeSource(source.path) }
        let entries = try FileManager.default.contentsOfDirectory(at: source, includingPropertiesForKeys: [.isSymbolicLinkKey, .isDirectoryKey], options: [])
        for entry in entries.sorted(by: { $0.lastPathComponent < $1.lastPathComponent }) {
            let values = try entry.resourceValues(forKeys: [.isSymbolicLinkKey, .isDirectoryKey])
            guard values.isSymbolicLink != true else { throw GatewayWorkspaceError.unsafeSource(entry.lastPathComponent) }
            let target = destination.appending(path: entry.lastPathComponent)
            if values.isDirectory == true {
                try createPrivateDirectory(target)
                try copySkillDirectory(entry, to: target, sourceRoot: sourceRoot, totalBytes: &totalBytes, fileCount: &fileCount)
            } else {
                let bytes = try readRegularFileWithoutFollowingLinks(entry, beneath: sourceRoot)
                totalBytes += bytes.count; fileCount += 1
                guard totalBytes <= 100_000_000, fileCount <= 10_000 else { throw GatewayWorkspaceError.unsafeSource("Skill package exceeds import limits.") }
                try publishNewFile(bytes, at: target)
                var sourceInfo = stat()
                guard lstat(entry.path, &sourceInfo) == 0, (sourceInfo.st_mode & S_IFMT) == S_IFREG else {
                    throw GatewayWorkspaceError.unsafeSource(entry.lastPathComponent)
                }
                // Imported scripts keep executable capability while owner/group/world write bits are removed.
                _ = chmod(target.path, mode_t(sourceInfo.st_mode & 0o555))
            }
        }
    }

    private func copySkillDirectory(_ source: URL, to destination: URL, sourceRoot: URL) throws {
        var totalBytes = 0, fileCount = 0
        try copySkillDirectory(source, to: destination, sourceRoot: sourceRoot, totalBytes: &totalBytes, fileCount: &fileCount)
    }

    private func validateWorkspacePath(_ path: URL, allowMissingTail: Bool) throws {
        let parts = path.standardizedFileURL.path.split(separator: "/").map(String.init)
        var cursor = URL(filePath: "/")
        var missing = false
        for (index, component) in parts.enumerated() {
            cursor.append(path: component)
            var info = stat()
            if lstat(cursor.path, &info) != 0 { missing = true; continue }
            if !missing, (info.st_mode & S_IFMT) == S_IFLNK, cursor.path == "/tmp",
               (try? FileManager.default.destinationOfSymbolicLink(atPath: cursor.path)) == "private/tmp" { continue }
            guard !missing, (info.st_mode & S_IFMT) == S_IFDIR else { throw GatewayWorkspaceError.unsafeSource(cursor.path) }
            if index == parts.count - 1 { continue }
        }
        if !allowMissingTail && missing { throw GatewayWorkspaceError.unsafeSource(path.path) }
    }

    private func skillTargetIDs(for agentID: String) -> [String] {
        guard let data = try? Data(contentsOf: defaultResources().appending(path: "agents.json")),
              let all = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let agent = all[agentID] as? [String: Any], let skill = agent["skills"] as? [String: Any] else { return [] }
        return ([skill] + (skill["aliases"] as? [[String: Any]] ?? [])).compactMap { $0["target_id"] as? String }
    }

    private func skillTargetDirectories(for agentID: String) throws -> [(id: String, directory: URL)] {
        let resources = defaultResources()
        let declarationsData = try Data(contentsOf: resources.appending(path: "agents.json"))
        guard let declarations = try JSONSerialization.jsonObject(with: declarationsData) as? [String: [String: Any]],
              let agent = declarations[agentID], let skills = agent["skills"] as? [String: Any] else { return [] }
        let settings = try currentSettings()
        let override = ((settings["agent_config_paths"] as? [String: [String: Any]])?[agentID])?["skills_global_dir"] as? String
        var values: [(String, String?)] = []
        if let targetID = skills["target_id"] as? String { values.append((targetID, override ?? skills["global_dir"] as? String)) }
        for alias in skills["aliases"] as? [[String: Any]] ?? [] {
            if let targetID = alias["target_id"] as? String { values.append((targetID, alias["global_dir"] as? String)) }
        }
        let home = homeOverride ?? ProcessInfo.processInfo.environment["HOME"].map { URL(filePath: $0) } ?? FileManager.default.homeDirectoryForCurrentUser
        var seen = Set<String>()
        return values.compactMap { value -> (id: String, directory: URL)? in
            let (id, raw) = value
            guard let raw, raw.hasPrefix("~/"), !raw.split(separator: "/").contains("..") else { return nil }
            let directory = home.appending(path: String(raw.dropFirst(2))).standardizedFileURL
            guard seen.insert(id + "\u{1f}" + directory.path).inserted else { return nil }
            return (id: id, directory: directory)
        }
    }

    private func centralSkillLinkNames(in directory: URL) throws -> Set<String> {
        var info = stat()
        guard lstat(directory.path, &info) == 0 else { return [] }
        guard (info.st_mode & S_IFMT) == S_IFDIR else { throw GatewayWorkspaceError.unsafeSource(directory.path) }
        let entries = try FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil, options: [])
        var result = Set<String>()
        let itemRoot = root.appending(path: "assets/skills/items").resolvingSymlinksInPath()
        for entry in entries {
            var entryInfo = stat()
            guard lstat(entry.path, &entryInfo) == 0, (entryInfo.st_mode & S_IFMT) == S_IFLNK,
                  let raw = try? FileManager.default.destinationOfSymbolicLink(atPath: entry.path) else { continue }
            let target = URL(filePath: raw, relativeTo: entry.deletingLastPathComponent()).resolvingSymlinksInPath()
            guard target.deletingLastPathComponent().standardizedFileURL.path == itemRoot.standardizedFileURL.path,
                  target.lastPathComponent == entry.lastPathComponent else { continue }
            result.insert(entry.lastPathComponent)
        }
        return result
    }

    private func projectSkillLink(_ id: String, in directory: URL, linked: Bool) throws -> WriteOutcome {
        let target = root.appending(path: "assets/skills/items/\(id)").resolvingSymlinksInPath()
        let destination = directory.appending(path: id)
        var info = stat()
        if lstat(destination.path, &info) == 0 {
            guard (info.st_mode & S_IFMT) == S_IFLNK,
                  let raw = try? FileManager.default.destinationOfSymbolicLink(atPath: destination.path) else {
                return WriteOutcome(.unsupported, target: directory.path, detail: "An existing non-managed Skill item will not be replaced.")
            }
            let existingTarget = URL(filePath: raw, relativeTo: destination.deletingLastPathComponent()).resolvingSymlinksInPath()
            guard existingTarget == target else {
                return WriteOutcome(.unsupported, target: directory.path, detail: "An existing Skill link points elsewhere and will not be replaced.")
            }
            if linked { return WriteOutcome(.noOp, target: directory.path) }
            guard unlink(destination.path) == 0 else { throw GatewayWorkspaceError.conflict(destination.path) }
            return WriteOutcome(.applied, target: directory.path)
        }
        guard errno == ENOENT else { throw GatewayWorkspaceError.unsafeSource(destination.path) }
        guard linked else { return WriteOutcome(.noOp, target: directory.path) }
        let temporary = directory.appending(path: ".gateway-skill-link-\(UUID().uuidString)")
        guard symlink(target.path, temporary.path) == 0 else { throw GatewayWorkspaceError.conflict(destination.path) }
        guard renameatx_np(AT_FDCWD, temporary.path, AT_FDCWD, destination.path, UInt32(RENAME_EXCL)) == 0 else {
            _ = unlink(temporary.path)
            return WriteOutcome(.unsupported, target: directory.path, detail: "A concurrent or external Skill item already occupies this name.")
        }
        return WriteOutcome(.applied, target: directory.path)
    }

    func createPrivateDirectory(_ directory: URL) throws {
        var info = stat()
        if lstat(directory.path, &info) == 0 {
            if directory.path == "/tmp", (info.st_mode & S_IFMT) == S_IFLNK,
               (try? FileManager.default.destinationOfSymbolicLink(atPath: directory.path)) == "private/tmp" { return }
            guard (info.st_mode & S_IFMT) == S_IFDIR else { throw GatewayWorkspaceError.unsafeSource(directory.path) }
            return
        }
        guard errno == ENOENT else { throw GatewayWorkspaceError.unsafeSource(directory.path) }
        try createPrivateDirectory(directory.deletingLastPathComponent())
        guard mkdir(directory.path, 0o700) == 0 else {
            var raced = stat()
            guard lstat(directory.path, &raced) == 0, (raced.st_mode & S_IFMT) == S_IFDIR else {
                throw GatewayWorkspaceError.unsafeSource(directory.path)
            }
            return
        }
    }

    private func readRegularFileWithoutFollowingLinks(_ file: URL, beneath base: URL) throws -> Data {
        let relative = String(file.standardizedFileURL.path.dropFirst(base.standardizedFileURL.path.count + 1))
        let components = relative.split(separator: "/").map(String.init)
        guard !components.isEmpty else { throw GatewayWorkspaceError.unsafeSource(relative) }
        let baseFD = open(base.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW)
        guard baseFD >= 0 else { throw GatewayWorkspaceError.unsafeSource(relative) }
        defer { _ = close(baseFD) }
        var directoryFD = baseFD
        var openedFDs: [Int32] = []
        defer { for fd in openedFDs { _ = close(fd) } }
        for component in components.dropLast() {
            let fd = openat(directoryFD, component, O_RDONLY | O_DIRECTORY | O_NOFOLLOW)
            guard fd >= 0 else { throw GatewayWorkspaceError.unsafeSource(relative) }
            openedFDs.append(fd); directoryFD = fd
        }
        let fd = openat(directoryFD, components.last!, O_RDONLY | O_NOFOLLOW)
        guard fd >= 0 else { throw GatewayWorkspaceError.unsafeSource(relative) }
        defer { _ = close(fd) }
        var info = stat()
        guard fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG, info.st_size >= 0, info.st_size < 32_000_000 else {
            throw GatewayWorkspaceError.unsafeSource(relative)
        }
        var data = Data(count: Int(info.st_size))
        let readCount = data.withUnsafeMutableBytes { buffer -> Int in
            var total = 0
            while total < buffer.count {
                guard let base = buffer.baseAddress else { return total }
                let count = Darwin.read(fd, base.advanced(by: total), buffer.count - total)
                if count <= 0 { return total }
                total += count
            }
            return total
        }
        var after = stat()
        guard readCount == data.count, fstat(fd, &after) == 0, after.st_dev == info.st_dev, after.st_ino == info.st_ino,
              after.st_size == info.st_size else { throw GatewayWorkspaceError.unsafeSource(relative) }
        return data
    }

    private func redactedBackupJSON(_ bytes: Data, path: String) throws -> Data {
        guard path.hasSuffix(".json") else { return bytes }
        let value = try JSONSerialization.jsonObject(with: bytes, options: [.fragmentsAllowed])
        func redact(_ value: Any) -> Any {
            if let object = value as? [String: Any] {
                var result: [String: Any] = [:]
                for (key, child) in object {
                    let normalized = key.lowercased().replacingOccurrences(of: "-", with: "_")
                    if isSensitiveName(normalized) { result[key] = "<redacted>" }
                    else if normalized == "url", let text = child as? String, containsURLSecret(text) { result[key] = "<redacted>" }
                    else if let text = child as? String, looksLikeCredential(text) { result[key] = "<redacted>" }
                    else { result[key] = redact(child) }
                }
                return result
            }
            if let array = value as? [Any] { return array.map(redact) }
            return value
        }
        return try JSONSerialization.data(withJSONObject: redact(value), options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
    }

    func publishNewFile(_ data: Data, at file: URL) throws {
        try validateWorkspacePath(file.deletingLastPathComponent(), allowMissingTail: true)
        if try fileExistsWithoutFollowingLinks(file) { throw GatewayWorkspaceError.conflict(file.path) }
        try createPrivateDirectory(file.deletingLastPathComponent())
        let temporary = file.deletingLastPathComponent().appending(path: ".gateway-write-\(UUID().uuidString).tmp")
        let fd = open(temporary.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { throw GatewayWorkspaceError.conflict(file.path) }
        defer { _ = close(fd); try? FileManager.default.removeItem(at: temporary) }
        var offset = 0
        try data.withUnsafeBytes { buffer in
            while offset < buffer.count {
                guard let base = buffer.baseAddress else { throw GatewayWorkspaceError.conflict(file.path) }
                let wrote = Darwin.write(fd, base.advanced(by: offset), buffer.count - offset)
                if wrote < 0 && errno == EINTR { continue }
                guard wrote > 0 else { throw GatewayWorkspaceError.conflict(file.path) }
                offset += wrote
            }
        }
        guard fsync(fd) == 0 else { throw GatewayWorkspaceError.conflict(file.path) }
        guard link(temporary.path, file.path) == 0 else { throw GatewayWorkspaceError.conflict(file.path) }
        _ = unlink(temporary.path)
    }

}
