"""Host-local thread library, project, section, search and read-state APIs.

All mutable catalog state is kept in lazily-created SQLite tables alongside the
host's existing session store. Project roots are logical registrations only;
the module never creates or scans arbitrary filesystem paths.
"""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import re
import uuid

from . import protocol as rpc
from .store import dump, ms
from .workspace import PROJECTLESS


METHODS = frozenset(
    {
        "thread/search",
        "thread/search/cancel",
        "thread/search/stream",
        "thread/search/stream/cancel",
        "thread/searchOccurrences",
        "thread/timeline/list",
        "thread/metadata/list",
        "thread/metadata/update",
        "thread/readState/update",
        "getConversationSummary",
        "threadSection/list",
        "threadSection/create",
        "threadSection/update",
        "threadSection/delete",
        "thread/section/move",
        "project/list",
        "project/read",
        "project/create",
        "project/import",
        "project/update",
        "project/delete",
        "project/move",
    }
)

_CONNECTIONS: dict[str, dict[int, object]] = {}
_SEARCHES: dict[tuple[str, int, bool, int | str], asyncio.Event] = {}
_DEFAULT_SECTION_KEY = "default-section"
_SECRET_URL = re.compile(r"://[^/]+@|[?#]", re.ASCII)
# Codex state/src/lib.rs reserves this identity even before the first list.
# Keep it independent of the optional host default and user-created sections.
PINNED_ID = "01984de2-8f74-7c91-a3b2-5c5e937cf318"


def _pinned():
    return {"id": PINNED_ID, "name": "Pinned", "appearance": None}


def section_clients(host):
    return tuple(_CONNECTIONS.get(_host_key(host), {}).values())



def _host_key(host) -> str:
    profile = host.profile
    value = [str(getattr(host, "account", "")), str(profile.key), str(profile.root)]
    return hashlib.sha256(dump(value).encode()).hexdigest()


def _import_legacy_pins(db, key):
    # Old WSL stores were already scoped by account/profile on disk. Claim
    # their unscoped rows once per database, even if the workspace changes.
    columns = {row[1] for row in db.execute("PRAGMA table_info(pinned_threads)")}
    if not {"thread", "position", "entered_at"} <= columns:
        return
    db.execute("SAVEPOINT legacy_pins")
    try:
        claimed = db.execute(
            "INSERT OR IGNORE INTO agw_library_settings(host,setting,value) "
            "VALUES('', 'legacy-pins-v1', ?)", (dump(key),)
        )
        if claimed.rowcount:
            # Keep explicit unpins, custom sections and existing pin order.
            # Archived source threads still serve as insertion anchors.
            db.execute(
                """INSERT INTO agw_library_memberships
                   (host,thread_id,section_id,entered_at,position,manual_order)
                   SELECT ?, p.thread, ?, p.entered_at,
                          (SELECT COALESCE(MAX(position), -1)
                           FROM agw_library_memberships WHERE host=? AND section_id=?)
                          + ROW_NUMBER() OVER (ORDER BY p.position, p.thread), 1
                   FROM pinned_threads p JOIN threads t ON t.id=p.thread
                   WHERE NOT EXISTS (SELECT 1 FROM agw_library_memberships m
                                     WHERE m.thread_id=p.thread)""",
                (key, PINNED_ID, key, PINNED_ID),
            )
    except Exception:
        db.execute("ROLLBACK TO legacy_pins")
        raise
    finally:
        db.execute("RELEASE legacy_pins")


def _db(host):
    db = host.store.db
    if getattr(host.store, "_agw_library_ready", False):
        return db
    db.execute(
        """CREATE TABLE IF NOT EXISTS agw_library_projects (
            host TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL,
            roots TEXT NOT NULL, metadata TEXT NOT NULL, position INTEGER NOT NULL,
            created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
            PRIMARY KEY(host,id))"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS agw_library_project_keys (
            host TEXT NOT NULL, idempotency_key TEXT NOT NULL, project_id TEXT NOT NULL,
            PRIMARY KEY(host,idempotency_key))"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS agw_library_sections (
            host TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL,
            appearance TEXT, position INTEGER NOT NULL, is_default INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(host,id))"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS agw_library_memberships (
            host TEXT NOT NULL, thread_id TEXT NOT NULL, section_id TEXT,
            entered_at INTEGER, position INTEGER NOT NULL DEFAULT 0,
            manual_order INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(host,thread_id))"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS agw_library_settings (
            host TEXT NOT NULL, setting TEXT NOT NULL, value TEXT NOT NULL,
            PRIMARY KEY(host,setting))"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS agw_library_thread_metadata (
            host TEXT NOT NULL, thread_id TEXT NOT NULL, value TEXT NOT NULL,
            PRIMARY KEY(host,thread_id))"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS agw_library_read_state (
            host TEXT NOT NULL, thread_id TEXT NOT NULL, activity INTEGER NOT NULL,
            nonce TEXT NOT NULL, unread INTEGER NOT NULL, latest_signature TEXT,
            PRIMARY KEY(host,thread_id))"""
    )
    columns = {row[1] for row in db.execute("PRAGMA table_info(agw_library_read_state)")}
    if "latest_signature" not in columns:
        db.execute("ALTER TABLE agw_library_read_state ADD COLUMN latest_signature TEXT")
    _import_legacy_pins(db, _host_key(host))
    host.store._agw_library_ready = True
    return db


def _default_project_id(host) -> str:
    return rpc.project_id(host.profile)


