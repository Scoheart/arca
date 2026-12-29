"""Read-only projection helpers for paginated thread history."""


def completion_view(meta, turn):
    """Paginated clients merge the final answer. Legacy clients expect all items."""
    if meta.get("historyMode") != "paginated":
        return turn
    last = next((i for i in reversed(turn["items"]) if i["type"] == "agentMessage"), None)
    return dict(turn, items=[last] if last else [], itemsView="summary" if last else "notLoaded")


def project_phases(turn):
    """Repair old terminal labels on replay without mutating live or stored turns."""
    items = turn["items"]
    if not any(i.get("type") == "agentMessage" and i.get("phase") == "final_answer"
               for i in items[:-1]):
        return turn
    return dict(turn, items=[
        dict(i, phase="commentary") if n + 1 < len(items) and i.get("type") == "agentMessage"
        and i.get("phase") == "final_answer" else i
        for n, i in enumerate(items)
    ])


def item_view(turn, view):
    """Return a detached turn projection without changing persisted history."""
    if view is None or view == "full":
        selected = list(turn["items"])
        view = "full" if view is None else view
    elif view == "notLoaded":
        selected = []
    elif view == "summary":
        items = turn["items"]
        first_user = next(
            (item for item in items if item.get("type") == "userMessage"), None
        )
        last_agent = next(
            (item for item in reversed(items) if item.get("type") == "agentMessage"),
            None,
        )
        selected = [item for item in (first_user, last_agent) if item is not None]
    else:
        raise ValueError("Invalid items view")
    result = dict(turn, items=selected, itemsView=view)
    # This store has no separately persisted metadata facts. None means the
    # page did not supply them; an empty page would falsely claim completeness.
    result["metadata"] = None
    return result


def validate_turns_params(params, *, default_view="full", allow_cursor=True):
    if not isinstance(params, dict):
        raise TypeError("Invalid turns page")
    direction = params.get("sortDirection")
    if direction is not None and direction not in ("asc", "desc"):
        raise ValueError("Invalid sort direction")
    view = params.get("itemsView")
    if view is None:
        view = default_view
    if view not in ("summary", "full", "notLoaded"):
        raise ValueError("Invalid items view")
    limit = params.get("limit")
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("Invalid turns page limit")
    if not allow_cursor and params.get("cursor") not in (None, ""):
        raise ValueError("Initial turns page does not accept a cursor")
    return view


def turns_page(turns, params, *, default_view="full", allow_cursor=True, inclusive=False):
    """Page turns in the App Server default newest-first order."""
    view = validate_turns_params(
        params, default_view=default_view, allow_cursor=allow_cursor
    )
    rows = list(turns)
    if params.get("sortDirection") in (None, "desc"):
        rows.reverse()
    anchor = params.get("_inclusiveItemId")
    if anchor is not None:
        index = next((i for i, turn in enumerate(rows) if turn.get("id") == anchor), None)
        if index is None:
            raise ValueError("Invalid cursor")
        rows = rows[index:]
        params = dict(params)
        params.pop("cursor", None)
    from .store import page

    result = page(rows, params, inclusive=inclusive)
    result["data"] = [item_view(turn, view) for turn in result["data"]]
    return result


def item_entry(turn_id, item):
    entry = dict(turnId=turn_id, item=item, outputDeferred=False)
    for field in ("startedAtMs", "completedAtMs"):
        if field in item:
            entry[field] = item[field]
    return entry


def with_reverse_cursor(result, kind, thread_id):
    # Reversing direction includes the first record, even on the first page.
    if result["data"]:
        first = result["data"][0]
        ident = first["item"]["id"] if kind == "item" else first["id"]
        result["backwardsCursor"] = f"at:{kind}:{thread_id}:{ident}"
    return result


def read_items(turns, params):
    turn_id = params.get("turnId")
    item_ids = params.get("itemIds")
    if not isinstance(turn_id, str) or not turn_id:
        raise ValueError("A turn ID is required")
    if (
        not isinstance(item_ids, list)
        or not 1 <= len(item_ids) <= 100
        or any(not isinstance(item_id, str) or not item_id for item_id in item_ids)
    ):
        raise ValueError("Expected 1 to 100 item IDs")
    turn = next((row for row in turns if row["id"] == turn_id), None)
    if turn is None:
        raise ValueError("Unknown item turn")
    wanted = set(item_ids)
    return {
        "data": [
            item_entry(turn_id, item)
            for item in turn["items"]
            if item["id"] in wanted
        ]
    }


def resume_head(thread_id, turn_id, item_id):
    """Both opaque start cursors include the newest row, unlike page continuations."""
    return {
        "turnsBackwardsCursor": f"at:turn:{thread_id}:{turn_id}" if turn_id else None,
        "itemsBackwardsCursor": f"at:item:{thread_id}:{item_id}" if item_id else None,
    }


def from_head(params, kind, thread_id):
    cursor = params.get("cursor")
    if not isinstance(cursor, str) or not cursor.startswith("at:"):
        return params
    prefix = f"at:{kind}:{thread_id}:"
    if not cursor.startswith(prefix) or len(cursor) == len(prefix):
        raise ValueError("Invalid history cursor")
    return dict(params, cursor=cursor[len(prefix):], sortDirection=params.get("sortDirection") or "desc")
