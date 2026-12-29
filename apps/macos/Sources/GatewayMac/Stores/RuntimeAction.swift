import Foundation
import GatewayCore

enum RuntimeAction: String, Identifiable, Sendable {
    case start = "Start service", stop = "Stop service", restart = "Restart service"
    case connect = "Resume cloud sync", disconnect = "Pause cloud sync"
    case install = "Install runtime", upgrade = "Update runtime", rollback = "Restore previous runtime"

    static var bundled: URL? {
        guard let path = Bundle.main.resourceURL?.appending(path: "Runtime"),
              FileManager.default.fileExists(atPath: path.appending(path: "managed-v2").path) else { return nil }
        return path
    }

    static var availablePackages: [RuntimeAction] {
        guard bundled != nil else { return [] }
        let home = FileManager.default.homeDirectoryForCurrentUser
        let root = home.appending(path: "Library/Application Support/Agent Gateway")
        let files = FileManager.default
        if files.fileExists(atPath: root.appending(path: "runtime/managed-v2").path) {
            return files.fileExists(atPath: root.appending(path: "previous/managed-v2").path) ? [.upgrade, .rollback] : [.upgrade]
        }
        return files.fileExists(atPath: home.appending(path: "Library/LaunchAgents/dev.scoheart.agent-gateway.plist").path) ? [] : [.install]
    }

    var id: String { rawValue }

    enum Failure: LocalizedError {
        case busy, installation, launch
        var errorDescription: String? {
            switch self {
            case .busy: "Wait for active work to finish and check the runtime version."
            case .installation: "A compatible user LaunchAgent is required."
            case .launch: "launchd could not change the service state."
            }
        }
    }

    func execute(_ client: RemoteGatewayClient) throws {
        if self == .install || self == .upgrade || self == .rollback {
            guard let bundle = Self.bundled, Self.availablePackages.contains(self) else { throw Failure.installation }
            let process = Process()
            process.executableURL = bundle.appending(path: ".venv/bin/python")
            process.arguments = ["-I", "-B", bundle.appending(path: "distribution.py").path,
                                 self == .install ? "install" : self == .upgrade ? "upgrade" : "rollback"]
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            try process.run()
            process.waitUntilExit()
            guard process.terminationStatus == 0 else { throw Failure.launch }
            return
        }
        if self == .connect || self == .disconnect {
            _ = try client.request(op: self == .connect ? "runtime-connect" : "runtime-disconnect")
            return
        }
        let label = "dev.scoheart.agent-gateway"
        let domain = "gui/\(getuid())"
        let file = FileManager.default.homeDirectoryForCurrentUser.appending(path: "Library/LaunchAgents/\(label).plist")
        let attrs = try FileManager.default.attributesOfItem(atPath: file.path)
        guard attrs[.type] as? FileAttributeType == .typeRegular,
              (attrs[.ownerAccountID] as? NSNumber)?.uint32Value == getuid(),
              let mode = attrs[.posixPermissions] as? NSNumber, mode.intValue & 0o022 == 0,
              let plist = try PropertyListSerialization.propertyList(from: Data(contentsOf: file), format: nil) as? [String: Any],
              plist["Label"] as? String == label, let base = plist["WorkingDirectory"] as? String,
              plist["ProgramArguments"] as? [String] == [base + "/agrctl", "serve"]
        else { throw Failure.installation }
        func launch(_ arguments: [String]) throws -> Bool {
            let process = Process()
            process.executableURL = URL(filePath: "/bin/launchctl")
            process.arguments = arguments
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            try process.run()
            process.waitUntilExit()
            return process.terminationStatus == 0
        }
        if self != .start {
            guard let reply = try? client.request(op: "prepare-stop"), reply["ready"]?.boolValue == true,
                  let pid = reply["pid"]?.intValue, pid > 1,
                  try launch(["bootout", domain + "/" + label]) else { throw Failure.busy }
        }
        if self != .start {
            for _ in 0..<160 {
                if try !launch(["print", domain + "/" + label]) { break }
                Thread.sleep(forTimeInterval: 0.2)
            }
            guard try !launch(["print", domain + "/" + label]) else { throw Failure.launch }
        }
        if self != .stop {
            for _ in 0..<25 {
                if try launch(["bootstrap", domain, file.path]) { return }
                Thread.sleep(forTimeInterval: 0.2)
            }
            throw Failure.launch
        }
    }
}
