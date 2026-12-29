# Agent Gateway

Agent Gateway is a native Swift app for macOS 26 and later. The v4.x macOS distribution includes `Arca.app` and a read-only `Agent Gateway.app`; the v5.0.0 release line is scoped to a standalone native `Agent Gateway.app` and the `agent-gateway` CLI.

**[Download the macOS release](https://github.com/Scoheart/arca/releases/latest)** · [Documentation](https://mux.scoheart.com/en/guide/what-is-arca) · [中文文档](https://mux.scoheart.com/guide/what-is-arca) · [Arca Web](https://arca-web-delta.vercel.app/)

## Current state

The v5.0.0 release workflow builds the Swift app and CLI as the only macOS products. The v4.x distribution and updater remain a separate product line. The former React/Tauri desktop and Rust CLI source remains in the repository as source material; it is not a compatibility or data migration path. Existing Arca apps and user data are left in place. New Agent Gateway workspaces use a fresh `~/.agent-gateway/` workspace with bundled provider and model catalogs and MCP templates generated from the standard AI Registry snapshots. Arca Web, iOS, and the documentation site remain separate projects.

## Install and run

For the v5.0.0 release line, download the Apple silicon DMG, open it, and drag **Agent Gateway.app** to **Applications**. Launch the app on macOS 26 or later. Browse the bundled provider and model catalog, choose MCP templates, and configure a new Agent Gateway workspace. Only declared, verified native adapters can project capabilities into an Agent; unsupported operations remain visible as pending or unsupported. Agent Gateway uses `~/.agent-gateway/` for its own workspace and preferences. It does not import or rewrite v4 Arca data.

### Remote

Remote connects to the user service through `~/.agent-gateway/control.sock`. Open **Remote → Runtime** to see local transport, cloud permissions, content sharing, delivery backlog and sync freshness. A cloud-only profile is independent of Codex Remote enrollment. An older daemon may report an active sync loop without a confirmed exchange. Only compatible services expose safe shutdown, recent session metrics and pending command reviews.

The standard app works with an independently installed user LaunchAgent. Bundled builds can install the matching runtime when no external installation owns the label. Stop a managed service while idle before updating or restoring it. An existing source installation is never silently replaced. Workspace tasks, scheduling, devices and policies use the paired HTTPS console and require a separate workspace login.

The separate CLI archive contains `bin/agent-gateway` and its `Resources/` data. Extract it and run the binary directly, or add the `bin` directory to your shell `PATH`:

```sh
tar -xzf agent-gateway_vX.Y.Z_aarch64-apple-darwin.tar.gz
./bin/agent-gateway --help
```

The v5.0.0 updater payload and `agent-gateway-update.json` are for Agent Gateway's update channel. They are not Tauri `latest.json` assets. The v4.x dual-app installer and its Arca updater retain their own release contracts.

## Development

Run the native development app from the repository root:

```sh
npm run dev:desktop
```

This builds and opens `apps/macos/` with the current user's `HOME`. The Swift package uses `apps/macos/Package.swift` and requires Xcode with a macOS 26 SDK.

[Repository structure and build commands](docs/architecture.md)

[MIT License](LICENSE) · © Scoheart
