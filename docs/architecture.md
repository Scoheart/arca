# Agent Gateway architecture

The macOS package lives in [apps/macos](../apps/macos/Package.swift). GatewayMac and GatewayCLI share GatewayCore. The native client connects to the independently managed runtime over the user control socket. A paired cloud console has its own authentication and permissions.

| Component | Source | Local check |
| --- | --- | --- |
| Swift app | [GatewayMac](../apps/macos/Sources/GatewayMac) | `npm run dev:desktop -- --build-only` |
| CLI | [GatewayCLI](../apps/macos/Sources/GatewayCLI) | `npm run build:cli` |
| Model, MCP and agent assets | [data](../packages/data) and [icons](../packages/provider-icons) | `npm run test:native` |
| Release metadata and CI | [workflows](../.github/workflows) | `npm run test:release` |

The web client, iOS client, playground and documentation site have separate build targets. They are not bundled into the macOS app. The signed desktop update archive, update manifest, installer and CLI archive are verified together for each release.
