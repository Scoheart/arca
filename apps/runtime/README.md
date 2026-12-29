# Agent Gateway Runtime

The macOS Desktop bundle installs the per-user service on first launch from Applications. It can run after Desktop quits. Open **Remote → Runtime** for service controls. Configuration, sessions and account credentials stay in the user profile. New installations start with no agents enabled. Pairing is a separate user action.

## Development

From the repository root use `make dependencies` to sync the frozen Python environment with uv and `make transport` to prepare the pinned upstream sources and build the Rust transport. Optional vendor integrations require Node and `npm ci --prefix apps/runtime/sdk --ignore-scripts --no-audit --no-fund`. These dependencies and vendor CLIs are not part of the public source tree.

Run `make test` for isolated checks. See [backend tests](tests/README.md) for optional integration suites. The cloud test accepts an explicit `--cloud-root` pointing to a separate AI Gateway checkout. The [control protocol](CONTROL.md) connects Swift and Python. [Registry sync](../../scripts/sync-agent-config.mjs) generates both offline catalogs from the same reviewed AI Registry commit.

## Standalone use

Run `./agrctl --help` from this directory. For an isolated checkout use a private AGW_HOME directory with `./agrctl init` and `./agrctl serve`. Keep it separate from the Desktop service. Running `./agrctl install` without AGW_HOME registers a persistent user LaunchAgent tied to this checkout. Only use it on a machine without an existing installation. Never commit effective configuration, provider secrets, pairing codes or local databases.

The transport uses a pinned Codex source revision. The upstream [license](transport/LICENSE) and [notices](transport/NOTICE) accompany the transport. Local modifications include sync metadata and version reporting.