def _project_id(host, meta) -> str | None:
    # Older hosts assigned every scratch chat to the profile's project.
    # Projectless aliases are presentation-only. Never change stored cwd.
    value = meta.get("projectId") or _default_project_id(host)
    if meta.get("_explicitProject") or value != _default_project_id(host):
        return value
    root = Path(host.profile.root)
    cwd = Path(meta.get("cwd") or root)
    if any(cwd.is_relative_to(base / PROJECTLESS) for base in (root, root.parent, Path.home())):
        return None
    return value


def _default_project(host) -> dict:
    project = rpc.project(host.profile)
    project.update(position=0, recencyAt=None)
    return project


def _project_row(row) -> dict:
    return {
        "id": row[0],
        "name": row[1],
        "roots": json.loads(row[2]),
        "metadata": json.loads(row[3]),
        "position": row[4],
        "createdAt": row[5],
        "updatedAt": row[6],
        "recencyAt": row[6],
    }


def _custom_projects(host) -> list[dict]:
    key = _host_key(host)
    rows = _db(host).execute(
        "SELECT id,name,roots,metadata,position,created_at,updated_at "
        "FROM agw_library_projects WHERE host=? ORDER BY position,created_at,id",
        (key,),
    ).fetchall()
    return [_project_row(row) for row in rows]


def _read_project(host, project_id: str) -> dict:
    if project_id == _default_project_id(host):
        return _default_project(host)
    for project in _custom_projects(host):
        if project["id"] == project_id:
            return project
    raise ValueError("Unknown project")


def _page(items: list, params: dict, *, prefix: str, key=lambda item: item["id"]):
    limit = params.get("limit", 50)
    if limit is None:
        limit = 50
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Invalid page limit")
    cursor = params.get("cursor")
    offset = 0
    if cursor:
        if not isinstance(cursor, str):
            raise ValueError("Invalid cursor")
        match = re.fullmatch(re.escape(prefix) + r"(0|[1-9][0-9]*)", cursor)
        if not match:
            raise ValueError("Invalid cursor")
        offset = int(match.group(1))
    data = items[offset : offset + limit]
    next_offset = offset + len(data)
    return {
        "data": data,
        "nextCursor": f"{prefix}{next_offset}" if next_offset < len(items) else None,
    }


def _validate_project_roots(host, roots) -> list[dict]:
    if not isinstance(roots, list) or not roots or len(roots) > 16:
        raise ValueError("Invalid project roots")
    allowed_root = host.profile.root.resolve(strict=True)
    result = []
    for entry in roots:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise ValueError("Invalid project root")
        path = entry["path"]
        if not path or "\0" in path:
            raise ValueError("Invalid project root")
        from pathlib import Path

        candidate = Path(path)
        if not candidate.is_absolute():
            raise ValueError("Project root must be absolute")
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError):
            raise ValueError("Project root does not exist") from None
        if not resolved.is_dir() or not resolved.is_relative_to(allowed_root):
            raise ValueError("Project root is outside the authorized workspace")
        result.append({"path": str(resolved)})
    if len({root["path"] for root in result}) != len(result):
        raise ValueError("Duplicate project root")
    return result


def _project_params(host, params, *, update=False) -> tuple[str, list, dict]:
    name = params.get("name")
    if not update and (not isinstance(name, str) or not name.strip() or len(name) > 200):
        raise ValueError("Invalid project name")
    if update and name is not None and (
        not isinstance(name, str) or not name.strip() or len(name) > 200
    ):
        raise ValueError("Invalid project name")
    current = _read_project(host, params.get("projectId")) if update else None
    if "roots" in params and params["roots"] is not None:
        roots = _validate_project_roots(host, params["roots"])
    elif update:
        roots = current["roots"]
    else:
        roots = _validate_project_roots(host, params.get("roots"))
    metadata = params.get("metadata", current["metadata"] if current else {})
    if metadata is None and update:
        metadata = current["metadata"]
    if not isinstance(metadata, dict) or len(metadata) > 128:
        raise ValueError("Invalid project metadata")
    if any(
        not isinstance(k, str) or not isinstance(v, str) or len(k) > 256 or len(v) > 4096
        for k, v in metadata.items()
    ):
        raise ValueError("Invalid project metadata")
    if update and name is None:
        name = current["name"]
    return name.strip(), roots, metadata


def _section_record(row) -> dict:
    return {"id": row[0], "name": row[1], "appearance": json.loads(row[2]) if row[2] else None}


def _default_section_id(host, *, create=True):
    db = _db(host)
    key = _host_key(host)
    row = db.execute(
        "SELECT value FROM agw_library_settings WHERE host=? AND setting=?",
        (key, _DEFAULT_SECTION_KEY),
    ).fetchone()
    if row:
        return json.loads(row[0])
    if not create:
        return None
    section_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "agent-gateway-section:" + key))
    with db:
        db.execute(
            "INSERT OR IGNORE INTO agw_library_sections(host,id,name,appearance,position,is_default) "
            "VALUES(?,?,?,?,0,1)",
            (key, section_id, "Agent Gateway", None),
        )
        db.execute(
            "INSERT OR IGNORE INTO agw_library_settings(host,setting,value) VALUES(?,?,?)",
            (key, _DEFAULT_SECTION_KEY, json.dumps(section_id)),
        )
    value = db.execute(
        "SELECT value FROM agw_library_settings WHERE host=? AND setting=?",
        (key, _DEFAULT_SECTION_KEY),
    ).fetchone()
    return json.loads(value[0])


