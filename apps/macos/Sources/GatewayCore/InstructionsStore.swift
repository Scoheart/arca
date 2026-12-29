import CryptoKit
import Darwin
import Foundation

public enum InstructionsStoreError: Error, LocalizedError, Equatable {
    case unsupported
    case unsafeTarget
    case stale
    case damaged
    case io(String)
    public var errorDescription: String? {
        switch self {
        case .unsupported: "No editable global instruction file is declared for this Agent."
        case .unsafeTarget: "The instruction target is missing, linked, or outside its declared source."
        case .stale: "The instruction file changed. Reopen it before saving."
        case .damaged: "The instruction declaration or file is not valid UTF-8 data."
        case .io(let detail): "Could not update instructions: \(detail)"
        }
    }
}

public struct InstructionCandidate: Codable, Identifiable, Equatable, Sendable {
    public let agentID: String
    public let sourceID: String
    public let path: String
    public let id: String
    public init(agentID: String, sourceID: String, path: String) {
        self.agentID = agentID; self.sourceID = sourceID; self.path = path
        self.id = agentID + ":" + sourceID + ":" + path
    }
}

public struct InstructionDocument: Codable, Equatable, Sendable {
    public let candidate: InstructionCandidate
    public let content: String
    public let revision: String
}

/// Reads only explicitly declared user-global instruction sources. It never creates or removes a source file.
public struct GatewayInstructionsStore: Sendable {
    public let home: URL
    public let resources: URL
    private let environment: [String: String]

    public init(home: URL = FileManager.default.homeDirectoryForCurrentUser, resources: URL, environment: [String: String] = ProcessInfo.processInfo.environment) {
        self.home = home.standardizedFileURL; self.resources = resources.standardizedFileURL; self.environment = environment
    }

    // Locations are candidates, including missing files. Never inspect their contents to choose a winner.
    func declaredLocations(agentID: String) throws -> [URL] {
        try declaredSources(agentID: agentID).flatMap { source in
            let root = resolvedRoot(source)
            var names = source.files
            if let directory = source.directoryPath { names.append(directory) }
            return names.compactMap { name -> URL? in
                guard !name.hasPrefix("/"), !name.split(separator: "/").contains("..") else { return nil }
                return root.appending(path: name)
            }
        }
    }

    public func candidates(agentID: String) throws -> [InstructionCandidate] {
        try declaredSources(agentID: agentID).flatMap { source -> [InstructionCandidate] in
            guard source.editable else { return [] }
            let root = resolvedRoot(source)
            let files = source.files.map { root.appending(path: $0) }
            var results = [InstructionCandidate]()
            let existing = files.filter { isSafeRegularFile($0, beneath: root) }
            let selected: [URL]
            switch source.selection {
            case "first-existing": selected = Array(existing.prefix(1))
            case "first-nonempty":
                let nonempty = existing.first { url in
                    guard let bytes = try? readRegular(url) else { return false }
                    return !bytes.isEmpty
                }
                selected = nonempty.map { [$0] } ?? Array(existing.prefix(1))
            default: selected = existing
            }
            for file in selected {
                results.append(InstructionCandidate(agentID: agentID, sourceID: source.id, path: file.path))
            }
            if source.directory, let folder = source.directoryPath.map({ root.appending(path: $0) }),
               let descendants = safeFiles(folder, extensions: source.extensions) {
                results.append(contentsOf: descendants.map { InstructionCandidate(agentID: agentID, sourceID: source.id, path: $0.path) })
            }
            return results
        }.sorted { ($0.sourceID, $0.path) < ($1.sourceID, $1.path) }
    }

    public func read(agentID: String, sourceID: String, path: String) throws -> InstructionDocument {
        let candidate = try authorizedCandidate(agentID: agentID, sourceID: sourceID, path: path)
        let url = URL(filePath: candidate.path)
        let bytes = try readRegular(url)
        guard let content = String(data: bytes, encoding: .utf8) else { throw InstructionsStoreError.damaged }
        return InstructionDocument(candidate: candidate, content: content, revision: Self.revision(bytes))
    }

