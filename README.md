# Agent Gateway

[Download the current macOS release](https://github.com/Scoheart/agent-gateway/releases/latest) · [Architecture](docs/architecture.md)

Agent Gateway is a native Swift desktop app and CLI for macOS 26 and later. Both use GatewayCore. The desktop manages a dedicated `~/.agent-gateway/` workspace. The separately installed Agent Gateway Runtime handles remote sessions and approval requests.

## Install and run

Download the Apple silicon DMG, open it, and drag **Agent Gateway.app** to **Applications**. Launch the app on macOS 26 or later. Browse the bundled provider and model catalog, choose MCP templates, and configure a new Agent Gateway workspace. Only declared, verified native adapters can project capabilities into an Agent; unsupported operations remain visible as pending or unsupported. Agent Gateway uses `~/.agent-gateway/` for its own workspace and preferences.

### Remote

Remote connects to the user service through `~/.agent-gateway/control.sock`. Open **Remote → Runtime** to see local transport, cloud permissions, content sharing, delivery backlog and sync freshness. A cloud-only profile is independent of Codex Remote enrollment. An older daemon may report an active sync loop without a confirmed exchange. Only compatible services expose safe shutdown, recent session metrics and pending command reviews.

The standard app works with an independently installed user LaunchAgent. Bundled builds can install the matching runtime when no external installation owns the label. Stop a managed service while idle before updating or restoring it. An existing source installation is never silently replaced. Workspace tasks, scheduling, devices and policies use the paired HTTPS console and require a separate workspace login.

The separate CLI archive contains `bin/agent-gateway` and its `Resources/` data. Extract it and run the binary directly, or add the `bin` directory to your shell `PATH`:

```sh
tar -xzf agent-gateway_vX.Y.Z_aarch64-apple-darwin.tar.gz
./bin/agent-gateway --help
```

The updater uses the signed Agent Gateway payload and `agent-gateway-update.json` from this repository’s release channel.

## Development

Run the native development app from the repository root:

```sh
npm run dev:desktop
```

This builds and opens `apps/macos/` with the current user's `HOME`. The Swift package uses `apps/macos/Package.swift` and requires Xcode with a macOS 26 SDK.

[Repository structure and build commands](docs/architecture.md)

[MIT License](LICENSE) · © Scoheart