def _membership(host, meta):
    db = _db(host)
    key = _host_key(host)
    row = db.execute(
        "SELECT section_id,entered_at,position,manual_order FROM agw_library_memberships "
        "WHERE host=? AND thread_id=?",
        (key, meta["id"]),
    ).fetchone()
    if row:
        section_id, entered_at, position, manual = row
        if manual or section_id is not None:
            section = None
            if section_id == PINNED_ID:
                section = _pinned()
            elif section_id:
                found = db.execute(
                    "SELECT id,name,appearance FROM agw_library_sections WHERE host=? AND id=?",
                    (key, section_id),
                ).fetchone()
                section = _section_record(found) if found else None
            return section, entered_at, position, True
    if not meta.get("projectId"):
        default_id = _default_section_id(host, create=False)
        if default_id:
            found = db.execute(
                "SELECT id,name,appearance FROM agw_library_sections WHERE host=? AND id=?",
                (key, default_id),
            ).fetchone()
            if found:
                return _section_record(found), None, int(meta.get("updatedAt") or 0), False
    return None, None, 0, False


def thread_filter(host, params, meta) -> bool:
    """Pure read filter for Host.list_threads; it never changes library state."""
    if "projectId" in params:
        wanted = params["projectId"] or None
        if wanted != _project_id(host, meta):
            return False
    if "sectionId" in params:
        wanted_section = params["sectionId"] or None
        section, _entered, _position, _manual = _membership(host, meta)
        current = section["id"] if section else None
        if current != wanted_section:
            return False
    return True


def thread_sort_position(host, meta) -> int:
    """Position for the `section_position` thread-list sort key."""
    section, _entered, position, manual = _membership(host, meta)
    if section is None:
        return int(meta.get("updatedAt") or 0)
    return int(position if manual else meta.get("updatedAt") or 0)


def decorate(host, meta, result) -> None:
    """Add only local catalog fields to a detached Host.view dictionary."""
    result["projectId"] = _project_id(host, meta)
    section, entered_at, _position, _manual = _membership(host, meta)
    result["section"] = section
    result["sectionEnteredAt"] = entered_at
    value = _metadata(host, meta["id"])
    result["gitInfo"] = value["gitInfo"]
    result["daybreakEnabled"] = value["daybreakEnabled"]


def _metadata(host, thread_id):
    row = _db(host).execute(
        "SELECT value FROM agw_library_thread_metadata WHERE host=? AND thread_id=?",
        (_host_key(host), thread_id),
    ).fetchone()
    return json.loads(row[0]) if row else {"gitInfo": None, "daybreakEnabled": None}


def _read_state(host, meta):
    key = _host_key(host)
    db = _db(host)
    row = db.execute(
        "SELECT activity,nonce,unread,latest_signature FROM agw_library_read_state WHERE host=? AND thread_id=?",
        (key, meta["id"]),
    ).fetchone()
    activity, nonce, unread, previous_signature = row if row else (None, None, False, None)
    current = int(meta.get("updatedAt") or 0)
    latest_signature = _latest_turn_signature(host, meta["id"])
    revision = hashlib.sha256(
        dump([meta["id"], current, latest_signature, nonce]).encode()
    ).hexdigest()
    # Older rows have no turn signature. Keep their historical timestamp
    # behavior until a user writes a new read receipt with the new column.
    changed_since_read = (
        activity != current
        or (previous_signature is not None and previous_signature != dump(latest_signature))
    )
    visible_unread = bool(row and (unread or changed_since_read))
    return {
        "firstUnread": {"type": "threadStart"} if visible_unread else None,
        "revision": revision,
    }


def _latest_turn_signature(host, thread_id):
    row = host.store.db.execute(
        "SELECT body FROM turns WHERE thread=? ORDER BY rowid DESC LIMIT 1", (thread_id,)
    ).fetchone()
    if not row:
        return None
    latest = json.loads(row[0])
    return [latest.get("id"), latest.get("status"), latest.get("completedAt")]


def read_state(host, meta):
    """Return the versioned local receipt used by thread/readState/update."""
    return _read_state(host, meta)


def delete_thread(host, thread_id):
    """Remove per-thread catalog rows after the owning session is deleted."""
    key = _host_key(host)
    db = _db(host)
    with db:
        for table in (
            "agw_library_memberships",
            "agw_library_thread_metadata",
            "agw_library_read_state",
        ):
            db.execute(
                f"DELETE FROM {table} WHERE host=? AND thread_id=?",
                (key, thread_id),
            )


def prepare_start(host, params):
    project_id = params.get("projectId")
    if not project_id or project_id == _default_project_id(host):
        return params
    project = _read_project(host, project_id)
    roots = [root["path"] for root in project["roots"]]
    cwd = params.get("cwd")
    if cwd is None:
        cwd = roots[0]
    resolved = _authorized_path(host, cwd)
    if not any(_inside(resolved, root) for root in roots):
        raise ValueError("Thread directory is outside the selected project")
    prepared = dict(params)
    prepared["cwd"] = resolved
    prepared["projectId"] = _default_project_id(host)
    return prepared


def finish_start(host, params, meta) -> None:
    project_id = params.get("projectId")
    if not project_id:
        meta["projectId"] = _default_project_id(host)
        return
    if project_id == _default_project_id(host):
        meta["_explicitProject"] = True
        meta["projectId"] = project_id
        return
    project = _read_project(host, project_id)
    if not any(_inside(meta.get("cwd", ""), root["path"]) for root in project["roots"]):
        raise ValueError("Thread directory is outside the selected project")
    meta["projectId"] = project_id


def _inside(path, root):
    from pathlib import Path

    try:
        return Path(path).resolve(strict=True).is_relative_to(Path(root).resolve(strict=True))
    except (OSError, RuntimeError, TypeError):
        return False


def _authorized_path(host, value):
    from pathlib import Path

    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError("Invalid project directory")
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = host.profile.root / candidate
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ValueError("Project directory does not exist") from None
    if not resolved.is_dir() or not resolved.is_relative_to(host.profile.root.resolve(strict=True)):
        raise ValueError("Project directory is outside the authorized workspace")
    return str(resolved)