    public func save(agentID: String, sourceID: String, path: String, content: String, expectedRevision: String) throws {
        let candidate = try authorizedCandidate(agentID: agentID, sourceID: sourceID, path: path)
        let url = URL(filePath: candidate.path)
        let fd = open(url.path, O_RDWR | O_NOFOLLOW)
        guard fd >= 0 else { throw errno == ENOENT || errno == ELOOP ? InstructionsStoreError.unsafeTarget : InstructionsStoreError.io(String(cString: strerror(errno))) }
        defer { _ = close(fd) }
        guard flock(fd, LOCK_EX) == 0 else { throw InstructionsStoreError.io(String(cString: strerror(errno))) }
        defer { _ = flock(fd, LOCK_UN) }
        var info = stat()
        guard fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else { throw InstructionsStoreError.unsafeTarget }
        var pathInfo = stat()
        guard lstat(url.path, &pathInfo) == 0, pathInfo.st_ino == info.st_ino, pathInfo.st_dev == info.st_dev else { throw InstructionsStoreError.stale }
        let original = try readDescriptor(fd)
        guard Self.revision(original) == expectedRevision else { throw InstructionsStoreError.stale }
        let backupFolder = home.appending(path: ".agent-gateway/workspace/backups/instructions")
        try FileManager.default.createDirectory(at: backupFolder, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: backupFolder.path)
        let backup = backupFolder.appending(path: "\(safe(candidate.agentID))-\(safe(candidate.sourceID))-\(expectedRevision).backup")
        if !FileManager.default.fileExists(atPath: backup.path) {
            let backupFD = open(backup.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
            guard backupFD >= 0 else { throw InstructionsStoreError.io(String(cString: strerror(errno))) }
            do { try writeDescriptor(original, to: backupFD); _ = fsync(backupFD); _ = close(backupFD) }
            catch { _ = close(backupFD); _ = unlink(backup.path); throw error }
        }
        let updated = Data(content.utf8)
        do {
            guard ftruncate(fd, 0) == 0, lseek(fd, 0, SEEK_SET) >= 0 else { throw InstructionsStoreError.io(String(cString: strerror(errno))) }
            try writeDescriptor(updated, to: fd)
            guard fsync(fd) == 0 else { throw InstructionsStoreError.io(String(cString: strerror(errno))) }
        } catch {
            _ = ftruncate(fd, 0); _ = lseek(fd, 0, SEEK_SET); try? writeDescriptor(original, to: fd); _ = fsync(fd)
            throw error
        }
        var after = stat()
        guard fstat(fd, &after) == 0, after.st_ino == info.st_ino, after.st_dev == info.st_dev else {
            throw InstructionsStoreError.stale
        }
        var pathAfter = stat()
        guard lstat(url.path, &pathAfter) == 0, pathAfter.st_ino == info.st_ino, pathAfter.st_dev == info.st_dev else {
            throw InstructionsStoreError.stale
        }
    }

    private struct Source {
        let id: String
        let root: String
        let env: [String]
        let files: [String]
        let editable: Bool
        let directory: Bool
        let directoryPath: String?
        let extensions: [String]
        let selection: String
    }

    private func declaredSources(agentID: String) throws -> [Source] {
        let url = resources.appending(path: "instruction-files.json")
        guard let bytes = try? Data(contentsOf: url), bytes.count < 24_000_000,
              let object = try? JSONSerialization.jsonObject(with: bytes) as? [String: Any],
              let profiles = object["profiles"] as? [[String: Any]] else { throw InstructionsStoreError.unsupported }
        guard let profile = profiles.first(where: { ($0["agent_ids"] as? [String])?.contains(agentID) == true }),
              let values = profile["sources"] as? [[String: Any]] else { throw InstructionsStoreError.unsupported }
        return values.compactMap { value in
            guard let id = value["id"] as? String, let root = value["root"] as? String,
                  !id.isEmpty, root.hasPrefix("~/"), !root.split(separator: "/").contains("..") else { return nil }
            let path = value["directory"] as? String
            return Source(id: id, root: root, env: value["env"] as? [String] ?? [],
                          files: value["files"] as? [String] ?? [], editable: valueEditable(value),
                          directory: path != nil, directoryPath: path,
                          extensions: value["extensions"] as? [String] ?? [],
                          selection: value["selection"] as? String ?? "additive")
        }
    }

    private func valueEditable(_ source: [String: Any]) -> Bool { source["editable"] as? Bool == true }

    private func resolvedRoot(_ source: Source) -> URL {
        for key in source.env {
            if let override = environment[key], override.hasPrefix("/"), !override.split(separator: "/").contains("..") {
                return URL(filePath: override).standardizedFileURL
            }
        }
        return home.appending(path: String(source.root.dropFirst(2))).standardizedFileURL
    }

    private func authorizedCandidate(agentID: String, sourceID: String, path: String) throws -> InstructionCandidate {
        guard let candidate = try candidates(agentID: agentID).first(where: { $0.sourceID == sourceID && $0.path == URL(filePath: path).standardizedFileURL.path }) else {
            throw InstructionsStoreError.unsafeTarget
        }
        return candidate
    }

    private func isSafeRegularFile(_ url: URL, beneath root: URL) -> Bool {
        guard url.standardizedFileURL.path.hasPrefix(root.path + "/") else { return false }
        var info = stat()
        return lstat(url.path, &info) == 0 && (info.st_mode & S_IFMT) == S_IFREG
    }

    private func safeFiles(_ folder: URL, extensions: [String]) -> [URL]? {
        var rootInfo = stat()
        guard lstat(folder.path, &rootInfo) == 0, (rootInfo.st_mode & S_IFMT) == S_IFDIR else { return nil }
        guard let children = try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil, options: [.skipsHiddenFiles]) else { return [] }
        var result = [URL]()
        for child in children.sorted(by: { $0.path < $1.path }) {
            var info = stat()
            guard lstat(child.path, &info) == 0 else { continue }
            if (info.st_mode & S_IFMT) == S_IFDIR {
                if let nested = safeFiles(child, extensions: extensions) { result.append(contentsOf: nested) }
            } else if (info.st_mode & S_IFMT) == S_IFREG, extensions.isEmpty || extensions.contains(child.pathExtension) {
                result.append(child)
            }
        }
        return result
    }

