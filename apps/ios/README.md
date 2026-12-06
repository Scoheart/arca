# Arca iOS

Send text model requests directly from an iPhone or iPad running iOS 17 or later.

## Run locally

Use Xcode 27 or later, XcodeGen, and Node.js. The repository root command generates the project and builds the `ArcaIOS` scheme for the simulator.

```sh
npm run build:ios
open apps/ios/ArcaIOS.xcodeproj
```

For development on a physical device, select your signing team for `ArcaIOS` in Signing & Capabilities.

## Configure and send a request

1. Tap the settings button in the top-right corner and add a provider from the panel. Choose a template or enter a base URL and protocol paths. API keys are stored in the iOS Keychain.
2. Choose a connection and protocol in the panel, then enter the model ID. Set system instructions, streaming, and any advanced parameters. Save a preset to reuse the model and settings.
3. Use **Preview Request** to inspect the URL and redacted request JSON. It uses your draft when available, can show the latest request for the current settings, and uses a labeled sample prompt before you send anything. Close the panel and tap Send to run your draft.

In the request preview, turn on **Wrap** to break long JSON lines. With **Wrap** off, swipe sideways to read a long line. Arca remembers your choice.

Replies and saved history render CommonMark and GitHub Flavored Markdown, including task lists and tables. Arca also renders footnotes, GitHub alerts, and inline and display LaTeX. Wide formulas fit within the screen and open at full size when tapped. Swipe sideways to see wide tables and code blocks. Tap **Load image** on a standalone HTTPS image to display it.

Open **Reasoning** above a reply to read any reasoning text or summary the provider returned. For compatible OpenAI Responses models, enable **Request Reasoning Summary** in Request Settings. Saved records include the reasoning received with their replies.

## Workbench modes

- **Request** sends a single prompt.
- **Chat** sends the completed turns in the current conversation as context. Open a chat from **History** to continue it, or tap **New Chat**. Use Gemini generateContent for multi-turn Gemini chats.
- **Agent** runs the calculator and device time with Chat Completions. Select a Responses model with web search support to search the web and open cited sources.

Use **Browse Models** next to **Model ID** on connections with a live model catalog. Search or select an ID from the provider, or type one in the field. **History** keeps requests and conversations on this device.

The visual system is defined in [DESIGN.md](DESIGN.md).

To import existing connections and model presets, select a copy of Arca's `~/.arca/assets/models/registry.json` using **Manage Providers** and **Import Arca Configuration**. Enter API keys on this device. Reimporting a file reuses matching connections.

Public providers and connections with API keys use HTTPS. For a local service without authentication, enter a network address your iPhone can reach.

Swipe right or touch and hold a provider template or saved connection to pin or unpin it. Custom entries come first, followed by pinned providers and then the rest. Each group is sorted alphabetically.

## Refresh provider templates

Run the sync from the repository root to bundle the checksum-verified [shared public catalog](https://github.com/Scoheart/model-providers). The app uses its own live-list adapters for supported providers and can browse bundled model IDs offline.

```sh
npm run catalog:sync
```
