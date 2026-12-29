import Foundation
import Darwin

public indirect enum RemoteJSON: Sendable, Equatable, Codable {
    case object([String: RemoteJSON])
    case array([RemoteJSON])
    case string(String)
    case integer(Int64)
    case number(Double)
    case bool(Bool)
    case null

    public init(from decoder: Decoder) throws {
        let value = try decoder.singleValueContainer()
        if value.decodeNil() { self = .null }
        else if let v = try? value.decode(Bool.self) { self = .bool(v) }
        else if let v = try? value.decode(Int64.self) { self = .integer(v) }
        else if let v = try? value.decode(Double.self) { self = .number(v) }
        else if let v = try? value.decode(String.self) { self = .string(v) }
        else if let v = try? value.decode([RemoteJSON].self) { self = .array(v) }
        else if let v = try? value.decode([String: RemoteJSON].self) { self = .object(v) }
        else { throw RemoteGatewayError.invalidResponse }
    }

    public func encode(to encoder: Encoder) throws {
        var value = encoder.singleValueContainer()
        switch self {
        case .object(let v): try value.encode(v)
        case .array(let v): try value.encode(v)
        case .string(let v): try value.encode(v)
        case .integer(let v): try value.encode(v)
        case .number(let v): try value.encode(v)
        case .bool(let v): try value.encode(v)
        case .null: try value.encodeNil()
        }
    }

    public subscript(_ key: String) -> RemoteJSON? {
        guard case .object(let object) = self else { return nil }
        return object[key]
    }
    public var stringValue: String? { if case .string(let value) = self { value } else { nil } }
    public var intValue: Int64? { if case .integer(let value) = self { value } else { nil } }
    public var boolValue: Bool? { if case .bool(let value) = self { value } else { nil } }
    public var arrayValue: [RemoteJSON]? { if case .array(let value) = self { value } else { nil } }
    public var objectValue: [String: RemoteJSON]? { if case .object(let value) = self { value } else { nil } }
}

public enum RemoteGatewayError: Error, LocalizedError, Equatable {
    case unavailable, invalidRequest, invalidResponse, daemon(String)
    public var errorDescription: String? {
        switch self {
        case .unavailable: "Agent Gateway is unavailable. Check that its local service is running."
        case .invalidRequest: "This Agent Gateway request is not supported."
        case .invalidResponse: "Agent Gateway returned an invalid response."
        case .daemon: "Agent Gateway could not complete the request."
        }
    }
}

/// Bounded, owner-checked client for the existing user-local Agent Gateway socket.
public struct RemoteGatewayClient: Sendable {
    private static let global: Set<String> = ["status", "runtime-status", "runtime-connect", "runtime-disconnect", "prepare-stop", "activity", "approvals"]
    public static let operations: Set<String> = global.union([ "enable", "disable", "pairView", "clients", "sessions", "models", "revoke"])
    public let socketURL: URL
    private let timeout: TimeInterval

    public init(home: URL = FileManager.default.homeDirectoryForCurrentUser, timeout: TimeInterval = 5) {
        socketURL = home.appending(path: ".agent-gateway/control.sock")
        self.timeout = min(max(timeout, 0.1), 5)
    }

    /// Test seam that still enforces owner, parent-directory and socket permissions.
    public init(socketURL: URL, timeout: TimeInterval = 5) {
        self.socketURL = socketURL
        self.timeout = min(max(timeout, 0.1), 5)
    }

    public func request(op: String, host: String? = nil, clientID: String? = nil, refresh: Bool = false, detail: Bool = false) throws -> RemoteJSON {
        guard Self.operations.contains(op), (Self.global.contains(op) ? host == nil : (host.map(Self.validID) ?? (op == "sessions"))) else {
            throw RemoteGatewayError.invalidRequest
        }
        if op == "revoke" && (clientID.map(Self.validClientID) != true) { throw RemoteGatewayError.invalidRequest }
        var request: [String: RemoteJSON] = ["op": .string(op)]
        if let host { request["host"] = .string(host) }
        if let clientID { request["clientId"] = .string(clientID) }
        if refresh { request["refresh"] = .bool(true) }
        if op == "clients" { request["detail"] = .bool(detail) }
        return try send(request)
    }

