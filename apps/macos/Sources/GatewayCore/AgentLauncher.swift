import AppKit
import Darwin
import Foundation

public enum AgentLaunchKind: String, Codable, Sendable { case app, cli }

public struct AgentLaunchPlan: Codable, Hashable, Sendable {
    public let agentID: String
    public let kind: AgentLaunchKind
    public let executable: URL
    public let arguments: [String]
    public var displayTarget: String { executable.path }

    public init(agentID: String, kind: AgentLaunchKind, executable: URL, arguments: [String]) {
        self.agentID = agentID; self.kind = kind; self.executable = executable; self.arguments = arguments
    }
}

public enum AgentLauncherError: Error, LocalizedError, Equatable {
    case unsafeDeclaration
    case unavailable
    case launchFailed(String)
    public var errorDescription: String? {
        switch self {
        case .unsafeDeclaration: "The launcher declaration is unsafe and cannot be used."
        case .unavailable: "No declared launcher is currently available."
        case .launchFailed(let reason): "The Agent could not be launched: \(reason)"
        }
    }
}

public struct GatewayLauncherCatalog: Sendable {
    private let entries: [String: AnySendable]
    private let applications: [URL]
    private let searchPaths: [URL]

    public init(resources: URL, applications: [URL] = [URL(filePath: "/Applications"), FileManager.default.homeDirectoryForCurrentUser.appending(path: "Applications")], searchPaths: [URL]? = nil) throws {
        let file = resources.appending(path: "agent-launchers.json")
        let data = try Data(contentsOf: file)
        guard data.count < 8_000_000,
              let raw = try JSONSerialization.jsonObject(with: data) as? [String: [String: Any]] else { throw AgentLauncherError.unsafeDeclaration }
        entries = raw.mapValues { AnySendable($0) }
        self.applications = applications
        self.searchPaths = searchPaths ?? ProcessInfo.processInfo.environment["PATH", default: ""].split(separator: ":").map { URL(filePath: String($0)) }
    }

    public func preview(agentID: String) throws -> AgentLaunchPlan? {
        guard let raw = entries[agentID]?.value else { return nil }
        guard let kindValue = raw["kind"] as? String, let kind = AgentLaunchKind(rawValue: kindValue),
              let candidates = raw["candidates"] as? [String], !candidates.isEmpty,
              candidates.allSatisfy({ !$0.isEmpty && !$0.contains("/") && !$0.contains("\\") && !$0.contains("..") && !$0.contains("\0") }) else {
            throw AgentLauncherError.unsafeDeclaration
        }
        let arguments = raw["args"] as? [String] ?? []
        guard arguments.allSatisfy({ !$0.contains("\0") }) else { throw AgentLauncherError.unsafeDeclaration }
        for candidate in candidates {
            if kind == .app {
                for base in applications {
                    let app = base.appending(path: candidate.hasSuffix(".app") ? candidate : candidate + ".app")
                    var info = stat()
                    if lstat(app.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR {
                        return AgentLaunchPlan(agentID: agentID, kind: kind, executable: app, arguments: [])
                    }
                }
            } else {
                for base in searchPaths {
                    let executable = base.appending(path: candidate)
                    var info = stat()
                    if lstat(executable.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG,
                       FileManager.default.isExecutableFile(atPath: executable.path) {
                        return AgentLaunchPlan(agentID: agentID, kind: kind, executable: executable, arguments: arguments)
                    }
                }
            }
        }
        return nil
    }
}

private struct AnySendable: @unchecked Sendable { let value: [String: Any]; init(_ value: [String: Any]) { self.value = value } }

public protocol AgentLauncherExecuting: Sendable { func launch(_ plan: AgentLaunchPlan) throws }

public enum AgentLauncherCommand {
    public static func terminalScript(for plan: AgentLaunchPlan) throws -> Data {
        guard plan.kind == .cli else { throw AgentLauncherError.unsafeDeclaration }
        let command = ([plan.executable.path] + plan.arguments).map(shellQuote).joined(separator: " ")
        return Data(("#!/bin/sh\nexec " + command + "\n").utf8)
    }

    private static func shellQuote(_ value: String) -> String {
        "'" + value.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }
}

public struct SystemAgentLauncherExecutor: AgentLauncherExecuting {
    public init() {}
    public func launch(_ plan: AgentLaunchPlan) throws {
        switch plan.kind {
        case .app:
            var info = stat()
            guard lstat(plan.executable.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR else { throw AgentLauncherError.unavailable }
            NSWorkspace.shared.open(plan.executable)
        case .cli:
            var info = stat()
            guard lstat(plan.executable.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG,
                  FileManager.default.isExecutableFile(atPath: plan.executable.path) else { throw AgentLauncherError.unavailable }
            let script = FileManager.default.temporaryDirectory.appending(path: "agent-gateway-launch-\(UUID().uuidString).command")
            let body = try AgentLauncherCommand.terminalScript(for: plan)
            guard FileManager.default.createFile(atPath: script.path, contents: body, attributes: [.posixPermissions: 0o700]) else {
                throw AgentLauncherError.launchFailed("Could not prepare the Terminal launcher file.")
            }
            let process = Process()
            process.executableURL = URL(filePath: "/usr/bin/open")
            process.arguments = ["-a", "/System/Applications/Utilities/Terminal.app", script.path]
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            do { try process.run() } catch { throw AgentLauncherError.launchFailed(error.localizedDescription) }
            process.waitUntilExit()
            guard process.terminationStatus == 0 else {
                throw AgentLauncherError.launchFailed("Terminal did not accept the launch request.")
            }
        }
    }
}

public final class RecordingAgentLauncherExecutor: AgentLauncherExecuting, @unchecked Sendable {
    private let lock = NSLock()
    private var stored = [AgentLaunchPlan]()
    public init() {}
    public var launches: [AgentLaunchPlan] { lock.lock(); defer { lock.unlock() }; return stored }
    public func launch(_ plan: AgentLaunchPlan) throws { lock.lock(); stored.append(plan); lock.unlock() }
}
