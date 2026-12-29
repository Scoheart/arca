import Foundation
import GatewayCore

enum RuntimeAction: String, Identifiable, Sendable {
    case start = "Start service", stop = "Stop service", restart = "Restart service"
    case connect = "Resume cloud sync", disconnect = "Pause cloud sync"
    case install = "Install runtime", upgrade = "Update runtime", repair = "Repair", uninstall = "Uninstall"

    static var bundled: URL? { Bundle.main.url(forResource: "Runtime", withExtension: "tar.gz") }

    static var availablePackages: [RuntimeAction] {
        guard bundled != nil else { return [] }
        let plan = RuntimePlan.current()
        switch plan {
        case .missing, .removed: return [.install]
        case .external: return []
        case .managed:
            var actions: [RuntimeAction] = [.repair, .uninstall]
            if plan.automatic(RuntimePlan.version) == .upgrade { actions.insert(.upgrade, at: 0) }
            return actions
        }
    }

    var id: String { rawValue }

    enum Failure: LocalizedError {
        case busy, installation, launch, package
        var errorDescription: String? {
            switch self {
            case .busy: "Wait for active work to finish and check the runtime version."
            case .installation: "A compatible user LaunchAgent is required."
            case .package: "Runtime setup failed. Check the installation and available disk space."
            case .launch: "launchd could not change the service state."
            }
        }
    }

    func execute(_ client: RemoteGatewayClient) throws {
        if [.install, .upgrade, .repair, .uninstall].contains(self) {
            guard let archive = Self.bundled, Self.availablePackages.contains(self) else { throw Failure.installation }
            if self != .install, UpdateInstaller.runtimeBlocker(client: client) != nil { throw Failure.busy }
            let action = switch self {
            case .install: "install"
            case .repair: "repair"
            case .uninstall: "uninstall"
            default: "upgrade"
            }
            try Self.apply(archive, action: action)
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
            guard UpdateInstaller.runtimeBlocker(client: client) == nil,
                  let reply = try? client.request(op: "prepare-stop"), reply["ready"]?.boolValue == true,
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

enum RuntimePlan: Equatable {
    case missing, removed, external, managed(String?)

    static let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""

    static func current(home: URL = FileManager.default.homeDirectoryForCurrentUser) -> Self {
        let base = home.appending(path: "Library/Application Support/Agent Gateway")
        let root = base.appending(path: "runtime")
        let plist = home.appending(path: "Library/LaunchAgents/dev.scoheart.agent-gateway.plist")
        let fm = FileManager.default
        let marker = root.appending(path: "managed-v2")
        for path in [base, root, marker, plist] {
            if (try? fm.destinationOfSymbolicLink(atPath: path.path)) != nil { return .external }
        }
        if fm.fileExists(atPath: plist.path) {
            guard let data = try? Data(contentsOf: plist),
                  let job = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
                  job["Label"] as? String == "dev.scoheart.agent-gateway",
                  job["WorkingDirectory"] as? String == root.path,
                  job["ProgramArguments"] as? [String] == [root.appending(path: "agrctl").path, "serve"]
            else { return .external }
        }
        if (try? String(contentsOf: marker, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines)) == "2" {
            let version = try? String(contentsOf: root.appending(path: "desktop-version"), encoding: .utf8)
            return .managed(version?.trimmingCharacters(in: .whitespacesAndNewlines))
        }
        if fm.fileExists(atPath: root.path) || fm.fileExists(atPath: plist.path)
            || fm.fileExists(atPath: home.appending(path: ".agent-gateway/control.sock").path) { return .external }
        return fm.fileExists(atPath: base.appending(path: "runtime-removed").path) ? .removed : .missing
    }

    func automatic(_ version: String) -> RuntimeAction? {
        guard !version.isEmpty else { return nil }
        switch self {
        case .missing: return .install
        case .managed(let installed):
            guard let installed else { return .upgrade }
            return installed.compare(version, options: .numeric) == .orderedAscending ? .upgrade : nil
        default: return nil
        }
    }
}

extension RuntimeAction {
    static func apply(_ archive: URL, action: String) throws {
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appending(path: "gateway-runtime-" + UUID().uuidString)
        try fm.createDirectory(at: folder, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? fm.removeItem(at: folder) }
        func run(_ executable: URL, _ args: [String]) throws {
            let process = Process()
            process.executableURL = executable
            process.arguments = args
            process.environment = ["HOME": fm.homeDirectoryForCurrentUser.path, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"]
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            try process.run()
            process.waitUntilExit()
            if process.terminationStatus == 75 { throw Failure.busy }
            guard process.terminationStatus == 0 else { throw Failure.package }
        }
        try run(URL(filePath: "/usr/bin/tar"), ["-xzf", archive.path, "-C", folder.path])
        let root = folder.appending(path: "Runtime")
        let version = try String(contentsOf: root.appending(path: "desktop-version"), encoding: .utf8)
        guard version.trimmingCharacters(in: .whitespacesAndNewlines) == RuntimePlan.version else { throw Failure.package }
        try run(root.appending(path: ".venv/bin/python"), ["-I", "-B", root.appending(path: "manage.py").path, action])
    }
}