    public func resolveApproval(_ row: RemoteJSON, accept: Bool) throws {
        guard let host = row["host"]?.stringValue, Self.validID(host) else { throw RemoteGatewayError.invalidRequest }
        var payload: [String: RemoteJSON] = ["op": .string("resolve-approval"), "host": .string(host),
                                           "decision": .string(accept ? "accept" : "decline")]
        for field in ["threadId", "turnId", "approvalId"] {
            guard let value = row[field]?.stringValue, !value.isEmpty, value.utf8.count <= 512 else {
                throw RemoteGatewayError.invalidRequest
            }
            payload[field] = .string(value)
        }
        guard try send(payload)["resolved"]?.boolValue == true else { throw RemoteGatewayError.invalidResponse }
    }

    private func send(_ request: [String: RemoteJSON]) throws -> RemoteJSON {
        let encoded = try JSONEncoder().encode(RemoteJSON.object(request)) + Data([0x0a])
        guard encoded.count <= 16_384 else { throw RemoteGatewayError.invalidRequest }
        let reply = try exchange(encoded)
        guard let envelope = reply.objectValue else { throw RemoteGatewayError.invalidResponse }
        if envelope["error"] != nil { throw RemoteGatewayError.daemon("request failed") }
        guard let result = envelope["result"] else { throw RemoteGatewayError.invalidResponse }
        if request["op"] == .string("pairView") { try Self.validatePairing(result) }
        return result
    }

    public static func validID(_ value: String) -> Bool {
        let bytes = Array(value.utf8)
        return !bytes.isEmpty && bytes.count <= 40 && bytes[0] >= 97 && bytes[0] <= 122
            && bytes.allSatisfy { (97...122).contains($0) || (48...57).contains($0) || $0 == 45 || $0 == 95 }
    }

    public static func validClientID(_ value: String) -> Bool {
        let bytes = Array(value.utf8)
        return !bytes.isEmpty && bytes.count <= 256 && bytes.allSatisfy { $0 >= 0x20 && $0 != 0x7f }
    }

    private static func validatePairing(_ value: RemoteJSON) throws {
        guard case .object(let fields) = value, Set(fields.keys) == ["qr", "expiresAt"],
              let rows = fields["qr"]?.arrayValue, (1...177).contains(rows.count),
              let expiry = fields["expiresAt"]?.intValue, expiry > 0 else { throw RemoteGatewayError.invalidResponse }
        for row in rows {
            guard let cells = row.arrayValue, cells.count == rows.count,
                  cells.allSatisfy({ $0.boolValue != nil }) else { throw RemoteGatewayError.invalidResponse }
        }
    }