def _cursor_key(value) -> str:
    return dump(value)


def _cursor_encode(anchor, scope, *, direction="asc", inclusive=False):
    raw = dump({"anchor": anchor, "direction": direction, "inclusive": inclusive, "scope": scope})
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _cursor_decode(cursor, scope, direction):
    if not isinstance(cursor, str) or len(cursor) > 4096:
        raise ValueError("Invalid history cursor")
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        value = json.loads(raw)
    except (ValueError, TypeError, json.JSONDecodeError):
        raise ValueError("Invalid history cursor") from None
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("anchor"), str)
        or value.get("direction") != direction
        or value.get("scope") != scope
        or type(value.get("inclusive", False)) is not bool
    ):
        raise ValueError("Invalid history cursor")
    return value


def decode_turn_cursor(thread_id, cursor):
    """Decode an occurrence anchor for Host's existing turns-page cursor.

    The source cursor is scoped to the thread, ascending, and inclusive so the
    matching turn remains on the page.  Returning a copy with the regular
    history scope lets the caller validate it before passing it to turns_page.
    """
    value = _cursor_decode(cursor, f"turns:{thread_id}", "asc")
    if value.get("direction") != "asc" or not value.get("inclusive"):
        raise ValueError("Invalid turn cursor")
    return {"itemId": value["anchor"], "inclusive": True}


def _paginate(items, params, *, scope, key, direction="asc", default_limit=50, max_limit=500):
    if direction not in ("asc", "desc"):
        raise ValueError("Invalid sort direction")
    limit = params.get("limit", default_limit)
    if limit is None:
        limit = default_limit
    if type(limit) is not int or not 1 <= limit <= max_limit:
        raise ValueError("Invalid page limit")
    ordered = list(items) if direction == "asc" else list(reversed(items))
    offset = 0
    cursor = params.get("cursor")
    if cursor:
        parsed = _cursor_decode(cursor, scope, direction)
        index = next((i for i, item in enumerate(ordered) if key(item) == parsed["anchor"]), None)
        if index is None:
            raise ValueError("Invalid history cursor")
        offset = index + (0 if parsed.get("inclusive") else 1)
    rows = ordered[offset : offset + limit]
    backwards = _cursor_encode(key(rows[0]), scope, direction=direction) if rows else None
    next_cursor = (
        _cursor_encode(key(rows[-1]), scope, direction=direction)
        if rows and offset + len(rows) < len(ordered)
        else None
    )
    return {"data": rows, "backwardsCursor": backwards, "nextCursor": next_cursor}


def _visible_text(item):
    kind = item.get("type")
    if kind == "agentMessage":
        return item.get("text", "") if isinstance(item.get("text"), str) else ""
    if kind != "userMessage":
        return ""
    content = item.get("content")
    if not isinstance(content, list):
        return ""
    return "\n".join(
        part.get("text", "")
        for part in content
        if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str)
    )


def _snippet(text, query):
    match = re.search(re.escape(query), text, re.IGNORECASE)
    if not match:
        return None
    start = max(0, match.start() - 70)
    end = match.end()
    snippet = text[start : end + 100]
    start_units = len(text[start : match.start()].encode("utf-16-le")) // 2
    match_units = len(match.group(0).encode("utf-16-le")) // 2
    return {
        "snippet": snippet,
        "snippetMatchRange": {"start": start_units, "end": start_units + match_units},
    }


def _search_query(value, *, stream=False):
    if not isinstance(value, str):
        raise ValueError("Expected a search term")
    query = value.strip()
    if not query or len(query) > 1024 or (stream and len(query.encode("utf-8")) > 65536):
        raise ValueError("Expected a search term of 1 to 1024 characters")
    return query


def _turns(host, meta):
    try:
        return host.view(meta, True).get("turns", [])
    except (AttributeError, KeyError, TypeError):
        return host.store.turns(meta["id"])


def _search_request_key(host, conn, stream, request_id):
    return (_host_key(host), id(conn), stream, request_id)


def _track_connection(host, conn):
    key = _host_key(host)
    _CONNECTIONS.setdefault(key, {})[id(conn)] = conn


def disconnect(host, conn) -> None:
    """Synchronously discard client search state; conn=None closes a Host."""
    key = _host_key(host)
    connections = _CONNECTIONS.get(key, {})
    if conn is None:
        target_ids = set(connections)
        _CONNECTIONS.pop(key, None)
    else:
        target_ids = {id(conn)}
        connections.pop(id(conn), None)
        if not connections:
            _CONNECTIONS.pop(key, None)
    for search_key, event in list(_SEARCHES.items()):
        if search_key[0] == key and search_key[1] in target_ids:
            event.set()
            _SEARCHES.pop(search_key, None)


async def _broadcast(host, method, params):
    key = _host_key(host)
    for conn in tuple(_CONNECTIONS.get(key, {}).values()):
        try:
            await conn({"method": method, "params": params})
        except (OSError, RuntimeError, TimeoutError, TypeError):
            disconnect(host, conn)


def _thread_summary(thread):
    return {
        "thread": thread,
        "snippet": thread.get("preview") or thread.get("name") or "",
    }


