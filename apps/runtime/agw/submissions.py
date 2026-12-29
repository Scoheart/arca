"""Explicit queued messages. Never replay work just because a client reconnects."""

import asyncio
import contextlib
import time

from . import assets
from .diagnostics import mark_model
from .protocol import apply_model_settings, text_input
from .store import page, uid
from .turn import Turn


def client_id(params, *, required=False):
    value = params.get("clientUserMessageId")
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError("Invalid submission ID")
    return value


def start_turn(host, meta, native, conn, params, delivery):
    """Admit work without yielding. SQLite commits the turn and queue together."""
    key = meta["id"]
    client = client_id(params)
    text = text_input(params)
    replay = host.store.duplicate(key, client)
    if replay:
        host.attach(key, conn)
        return {"turn": replay}
    if key in host.active:
        raise ValueError("Thread is busy")
    if len(host.active) >= host.cfg.limit:
        raise ValueError("Host concurrency limit reached")
    if host.active_count() >= host.global_limit:
        raise ValueError("Gateway concurrency limit reached")
    # The mobile composer includes its Codex execution defaults on every
    # send. Only take the text and model fields. The host owns all execution
    # policy, sandbox paths, network rules and per-command approvals.
    apply_model_settings(host.profile, meta, params, native=native)
    mark_model(host.profile, host.preference_version, meta)
    if host.workspace.cwd(meta["cwd"], stored=True) != meta["cwd"]:
        raise ValueError("Workspace moved")
    queue = meta.get("queued", [])
    queued = next((q for q in queue if q["clientUserMessageId"] == client), None)
    if queued:
        if text_input(queued) != text:
            raise ValueError("Invalid submission ID")
        queue.remove(queued)
    params = assets.prepare_input(host, meta, params)
    client = client_id(params)
    text = text_input(params)
    work = Turn(host, meta, native, conn, text, client)
    meta.update(updatedAt=int(time.time()), preview=meta["preview"] or text[:180])
    files = params.get("_agw_attachment_files", [])
    committed = False
    try:
        if files and client:
            committed = assets.commit_turn_refs(host, key, client, files)
        host.store.begin(meta, work.turn, client)
    except Exception:
        if committed:
            assets.rollback_turn_refs(host, key, client, files)
        else:
            assets.discard_uncommitted_files(host, key, files)
        raise
    work.attachment_files = files
    work.prompt_suffix = params.get("_agw_prompt_suffix", "")
    work.timing("turn/admitted")
    host.attach(key, conn)
    host.active[key] = work
    work.task = asyncio.create_task(work.execute(delivery.acknowledged))
    if queued:
        delivery.notify(key, "thread/queue/changed", threadId=key)
    return {"turn": work.start_view()}


def queue_request(host, meta, native, archived, conn, method, params, delivery):
    key = meta["id"]
    queue = meta.setdefault("queued", [])
    if method == "list":
        host.attach(key, conn)
        return page(queue, params)
    if archived:
        raise ValueError("Thread is archived")
    result = {}
    committed = False
    ident = params.get("queuedSubmissionId")
    item = next((x for x in queue if x["id"] == ident), None)
    if method == "add":
        client = client_id(params, required=True)
        text = text_input(params)
        if host.store.duplicate(key, client):
            raise ValueError("Submission already started")
        existing = next((x for x in queue if x["clientUserMessageId"] == client), None)
        if existing:
            host.attach(key, conn)
            return {"queuedSubmission": existing}
        if len(queue) >= 32 or sum(len(x["input"][0]["text"]) for x in queue) + len(text) > 256000:
            raise ValueError("Queue full")
        params = assets.prepare_input(host, meta, params)
        text = text_input(params)
        item = dict(
            clientUserMessageId=client,
            id=uid(),
            input=[{"type": "text", "text": text}],
            responsesapiClientMetadata=None,
        )
        files = params.get("_agw_attachment_files", [])
        if files:
            try:
                committed = assets.commit_turn_refs(host, key, client, files)
            except Exception:
                assets.discard_uncommitted_files(host, key, files)
                raise
        queue.append(item)
        result = {"queuedSubmission": item}
    elif method == "update" and item:
        previous = dict(item)
        client = item["clientUserMessageId"]
        supplied = params.get("clientUserMessageId")
        if supplied is not None and supplied != client:
            raise ValueError("Invalid submission ID")
        params = dict(params, clientUserMessageId=client)
        text = text_input(params)
        prospective_size = sum(len(x["input"][0]["text"]) for x in queue) - len(item["input"][0]["text"]) + len(text)
        if prospective_size > 256000:
            raise ValueError("Queue full")
        params = assets.prepare_input(host, meta, params, replace_existing=True)
        text = text_input(params)
        files = params.get("_agw_attachment_files", [])
        item["input"] = [{"type": "text", "text": text}]
        try:
            host.store.save(meta)
            assets.commit_turn_refs(host, key, client, files, replace=True)
        except Exception:
            item.clear()
            item.update(previous)
            host.store.save(meta)
            assets.discard_uncommitted_files(host, key, files)
            raise
        result = {"queuedSubmission": item}
    elif method == "delete":
        if item:
            queue.remove(item)
            host.store.save(meta)
            assets.commit_turn_refs(host, key, item["clientUserMessageId"], [], replace=True)
            host.attach(key, conn)
            delivery.notify(key, "thread/queue/changed", threadId=key)
            return {"deleted": True}
        result = {"deleted": bool(item)}
    elif method == "reorder":
        ids = params["queuedSubmissionIds"]
        by_id = {x["id"]: x for x in queue}
        if (
            not isinstance(ids, list)
            or len(ids) != len(queue)
            or set(ids) != set(by_id)
        ):
            raise ValueError("Invalid order")
        meta["queued"] = [by_id[i] for i in ids]
    elif method == "start" and queue:
        item = queue[0] if ident is None else item
        if not item:
            raise ValueError("Unknown submission")
        return start_turn(host, meta, native, conn, item, delivery)
    else:
        raise ValueError("Unknown submission")
    if len(queue) > 32 or sum(len(x["input"][0]["text"]) for x in queue) > 256000:
        raise ValueError("Queue full")
    try:
        host.store.save(meta)
    except Exception:
        if method == "add":
            if committed:
                assets.rollback_turn_refs(host, key, item["clientUserMessageId"], params.get("_agw_attachment_files", []))
            else:
                assets.discard_uncommitted_files(host, key, params.get("_agw_attachment_files", []))
            with contextlib.suppress(ValueError):
                queue.remove(item)
        raise
    host.attach(key, conn)
    delivery.notify(key, "thread/queue/changed", threadId=key)
    return result