    private func exchange(_ request: Data) throws -> RemoteJSON {
        let parent = socketURL.deletingLastPathComponent()
        var directoryInfo = stat()
        var socketInfo = stat()
        guard lstat(parent.path, &directoryInfo) == 0,
              (directoryInfo.st_mode & S_IFMT) == S_IFDIR, directoryInfo.st_uid == getuid(),
              (directoryInfo.st_mode & 0o777) == 0o700,
              lstat(socketURL.path, &socketInfo) == 0,
              (socketInfo.st_mode & S_IFMT) == S_IFSOCK, socketInfo.st_uid == getuid(),
              (socketInfo.st_mode & 0o777) == 0o600 else { throw RemoteGatewayError.unavailable }

        let descriptor = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
        guard descriptor >= 0 else { throw RemoteGatewayError.unavailable }
        defer { Darwin.close(descriptor) }
        var noSignal: Int32 = 1
        guard setsockopt(descriptor, SOL_SOCKET, SO_NOSIGPIPE, &noSignal, socklen_t(MemoryLayout<Int32>.size)) == 0 else {
            throw RemoteGatewayError.unavailable
        }
        let flags = fcntl(descriptor, F_GETFL, 0)
        guard flags >= 0, fcntl(descriptor, F_SETFL, flags | O_NONBLOCK) == 0 else { throw RemoteGatewayError.unavailable }
        var address = sockaddr_un()
        address.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
        address.sun_family = sa_family_t(AF_UNIX)
        let pathBytes = Array(socketURL.path.utf8) + [0]
        guard pathBytes.count <= MemoryLayout.size(ofValue: address.sun_path) else { throw RemoteGatewayError.unavailable }
        withUnsafeMutableBytes(of: &address.sun_path) { raw in raw.copyBytes(from: pathBytes) }
        let addressLength = socklen_t(MemoryLayout<sockaddr_un>.offset(of: \.sun_path)! + pathBytes.count)
        let connected = withUnsafePointer(to: &address) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.connect(descriptor, $0, addressLength) }
        }
        let deadline = DispatchTime.now().uptimeNanoseconds + UInt64(timeout * 1_000_000_000)
        if connected != 0 && errno != EINPROGRESS { throw RemoteGatewayError.unavailable }
        if connected != 0 {
            try wait(descriptor, events: Int16(POLLOUT), deadline: deadline)
            var error = Int32.zero
            var length = socklen_t(MemoryLayout<Int32>.size)
            guard getsockopt(descriptor, SOL_SOCKET, SO_ERROR, &error, &length) == 0, error == 0 else { throw RemoteGatewayError.unavailable }
        }
        var afterDirectory = stat()
        var afterSocket = stat()
        guard lstat(parent.path, &afterDirectory) == 0, lstat(socketURL.path, &afterSocket) == 0,
              directoryInfo.st_dev == afterDirectory.st_dev, directoryInfo.st_ino == afterDirectory.st_ino,
              socketInfo.st_dev == afterSocket.st_dev, socketInfo.st_ino == afterSocket.st_ino,
              (afterDirectory.st_mode & S_IFMT) == S_IFDIR, afterDirectory.st_uid == getuid(), (afterDirectory.st_mode & 0o777) == 0o700,
              (afterSocket.st_mode & S_IFMT) == S_IFSOCK, afterSocket.st_uid == getuid(), (afterSocket.st_mode & 0o777) == 0o600 else {
            throw RemoteGatewayError.unavailable
        }
        try writeAll(descriptor, request, deadline: deadline)
        var response = Data()
        var buffer = [UInt8](repeating: 0, count: 8192)
        while response.count <= 1_048_576 {
            try wait(descriptor, events: Int16(POLLIN | POLLHUP), deadline: deadline)
            let count = Darwin.read(descriptor, &buffer, buffer.count)
            if count == 0 { throw RemoteGatewayError.invalidResponse }
            guard count > 0 else { if errno == EINTR || errno == EAGAIN { continue }; throw RemoteGatewayError.unavailable }
            if let newline = buffer[..<count].firstIndex(of: 0x0a) {
                let fragment = Data(buffer[..<newline])
                guard response.count + fragment.count <= 1_048_576 else { throw RemoteGatewayError.invalidResponse }
                response.append(fragment)
                break
            }
            response.append(contentsOf: buffer[..<count])
        }
        guard response.count <= 1_048_576 else { throw RemoteGatewayError.invalidResponse }
        do { return try JSONDecoder().decode(RemoteJSON.self, from: response) }
        catch { throw RemoteGatewayError.invalidResponse }
    }

    private func writeAll(_ descriptor: Int32, _ data: Data, deadline: UInt64) throws {
        try data.withUnsafeBytes { raw in
            var offset = 0
            while offset < raw.count {
                try wait(descriptor, events: Int16(POLLOUT), deadline: deadline)
                let count = Darwin.write(descriptor, raw.baseAddress!.advanced(by: offset), raw.count - offset)
                if count > 0 { offset += count }
                else if errno != EINTR && errno != EAGAIN { throw RemoteGatewayError.unavailable }
            }
        }
    }

    private func wait(_ descriptor: Int32, events: Int16, deadline: UInt64) throws {
        while true {
            let now = DispatchTime.now().uptimeNanoseconds
            guard deadline > now else { throw RemoteGatewayError.unavailable }
            let remaining = Double(deadline - now) / 1_000_000_000
            var item = pollfd(fd: descriptor, events: events, revents: 0)
            let milliseconds = Int32(min(5000, max(1, remaining * 1000)))
            let result = poll(&item, 1, milliseconds)
            if result > 0 { if item.revents & Int16(POLLERR | POLLNVAL) != 0 { throw RemoteGatewayError.unavailable }; return }
            if result == 0 { continue }
            if errno != EINTR { throw RemoteGatewayError.unavailable }
        }
    }
}
