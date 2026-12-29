# Agent Gateway architecture

The macOS package lives in [apps/macos](../apps/macos/Package.swift). GatewayMac and GatewayCLI share GatewayCore. The native client connects to the independently managed runtime over the user control socket. A paired cloud console has its own authentication and permissions.

| Component | Source | Local check |
| --- | --- | --- |
| Swift app | [GatewayMac](../apps/macos/Sources/GatewayMac) | `npm run dev:desktop -- --build-only` |
| CLI | [GatewayCLI](../apps/macos/Sources/GatewayCLI) | `npm run build:cli` |
| Model, MCP and agent assets | [data](../packages/data) and [icons](../packages/provider-icons) | `npm run test:native` |
| Release metadata and CI | [workflows](../.github/workflows) | `npm run test:release` |

The web client, iOS client, playground and documentation site have separate build targets. They are not bundled into the macOS app. The signed desktop update archive, update manifest, installer and CLI archive are verified together for each release.

### Agent configuration catalog

[AI Registry](https://github.com/Scoheart/ai-registry/tree/main/data/agents) owns the portable client profiles. Each profile groups its model paths, MCP layout, skills, subagents, hooks, startup agents, plugin host and launcher. Shared instruction sources and plugin roots live in the configuration index. Discovery-only identities in `agent-catalog.json` carry no native write authority.

To refresh, review a Registry commit and run `npm run catalog:sync:agents -- --ref <40-character-commit>`. This verifies the published SHA-256 and generates `agents.json`, `agent-launchers.json` and `instruction-files.json` for both native targets. Commit these files and `packages/data/agent-config.lock.json` together. The lock pins the source commit, source checksum and the three generated digests. `npm run test:release` checks the local projections offline. To reproduce them independently, run `npm run catalog:sync:agents -- --check`, optionally with `--source /path/to/dist/agents/configurations.json` and the adjacent checksum. Roll back by syncing the prior reviewed commit.

The native app resolves templates on this Mac. The workspace defaults to `~/.agent-gateway/workspace` and respects `GATEWAY_HOME`. Local path overrides and assignments belong in `settings.json`, managed write fingerprints in `native-projections.json`, and per-client settings in the paths shown by **All Paths**. The runtime has a separate `~/.agent-gateway/config.toml`. Never upload the effective configuration, secret values or installation inventory to the public Registry. Adapter selection is limited to reviewed native implementations.

### Native Agent definitions

On an Agent page, Add or Unassign updates the workspace. Choose Apply in the same tab to review the destination, shared clients, and pending writes or removals. Apply Changes rechecks that review. The CLI equivalent is `agent-gateway apply <agent-id> <subagents|hooks|startup>` and writes immediately.

GatewayCore uses the bundled user targets in `packages/data/agents.json`. Subagents use Antigravity JSON or Claude Markdown. Startup Agents use Claude or OpenCode Markdown or Vibe TOML. Installing a definition leaves startup defaults unchanged. Claude Code and Codex command hooks merge into the existing hooks map. The host may run a hook automatically after installation. Gateway never runs the command during projection.

Shared clients use the union of assignments for their target. Removing the last assignment and applying removes the managed entry if its digest still matches. External edits, ambiguous documents, unsafe links and name collisions block the write. Private copies of replaced files live under `backups/native` in the workspace. The projection ledger contains fingerprints and identifiers, without command bodies.

### Native plugins

Open **Capabilities → Plugins** or select **Plugins** on a supported Agent. The list shows native user configuration. Cache-only entries have a separate filter. An enabled switch describes configuration and does not establish that a running process loaded the plugin. Start a new host session after making changes.

| Host | Install | Update and remove |
| --- | --- | --- |
| Codex CLI, ChatGPT and Codex IDE | Enter `name@marketplace` from a registered marketplace. The three clients share `~/.codex/config.toml`. | Refresh the selected Git marketplace when applicable and reinstall via Codex. Removal uses the native CLI. |
| Claude Code | Enter `name@marketplace` from a registered marketplace. Project and managed records are read only. | Use Claude Code’s user scope. Uninstall retains plugin data. |
| OpenCode CLI and Desktop | Choose a local JS or TS file or enter an npm package for the native server plugin loader. | Select a replacement script of the same type or use the latest npm release. Removing a script leaves its original import source alone. |

Only install code you trust. GatewayCore reads metadata without executing plugins and verifies changes by rereading native state. The plugin inspector links to the host configuration and package paths. **From plugins** lists components declared by enabled packages separately from individually assigned assets.

OpenCode package installation uses the native `opencode plugin` command with an isolated configuration directory. The verified entry goes into the global `opencode.json` plugin array. Disabled package specifications and ordering live in `plugins/opencode-disabled.json` under the Gateway workspace. A disabled local script uses the `.disabled` suffix. A stale review or ambiguous configuration stops the operation. Native file backups are kept under `backups/native` in the workspace.

### Desktop proxy

In Settings → Proxy, choose System (default), Direct, HTTP CONNECT, HTTPS CONNECT or SOCKS5. Manual modes accept a host and port without credentials. Test Connection fetches and parses the update manifest using the draft route without saving it. Save Proxy changes future desktop update checks and package downloads. Choose System and save to remove the override. Manual routes disable direct failover. The independent Runtime, Agent processes, external browser links and macOS network settings are unchanged.
