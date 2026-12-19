# Repository structure

Arca's applications, Rust Core, and public catalogs are maintained in one repository. Run the development commands below from the repository root.

| Application | Directory | Command |
| --- | --- | --- |
| macOS desktop | [`apps/desktop/`](../apps/desktop) | `npm run dev:desktop` |
| CLI and terminal UI | [`apps/cli/`](../apps/cli) | `npm run build:cli` |
| Hosted model console | [`apps/web/`](../apps/web) | `npm run dev:web` or `npm run build:web` |
| iPhone and iPad app | [`apps/ios/`](../apps/ios) | `npm run build:ios` |
| Local model playground | [`apps/playground/`](../apps/playground) | `npm run build:playground` |
| Documentation site | [`apps/website/`](../apps/website) | `npm run build:website` |

For an app with a `package-lock.json`, install its dependencies with `npm --prefix apps/<app> ci` before running the app command. The desktop entry point builds and stages the CLI sidecar. On macOS, `./scripts/build_and_run.sh --verify` starts the desktop preview and waits for its process. The iOS entry point uses Xcode 27, XcodeGen, and Node.js to generate the project and build for the simulator.

## Shared code and data

- [`packages/core/`](../packages/core) owns Agent discovery, asset management, credential backend access, and safe configuration writes. Desktop Tauri commands and the CLI call the [Core application API](../packages/core/src/application). Domain contracts live in [`packages/core/src/domain/`](../packages/core/src/domain).
- The [Core Provider catalog](../packages/core/src/resources/model/provider_catalog.rs) loads the same generated public templates as Web and iOS. [Connection validation](../packages/core/src/resources/model/endpoint.rs) and [live discovery](../packages/core/src/resources/model/discovery.rs) are separate modules.
- [Scoheart/ai-registry](https://github.com/Scoheart/ai-registry) owns public provider IDs, supported protocols, endpoints, documentation, and exact model IDs. `npm run catalog:sync` verifies `dist/models/index.json` against its SHA-256 and reads the indexed provider packs with up to four concurrent requests. Every row is checked against its index hash, byte length, identity, and model count. The generated templates record the index checksum. Use `--ref <commit>` to pin the source, `--source <path/to/index.json>` for a local index with its adjacent checksum and `packs/` directory, and `--check` to compare generated files without writing. [Arca runtime rules](../packages/data/provider-runtime.json) describe loopback defaults, account-specific setup, existing provider kinds, and discovery behavior.
- [`packages/provider-icons/`](../packages/provider-icons) holds the artwork and aliases used by desktop, Web, and iOS. The iOS build generates a native asset catalog from the shared files. Web and desktop bundle them through Vite.
- [`packages/passbolt-helper/`](../packages/passbolt-helper) is the optional Go helper for Passbolt credential stores.

## Build and release

The Rust workspace builds Core and the CLI. The desktop app keeps its Tauri lockfile and packages the CLI binary with the macOS bundle. The local playground is built before the release CLI and is served by `arca model playground`.

Cargo uses the Git-ignored root `target/` directory for workspace builds. Set `CARGO_TARGET_DIR` to an absolute path to keep that build output outside the checkout.

Repository tooling lives in [`scripts/`](../scripts). Agent capability audits and historical reports live in [`docs/analysis/`](analysis). Installable Agent Skills live in [`skills/`](../skills).

Use `apps/web` as the Vercel project root for the hosted model console and `apps/website` for the documentation site. The model console build needs access to shared files outside its app directory. [Vercel Root Directory settings](https://vercel.com/docs/builds/configure-a-build#root-directory)