    private func readRegular(_ url: URL) throws -> Data {
        let fd = open(url.path, O_RDONLY | O_NOFOLLOW)
        guard fd >= 0 else { throw InstructionsStoreError.unsafeTarget }
        defer { _ = close(fd) }
        var info = stat()
        guard fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else { throw InstructionsStoreError.unsafeTarget }
        return try readDescriptor(fd)
    }

    private func readDescriptor(_ fd: Int32) throws -> Data {
        guard lseek(fd, 0, SEEK_SET) >= 0 else { throw InstructionsStoreError.io(String(cString: strerror(errno))) }
        var data = Data(); var buffer = [UInt8](repeating: 0, count: 64 * 1024)
        while true {
            let count = Darwin.read(fd, &buffer, buffer.count)
            if count == 0 { break }
            if count < 0 { if errno == EINTR { continue }; throw InstructionsStoreError.io(String(cString: strerror(errno))) }
            data.append(buffer, count: count)
            guard data.count <= 16_000_000 else { throw InstructionsStoreError.damaged }
        }
        return data
    }

    private func writeDescriptor(_ data: Data, to fd: Int32) throws {
        try data.withUnsafeBytes { buffer in
            var offset = 0
            while offset < buffer.count {
                let count = write(fd, buffer.baseAddress!.advanced(by: offset), buffer.count - offset)
                if count < 0 { if errno == EINTR { continue }; throw InstructionsStoreError.io(String(cString: strerror(errno))) }
                offset += count
            }
        }
    }

    private static func revision(_ data: Data) -> String { SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined() }
    private func safe(_ value: String) -> String { value.map { $0.isLetter || $0.isNumber || $0 == "-" || $0 == "_" ? $0 : "_" }.reduce(into: "") { $0.append($1) } }
}
