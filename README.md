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

### Desktop updates

Starting with 5.3.0, use **Agent Gateway → Check for Updates…** or **Settings → Software Update**. Earlier releases require a one-time DMG installation. The official app checks at launch and every six hours by default. Automatic downloads are opt-in. A manual check works even when scheduled checks are off.

**Install and Restart** requires confirmation and a writable installation at `/Applications/Agent Gateway.app` on Apple silicon. The app waits for idle local and cloud sessions, approvals, delivery queues and app writes. If the local service cannot confirm its state, the app retries every 30 seconds. Choose **Postpone** to cancel the wait. Use the DMG if you do not run the service. The update replaces the desktop bundle and its embedded CLI only. The standalone CLI and Runtime have independent lifecycles.

The client verifies the pinned Minisign key, signed release name, version and archive bytes before extraction, then checks the app identity, architecture and code signature. It exchanges the app directories atomically and restores the original if the replacement fails its launch handshake. The release feed is `agent-gateway-update.json` on this repository’s latest stable release. The BLAKE2b implementation in `apps/macos/Sources/CBlake2` comes from [the upstream reference implementation](https://github.com/BLAKE2/BLAKE2/tree/ed1974ea83433eba7b2d95c5dcd9ac33cb847913/ref) under CC0.

To include the offline signed archive test, set `GATEWAY_TEST_SIGNED_PACKAGE` to the local path of the official v5.2.2 Apple silicon update archive before running `npm run test:native`.

## Stable release from a Mac

1. Dispatch Direct stable release on the reviewed main commit with the chosen version scope. Wait for the release commit, immutable tag and draft. This step does not schedule a macOS runner.
2. Run `bash scripts/release-local.sh vX.Y.Z` on an Apple silicon Mac with Xcode and authenticated GitHub CLI. The script builds the exact tag in isolation with two jobs. It checks the native app, CLI and DMG, uploads three packages directly to the draft and dispatches the Linux signing job with their SHA-256 digests. Use `--package-only` to stop before upload.
3. Follow the signing run. GitHub verifies the three files against the supplied digests, signs the updater, verifies the signature and publishes the four assets. Independently verify the release with `bash .github/scripts/verify-stable-release.sh --source-root "$PWD" --wait vX.Y.Z`.

Packages and the dispatch receipt are in `~/Library/Caches/Agent-Gateway/local-releases/<tag>-<commit>/`. Resume an interrupted upload with the same command. A conflicting file stops delivery. If dispatch is uncertain, check the existing run and draft before retrying. Never replace published assets. Signing secrets stay in GitHub Actions.

## Development

Run the native development app from the repository root:

```sh
npm run dev:desktop
```

This builds and opens `apps/macos/` with the current user's `HOME`. The Swift package uses `apps/macos/Package.swift` and requires Xcode with a macOS 26 SDK.

[Repository structure and build commands](docs/architecture.md)

[MIT License](LICENSE) · © Scoheart
