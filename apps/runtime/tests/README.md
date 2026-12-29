# Native backend tests

Run these commands from `apps/runtime`, the parent of this directory:

```sh
.venv/bin/python -B -m unittest tests.test_native_parity -v
.venv/bin/python -B tests/native_acceptance.py
```

`test_native_parity` fixes the expected factory class and capability set for all
27 non-Echo entries in `agw.catalog.ADAPTERS`, with independent class and
capability expectations. It also runs local peers through production adapter
paths. New vendor protocol fixtures exercise Cursor/Amp/Auggie through `Host`,
Codex/DeepSeek/Cline through their native JSON-RPC or CLI contracts, and the
seven stream adapters through their native output contracts. These fixtures do
not prove that a vendor CLI is installed, authenticated, or able to reach a
model.

`native_acceptance.py` is the per-backend acceptance index. Twelve original entries
exercise a native CLI or worker against a synthetic loopback model, including
first-turn and resume behavior: OpenCode, Freehand, Kimi, Claude, Pi, Gemini,
Antigravity, Droid, Copilot, Qwen, Kilo, and Grok. Qoder and CodeBuddy are the
two exceptions: their indexed offline tests stop at SDK initialization and do
not submit a prompt or establish conversation behavior. Some entries require
the relevant native CLI, SDK bundle, platform, or sandbox. The script reports
each result and returns nonzero if an entry fails, is skipped, or the index no
longer matches the catalog. A skip is not acceptance evidence.

Each added entry runs only that adapter's own fixed case. Host integration
fixtures remain in the full suite and cover first turns, cold worker release,
resume, completed reply text, and stable native handles using deterministic
local CLI or RPC peers. Codex and ZCode use installed CLIs against synthetic
localhost models across a cold restart. DeepSeek uses the installed DSH CLI
against a localhost Messages endpoint; Goose and Vibe use their installed CLIs
against localhost OpenAI-compatible endpoints. Cline uses its installed CLI
against a localhost provider across two process launches; because JSON mode
cannot resume a native session, the gateway replays only its bounded saved
public user/assistant text for the second turn. The Cline test verifies that
the native session IDs differ and the second request contains both turns.
Those six local loopbacks use private test keys/configuration and deny
external network. Cursor, Amp, and
Auggie acceptance uses Host plus native CLI protocol fixtures; their installed
`--version` launch probes are tested separately. MiniMax's installed CLI has
been observed to require its native sign-in before sending an Agent request;
the acceptance row therefore remains a Host protocol fixture, not a real
provider conversation. None of the startup probes claims that a backend is
authenticated or can reach a real provider. Host protocol fixtures for all
new backends remain in the full suite alongside this per-backend acceptance
matrix.

`test_native_rpc_runtime.py` separately probes each of the 13 newly registered
commands through the production `Profile.context` and `Context.launch` paths.
It uses `--version`, a private thread HOME, and an added deny-network sandbox
rule; it never reads user credentials or sends a prompt. Missing binaries are
reported as skips, never as successful installations.

Tests use temporary state and synthetic providers or local fixtures. They do
not require a real account or model. The offline Qoder initialization probe can
skip when its CLI rejects synthetic authentication while networking is denied.
The parity test's temporary SDK fixture covers the bridge boundary separately;
it does not upgrade that CLI initialization probe into a real Qoder turn test.

## Queue, steer, and approvals

Gateway `thread/queue/*` stores explicit queued submissions for a later start.
Native `turn/steer` sends additional text into an already active native turn
and is available only when the backend declares and implements `steer`. These
are separate behaviors; a gateway queued submission does not prove native
steering support.

For a native permission request, an adapter that declares `approve` calls the
gateway approval callback and sends the resulting allow or deny decision back
through its protocol. Tests use synthetic requests and verify the decision
path; the capability never means automatic approval.

## Updating the matrix

When adding a backend, update `agw/catalog.py`, then add its independently
expected factory class and capabilities to `test_native_parity.py`. Add a
representative native protocol or CLI/loopback test, and add exactly one entry
to `native_acceptance.py`. Keep the acceptance boundary accurate: an SDK import
or initialization test is not a conversation test. The acceptance script
checks that its entries match every non-Echo catalog adapter.

`protocol_inventory.json` is a separate inventory of the Codex transport
protocol, not the native-backend list. When that protocol changes, update the
generated/runtime contracts and the inventory together, then run
`tests.test_protocol_inventory`; do not add a backend there to satisfy the
native adapter matrix.

The standalone Pi bridge has its own protocol, storage, and test suite. Passing
that suite does not prove Agent Gateway's Pi adapter works, and Gateway Pi
tests do not prove the standalone bridge works. Run and report each suite as
separate evidence.

## Shared protocol inventory and Pi parity

`protocol_inventory.json` freezes the Codex 0.177.4 request baseline (197
names from `CodexClientMethodNames`) and its independent Pi App Server surface
(136 registered methods). The JSON snapshot is independent of the private fork
path. `test_protocol_inventory.py` checks frozen digests, classification
coverage and disjointness, method-to-router ownership, real `Host.handle`
responses for every real or partial method, safe errors for every explicit
rejection, and a sanitized error without side effects for an unknown method. When the
optional transport build is absent, only the generated transport schema
comparison skips; the static protocol and dispatch checks still run.

The 0.177.4 request classifications currently contain 99 real or partial
implementations, 36 explicit compatibility responses, and 62 explicit
rejections. These labels describe observed gateway behavior. Compatibility
placeholders return schema-compatible empty or neutral data and do not imply
an available account, provider, native capability, or model. In particular,
`account/logout` is rejected because the gateway does not own third-party
credentials. Unknown methods remain unclassified and receive a sanitized
unsupported-method error. The three `thread/backgroundTerminals/*` methods
return only the fixed empty list, empty clean result, or `terminated: false`.

`test_pi_parity.py` holds the Pi registration list in a separate inventory so
Pi-only methods are not counted as Codex additions. It tests the registered
compatibility routes through actual dispatch. The small extra compatibility
surface and transport-only additions are listed separately in the JSON.

## Shared library and backend coverage

`test_library.py` tests project, section, thread metadata, timeline, search,
summary, and read-state operations through `Host.handle` for all 27 backend
profiles using a fixed expected set and a synthetic backend. Library tests cover persistence across Host restart, cross-connection state,
page cursors, cancellation scoped to connection and request ID, authorized
project roots, deletion cleanup, same-second unread revisions, and UTF-16
snippet ranges for Unicode text. Project and section rows live in additive
SQLite tables under each Host store; existing conversation rows are retained.
Legacy read receipts without a latest-turn signature remain readable.

## Restricted host operations and evidence boundary

The shared route accepts a finite command set and rejects shell interpreters,
environment overrides, and unbounded options. PTY support is limited to a
bounded `/bin/cat` flow on POSIX; its tests cover resizing, input close,
termination, timeout, and disconnect cleanup. Filesystem calls use authorized
workspace paths. Project roots must already exist within an authorized root;
project import validates all referenced threads before changing records.
Tests use temporary directories and local fixtures. They do not establish that
a native CLI, vendor account, real model, phone UI, or iOS rendering works.
The separate `native_acceptance.py` index is the boundary for per-backend
native probes, and a skipped entry is not acceptance evidence.
