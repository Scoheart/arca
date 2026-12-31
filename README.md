# Agent Gateway

[Download the current macOS release](https://github.com/Scoheart/agent-gateway/releases/latest) · [Architecture](docs/architecture.md)

Agent Gateway is a native Swift desktop app and CLI for macOS 26 and later. Both use GatewayCore. The desktop manages a dedicated `~/.agent-gateway/` workspace. The bundled Agent Gateway Runtime handles remote sessions and approval requests.

Agent details and the CLI share [official links and setup guides](docs/agent-install-links.md) from the pinned AI Registry catalog.

## Install and run

Download the Apple silicon DMG, open it, and drag **Agent Gateway.app** to **Applications**. Launch the app on macOS 26 or later. Browse the bundled provider and model catalog, choose MCP templates, and configure a new Agent Gateway workspace. Only declared, verified native adapters can project capabilities into an Agent; unsupported operations remain visible as pending or unsupported. Agent Gateway uses `~/.agent-gateway/` for its own workspace and preferences.

### Remote

Remote connects to the user service through `~/.agent-gateway/control.sock`. Open **Remote → Runtime** to see local transport, cloud permissions, content sharing, delivery backlog and sync freshness. A cloud-only profile is independent of Codex Remote enrollment. An older daemon may report an active sync loop without a confirmed exchange. Only compatible services expose safe shutdown, recent session metrics and pending command reviews.

Cloud sync and explicit history imports use `/api/agent/v1/runtime/sync` and `/api/agent/v1/runtime/history`. Hosted model requests use `/api/model/v1`. The managed installer migrates the previous device binding on the same origin during upgrade. Requests never retry a retired route. Rebind destination-specific model credentials in Remote if required. Upgrading does not import historical sessions.

Move **Agent Gateway.app** to **Applications** and open it once. Desktop installs the bundled Runtime for your macOS account, starts it and registers it to run at login. You can close Desktop without stopping Runtime. No additional Python installation or cloud pairing is needed for the local service. Developer builds and copies opened from the DMG skip automatic setup. External installations remain under their own management.

Use **Remote → Runtime** to start, stop, restart, update, repair or uninstall the managed service. Uninstall keeps your configuration and history and disables automatic setup until you select Install again. Individual agents may need their own CLI, credentials or optional Node SDK dependencies. For the latter, review the bundled lockfile and run `npm ci --prefix "$HOME/Library/Application Support/Agent Gateway/runtime/sdk" --ignore-scripts --no-audit --no-fund` when needed.

Workspace tasks, scheduling, devices and policies use the paired HTTPS console and require a separate workspace login.

The separate CLI archive contains `bin/agent-gateway` and its `Resources/` data. Extract it and run the binary directly, or add the `bin` directory to your shell `PATH`:

```sh
tar -xzf agent-gateway_vX.Y.Z_aarch64-apple-darwin.tar.gz
./bin/agent-gateway --help
```

### Desktop updates

Starting with 5.3.0, use **Agent Gateway → Check for Updates…** or **Settings → Software Update**. Earlier releases require a one-time DMG installation. The official app checks at launch and every six hours by default. Automatic downloads are opt-in. A manual check works even when scheduled checks are off.

**Install and Restart** requires confirmation and a writable installation at `/Applications/Agent Gateway.app` on Apple silicon. The app waits for idle local and cloud sessions, approvals, delivery queues and app writes. If the local service cannot confirm its state, the app retries every 30 seconds. Choose **Postpone** to cancel the wait. Use the DMG if you do not run the service. After relaunch, Desktop updates an older managed Runtime when idle. Standalone CLI installations are independent.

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

## Product workspace

The Swift package in [apps/macos](apps/macos) contains Desktop, CLI and GatewayCore. [apps/runtime](apps/runtime) owns Python, its Node bridges and the Rust transport. Both sides use the [local socket protocol](packages/protocol/control.schema.json). AI Registry remains a separate data repository.

Run commands from the product root on Apple silicon with macOS 26, Xcode, Node 24, uv and Rust installed.

| Command | Purpose |
| --- | --- |
| `make dev` | Open the development client without automatic service installation |
| `make build` | Build Swift release products and the Rust transport with frozen Python dependencies |
| `make test` | Run isolated Runtime, installer, Swift, Node and release contract tests |
| `make registry-check REGISTRY=../ai-registry` | Check both projections against the pinned Registry commit |
| `npm run catalog:sync -- --source ../ai-registry --ref COMMIT` | Refresh both projections together |
| `make package TAG=vX.Y.Z` | Package a verified immutable release tag locally |
| `make release TAG=vX.Y.Z` | Upload checked assets to the matching draft and dispatch signing |

Stable packaging reads version.txt from the tag for Desktop, CLI and the managed Runtime. Dependency manifests and transport compatibility versions are internal. For a transport change, review the pinned sources, build and test on Apple silicon, then refresh the input hashes and binary SHA-256 in apps/macos/Runtime/runtime.lock.json. Supply the reviewed executable via GATEWAY_TRANSPORT or the digest-keyed local cache. Packaging fails if either source or binary differs.

The catalog sync requires AI Registry v4 packs. It validates per-model free quotas, projects the public conditions and quota label into the bundled catalog, and never reads account balances. Sync with `node scripts/sync-agent-config.mjs --source PATH --ref SHA` and repeat with `--check`.
