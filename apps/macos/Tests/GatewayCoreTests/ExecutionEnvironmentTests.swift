import Foundation
import XCTest
@testable import GatewayCore

final class ExecutionEnvironmentTests: XCTestCase {
    func testPerProfileDefaultAndPersistence() throws {
        let home = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: home) }
        let store = ExecutionEnvironmentStore(home: home)
        XCTAssertEqual(try store.read("pi").mode, .native)
        try store.save(.init(mode: .shared, tools: [.grok]), for: "pi")
        XCTAssertEqual(try ExecutionEnvironmentStore(home: home).read("pi"), .init(mode: .shared, tools: [.grok]))
        XCTAssertEqual(try store.read("pi-work").mode, .native)
        try store.save(.init(mode: .isolated), for: "pi")
        XCTAssertEqual(try store.read("pi"), .init(mode: .isolated))
        XCTAssertThrowsError(try store.save(.init(mode: .native), for: "../other"))
        XCTAssertThrowsError(try store.save(.init(mode: .shared), for: "pi"))
        XCTAssertThrowsError(try store.save(.init(mode: .isolated, tools: [.grok]), for: "pi"))
        let path = home.appending(path: ".agent-gateway/environments/pi.json")
        try Data("invalid".utf8).write(to: path)
        XCTAssertThrowsError(try store.read("pi"))
    }
}
