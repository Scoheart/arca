import Foundation
import Darwin
import Testing
@testable import GatewayCore

@Test func instructionsSavePreservesExistingInodeUsesCASAndBackup() throws {
    let root = URL(filePath: "/private/tmp/gateway-instructions-test-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    let home = root.appending(path: "home")
    let resources = root.appending(path: "resources")
    try FileManager.default.createDirectory(at: home.appending(path: ".codex"), withIntermediateDirectories: true)
    try FileManager.default.createDirectory(at: resources, withIntermediateDirectories: true)
    try Data(#"{"profiles":[{"agent_ids":["codex"],"sources":[{"id":"global","root":"~/.codex","env":[],"files":["AGENTS.override.md","AGENTS.md"],"selection":"first-nonempty","editable":true}]}]}"#.utf8).write(to: resources.appending(path: "instruction-files.json"))
    let target = home.appending(path: ".codex/AGENTS.md")
    try Data("Original instructions\n".utf8).write(to: target)
    var before = stat(); #expect(lstat(target.path, &before) == 0)
    let store = GatewayInstructionsStore(home: home, resources: resources)
    let document = try store.read(agentID: "codex", sourceID: "global", path: target.path)
    try store.save(agentID: "codex", sourceID: "global", path: target.path,
                   content: "Updated instructions\n", expectedRevision: document.revision)
    var after = stat(); #expect(lstat(target.path, &after) == 0)
    #expect(before.st_ino == after.st_ino)
    #expect(String(decoding: try Data(contentsOf: target), as: UTF8.self) == "Updated instructions\n")
    #expect(throws: InstructionsStoreError.stale) {
        try store.save(agentID: "codex", sourceID: "global", path: target.path, content: "stale", expectedRevision: document.revision)
    }
    let backupFolder = home.appending(path: ".agent-gateway/workspace/backups/instructions")
    #expect(try FileManager.default.contentsOfDirectory(atPath: backupFolder.path).count == 1)
}

@Test func instructionsStoreNeverCreatesDeclaredButMissingFileAndRejectsSymlink() throws {
    let root = URL(filePath: "/private/tmp/gateway-instructions-safe-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    let home = root.appending(path: "home")
    let resources = root.appending(path: "resources")
    try FileManager.default.createDirectory(at: home.appending(path: ".codex"), withIntermediateDirectories: true)
    try FileManager.default.createDirectory(at: resources, withIntermediateDirectories: true)
    try Data(#"{"profiles":[{"agent_ids":["codex"],"sources":[{"id":"global","root":"~/.codex","env":[],"files":["AGENTS.override.md","AGENTS.md"],"selection":"first-nonempty","editable":true}]}]}"#.utf8).write(to: resources.appending(path: "instruction-files.json"))
    let missing = home.appending(path: ".codex/AGENTS.md")
    let store = GatewayInstructionsStore(home: home, resources: resources)
    #expect(try store.candidates(agentID: "codex").isEmpty)
    #expect(!FileManager.default.fileExists(atPath: missing.path))
    let outside = root.appending(path: "outside")
    try Data("do not edit".utf8).write(to: outside)
    try FileManager.default.createSymbolicLink(at: missing, withDestinationURL: outside)
    #expect(throws: InstructionsStoreError.unsafeTarget) {
        _ = try store.read(agentID: "codex", sourceID: "global", path: missing.path)
    }
}

@Test func instructionsCandidatesHonorFirstNonemptyNativeSelection() throws {
    let root = URL(filePath: "/private/tmp/gateway-instructions-selection-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: root) }
    let home = root.appending(path: "home")
    let resources = root.appending(path: "resources")
    try FileManager.default.createDirectory(at: home.appending(path: ".codex"), withIntermediateDirectories: true)
    try FileManager.default.createDirectory(at: resources, withIntermediateDirectories: true)
    try Data(#"{"profiles":[{"agent_ids":["codex"],"sources":[{"id":"global","root":"~/.codex","env":[],"files":["AGENTS.override.md","AGENTS.md"],"selection":"first-nonempty","editable":true}]}]}"#.utf8).write(to: resources.appending(path: "instruction-files.json"))
    try Data().write(to: home.appending(path: ".codex/AGENTS.override.md"))
    try Data("active".utf8).write(to: home.appending(path: ".codex/AGENTS.md"))
    let store = GatewayInstructionsStore(home: home, resources: resources)
    do {
        let paths = try store.candidates(agentID: "codex").map(\.path)
        #expect(paths == [home.appending(path: ".codex/AGENTS.md").standardizedFileURL.path])
    } catch { Issue.record("Candidate resolution threw: \(error)") }
}
