---
version: alpha
name: Arca Folio
description: Warm paper and ink workspace for Arca iOS.
colors:
  primary: "#B8502A"
  light:
    canvas: "#F7F5F0"
    sidebar: "#EFECE6"
    surface: "#FFFFFF"
    subtle: "#EFECE6"
    selected: "#E6E1D6"
    hairline: "#DDD8CE"
    textPrimary: "#171614"
    textSecondary: "#5C5852"
    textTertiary: "#69635B"
    accent: "#B8502A"
    accentText: "#A24422"
    onAccent: "#FFFFFF"
    success: "#246A4A"
    warning: "#865016"
    error: "#B83227"
  dark:
    canvas: "#121110"
    sidebar: "#0D0C0B"
    surface: "#1C1B19"
    subtle: "#252320"
    selected: "#302D28"
    hairline: "#33302B"
    textPrimary: "#F2EFE9"
    textSecondary: "#A8A39B"
    textTertiary: "#9B948A"
    accent: "#E0744B"
    accentText: "#EA835E"
    onAccent: "#121110"
    success: "#4DA87A"
    warning: "#E09B45"
    error: "#EF7166"
typography:
  display:
    fontFamily: "SF Pro Display, PingFang SC, sans-serif"
    fontSize: 24px
    fontWeight: 600
    lineHeight: 29px
  title:
    fontFamily: "SF Pro Text, PingFang SC, sans-serif"
    fontSize: 17px
    fontWeight: 600
    lineHeight: 22px
  section:
    fontFamily: "SF Pro Text, PingFang SC, sans-serif"
    fontSize: 12px
    fontWeight: 600
    lineHeight: 16px
  body:
    fontFamily: "SF Pro Text, PingFang SC, sans-serif"
    fontSize: 16px
    fontWeight: 400
    lineHeight: 20px
  code:
    fontFamily: "SF Mono, Menlo, monospace"
    fontSize: 13.5px
    fontWeight: 400
    lineHeight: 17px
  telemetry:
    fontFamily: "SF Mono, Menlo, monospace"
    fontSize: 12.5px
    fontWeight: 500
    lineHeight: 17px
  control:
    fontFamily: "SF Pro Text, PingFang SC, sans-serif"
    fontSize: 14px
    fontWeight: 500
    lineHeight: 19px
  caption:
    fontFamily: "SF Pro Text, PingFang SC, sans-serif"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 16px
rounded:
  field: 10px
  card: 14px
  circle: 999px
spacing:
  hairline: 0.5px
  signal: 6px
  touch: 44px
  gutter: 16px
  reading: 760px
  compactDrawer: 360px
  historyPane: 320px
  settingsPane: 360px
