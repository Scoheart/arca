import Foundation
import Testing
@testable import GatewayCore
@testable import GatewayMac

struct NativePluginTests {
    private func fixture(_ run: (PluginManager, URL) throws -> Void) throws {
        let home = URL(filePath: "/private/tmp").appending(path: "gw-plugins-" + UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: home) }
        try FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
        try run(PluginManager(home: home), home)
    }

    private func write(_ home: URL, _ file: String, _ value: String) throws {
        let url = home.appending(path: file)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data(value.utf8).write(to: url)
    }

    @Test func sharedHostsAndTabs() {
        #expect(PluginHost.agent("codex-desktop") == .codex)
        #expect(PluginHost.agent("codex-ide") == .codex)
        #expect(PluginHost.agent("opencode-desktop") == .opencode)
        #expect(PluginHost.agent("claude-code") == .claude)
        #expect(PluginHost.agent("claude-desktop") == nil)
        #expect(PluginHost.agent("unknown") == nil)
        let tabs = CapabilityTab.layout(.init(availableWidth: 900), plugins: true)
        #expect(tabs.items.map(\.title) == ["Models", "MCP Servers", "Skills", "Plugins", "Subagents", "Hooks", "Startup Agents"])
        #expect(tabs.width <= 856)
        #expect(CapabilityTab.layout(.init(availableWidth: 900), plugins: false).items.count == 6)
    }

    @Test func codexCacheIsNotAnInstallation() throws {
        try fixture { manager, home in
            let config = "[other]\nvalue = 9\n[plugins.\"demo@test\"]\nenabled = true # keep\n"
            try write(home, ".codex/config.toml", config)
            for name in ["demo", "extra"] {
                let folder = ".codex/plugins/cache/test/\(name)/1/"
                try write(home, folder + ".codex-plugin/plugin.json", #"{"version":"1","skills":"./skills","dependencies":["helper"]}"#)
                try write(home, folder + "skills/review/SKILL.md", "# Review")
                try write(home, folder + ".mcp.json", #"{"mcpServers":{"hello":{"command":"echo","env":{"TOKEN":"never-display"}}}}"#)
                try write(home, folder + "hooks/hooks.json", #"{"hooks":{"Stop":[]}}"#)
            }
            let list = try manager.list(.codex)
            #expect(list.count == 2)
            let item = try #require(list.first { $0.selector == "demo@test" })
            #expect(item.enabled == true)
            #expect(item.components.map(\.name).sorted() == ["Stop", "hello", "review"])
            #expect(item.dependencies == ["helper"])
            #expect(!String(describing: item).contains("never-display"))
            #expect(list.first { $0.selector == "extra@test" }?.scope == .cache)
            try manager.perform(.disable, item: item)
            #expect(try String(contentsOf: home.appending(path: ".codex/config.toml"), encoding: .utf8) == config.replacingOccurrences(of: "true", with: "false"))
            #expect(throws: (any Error).self) { try manager.perform(.remove, item: item) }
            let fresh = try #require(manager.list(.codex).first { $0.selector == "demo@test" })
            try manager.perform(.enable, item: fresh)
            #expect(try String(contentsOf: home.appending(path: ".codex/config.toml"), encoding: .utf8) == config)
        }
    }

    @Test func scopedClaudeAndValidation() throws {
        try fixture { manager, home in
            try write(home, ".claude/plugins/installed_plugins.json", #"{"plugins":{"demo@test":[{"scope":"user","version":"1"},{"scope":"project","version":"2"}]}}"#)
            try write(home, ".claude/settings.json", #"{"enabledPlugins":{"demo@test":false}}"#)
            let rows = try manager.list(.claude)
            #expect(rows.count == 2)
            #expect(rows.first { $0.scope == .user }?.enabled == false)
            let project = try #require(rows.first { $0.scope == .project })
            #expect(!project.editable)
            #expect(throws: (any Error).self) { try manager.perform(.remove, item: project) }
            for value in ["--help", "one", "../foo@market", "abc@market;sh", "foo@bar\n", "a@b@c"] {
                #expect(!PluginHost.codex.accepts(value))
                #expect(!PluginHost.claude.accepts(value))
            }
            #expect(PluginHost.opencode.accepts("@scope/plugin@1.2.3"))
            #expect(!PluginHost.opencode.accepts("file:///tmp/other"))
        }
    }

    @Test func localOpenCodeLifecycle() throws {
        try fixture { manager, home in
            let file = home.appending(path: "demo.js")
            try write(home, "demo.js", "export const demo = 1")
            try manager.installFile(file)
            func current() throws -> NativePlugin { try #require(manager.list(.opencode).first) }
            let original = try current()
            #expect(throws: (any Error).self) { try manager.installFile(file) }
            try manager.perform(.disable, item: original)
            #expect(try current().enabled == false)
            try write(home, "demo.js", "export const demo = 2")
            try manager.perform(.update, item: current(), replacement: file)
            #expect(try current().enabled == false)
            try manager.perform(.enable, item: current())
            #expect(try String(contentsOf: home.appending(path: ".config/opencode/plugins/demo.js"), encoding: .utf8) == "export const demo = 2")
            try manager.perform(.remove, item: current())
            #expect(try manager.list(.opencode).isEmpty)
            #expect(FileManager.default.fileExists(atPath: file.path))
            let alias = home.appending(path: "alias.js")
            try FileManager.default.createSymbolicLink(at: alias, withDestinationURL: file)
            #expect(throws: (any Error).self) { try manager.installFile(alias) }
        }
    }

    @Test func packageLifecycleRetainsOtherKeysAndOrder() throws {
        try fixture { manager, home in
            let path = ".config/opencode/opencode.json"
            let config = #"{"other" : { "keep": true },"plugin":["@scope/demo@1.0.0","second"]}"#
            try write(home, path, config)
            func current() throws -> NativePlugin {
                try #require(manager.list(.opencode).first { $0.selector.hasPrefix("@scope/demo") })
            }
            try manager.perform(.disable, item: current())
            #expect(try current().enabled == false)
            #expect(try String(contentsOf: home.appending(path: path), encoding: .utf8) == config.replacingOccurrences(of: #""@scope/demo@1.0.0","#, with: ""))
            try manager.perform(.enable, item: current())
            #expect(try String(contentsOf: home.appending(path: path), encoding: .utf8) == config)
            try manager.perform(.disable, item: current())
            try manager.perform(.remove, item: current())
            #expect(try manager.list(.opencode).map(\.selector) == ["second"])
        }
    }

    @Test func packageConflictsNeverOverwriteNewerData() throws {
        try fixture { manager, home in
            let path = ".config/opencode/opencode.json"
            try write(home, path, #"{"plugin":["one@1"]}"#)
            let row = try #require(manager.list(.opencode).first)
            let newer = #"{"plugin":["one@1","one@2"]}"#
            try write(home, path, newer)
            #expect(throws: (any Error).self) { try manager.perform(.disable, item: row) }
            #expect(throws: (any Error).self) { try manager.list(.opencode) }
            #expect(try String(contentsOf: home.appending(path: path), encoding: .utf8) == newer)
        }
    }

    @Test func refusesAmbiguousNativeInputs() throws {
        try fixture { manager, home in
            try write(home, ".codex/config.toml", "[plugins.\"demo@test\"]\nenabled=true\nenabled=false\n")
            #expect(throws: (any Error).self) { try manager.list(.codex) }
            try write(home, ".config/opencode/opencode.json", #"{"plugin":[],"plugin":["lost"]}"#)
            #expect(throws: (any Error).self) { try manager.list(.opencode) }
            try write(home, ".config/opencode/opencode.json", #"{"plugin":[]}"#)
            try write(home, ".agent-gateway/workspace/plugins/opencode-disabled.json", #"{"disabled":42}"#)
            #expect(throws: (any Error).self) { try manager.list(.opencode) }
            try write(home, ".claude/settings.json", #"{"enabledPlugins":{"x@y":true}}"#)
            try write(home, ".claude/plugins/installed_plugins.json", #"{"plugins":[]}"#)
            #expect(throws: (any Error).self) { try manager.list(.claude) }
        }
    }

    @Test func nativePackagePlanSupportsDisabledUpdates() throws {
        try fixture { _, home in
            let tool = home.appending(path: "opencode")
            let script = #"""
            #!/bin/sh
            set -eu
            test "$1" = plugin
            if test "$2" = --help; then echo 'plugin <module> --global --pure --force'; exit 0; fi
            test "$3" = --global && test "$4" = --pure
            test "$XDG_CONFIG_HOME" != "$HOME/.config" || exit 12
            mkdir -p "$XDG_CONFIG_HOME/opencode"
            printf '{"plugin":["%s"]}' "$2" > "$XDG_CONFIG_HOME/opencode/opencode.json"
            """#
            try write(home, "opencode", script)
            try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: tool.path)
            let manager = PluginManager(home: home, executables: [.opencode: tool])
            let config = home.appending(path: ".config/opencode/opencode.json")
            func current() throws -> NativePlugin { try #require(manager.list(.opencode).first) }
            try manager.install("@scope/test@1.0.0", on: .opencode)
            #expect(try current().version == "1.0.0")
            try manager.perform(.disable, item: current())
            let before = try Data(contentsOf: config)
            try manager.perform(.update, item: current())
            #expect(try current().enabled == false)
            #expect(try current().selector == "@scope/test@latest")
            #expect(try Data(contentsOf: config) == before)
            try manager.perform(.enable, item: current())
            try manager.perform(.update, item: current())
            #expect(try current().enabled == true)
            try manager.perform(.remove, item: current())
            #expect(try manager.list(.opencode).isEmpty)
        }
    }

    @Test func filtersAndFullDescriptionFollowNativeData() throws {
        try fixture { manager, home in
            let text = "Chrome integration\n\n" + String(repeating: "Review the selected plugin. ", count: 20)
            let meta = try JSONSerialization.data(withJSONObject: ["description": text])
            try write(home, ".codex/config.toml", "[plugins.\"active@test\"]\nenabled=true\n[plugins.\"paused@test\"]\nenabled=false\n")
            for name in ["active", "paused", "cached"] {
                try write(home, ".codex/plugins/cache/test/\(name)/1/.codex-plugin/plugin.json", String(decoding: meta, as: UTF8.self))
            }
            let entries = try manager.list(.codex)
            #expect(entries.first?.summary == text)
            #expect(PluginFilter.allCases.map { mode in entries.filter(mode.includes).count } == [2, 1, 1, 1])
            #expect(PluginFilter.layout.width == 390)
            #expect(PluginFilter.layout.items.map(\.rawValue) == ["Installed", "Enabled", "Disabled", "Cache only"])
        }
    }
}
