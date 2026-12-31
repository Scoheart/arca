import Foundation

/// Public navigation only. Never read a destination from an agent's local overrides.
public struct AgentResources: Codable, Sendable {
    public struct Access: Codable, Sendable {
        public enum Kind: String, Codable, Sendable { case download, install, readme, web, product, directory }
        public let kind: Kind
        public let url: URL
    }

    public let website: URL
    public let access: Access
    public let docs: URL
    public let github: URL?
    private let guides: [String: URL]

    public func guide(for section: String) -> URL? {
        guides[section]
    }

    static func isPublic(_ value: String) -> Bool {
        guard value.count <= 2048, value.hasPrefix("https://"),
              value.rangeOfCharacter(from: .whitespacesAndNewlines) == nil,
              !value.contains("\\"), let parts = URLComponents(string: value),
              parts.user == nil, parts.password == nil, parts.port == nil,
              let host = parts.host?.lowercased(),
              host.range(of: #"^[a-z0-9.-]+\.[a-z]{2,}$"#, options: .regularExpression) != nil,
              !["localhost","local","lan","internal","home","invalid","test","onion","ts.net"]
                .contains(where: { host == $0 || host.hasSuffix("." + $0) })
        else { return false }
        guard let query = parts.percentEncodedQuery else { return true }
        switch host {
        case "play.google.com": return query.range(of: #"^id=[\w.]+$"#, options: .regularExpression) != nil
        case "marketplace.visualstudio.com": return query.range(of: #"^itemName=[\w.-]+$"#, options: .regularExpression) != nil
        case "qoder.com": return query == "product=qoderwake"
        default: return false
        }
    }

    var valid: Bool {
        if let github, github.absoluteString.range(
            of: #"^https://github\.com/[\w-]+/[\w.-]+$"#, options: .regularExpression
        ) == nil { return false }
        return ([website, access.url, docs] + guides.values).allSatisfy { Self.isPublic($0.absoluteString) }
    }
}
