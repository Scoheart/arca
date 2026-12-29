import Foundation
import Network
import Testing
@testable import GatewayMac

struct DesktopProxyTests {
    @Test func validationAndRouting() throws {
        #expect(try DesktopProxy.system.configuration().connectionProxyDictionary == nil)
        #expect(try DesktopProxy(mode: .direct).configuration().connectionProxyDictionary != nil)
        for mode in [DesktopProxy.Mode.http, .https, .socks5] {
            let proxy = DesktopProxy(mode: mode, host: "127.0.0.1", port: "7890")
            let routes = try proxy.configuration().proxyConfigurations
            #expect(routes.count == 1)
            #expect(routes.first?.allowFailover == false)
            for host in ["", "http://host", "user:password@host", "bad host", "x/path", "host?secret", "host:80", "host\nname"] {
                #expect(throws: (any Error).self) { try DesktopProxy(mode: mode, host: host, port: "80").configuration() }
            }
            for port in ["", "-1", "0", "65536", "10.1", "+80"] {
                #expect(throws: (any Error).self) { try DesktopProxy(mode: mode, host: "localhost", port: port).configuration() }
            }
        }
    }

    @MainActor @Test func savedRouteIsLocalAndReversible() throws {
        let suite = "proxy-test-" + UUID().uuidString
        let defaults = try #require(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let updater = DesktopUpdates(defaults: defaults)
        #expect(updater.proxy == .system)
        let route = DesktopProxy(mode: .socks5, host: "::1", port: "1080")
        try updater.saveProxy(route)
        #expect(DesktopUpdates(defaults: defaults).proxy == route)
        #expect(throws: (any Error).self) { try updater.saveProxy(DesktopProxy(mode: .http, host: "user:password@host", port: "80")) }
        #expect(DesktopUpdates(defaults: defaults).proxy == route)
        try updater.saveProxy(.system)
        #expect(DesktopUpdates(defaults: defaults).proxy == .system)
    }
}

extension DesktopProxyTests {
    // Only listen on loopback. A successful handshake with a host is deliberately impossible.
    @Test func realSessionReachesSelectedLocalProxy() async throws {
        for mode in [DesktopProxy.Mode.http, .https, .socks5] {
            let listener = socket(AF_INET, SOCK_STREAM, 0)
            try #require(listener >= 0)
            defer { close(listener) }
            var address = sockaddr_in()
            address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
            address.sin_family = sa_family_t(AF_INET)
            address.sin_addr.s_addr = inet_addr("127.0.0.1")
            var size = socklen_t(MemoryLayout<sockaddr_in>.size)
            let bound = withUnsafeMutablePointer(to: &address) { ptr in
                ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    bind(listener, $0, size) == 0 && getsockname(listener, $0, &size) == 0
                }
            }
            try #require(bound && listen(listener, 2) == 0)
            let route = DesktopProxy(mode: mode, host: "127.0.0.1", port: String(UInt16(bigEndian: address.sin_port)))
            let session = URLSession(configuration: try route.configuration())
            defer { session.invalidateAndCancel() }
            let request = session.dataTask(with: URL(string: "https://gateway-test.invalid/")!)
            request.resume()
            let prefix = await Task.detached {
                var descriptor = pollfd(fd: listener, events: Int16(POLLIN), revents: 0)
                guard poll(&descriptor, 1, 3000) > 0 else { return [UInt8]() }
                let client = accept(listener, nil, nil)
                guard client >= 0 else { return [UInt8]() }
                defer { close(client) }
                descriptor.fd = client
                guard poll(&descriptor, 1, 3000) > 0 else { return [UInt8]() }
                var bytes = [UInt8](repeating: 0, count: 512)
                let count = read(client, &bytes, bytes.count)
                return Array(bytes.prefix(max(0, count)))
            }.value
            request.cancel()
            switch mode {
            case .http: #expect(String(decoding: prefix, as: UTF8.self).hasPrefix("CONNECT gateway-test.invalid:443"))
            case .https: #expect(prefix.first == 0x16)
            case .socks5: #expect(prefix.first == 5)
            default: Issue.record("Unexpected test mode")
            }
        }
    }
}
