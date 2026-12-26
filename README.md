<img src="apps/desktop/src-tauri/icons/icon.png" width="72" align="right" alt="Arca icon">

# Arca

Manage model providers, MCP servers, and skills for your AI agents from one place.

**[Download for macOS](https://github.com/Scoheart/arca/releases/latest)** · [Documentation](https://mux.scoheart.com/en/guide/what-is-arca) · [中文文档](https://mux.scoheart.com/guide/what-is-arca) · [Arca Web](https://arca-web-delta.vercel.app/)

## What you can do

- **Models** — Choose a provider template or configure a custom API. Add reusable model profiles from the provider's model list or by ID, and keep API keys in a credential store.
- **MCPs and Skills** — Import them once. Choose which agents use them from each agent’s workspace.
- **Agents** — Configure and launch Codex, Claude Code, Cursor, OpenCode, and other supported agents. Browse local sessions with Trace.

## Get started

Download the Apple silicon installer and drag **Arca.app** to **Applications**. The same DMG includes **Agent Gateway.app**, a separate native app that requires macOS 26 or later. Install either app, or both. Agent Gateway reads your existing agents, Models, MCPs, and Skills without changing them; its view preferences are stored separately.

Add a connection under **Models → Add Provider**, then add a model. Open an agent in Arca and choose the models, MCP servers, and skills you want it to use.

The desktop app bundles the `arca` CLI, also available as a separate release download. Use it to manage agents and their assets, run model requests, or inspect traces and captures. Run `arca --help` for commands or `arca` for the interactive MCP workspace.

Use **Arca Web** to send a single model request or start a chat in your browser.

[Models and credential stores](apps/website/en/guide/models.md) · [Supported agents](apps/website/en/guide/agents.md) · [CLI guide](apps/website/en/guide/cli.md)

## Development

```sh
npm --prefix apps/desktop ci
npm run dev:desktop
```

[Repository structure and build commands](docs/architecture.md)

[MIT License](LICENSE) · © Scoheart
