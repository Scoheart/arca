import Foundation

public struct RuntimeSnapshot: Sendable {
    public let raw: RemoteJSON
    private let remoteIDs: Set<String>
    public init(raw: RemoteJSON, remoteIDs: Set<String> = []) {
        self.raw = raw
        self.remoteIDs = remoteIDs
    }

    public var allowed: [String] { raw["allowedAgents"]?.arrayValue?.compactMap(\.stringValue) ?? [] }
    public var exclusive: [String] {
        // A registered Remote host takes precedence over a cloud-only fallback.
        (raw["cloudOnlyAgents"]?.arrayValue?.compactMap(\.stringValue) ?? []).filter { !remoteIDs.contains($0) }
    }
    public var running: Bool { raw["connected"]?.boolValue == true }
    public var bound: Bool { raw["bound"]?.boolValue == true }
    public var lastSync: Date? {
        guard let stamp = raw["lastSyncAt"]?.stringValue else { return nil }
        return try? Date(stamp, strategy: Date.ISO8601FormatStyle(includingFractionalSeconds: true))
    }
    public var health: String {
        guard bound else { return "Not paired" }
        guard running else { return "Sync paused" }
        if raw["hostAccountValidated"]?.boolValue == false { return "Check account" }
        if (raw["syncFailures"]?.intValue ?? 0) > 0 { return "Retrying" }
        guard let lastSync else { return "Sync unverified" }
        return (-5...70).contains(Date().timeIntervalSince(lastSync)) ? "Synced" : "Sync delayed"
    }

    public func route(_ id: String) -> String? {
        guard allowed.contains(id) else { return nil }
        if raw["cloudOnlyErrors"]?[id] != nil { return "Cloud error" }
        if raw["policyEnabled"]?[id]?.boolValue == false { return "Cloud blocked" }
        return exclusive.contains(id) ? "Cloud only" : "Cloud allowed"
    }

    public var console: URL? {
        guard let origin = raw["consoleOrigin"]?.stringValue,
              let url = URL(string: origin), url.scheme == "https", url.host != nil,
              url.user == nil, url.password == nil, url.path.isEmpty,
              url.query == nil, url.fragment == nil else { return nil }
        return url.appending(path: "agents")
    }
}
