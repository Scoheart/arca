import Foundation
import Network

struct DesktopProxy: Codable, Equatable, Sendable {
    enum Mode: String, CaseIterable, Codable {
        case system = "System", direct = "Direct", http = "HTTP", https = "HTTPS", socks5 = "SOCKS5"

        var manual: Bool { self != .system && self != .direct }
    }

    enum Invalid: LocalizedError {
        case host, port, busy
        var errorDescription: String? {
            switch self {
            case .host: "Enter a hostname or IP address without a scheme, port or credentials."
            case .port: "Enter a port from 1 to 65535."
            case .busy: "Wait for the current update operation to finish."
            }
        }
    }

    static let system = DesktopProxy(mode: .system)
    static let key = "network.desktopProxy"
    var mode: Mode
    var host = ""
    var port = ""

    func validated() throws -> DesktopProxy {
        guard mode.manual else { return DesktopProxy(mode: mode) }
        let domain = host.utf8.count <= 253 && host.split(separator: ".", omittingEmptySubsequences: false).allSatisfy {
            !$0.isEmpty && $0.utf8.count <= 63 && !$0.hasPrefix("-") && !$0.hasSuffix("-")
                && $0.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "-") }
        }
        guard !host.isEmpty, !host.contains("%"), !host.contains("\0"),
              domain || IPv6Address(host) != nil else { throw Invalid.host }
        guard port.utf8.allSatisfy({ (48...57).contains($0) }), let number = UInt16(port), number > 0 else {
            throw Invalid.port
        }
        return self
    }

    func configuration() throws -> URLSessionConfiguration {
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false
        config.urlCredentialStorage = nil
        switch mode {
        case .system: break
        case .direct:
            config.connectionProxyDictionary = [:]
        case .http, .https, .socks5:
            _ = try validated()
            guard let port = NWEndpoint.Port(port) else { throw Invalid.port }
            let endpoint = NWEndpoint.hostPort(host: .init(host), port: port)
            var route = mode == .socks5 ? ProxyConfiguration(socksv5Proxy: endpoint)
                : ProxyConfiguration(httpCONNECTProxy: endpoint, tlsOptions: mode == .https ? NWProtocolTLS.Options() : nil)
            route.allowFailover = false
            config.proxyConfigurations = [route]
        }
        return config
    }
}