async def _search(host, conn, params, delivery, *, stream):
    query = _search_query(params.get("searchTerm"), stream=stream)
    if delivery.request_id is None or type(delivery.request_id) not in (int, str):
        raise ValueError("Missing search request ID")
    if params.get("sortKey") not in (None, "created_at", "updated_at", "recency_at"):
        raise ValueError("Invalid search sort key")
    direction = params.get("sortDirection") or "desc"
    if direction not in ("asc", "desc"):
        raise ValueError("Invalid sort direction")
    archived = params.get("archived") is True
    if params.get("archived") not in (None, True, False):
        raise ValueError("Invalid archived filter")
    source_kinds = params.get("sourceKinds")
    if source_kinds is not None and (
        not isinstance(source_kinds, list)
        or any(not isinstance(item, str) for item in source_kinds)
    ):
        raise ValueError("Invalid source filter")
    event = asyncio.Event()
    request_key = _search_request_key(host, conn, stream, delivery.request_id)
    _SEARCHES[request_key] = event
    matches = []
    try:
        rows = host.store.list(archived)
        sort_field = {"created_at": "createdAt", "updated_at": "updatedAt", "recency_at": "recencyAt"}.get(params.get("sortKey") or "created_at")
        for index, meta in enumerate(rows):
            if index % 16 == 0:
                await asyncio.sleep(0)
                if event.is_set():
                    raise ValueError("Search cancelled")
            source = meta.get("source", "appServer")
            if source_kinds and source not in source_kinds:
                continue
            snippets = []
            for turn in _turns(host, meta):
                for item in turn.get("items", []):
                    snippet = _snippet(_visible_text(item), query)
                    if snippet:
                        snippets.append(snippet["snippet"])
            if not snippets:
                snippet = _snippet((meta.get("name") or "") + " " + (meta.get("preview") or ""), query)
                if snippet:
                    snippets.append(snippet["snippet"])
            if snippets:
                view = host.view(meta) if hasattr(host, "view") else dict(meta)
                decorate(host, meta, view)
                hit = {"thread": view, "snippet": snippets[0]}
                matches.append(hit)
                if stream and len(matches) <= 5:
                    await conn({
                        "method": "thread/search/partial",
                        "params": {"data": [hit], "requestId": delivery.request_id},
                    })
        if event.is_set():
            raise ValueError("Search cancelled")
        matches.sort(
            key=lambda hit: (
                (hit["thread"].get(sort_field) or hit["thread"].get("updatedAt") or 0),
                hit["thread"].get("id", ""),
            ),
            reverse=direction == "desc",
        )
        scope = "search:" + hashlib.sha256(
            dump([query, archived, params.get("sortKey"), source_kinds]).encode()
        ).hexdigest()
        return _paginate(
            matches,
            params,
            scope=scope,
            direction=direction,
            key=lambda hit: hit["thread"]["id"],
        )
    finally:
        _SEARCHES.pop(request_key, None)


def _get_thread(host, thread_id):
    if not isinstance(thread_id, str) or not thread_id:
        raise ValueError("Invalid thread ID")
    meta, _native, _archived = host.store.read(thread_id)
    return meta


def _metadata_facts(turns):
    entries = []
    for turn in turns:
        user_seen = False
        for ordinal, item in enumerate(turn.get("items", [])):
            common = {
                "firstSeenOrdinal": ordinal,
                "sourceItemId": item.get("id"),
                "turnId": turn["id"],
            }
            if item.get("type") == "userMessage":
                if not user_seen:
                    user_seen = True
                    continue
                content = item.get("content", [])
                for content_index, part in enumerate(content if isinstance(content, list) else []):
                    if not isinstance(part, dict):
                        continue
                    extra = {"contentIndex": content_index}
                    if content_index == 0 and item.get("clientId"):
                        extra["clientId"] = item["clientId"]
                    if part.get("type") in ("image", "localImage"):
                        record = {"type": "steerInlineImage", **extra}
                    elif part.get("type") in ("text", "inputText"):
                        record = {"type": "steer", "input": part, **extra}
                    elif part.get("type") in ("file", "localFile") and isinstance(part.get("path"), str):
                        record = {"type": "attachment", "path": part["path"]}
                    else:
                        continue
                    entries.append({**common, "record": record})
            elif item.get("type") == "webSearch":
                entries.append({
                    **common,
                    "record": {
                        "type": "webSearch",
                        "query": item.get("query"),
                        "queries": item.get("queries", []),
                        "viewedUrl": None,
                        "links": [],
                    },
                })
    return entries


def _timeline(turns):
    entries = []
    for turn in turns:
        turn_id = turn["id"]
        started = turn.get("startedAt")
        entries.append({
            "type": "turnStarted", "position": len(entries), "turnId": turn_id,
            "startedAt": started, "started_at": started, "turn_id": turn_id,
        })
        for item in turn.get("items", []):
            entries.append({"type": "item", "position": len(entries), "turnId": turn_id, "item": item})
        if turn.get("status") != "inProgress":
            completed = turn.get("completedAt")
            duration = turn.get("durationMs")
            entries.append({
                "type": "turnCompleted", "position": len(entries), "turnId": turn_id,
                "status": turn.get("status"), "error": turn.get("error"),
                "startedAt": started, "completedAt": completed, "durationMs": duration,
                "started_at": started, "turn_id": turn_id,
                "completed_at": completed, "duration_ms": duration,
            })
    return entries


def _project_event(host, conn, project_id, change_type):
    return _broadcast(host, "project/changed", {"projectId": project_id, "changeType": change_type})


def _create_project(host, params):
    name, roots, metadata = _project_params(host, params)
    key = _host_key(host)
    idem = params.get("idempotencyKey")
    if not isinstance(idem, str) or not idem.strip() or len(idem) > 256:
        raise ValueError("Invalid project idempotency key")
    db = _db(host)
    existing = db.execute(
        "SELECT project_id FROM agw_library_project_keys WHERE host=? AND idempotency_key=?",
        (key, idem),
    ).fetchone()
    if existing:
        return _read_project(host, existing[0])
    if _default_project_id(host) in {project["id"] for project in _custom_projects(host)}:
        raise ValueError("Invalid project identity")
    now = int(__import__("time").time())
    project_id = str(uuid.uuid4())
    projects = _custom_projects(host)
    with db:
        db.execute(
            "INSERT INTO agw_library_projects(host,id,name,roots,metadata,position,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (key, project_id, name, dump(roots), dump(metadata), len(projects) + 1, now, now),
        )
        db.execute(
            "INSERT INTO agw_library_project_keys(host,idempotency_key,project_id) VALUES(?,?,?)",
            (key, idem, project_id),
        )
    return _read_project(host, project_id)