components:
  rule-light:
    backgroundColor: "{colors.light.hairline}"
    height: "{spacing.hairline}"
  rule-dark:
    backgroundColor: "{colors.dark.hairline}"
    height: "{spacing.hairline}"
  subheading-light:
    backgroundColor: "{colors.light.canvas}"
    textColor: "{colors.light.textSecondary}"
    typography: "{typography.section}"
  subheading-dark:
    backgroundColor: "{colors.dark.canvas}"
    textColor: "{colors.dark.textSecondary}"
    typography: "{typography.section}"
  ready-light:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.success}"
    typography: "{typography.caption}"
  ready-dark:
    backgroundColor: "{colors.dark.surface}"
    textColor: "{colors.dark.success}"
    typography: "{typography.caption}"
  canvas-light:
    backgroundColor: "{colors.light.canvas}"
    textColor: "{colors.light.textPrimary}"
    typography: "{typography.body}"
  telemetry-pill-light:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.textPrimary}"
    typography: "{typography.telemetry}"
    rounded: "{rounded.field}"
  mode-active-light:
    backgroundColor: "{colors.light.selected}"
    textColor: "{colors.light.accentText}"
    typography: "{typography.control}"
    rounded: "{rounded.field}"
  composer-light:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.textPrimary}"
    typography: "{typography.body}"
    rounded: "{rounded.card}"
  send-light:
    backgroundColor: "{colors.light.accent}"
    textColor: "{colors.light.onAccent}"
    typography: "{typography.control}"
    rounded: "{rounded.circle}"
  ledger-light:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.textPrimary}"
    typography: "{typography.control}"
    rounded: "{rounded.card}"
  search-light:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.textTertiary}"
    typography: "{typography.control}"
    rounded: "{rounded.field}"
  prompt-light:
    backgroundColor: "{colors.light.subtle}"
    textColor: "{colors.light.textPrimary}"
    typography: "{typography.body}"
    rounded: "{rounded.field}"
  code-light:
    backgroundColor: "{colors.light.subtle}"
    textColor: "{colors.light.textPrimary}"
    typography: "{typography.code}"
    rounded: "{rounded.field}"
  metrics-light:
    backgroundColor: "{colors.light.canvas}"
    textColor: "{colors.light.textTertiary}"
    typography: "{typography.telemetry}"
  model-selected-light:
    backgroundColor: "{colors.light.selected}"
    textColor: "{colors.light.textPrimary}"
    typography: "{typography.telemetry}"
    rounded: "{rounded.field}"
  source-light:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.textPrimary}"
    typography: "{typography.control}"
    rounded: "{rounded.field}"
  warning-light:
    backgroundColor: "{colors.light.subtle}"
    textColor: "{colors.light.warning}"
    typography: "{typography.control}"
    rounded: "{rounded.field}"
  error-light:
    backgroundColor: "{colors.light.subtle}"
    textColor: "{colors.light.error}"
    typography: "{typography.control}"
    rounded: "{rounded.field}"
  canvas-dark:
    backgroundColor: "{colors.dark.canvas}"
    textColor: "{colors.dark.textPrimary}"
    typography: "{typography.body}"
  telemetry-pill-dark:
    backgroundColor: "{colors.dark.surface}"
    textColor: "{colors.dark.textPrimary}"
    typography: "{typography.telemetry}"
    rounded: "{rounded.field}"
  mode-active-dark:
    backgroundColor: "{colors.dark.selected}"
    textColor: "{colors.dark.accentText}"
    typography: "{typography.control}"
    rounded: "{rounded.field}"
  composer-dark:
    backgroundColor: "{colors.dark.surface}"
    textColor: "{colors.dark.textPrimary}"
    typography: "{typography.body}"
    rounded: "{rounded.card}"
  send-dark:
    backgroundColor: "{colors.dark.accent}"
    textColor: "{colors.dark.onAccent}"
    typography: "{typography.control}"
    rounded: "{rounded.circle}"
  ledger-dark:
    backgroundColor: "{colors.dark.surface}"
    textColor: "{colors.dark.textPrimary}"
    typography: "{typography.control}"
    rounded: "{rounded.card}"
  search-dark:
    backgroundColor: "{colors.dark.surface}"
    textColor: "{colors.dark.textTertiary}"
    typography: "{typography.control}"
    rounded: "{rounded.field}"
  prompt-dark:
    backgroundColor: "{colors.dark.subtle}"
    textColor: "{colors.dark.textPrimary}"
    typography: "{typography.body}"
    rounded: "{rounded.field}"
  code-dark:
    backgroundColor: "{colors.dark.subtle}"
    textColor: "{colors.dark.textPrimary}"
    typography: "{typography.code}"
    rounded: "{rounded.field}"
  metrics-dark:
    backgroundColor: "{colors.dark.canvas}"
    textColor: "{colors.dark.textTertiary}"
    typography: "{typography.telemetry}"
  model-selected-dark:
    backgroundColor: "{colors.dark.selected}"
    textColor: "{colors.dark.textPrimary}"
    typography: "{typography.telemetry}"
    rounded: "{rounded.field}"
  source-dark:
    backgroundColor: "{colors.dark.surface}"
    textColor: "{colors.dark.textPrimary}"
    typography: "{typography.control}"
    rounded: "{rounded.field}"
  warning-dark:
    backgroundColor: "{colors.dark.subtle}"
    textColor: "{colors.dark.warning}"
    typography: "{typography.control}"
    rounded: "{rounded.field}"
  error-dark:
    backgroundColor: "{colors.dark.subtle}"
    textColor: "{colors.dark.error}"
    typography: "{typography.control}"
    rounded: "{rounded.field}"
---

## Overview

Arca Folio is a native SwiftUI iOS workspace for single requests, continuous chats, and tool-assisted runs. The telemetry pill keeps the provider, model, protocol, and current state visible. Tap it to browse models or open settings. Responses read down an open document column. The interface uses English controls and system typography for mixed Chinese, English, and code. Token sizes use pixels for DESIGN.md and map one-to-one to points in SwiftUI.

## Colors

Light mode uses warm paper, white surfaces, and terracotta. Dark mode uses ink, warm gray surfaces, and a brighter accent. `accent` fills the send action. `accentText` is the higher-contrast ink on pale and selected surfaces. The implementation adjusts the proposed tertiary, warning, and dark error inks for small-text contrast. The same warning tint supports missing credentials and stops, with a label for the exact state. Success and failure are visible in text or symbols as well as color.

