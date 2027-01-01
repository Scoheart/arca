import Foundation
import Darwin

public struct ExecutionEnvironment: Codable, Equatable, Sendable {
    public enum Mode: String, Codable, CaseIterable, Sendable {
        case native, shared, isolated
    }
    public enum Tool: String, Codable, CaseIterable, Sendable {
        case grok, claude, gemini
    }
    public var mode: Mode
    public var tools: Set<Tool>

    public init(mode: Mode = .native, tools: Set<Tool> = []) {
        self.mode = mode
        self.tools = tools
    }

    public var isValid: Bool { (mode == .shared) == !tools.isEmpty }
}

/// Local preferences are scoped to the exact Remote profile. No secrets, command
/// text or file paths are accepted. The runtime reads one snapshot per turn.
public struct ExecutionEnvironmentStore: Sendable {
    private let home: URL

    public init(home: URL = FileManager.default.homeDirectoryForCurrentUser) {
        self.home = home
    }

    private func file(_ id: String, create: Bool) throws -> URL {
        guard RemoteGatewayClient.validID(id) else { throw RemoteGatewayError.invalidRequest }
        let fm = FileManager.default
        var url = home
        for component in [".agent-gateway", "environments"] {
            url.append(path: component)
            if create {
                try fm.createDirectory(at: url, withIntermediateDirectories: true,
                                       attributes: [.posixPermissions: 0o700])
            }
            var info = stat()
            guard lstat(url.path, &info) == 0 else {
                if !create && errno == ENOENT { continue }
                throw RemoteGatewayError.unavailable
            }
            guard info.st_mode & S_IFMT == S_IFDIR, info.st_uid == getuid(),
                  info.st_mode & 0o022 == 0 else { throw RemoteGatewayError.unavailable }
        }
        return url.appending(path: id + ".json")
    }

    public func read(_ id: String) throws -> ExecutionEnvironment {
        let url = try file(id, create: false)
        let fd = open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
        if fd < 0 && errno == ENOENT { return .init() }
        guard fd >= 0 else { throw RemoteGatewayError.unavailable }
        defer { close(fd) }
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG,
              info.st_uid == getuid(), info.st_mode & 0o077 == 0,
              info.st_size <= 2048 else { throw RemoteGatewayError.invalidResponse }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: false)
        let data = try handle.read(upToCount: 2049) ?? Data()
        let setting = try JSONDecoder().decode(ExecutionEnvironment.self, from: data)
        guard setting.isValid else { throw RemoteGatewayError.invalidResponse }
        return setting
    }

    public func save(_ setting: ExecutionEnvironment, for id: String) throws {
        guard setting.isValid else { throw RemoteGatewayError.invalidRequest }
        let url = try file(id, create: true)
        let tmp = url.deletingLastPathComponent().appending(path: UUID().uuidString)
        let fd = open(tmp.path, O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { throw RemoteGatewayError.unavailable }
        defer { close(fd); unlink(tmp.path) }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: false)
        try handle.write(contentsOf: JSONEncoder().encode(setting))
        try handle.synchronize()
        guard rename(tmp.path, url.path) == 0 else { throw RemoteGatewayError.unavailable }
    }
}