async def handle(host, conn, method, p, delivery) -> dict:
    _track_connection(host, conn)
    db = _db(host)
    key = _host_key(host)
    if method == "thread/search":
        return await _search(host, conn, p, delivery, stream=False)
    if method == "thread/search/stream":
        return await _search(host, conn, p, delivery, stream=True)
    if method in ("thread/search/cancel", "thread/search/stream/cancel"):
        request_id = p.get("requestId")
        if type(request_id) not in (int, str):
            raise ValueError("Invalid search request ID")
        stream = method == "thread/search/stream/cancel"
        event = _SEARCHES.get(_search_request_key(host, conn, stream, request_id))
        if event:
            event.set()
        return {}
    if method == "thread/searchOccurrences":
        meta = _get_thread(host, p.get("threadId"))
        query = _search_query(p.get("searchTerm"))
        matches = []
        for turn in _turns(host, meta):
            for item in turn.get("items", []):
                snippet = _snippet(_visible_text(item), query)
                if snippet:
                    anchor = _cursor_encode(turn["id"], f"turns:{meta['id']}", inclusive=True)
                    matches.append({
                        **snippet, "itemId": item["id"], "turnId": turn["id"], "turnCursor": anchor,
                    })
        scope = f"hits:{meta['id']}:" + hashlib.sha256(query.encode()).hexdigest()
        return _paginate(
            matches, p, scope=scope,
            key=lambda row: _cursor_key([row["turnId"], row["itemId"]]),
        )
    if method == "thread/timeline/list":
        meta = _get_thread(host, p.get("threadId"))
        entries = _timeline(_turns(host, meta))
        page = _paginate(
            entries, p, scope=f"timeline:{meta['id']}",
            key=lambda row: _cursor_key([row["turnId"], row["type"], row.get("item", {}).get("id") if row["type"] == "item" else None]),
        )
        return {"activeRealtimeSessionAtPageStart": None, **page}
    if method == "thread/metadata/list":
        meta = _get_thread(host, p.get("threadId"))
        turns = _turns(host, meta)
        selected = turns
        turn_id = p.get("turnId")
        if turn_id is not None:
            selected = [turn for turn in turns if turn.get("id") == turn_id]
            if not selected:
                raise ValueError("Unknown metadata turn")
        else:
            selected = list(reversed(turns))
        facts = _metadata_facts(selected)
        scope = f"metadata:{meta['id']}:{turn_id or ''}"
        result = _paginate(facts, p, scope=scope, key=lambda row: _cursor_key([
            row["turnId"], row.get("sourceItemId"), row["record"].get("contentIndex"),
        ]), max_limit=128, default_limit=128)
        return {"data": result["data"], "nextCursor": result["nextCursor"], "unavailableTurnIds": []}
    if method == "thread/metadata/update":
        meta = _get_thread(host, p.get("threadId"))
        value = _metadata(host, meta["id"])
        if p.get("gitInfo") is not None:
            patch = p["gitInfo"]
            if not isinstance(patch, dict) or set(patch) - {"branch", "originUrl", "sha"}:
                raise ValueError("Invalid git metadata")
            current = dict(value["gitInfo"] or {"branch": None, "originUrl": None, "sha": None})
            for field, item in patch.items():
                if item is not None and (not isinstance(item, str) or not item.strip() or len(item) > 2048):
                    raise ValueError("Invalid git metadata")
                if field == "originUrl" and item and _SECRET_URL.search(item):
                    raise ValueError("Use a credential-free Git origin URL")
                current[field] = item.strip() if isinstance(item, str) else None
            value["gitInfo"] = current
        if p.get("daybreakEnabled") is not None:
            if type(p["daybreakEnabled"]) is not bool:
                raise ValueError("Invalid daybreak setting")
            value["daybreakEnabled"] = p["daybreakEnabled"]
        if "projectId" in p and p["projectId"] is not None:
            requested = p["projectId"] or _default_project_id(host)
            _read_project(host, requested)
            meta["_explicitProject"] = bool(p["projectId"])
            meta["projectId"] = requested
            host.store.save(meta)
            if p["projectId"]:
                await conn({"method": "thread/project/updated", "params": {"projectId": requested, "threadId": meta["id"]}})
        with db:
            db.execute(
                "INSERT INTO agw_library_thread_metadata(host,thread_id,value) VALUES(?,?,?) "
                "ON CONFLICT(host,thread_id) DO UPDATE SET value=excluded.value",
                (key, meta["id"], dump(value)),
            )
        thread = host.view(meta) if hasattr(host, "view") else dict(meta)
        decorate(host, meta, thread)
        return {"thread": thread}
    if method == "thread/readState/update":
        meta = _get_thread(host, p.get("threadId"))
        operation = p.get("operation")
        if not isinstance(operation, dict) or operation.get("type") not in ("read", "unread"):
            raise ValueError("Invalid read state operation")
        current = _read_state(host, meta)
        if not isinstance(p.get("expectedRevision"), str) or current["revision"] != p["expectedRevision"]:
            raise ValueError("Thread changed. Refresh before changing read state.")
        unread = operation["type"] == "unread"
        with db:
            db.execute(
                "INSERT INTO agw_library_read_state(host,thread_id,activity,nonce,unread,latest_signature) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(host,thread_id) DO UPDATE SET activity=excluded.activity,nonce=excluded.nonce,unread=excluded.unread,latest_signature=excluded.latest_signature",
                (key, meta["id"], int(meta.get("updatedAt") or 0), str(uuid.uuid4()), int(unread), dump(_latest_turn_signature(host, meta["id"]))),
            )
        state = _read_state(host, meta)
        await _broadcast(host, "thread/readState/changed", {"readState": state, "threadId": meta["id"]})
        return {"readState": state}
    if method == "getConversationSummary":
        thread_id = p.get("conversationId")
        if not isinstance(thread_id, str) or not thread_id:
            raise ValueError("Conversation is not published by this host")
        meta = _get_thread(host, thread_id)
        stored = _metadata(host, thread_id)
        git = stored["gitInfo"]
        created = meta.get("createdAt")
        updated = meta.get("updatedAt")
        iso = lambda value: datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z") if isinstance(value, (int, float)) else None
        return {"summary": {
            "conversationId": thread_id,
            "path": meta.get("path") or f"agent-gateway://{host.profile.key}/{thread_id}",
            "preview": meta.get("preview") or "",
            "timestamp": iso(created),
            "updatedAt": iso(updated),
            "modelProvider": meta.get("modelProvider") or host.profile.model_provider,
            "cwd": meta.get("cwd") or str(host.profile.root),
            "cliVersion": meta.get("cliVersion") or "agent-gateway",
            "source": {"custom": "agent-gateway"},
            "gitInfo": ({"branch": git.get("branch"), "origin_url": git.get("originUrl"), "sha": git.get("sha")} if git else None),
        }}
    if method.startswith("threadSection/"):
        if method == "threadSection/list":
            _default_section_id(host)
            sections = [_pinned()] + [_section_record(row) for row in db.execute(
                "SELECT id,name,appearance FROM agw_library_sections WHERE host=? AND id<>? ORDER BY position,id",
                (key, PINNED_ID),
            )]
            return _page(sections, p, prefix="pi-sections:")
        if method == "threadSection/create":
            name = p.get("name")
            if not isinstance(name, str) or not name.strip() or len(name) > 200:
                raise ValueError("Invalid section name")
            appearance = p.get("appearance")
            if appearance is not None and (
                not isinstance(appearance, dict)
                or set(appearance) - {"color", "icon"}
                or any(value is not None and not isinstance(value, str) for value in appearance.values())
            ):
                raise ValueError("Invalid section appearance")
            default_id = _default_section_id(host)
            default = db.execute(
                "SELECT id,name,appearance FROM agw_library_sections WHERE host=? AND id=?",
                (key, default_id),
            ).fetchone() if default_id else None
            if default and default[1] == name:
                return {"section": _section_record(default)}
            section_id = str(uuid.uuid4())
            count = db.execute("SELECT count(*) FROM agw_library_sections WHERE host=?", (key,)).fetchone()[0]
            with db:
                db.execute(
                    "INSERT INTO agw_library_sections(host,id,name,appearance,position,is_default) VALUES(?,?,?,?,?,0)",
                    (key, section_id, name, dump(appearance) if appearance is not None else None, count),
                )
            return {"section": {"id": section_id, "name": name, "appearance": appearance}}
        if method in {"threadSection/update", "threadSection/delete"} and p.get("sectionId") == PINNED_ID:
            raise ValueError("Built-in section")
        if method == "threadSection/update":
            section_id = p.get("sectionId")
            name = p.get("name")
            if not isinstance(section_id, str) or not isinstance(name, str) or not name.strip() or len(name) > 200:
                raise ValueError("Invalid section update")
            row = db.execute("SELECT id,name,appearance FROM agw_library_sections WHERE host=? AND id=?", (key, section_id)).fetchone()
            if not row:
                raise ValueError("Unknown section")
            appearance = json.loads(row[2]) if row[2] else None
            if "appearance" in p:
                appearance = p["appearance"]
                if appearance is not None and (
                    not isinstance(appearance, dict)
                    or set(appearance) - {"color", "icon"}
                    or any(value is not None and not isinstance(value, str) for value in appearance.values())
                ):
                    raise ValueError("Invalid section appearance")
            with db:
                db.execute("UPDATE agw_library_sections SET name=?,appearance=? WHERE host=? AND id=?", (name, dump(appearance) if appearance is not None else None, key, section_id))
            return {"section": {"id": section_id, "name": name, "appearance": appearance}}
        if method == "threadSection/delete":
            section_id = p.get("sectionId")
            row = db.execute("SELECT id FROM agw_library_sections WHERE host=? AND id=?", (key, section_id)).fetchone()
            if not row:
                raise ValueError("Unknown section")
            with db:
                db.execute("DELETE FROM agw_library_sections WHERE host=? AND id=?", (key, section_id))
                db.execute("UPDATE agw_library_memberships SET section_id=NULL,entered_at=NULL WHERE host=? AND section_id=?", (key, section_id))
                current = _default_section_id(host, create=False)
                if current == section_id:
                    db.execute("UPDATE agw_library_settings SET value='null' WHERE host=? AND setting=?", (key, _DEFAULT_SECTION_KEY))
            return {}
    if method == "thread/section/move":
        thread_id = p.get("threadId")
        _get_thread(host, thread_id)
        if "sectionId" not in p:
            raise ValueError("Missing section")
        section_id = p["sectionId"]
        before_id = p.get("beforeThreadId")
        if section_id is None:
            if before_id is not None:
                raise ValueError("Cannot reorder outside a section")
            # Explicit unpin overrides the implicit default for this thread only.
            with db:
                db.execute(
                    "INSERT INTO agw_library_memberships(host,thread_id,section_id,entered_at,position,manual_order) "
                    "VALUES(?,?,NULL,NULL,0,1) ON CONFLICT(host,thread_id) DO UPDATE SET "
                    "section_id=NULL,entered_at=NULL,position=0,manual_order=1",
                    (key, thread_id),
                )
            delivery.notify(thread_id, "thread/section/changed", threadId=thread_id, sectionId=None)
            return {}
        if not isinstance(section_id, str):
            raise ValueError("Invalid section")
        if section_id != PINNED_ID and not db.execute(
            "SELECT 1 FROM agw_library_sections WHERE host=? AND id=?", (key, section_id)
        ).fetchone():
            raise ValueError("Unknown section")
        members = []
        for thread in host.store.list():
            section, _entered, pos, _manual = _membership(host, thread)
            if thread["id"] != thread_id and (section["id"] if section else None) == section_id:
                members.append((pos, thread["id"]))
        # Desktop can archive a pinned source immediately before positioning
        # its fork. Preserve explicit archived slots without listing the chats.
        members.extend(db.execute(
            "SELECT m.position, m.thread_id FROM agw_library_memberships m "
            "JOIN threads t ON t.id=m.thread_id "
            "WHERE t.archived=1 AND m.host=? AND m.section_id=? AND m.thread_id<>?",
            (key, section_id, thread_id),
        ))
        members.sort()
        ids = [item_id for _position, item_id in members]
        if before_id is not None:
            if not isinstance(before_id, str) or before_id not in ids:
                raise ValueError("Insertion reference is not in the destination section")
            index = ids.index(before_id)
        else:
            index = len(ids)
        ids.insert(index, thread_id)
        with db:
            for position, item_id in enumerate(ids):
                existing = db.execute("SELECT entered_at,section_id FROM agw_library_memberships WHERE host=? AND thread_id=?", (key, item_id)).fetchone()
                entered = existing[0] if existing and existing[1] == section_id else (int(__import__("time").time()) if section_id else None)
                db.execute(
                    "INSERT INTO agw_library_memberships(host,thread_id,section_id,entered_at,position,manual_order) VALUES(?,?,?,?,?,1) "
                    "ON CONFLICT(host,thread_id) DO UPDATE SET section_id=excluded.section_id,entered_at=excluded.entered_at,position=excluded.position,manual_order=1",
                    (key, item_id, section_id, entered, position),
                )
        delivery.notify(thread_id, "thread/section/changed", threadId=thread_id, sectionId=section_id)
        return {}
    if method.startswith("project/"):
        if method == "project/list":
            default = _default_project(host)
            projects = [default, *_custom_projects(host)]
            return _page(projects, p, prefix="pi-projects:")
        if method == "project/read":
            return {"project": _read_project(host, p.get("projectId"))}
        if method in ("project/create", "project/import"):
            thread_ids = p.get("threads", []) if method == "project/import" else []
            if not isinstance(thread_ids, list) or any(not isinstance(t, str) for t in thread_ids):
                raise ValueError("Invalid thread list")
            for thread_id in thread_ids:
                _get_thread(host, thread_id)
            project = _create_project(host, p)
            if method == "project/import":
                for thread_id in thread_ids:
                    meta, _native, _archived = host.store.read(thread_id)
                    meta["projectId"] = project["id"]
                    host.store.save(meta)
                await _project_event(host, conn, project["id"], "created")
            else:
                await _project_event(host, conn, project["id"], "created")
            return {"project": project}
        if method == "project/update":
            project_id = p.get("projectId")
            current = _read_project(host, project_id)
            if project_id == _default_project_id(host):
                raise ValueError("Default project cannot be changed")
            name, roots, metadata = _project_params(host, p, update=True)
            now = int(__import__("time").time())
            with db:
                db.execute(
                    "UPDATE agw_library_projects SET name=?,roots=?,metadata=?,updated_at=? WHERE host=? AND id=?",
                    (name, dump(roots), dump(metadata), now, key, project_id),
                )
            await _project_event(host, conn, project_id, "updated")
            return {"project": _read_project(host, project_id)}
        if method == "project/delete":
            project_id = p.get("projectId")
            if project_id == _default_project_id(host):
                raise ValueError("Default project cannot be deleted")
            _read_project(host, project_id)
            with db:
                db.execute("DELETE FROM agw_library_projects WHERE host=? AND id=?", (key, project_id))
                db.execute("DELETE FROM agw_library_project_keys WHERE host=? AND project_id=?", (key, project_id))
                for meta in (*host.store.list(), *host.store.list(True)):
                    if meta.get("projectId") == project_id:
                        meta["projectId"] = _default_project_id(host)
                        host.store.save(meta)
            await _project_event(host, conn, project_id, "deleted")
            return {}
        if method == "project/move":
            project_id = p.get("projectId")
            project = _read_project(host, project_id)
            if project_id == _default_project_id(host):
                raise ValueError("Default project order is fixed")
            before_id = p.get("beforeProjectId")
            custom = _custom_projects(host)
            custom = [item for item in custom if item["id"] != project_id]
            if before_id is None:
                position = len(custom)
            elif before_id == _default_project_id(host):
                position = 0
            else:
                ids = [item["id"] for item in custom]
                if before_id not in ids:
                    raise ValueError("Unknown project")
                position = ids.index(before_id)
            custom.insert(position, project)
            with db:
                for order, item in enumerate(custom, 1):
                    db.execute("UPDATE agw_library_projects SET position=? WHERE host=? AND id=?", (order, key, item["id"]))
            await _project_event(host, conn, project_id, "updated")
            return {}
    raise NotImplementedError
