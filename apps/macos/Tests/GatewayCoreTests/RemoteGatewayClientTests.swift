import Foundation
import XCTest
import Darwin
@testable import GatewayCore

final class RemoteGatewayClientTests: XCTestCase {
    func testClientRejectsSocketDirectoryWithBroadPermissions() throws {
        let root = URL(filePath: "/tmp/gr-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: root.path)

        let client = RemoteGatewayClient(socketURL: root.appending(path: "control.sock"))
        XCTAssertThrowsError(try client.request(op: "status"))
    }

    func testClientRejectsOperationsOutsideControlAllowlist() throws {
        let client = RemoteGatewayClient(socketURL: FileManager.default.temporaryDirectory
            .appending(path: "missing-\(UUID().uuidString)/control.sock"))
        XCTAssertThrowsError(try client.request(op: "runtime-connect"))
        XCTAssertThrowsError(try client.request(op: "runtime-unbind")) { error in
            guard case RemoteGatewayError.invalidRequest = error else { return XCTFail("Expected local rejection") }
        }
    }

    func testClientExchangesOneBoundedLineWithPrivateLocalSocket() throws {
        let root = URL(filePath: "/tmp/gr-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: root) }
        let path = root.appending(path: "control.sock")
        let listener = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
        XCTAssertGreaterThanOrEqual(listener, 0)
        defer { Darwin.close(listener) }
        var address = sockaddr_un()
        address.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
        address.sun_family = sa_family_t(AF_UNIX)
        let bytes = Array(path.path.utf8) + [0]
        XCTAssertLessThanOrEqual(bytes.count, MemoryLayout.size(ofValue: address.sun_path))
        withUnsafeMutableBytes(of: &address.sun_path) { $0.copyBytes(from: bytes) }
        let length = socklen_t(MemoryLayout<sockaddr_un>.offset(of: \.sun_path)! + bytes.count)
        let bound = withUnsafePointer(to: &address) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.bind(listener, $0, length) }
        }
        XCTAssertEqual(bound, 0)
        XCTAssertEqual(Darwin.listen(listener, 1), 0)
        XCTAssertEqual(chmod(path.path, 0o600), 0)

        let finished = DispatchSemaphore(value: 0)
        let captured = CapturedRequest()
        DispatchQueue.global().async {
            let accepted = Darwin.accept(listener, nil, nil)
            if accepted >= 0 {
                defer { Darwin.close(accepted); finished.signal() }
                var bytes = [UInt8](repeating: 0, count: 4096)
                let count = Darwin.read(accepted, &bytes, bytes.count)
                if count > 0 { captured.set(Data(bytes[..<count])) }
                let reply = Data("{\"result\":{\"count\":1,\"clients\":[{\"clientId\":\"opaque-id\",\"displayName\":\"Synthetic phone\",\"deviceType\":\"iPhone\",\"platform\":\"iOS\"}]}}\n".utf8)
                reply.withUnsafeBytes { _ = Darwin.write(accepted, $0.baseAddress, $0.count) }
            } else { finished.signal() }
        }

        let client = RemoteGatewayClient(socketURL: path)
        let result = try client.request(op: "clients", host: "mock", detail: true)
        XCTAssertEqual(result["count"]?.intValue, 1)
        XCTAssertEqual(result["clients"]?.arrayValue?.first?["displayName"]?.stringValue, "Synthetic phone")
        XCTAssertEqual(finished.wait(timeout: .now() + 1), .success)
        let envelope = try XCTUnwrap(try JSONDecoder().decode(RemoteJSON.self, from: captured.get()))
        XCTAssertEqual(envelope["op"]?.stringValue, "clients")
        XCTAssertEqual(envelope["host"]?.stringValue, "mock")
        XCTAssertEqual(envelope["detail"]?.boolValue, true)
    }

    func testClientValidatesHostAndAllowsOpaqueBoundedDeviceIDs() {
        XCTAssertFalse(RemoteGatewayClient.validID("Uppercase"))
        XCTAssertTrue(RemoteGatewayClient.validID("codex-remote_1"))
        XCTAssertTrue(RemoteGatewayClient.validClientID("client:device/02?token=not-a-token"))
        XCTAssertFalse(RemoteGatewayClient.validClientID("device\nvalue"))
    }
}

private final class CapturedRequest: @unchecked Sendable {
    private let lock = NSLock()
    private var data = Data()
    func set(_ value: Data) { lock.lock(); data = value; lock.unlock() }
    func get() -> Data { lock.lock(); defer { lock.unlock() }; return data }
}
