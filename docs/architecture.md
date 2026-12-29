# Agent Gateway architecture

The macOS package lives in [apps/macos](../apps/macos/Package.swift). GatewayMac and GatewayCLI share GatewayCore. The native client connects to the independently managed runtime over the user control socket. A paired cloud console has its own authentication and permissions.

| Component | Source | Local check |
| --- | --- | --- |
| Swift app | [GatewayMac](../apps/macos/Sources/GatewayMac) | `npm run dev:desktop -- --build-only` |
| CLI | [GatewayCLI](../apps/macos/Sources/GatewayCLI) | `npm run build:cli` |
| Model, MCP and agent assets | [data](../packages/data) and [icons](../packages/provider-icons) | `npm run test:native` |
| Release metadata and CI | [workflows](../.github/workflows) | `npm run test:release` |

The web client, iOS client, playground and documentation site have separate build targets. They are not bundled into the macOS app. The signed desktop update archive, update manifest, installer and CLI archive are verified together for each release.

### Native Agent definitions

On an Agent page, Add or Unassign updates the workspace. Choose Apply in the same tab to review the destination, shared clients, and pending writes or removals. Apply Changes rechecks that review. The CLI equivalent is `agent-gateway apply <agent-id> <subagents|hooks|startup>` and writes immediately.

GatewayCore uses the bundled user targets in `packages/data/agents.json`. Subagents use Antigravity JSON or Claude Markdown. Startup Agents use Claude or OpenCode Markdown or Vibe TOML. Installing a definition leaves startup defaults unchanged. Claude Code and Codex command hooks merge into the existing hooks map. The host may run a hook automatically after installation. Gateway never runs the command during projection.

Shared clients use the union of assignments for their target. Removing the last assignment and applying removes the managed entry if its digest still matches. External edits, ambiguous documents, unsafe links and name collisions block the write. Private copies of replaced files live under `backups/native` in the workspace. The projection ledger contains fingerprints and identifiers, without command bodies.

### Desktop proxy

In Settings → Proxy, choose System (default), Direct, HTTP CONNECT, HTTPS CONNECT or SOCKS5. Manual modes accept a host and port without credentials. Test Connection fetches and parses the update manifest using the draft route without saving it. Save Proxy changes future desktop update checks and package downloads. Choose System and save to remove the override. Manual routes disable direct failover. The independent Runtime, Agent processes, external browser links and macOS network settings are unchanged.
