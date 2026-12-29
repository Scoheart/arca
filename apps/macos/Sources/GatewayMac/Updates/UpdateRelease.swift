import CBlake2
import CryptoKit
import Foundation

enum UpdateFailure: LocalizedError {
    case manifest, signature, location, invalidApp, launch, rollback(URL), network

    var errorDescription: String? {
        switch self {
        case .manifest: "The update manifest does not match this Mac or release channel."
        case .signature: "The update signature is invalid. The package was rejected."
        case .location: "Install the official app in Applications on a writable volume to update it."
        case .invalidApp: "The downloaded app failed validation."
        case .launch: "The new app failed to start. The previous version has been restored."
        case .rollback(let path): "Could not restore the previous app. Backup: \(path.path)"
        case .network: "Could not download the update. Check your connection and try again."
        }
    }
}

struct UpdateRelease: Sendable {
    static let channel = "https://github.com/Scoheart/agent-gateway/releases"
    static let manifestURL = URL(string: channel + "/latest/download/agent-gateway-update.json")!
    // Pinned independently of the downloaded manifest. See .github/agent-gateway-updater.pub.
    static let publicKey = "RWT1OS7Qyj0B+UWtIQc71oFkGvdUczU3AP+tOcnlJ1umTikuhTwXPkhu"
    let version: String
    let url: URL
    private let signature: Data
    private let key: Curve25519.Signing.PublicKey

    private struct Manifest: Decodable {
        struct Asset: Decodable { let url, signature: String }
        let version: String
        let platforms: [String: Asset]
    }

    private static func parts(_ version: String) throws -> [Int] {
        let values = version.split(separator: ".", omittingEmptySubsequences: false)
        guard values.count == 3 else { throw UpdateFailure.manifest }
        return try values.map {
            guard let number = Int($0), number >= 0, String(number) == $0 else { throw UpdateFailure.manifest }
            return number
        }
    }

    static func newer(_ candidate: String, than installed: String) throws -> Bool {
        try parts(installed).lexicographicallyPrecedes(parts(candidate))
    }

    static func decode(_ data: Data) throws -> UpdateRelease {
        let manifest = try JSONDecoder().decode(Manifest.self, from: data)
        let version = manifest.version
        _ = try parts(version)
        let file = "Agent-Gateway-AutoUpdate-v\(version)-macOS-Apple-Silicon.app.tar.gz"
        let expected = "\(channel)/download/v\(version)/\(file)"
        guard let asset = manifest.platforms["darwin-aarch64"], asset.url == expected,
              let url = URL(string: expected) else { throw UpdateFailure.manifest }

        // Check the signed file name and version before offering a download.
        guard let envelope = Data(base64Encoded: asset.signature),
              let text = String(data: envelope, encoding: .utf8) else { throw UpdateFailure.signature }
        let lines = text.split(whereSeparator: \.isNewline).map(String.init)
        let prefix = "trusted comment: "
        guard lines.count == 4, lines[2].hasPrefix(prefix),
              lines[2].hasSuffix("\tfile:\(file)\tversion:\(version)"),
              let pub = Data(base64Encoded: publicKey), pub.count == 42,
              let packet = Data(base64Encoded: lines[1]), packet.count == 74,
              packet.prefix(2) == Data("ED".utf8), packet[2..<10] == pub[2..<10],
              let global = Data(base64Encoded: lines[3]), global.count == 64 else { throw UpdateFailure.signature }
        let key = try Curve25519.Signing.PublicKey(rawRepresentation: pub.suffix(32))
        let signature = Data(packet.suffix(64))
        let trusted = Data(lines[2].dropFirst(prefix.count).utf8)
        guard key.isValidSignature(global, for: signature + trusted) else { throw UpdateFailure.signature }
        return UpdateRelease(version: version, url: url, signature: signature, key: key)
    }

    func verify(_ data: Data) throws {
        var hash = Data(count: 64)
        let result = hash.withUnsafeMutableBytes { output in
            data.withUnsafeBytes { bytes in
                blake2b(output.baseAddress, output.count, bytes.baseAddress, bytes.count, nil, 0)
            }
        }
        guard result == 0, key.isValidSignature(signature, for: hash) else { throw UpdateFailure.signature }
    }
}
