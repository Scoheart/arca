# Agent Gateway architecture

The macOS package lives in [apps/macos](../apps/macos/Package.swift). GatewayMac and GatewayCLI share GatewayCore. The native client connects to the per-user runtime over the user control socket. A paired cloud console has its own authentication and permissions.

| Component | Source | Local check |
| --- | --- | --- |
| Swift app | [GatewayMac](../apps/macos/Sources/GatewayMac) | `npm run dev:desktop -- --build-only` |
| CLI | [GatewayCLI](../apps/macos/Sources/GatewayCLI) | `npm run build:cli` |
| Model, MCP and agent assets | [data](../packages/data) and [icons](../packages/provider-icons) | `npm run test:native` |
| Release metadata and CI | [workflows](../.github/workflows) | `npm run test:release` |

The web client, iOS client, playground and documentation site have separate build targets. They are not bundled into the macOS app. The signed desktop update archive, update manifest, installer and CLI archive are verified together for each release.

### Remote execution environments on macOS

In Remote, select an agent profile and choose its execution environment. A profile without a preference uses Native, including profiles created before this feature. This changes which local sign-ins a remote agent can read. Choose Isolated before upgrading Runtime for any profile that should retain the previous behavior.

| Mode | Worker and tool access |
| --- | --- |
| Native | Uses the Mac user’s home, adds `~/.local/bin` and `~/bin` to the system tool path and allows access to local Grok Build, Claude Code and Gemini CLI profiles. |
| Selective sharing | Keeps the worker’s private home. The selected tools use the Mac user’s home through launchers on the worker’s path. The agent can read the selected tool profiles, including their login data. |
| Isolated | Keeps the private home and system tool path without sharing local sign-ins. |

These modes retain project permissions, private Gateway model settings and the macOS sandbox. They do not load shell startup files or import arbitrary environment variables. Shared tools use their existing installations. Only selected runtime data such as sessions, logs and caches is writable in their profiles. A login refresh may require opening the tool on the Mac.

The desktop stores only the mode and tool IDs in `~/.agent-gateway/environments/<profile>.json`. The updated Runtime checks the preference on the next turn and reopens a worker when the selection changes. Running turns keep their existing access. Invalid preferences block launch. Older runtimes continue using isolation until upgraded. Linux workers retain their existing behavior.

### Shared AI Registry snapshot

[AI Registry](https://github.com/Scoheart/ai-registry/tree/main/data/agents) owns the portable client profiles. Each profile groups its model paths, MCP layout, skills, subagents, hooks, startup agents, plugin host and launcher. Shared instruction sources and plugin roots live in the configuration index. Discovery-only identities in `agent-catalog.json` carry no native write authority.

One reviewed Registry commit supplies both native targets with profiles, discovery identities, launchers, instruction roots, backend identities, provider and protocol defaults, model packs, MCP recipes and capability templates. The app reads this snapshot offline. Use `agent-gateway registry status` to identify it. The CLI can also search `agents`, `backends`, `providers`, `models`, `mcps`, `skills`, `plugins`, `subagents`, `hooks` and `startup`. The independent Runtime imports the same backend IDs and labels. Its adapter implementations and live model discovery stay local.

Add opens AI Registry in the library and on Agent pages. Manual keeps a separate draft. Review the selected model’s provider and endpoint before saving. A missing provider with a supported endpoint can be created together with the profile. Multiple matches require an explicit choice. MCP recipes can suggest an HTTPS URL or a command and arguments. Resolve placeholders and configure required host variables separately. Selecting an entry does not run commands or install software. Plugin installation uses the chosen host and requires confirmation.

To refresh, review a Registry commit and run `npm run catalog:sync -- --source ../ai-registry --ref <40-character-commit>`. The importer reads Git objects and verifies the public checksums. Commit the generated resources and `packages/data/agent-config.lock.json` together. The lock records four source digests and the generated file digests. Run `npm run catalog:sync -- --source ../ai-registry --check` to reproduce the pinned snapshot or omit `--source ../ai-registry` to fetch that commit. Run `npm run test:release` for offline checks. To roll back, sync the prior reviewed commit and rebuild.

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

## Desktop Runtime lifecycle

The signed app contains a versioned Runtime.tar.gz. The local release script exports Swift, Python, SDK and Rust sources from the same immutable tag. It verifies the reviewed transport digest and compares the Runtime Registry projection to the Desktop snapshot. GATEWAY_TRANSPORT can point to the matching binary outside the default cache. The standalone CLI does not carry the service.

Only the installed production app performs automatic setup. The per-user LaunchAgent runs from `~/Library/Application Support/Agent Gateway/runtime`. The service owns its control socket in `~/.agent-gateway`. Device enrollment, credentials, settings and session history stay outside the payload. Existing optional SDKs are preserved when the package lock matches. A changed SDK lock blocks automatic replacement.

Before replacing a managed installation, Desktop checks activity and the installer verifies the service identity and PID, pending work and prepare-stop response. Busy upgrades retry every 30 seconds while Desktop remains open. Replacement uses a temporary staging directory on the same volume and restores the prior installation on launch failure. Uninstall leaves a runtime-removed marker to preserve that choice across launches.
