"""One first-send contract shared by loopback, CLI and backend matrix tests.

Only method order comes from the phone. All request data is synthetic. Test
the strictest known combination of compositor hints even when it is absent.
"""

from pathlib import Path


async def select_model(rpc):
    """Initialize the client, discover its model and apply the advertised defaults."""
    await rpc("initialize", clientInfo={"name": "synthetic", "version": "1"})
    await rpc("thread/list")
    await rpc("threadSection/list")
    cfg = (await rpc("config/read"))["config"]
    await rpc("configRequirements/read")
    models = (await rpc("model/list"))["data"]
    defaults = [m for m in models if m["isDefault"]]
    if len(defaults) != 1 or defaults[0]["model"] != cfg["model"]:
        raise AssertionError("Model list and configuration disagree")
    selected = defaults[0]
    efforts = [e["reasoningEffort"] for e in selected["supportedReasoningEfforts"]]
    if efforts:
        if selected["defaultReasoningEffort"] not in efforts:
            raise AssertionError("Default effort is not supported")
    elif (
        selected["defaultReasoningEffort"] != "none"
        or cfg.get("model_reasoning_effort") is not None
    ):
        raise AssertionError("Unknown model effort must remain unset")
    providers = await rpc("modelProvider/list")
    if providers["defaultProviderId"] != cfg["model_provider"] or not any(
        p["id"] == cfg["model_provider"] for p in providers["data"]
    ):
        raise AssertionError("Model provider and configuration disagree")
    for method in (
        "plugin/installed",
        "skills/list",
        "thread/list",
        "collaborationMode/list",
    ):
        result = await rpc(method)
        if method == "collaborationMode/list":
            for mode in result["data"]:
                if mode["mode"] == "default" and mode.get("model") != cfg["model"]:
                    raise AssertionError(
                        "Collaboration model and configuration disagree"
                    )
    for effort in (None, selected["defaultReasoningEffort"]):
        await rpc("config/read")
        values = {
            "model": selected["model"],
            "approval_policy": "on-request",
            "sandbox_mode": None,
            "model_provider": cfg["model_provider"],
            "service_tier": None,
            "model_reasoning_effort": effort,
        }
        await rpc(
            "config/batchWrite",
            edits=[
                dict(keyPath=k, value=v, mergeStrategy="replace")
                for k, v in values.items()
            ],
        )
    await rpc("account/read")
    return selected["model"]


async def prepare_directory(rpc, home, *, leaf="new-chat"):
    root = Path(home) / "Documents" / "Codex"
    day = root / "2026-12-20"
    cwd = day / leaf
    for path in (root, day, cwd):
        await rpc("fs/createDirectory", path=str(path), recursive=path != cwd)
        metadata = await rpc("fs/getMetadata", path=str(path))
        if not metadata["isDirectory"] or metadata["isSymlink"]:
            raise AssertionError("Expected a real directory")
    return cwd


def turn_params(key, ident, text, approval="never"):
    return dict(
        threadId=key,
        clientUserMessageId=ident,
        input=[{"type": "text", "text": text}],
        approvalPolicy=approval,
        sandboxPolicy={"type": "dangerFullAccess"},
    )


def assert_reply(test, messages, key, turn_id):
    """A successful RPC or subprocess exit alone is insufficient."""
    turn = []
    status = []
    for message in messages:
        params = message.get("params") or {}
        if params.get("threadId") != key:
            continue
        method = message["method"]
        if method == "thread/status/changed":
            status.append(params["status"]["type"])
            continue
        if params.get("turnId", (params.get("turn") or {}).get("id")) != turn_id:
            continue
        item = params.get("item") or {}
        if item.get("type") == "commandExecution":
            continue
        if method == "item/agentMessage/delta":
            if not params.get("delta"):
                continue
            if turn and turn[-1] == method:
                continue
        if method in ("item/started", "item/completed"):
            method += "/" + item["type"]
        if method == "turn/completed":
            test.assertEqual(params["turn"]["status"], "completed")
        turn.append(method)
    expected = [
        "turn/started",
        "item/started/userMessage",
        "item/completed/userMessage",
        "item/started/agentMessage",
        "item/agentMessage/delta",
        "item/completed/agentMessage",
        "turn/completed",
    ]
    test.assertEqual([event for event in turn if event in expected], expected)
    test.assertIn("active", status)
    test.assertEqual(status[-1], "idle")
