import Foundation

enum StreamFrame {
    case payload(event: String, data: Data)
    case done
}

private let maxFrame = 512 * 1024

struct SSEFrames {
    private var line = Data()
    private var data = Data()
    private var event = ""

    mutating func push(_ byte: UInt8) throws -> StreamFrame? {
        if byte == 10 { return try endLine() }
        guard line.count < maxFrame else { throw ArcaError.responseLimit }
        line.append(byte)
        return nil
    }

    mutating func finish() throws -> StreamFrame? {
        if !line.isEmpty, let frame = try endLine() { return frame }
        return flush()
    }

    private mutating func endLine() throws -> StreamFrame? {
        if line.last == 13 { line.removeLast() }
        defer { line.removeAll(keepingCapacity: true) }
        if line.isEmpty { return flush() }
        guard let value = String(data: line, encoding: .utf8) else { throw ArcaError.invalidResponse }
        if value.hasPrefix("data:") {
            var fragment = value.dropFirst(5)
            if fragment.first == " " { fragment = fragment.dropFirst() }
            guard data.count + fragment.utf8.count + 1 <= maxFrame else { throw ArcaError.responseLimit }
            if !data.isEmpty { data.append(10) }
            data.append(contentsOf: fragment.utf8)
        } else if value.hasPrefix("event:") {
            event = value.dropFirst(6).trimmingCharacters(in: .whitespaces)
        }
        return nil
    }

    private mutating func flush() -> StreamFrame? {
        defer {
            data.removeAll(keepingCapacity: true)
            event = ""
        }
        if data.isEmpty { return nil }
        if data == Data("[DONE]".utf8) { return .done }
        return .payload(event: event, data: data)
    }
}

struct BedrockFrames {
    private var bytes: [UInt8] = []
    private var total = 0
    private var headers = 0

    var isEmpty: Bool { bytes.isEmpty }

    mutating func push(_ byte: UInt8) throws -> StreamFrame? {
        bytes.append(byte)
        if bytes.count == 12 {
            total = Int(word(0))
            headers = Int(word(4))
            guard (16...maxFrame).contains(total), headers <= total - 16,
                  crc(bytes.prefix(8)) == word(8) else { throw ArcaError.invalidResponse }
        }
        guard total > 0, bytes.count == total else { return nil }
        defer { bytes.removeAll(keepingCapacity: true); total = 0 }
        guard crc(bytes.dropLast(4)) == word(total - 4) else { throw ArcaError.invalidResponse }
        return .payload(event: try eventName(), data: Data(bytes[(12 + headers)..<(total - 4)]))
    }

    private func word(_ offset: Int) -> UInt32 {
        bytes[offset..<(offset + 4)].reduce(0) { ($0 << 8) | UInt32($1) }
    }

    private func eventName() throws -> String {
        let end = 12 + headers
        var cursor = 12
        var message: String?
        var event: String?

        func take(_ size: Int) throws -> ArraySlice<UInt8> {
            guard size <= end - cursor else { throw ArcaError.invalidResponse }
            defer { cursor += size }
            return bytes[cursor..<(cursor + size)]
        }

        func nextByte() throws -> UInt8 {
            let data = try take(1)
            guard let value = data.first else { throw ArcaError.invalidResponse }
            return value
        }

        while cursor < end {
            let size = Int(try nextByte())
            let name = String(decoding: try take(size), as: UTF8.self)
            let type = try nextByte()
            let length: Int
            switch type {
            case 0, 1: length = 0
            case 2: length = 1
            case 3: length = 2
            case 4: length = 4
            case 5, 8: length = 8
            case 6, 7: length = try take(2).reduce(0) { ($0 << 8) | Int($1) }
            case 9: length = 16
            default: throw ArcaError.invalidResponse
            }
            let value = try take(length)
            if type == 7 {
                if name == ":message-type" { message = String(decoding: value, as: UTF8.self) }
                if name == ":event-type" { event = String(decoding: value, as: UTF8.self) }
            }
        }
        if message == "exception" || message == "error" { return "bedrock.exception" }
        guard message == "event", let event else { throw ArcaError.invalidResponse }
        return event
    }

    private static let crcTable = (0..<256).map { index in
        (0..<8).reduce(UInt32(index)) { value, _ in
            (value >> 1) ^ (value & 1 == 1 ? 0xEDB88320 : 0)
        }
    }

    private func crc(_ data: ArraySlice<UInt8>) -> UInt32 {
        data.reduce(UInt32.max) { state, byte in
            (state >> 8) ^ Self.crcTable[Int((state ^ UInt32(byte)) & 255)]
        } ^ UInt32.max
    }
}

struct CredentialRedactor {
    let key: String?
    private var pending = ""

    init(key: String?) { self.key = key }

    mutating func append(_ fragment: String) -> String {
        guard let key, !key.isEmpty else { return fragment }
        pending += fragment
        let replaced = pending.replacingOccurrences(of: key, with: "[API key hidden]")
        var cut = replaced.endIndex
        var index = cut
        for _ in 0..<min(key.count - 1, replaced.count) {
            index = replaced.index(before: index)
            if key.hasPrefix(String(replaced[index...])) { cut = index }
        }
        let visible = String(replaced[..<cut])
        pending = String(replaced[cut...])
        return visible
    }

    mutating func finish() -> String {
        defer { pending = "" }
        return pending
    }
}