## Typography

Use SF Pro and PingFang SC via system fallback. Scaled system font metrics keep display, body, and controls usable with Dynamic Type. Use SF Mono for model IDs, base URLs, code, and run metrics. Prose in the reading column has 4pt extra line spacing. Headings, code blocks, and tables structure the model response. Citation links and optional source cards stay near the response.

## Layout

Top controls open History on the left, models or settings in the middle, and Request Settings on the right. The mode track underneath keeps Request, Chat, and Agent visible. Chat places New Chat on the same row. The reading column and composer have 16pt gutters and a 760pt maximum width. In compact layouts, the full-width workbench slides aside to reveal the selected sidebar. Each sidebar is up to 360pt wide and keeps a tappable portion of the workbench visible. At regular widths of 820pt or more, History docks at 320pt and Settings at 360pt. All key tap targets have a minimum 44pt height. Scroll views respect the keyboard, and the composer uses the bottom safe area.

## Elevation & Depth

On iOS 26 and later, Liquid Glass floats the history, model and settings controls above the reading canvas. The composer pairs a glass input with a prominent system glass send button. Safe-area bars let the system treat scroll edges behind the controls. The sidebar canvas uses a deeper tone, and the rounded workbench picks up a fine outline and shadow as it moves. Model, Provider, preset, saved-record, and preview sheets use native navigation and presentation materials.

Paper and ink colors anchor conversation content, form rows, and code blocks. On earlier systems, solid surfaces and half-point rules provide the same separation.

## Shapes

Use a 14pt radius for grouped reading surfaces and 10pt for fields and prompts. The glass toolbar uses circles and capsules. The workbench corner radius increases to 32pt as a sidebar opens, and the expanding composer uses a 25pt radius. The send and stop controls share a circular glass button. A 6pt telemetry dot marks idle, activity, ready, warning, or error in context.

## Motion & Micro-interaction

Sidebar transitions use a 0.30-second spring with 0.88 damping. A horizontal swipe from either edge reveals its sidebar. Tapping the exposed strip, swiping it back, or using the close button returns to the workbench. With Reduce Motion, the sidebar fades into its position over 0.15 seconds. The active telemetry dot pulses over 1.2 seconds and stays static with Reduce Motion. Disclosures use a short 0.24-second transition. Streaming follows the tail until the reader scrolls back. Copy actions show brief confirmation.

## Voice & Content Strategy

Use direct English action names. Keep labels near the relevant fields. Guide empty screens to an available action. Show whether a request is connecting, streaming, stopped, or failed. Preserve an entered draft until a request begins, clear on send, and restore a failed or stopped prompt if there is no newer draft.

## Components

- **Workbench.** The telemetry pill sets the target. iOS 27 uses the system tabs picker for Request, Chat, and Agent. iOS 26 uses the segmented picker. Larger Dynamic Type sizes use the adaptive text controls. Prompts use a muted panel and replies use full-width prose. Tool history expands on demand. Linked sources and run metrics appear with the reply.
- **History and Saved Record.** The left sidebar has a search field above a flat list grouped by date. A glass New Chat action sits at the bottom. Chat rows reopen a conversation, while a record opens its prompt, reply, context, metrics, tool calls, and sources. Search includes locally stored text.
- **Request Settings.** Connection, Instructions, and Execution use ledger sections. Current Provider, model, and protocol remain editable. Advanced parameters disclose on demand. The footer groups Preview Request and Save Preset, and the header opens Presets.
- **Models.** A persistent native search field matches a live model by name or ID. The selected row has a checkmark and selected surface. Refresh and retry remain visible in the appropriate states. A tap fills the model ID and returns to the originating screen.
- **Providers.** The manager shows provider logos, base URLs, pin state, and credential status. Templates keep Custom first, then pinned templates, then alphabetized templates. The connection editor uses ledger fields, masked Keychain input, and inline validation. Files import and deletion confirmation use the system UI.
- **Presets and Request Preview.** Presets show the name, model, and request options. The name sheet validates empty and duplicate names and supports deliberate replacement. Preview shows method, URL, redacted headers, and selectable JSON with a copy action.

## Do's and Don'ts

- Keep request destinations, copy actions, and error recovery visible. Use the same role tokens across the full app.
- Keep provider brands inside the icon well. Keep credentials masked and authentication headers redacted in previews.
- Keep the default interaction local and native. Preserve access to model IDs, settings, and history at accessibility text sizes.

<!-- Visual direction by Gemini 4 Neon in Antigravity desktop. -->
