# Control protocol

Desktop and agrctl use a per-user Unix socket at `~/.agent-gateway/control.sock`.
Each request and reply is a newline-terminated JSON object. See the [envelope schema](../../packages/protocol/control.schema.json).
The service dispatches requests in [Service.control](agw/service.py). The Swift client uses [RemoteGatewayClient](../macos/Sources/GatewayCore/RemoteGatewayClient.swift).

For maintenance, read status, runtime-status and approvals. Require zero local and cloud activity, pending events, approvals and receipts. A successful prepare-stop response must match the managed process ID before stopping the LaunchAgent. Unknown activity blocks automatic replacement. Protocol version 2 supports safe shutdown. A running transport alone does not establish pairing or successful inference.
