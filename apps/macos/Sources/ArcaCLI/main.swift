import ArcaCore
import Foundation

let arguments = CommandLine.arguments.dropFirst().filter { $0 != "--json" }
let encoder = JSONEncoder()
encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
func emit<T: Encodable>(_ value: T) throws {
    FileHandle.standardOutput.write(try encoder.encode(value))
    print()
}
do {
    let reader = WorkspaceReader.local()
    switch arguments.first {
    case "--version", "version":
        let file = reader.resources.appending(path:"version.txt")
        print("arca " + (try String(contentsOf:file, encoding:.utf8)).trimmingCharacters(in:.whitespacesAndNewlines))
    case "workspace": try emit(reader.read())
    case "agent", "agents":
        let query = arguments.dropFirst().filter { $0 != "list" }.joined(separator:" ")
        try emit(reader.read().search(query))
    case "library":
        let filter = arguments.dropFirst().first
        let rows = try reader.read().assets.filter { filter == nil || filter == $0.category.rawValue }
        try emit(rows)
    case "status":
        let workspace = try reader.read()
        let id = arguments.dropFirst().last
        try emit(workspace.assets.filter { asset in
            if let id { return asset.connections[id] != nil }
            return !asset.connections.isEmpty
        })
    case nil, "--help", "help": print("arca [--json] workspace | agents [query] | library [category] | status [agent] | --version")
    default: throw WorkspaceError.unavailable
    }
} catch {
    FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
    exit(1)
}
