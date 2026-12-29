# Repository structure

The v4.x macOS distribution contains `Arca.app` and a read-only `Agent Gateway.app`; its updater remains Arca-only. The v5.0.0 release line is a standalone native Swift Agent Gateway app and CLI, built on macOS 26 runners from `apps/macos/`. Other Arca projects remain independently maintained in this repository.

| Product | Directory | Current role |
| --- | --- | --- |
| Agent Gateway macOS app and CLI | [`apps/macos/`](../apps/macos) | Native Swift release products; `npm run dev:desktop` launches the local app preview. |
| Former React/Tauri desktop and Rust CLI | [`apps/desktop/`](../apps/desktop), [`apps/cli/`](../apps/cli), [`packages/core/`](../packages/core) | Retained source for features not yet migrated; these are not built or packaged by Direct Stable. |
| Arca Web | [`apps/web/`](../apps/web) | Hosted model console, developed separately. |
| iPhone and iPad app | [`apps/ios/`](../apps/ios) | Separate native app. |
| Local model playground | [`apps/playground/`](../apps/playground) | Existing model playground project. |
| Documentation site | [`apps/website/`](../apps/website) | Arca product documentation. |

## Native macOS release

For the v5.0.0 release line, `.github/workflows/direct-stable-release.yml` accepts a manual patch, minor, or major request from the current `main` head. It updates the version source, changelog, and website reference, creates one Draft and immutable tag, then dispatches one macOS 26 build. The build uses the Swift products `GatewayMac` and `agent-gateway`, assembles one `Agent Gateway.app` (`com.scoheart.agent-gateway`), and packages the CLI with both `bin/` and `Resources/`. The existing v4.x installer and Arca updater keep their own package and update contracts.

The v5.0.0 stable release contract contains exactly four assets: the Agent Gateway DMG, CLI archive, signed app updater tarball, and `agent-gateway-update.json`. The updater payload is signed by the locked official Tauri signer using the existing release key, then independently checked against the public key stored in `.github/agent-gateway-updater.pub`. Tauri is used for its established signer only; the release does not build a Tauri app or publish Tauri `latest.json`.

The local development entry point is `npm run dev:desktop`; it delegates to `apps/macos/script/build_and_run.sh`. The script uses the user's current `HOME` and the Agent Gateway workspace. Release helpers keep Swift scratch data under the workflow's temporary build directory and refuse to overwrite existing output directories or assets.

### Remote service boundary

The macOS app's **Remote** tab connects to a separate local Agent Gateway host service through the owner-only `~/.agent-gateway/control.sock`. The app and CLI package do not install or launch that host service. To use Remote, install and bootstrap the host service separately; from its checkout, run `./agrctl install` on macOS and confirm it with `agrctl status`. The app currently connects only at the default `~/.agent-gateway` state path. A missing or stopped service leaves Remote unavailable; it does not prevent local workspace and catalog use.

Native projection is adapter-driven. The app can write only capability targets with a declared and verified native adapter. Other desired assignments remain pending or unsupported until an adapter is available; catalog presence alone does not imply that an Agent can consume the capability.

## Shared registry data and source boundary

The Swift app and CLI bundle the checked-in agent, launcher, Instructions, MCP, provider-template, provider-model, provider-runtime, provider icon, and other data under `packages/`. `provider-templates.json` and `provider-models.json` are generated from the standard AI Registry Models v3 snapshot; `servers.json` is generated from its MCP Registry response. `provider-runtime.json` contains Arca's local provider adapters. The `GatewayCore` resource lookup resolves `Resources/` relative to the executable bundle; the standalone CLI archive places that directory beside `bin/`. Assembly and release verification check the resource files, JSON shape, nonempty icon folders, CLI executable, and app/CLI resource parity.

The old Rust Core and Tauri/React implementation remains source material, not a compatibility or historical data migration path. New workspaces start from the bundled registry catalogs. Existing Arca apps and user data remain in place and are not imported, deleted, or rewritten by this release workflow. Arca Web, iOS, the playground, and the docs site have separate build and development commands. Their separate release and deployment flows are not part of the Agent Gateway macOS Direct Stable workflow.

Repository tooling lives in [`scripts/`](../scripts). Agent capability audits and historical reports live in [`docs/analysis/`](analysis). Installable Agent Skills live in [`skills/`](../skills).
