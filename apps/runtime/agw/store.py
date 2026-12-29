"""Small durable projection of published threads. No provider settings or credentials."""

import hashlib
import json
import sqlite3
import time
import uuid
from pathlib import Path


def uid():
    return str(uuid.uuid4())


def ms():
    return time.time_ns() // 1_000_000


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def page(items, params, key=lambda x: x["id"], *, inclusive=False, select=None):
    limit = max(1, min(200, int(params.get("limit") or 50)))
    cursor = params.get("cursor")
    anchor = isinstance(cursor, dict)
    if anchor:
        if select is None or cursor.get("type") != "item" or not cursor.get("itemId"):
            raise ValueError("Invalid item cursor")
        cursor = cursor["itemId"]
    start = 0
    if cursor:
        start = next(
            (
                i if inclusive else i + 1
                for i, item in enumerate(items)
                if key(item) == cursor and (not anchor or select(item))
            ), None
        )
        if start is None:
            raise ValueError("Invalid cursor")
    # Resolve opaque thread-wide cursors before narrowing to a single turn.
    if select is not None:
        items = [item for item in items[start:] if select(item)]
        start = 0
    rows = items[start : start + limit]
    return dict(
        data=rows,
        nextCursor=key(rows[-1]) if rows and start + limit < len(items) else None,
        backwardsCursor=key(rows[0]) if rows and start else None,
    )


class Store:
    def __init__(self, directory: Path | None):
        self.db = sqlite3.connect(":memory:" if directory is None else directory / "index.sqlite")
        if directory is None:
            self.db.execute("PRAGMA temp_store=MEMORY")
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS threads (
          id TEXT PRIMARY KEY, meta TEXT NOT NULL, native TEXT, archived INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS turns (
          id TEXT PRIMARY KEY, thread TEXT NOT NULL REFERENCES threads(id), client TEXT,
          body TEXT NOT NULL, UNIQUE(thread,client));
        CREATE INDEX IF NOT EXISTS by_thread ON turns(thread);
        CREATE TABLE IF NOT EXISTS session_branches (
          id TEXT PRIMARY KEY, thread TEXT NOT NULL, reason TEXT NOT NULL,
          created_at INTEGER NOT NULL, body TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS branches_by_thread
          ON session_branches(thread, created_at);
        """)
        for (row,) in self.db.execute(
            "SELECT body FROM turns WHERE json_extract(body,'$.status')='inProgress'"
        ).fetchall():
            turn = json.loads(row)
            turn.update(status="interrupted", completedAt=int(time.time()), error=None)
            for item in turn["items"]:
                if item.get("status") == "inProgress":
                    item["status"] = "failed"
            self.save_turn(turn)

    def close(self):
        self.db.close()

    def new(self, meta):
        with self.db:
            self.db.execute(
                "INSERT INTO threads(id,meta) VALUES(?,?)", (meta["id"], dump(meta))
            )

    def save(self, meta):
        with self.db:
            self.db.execute(
                "UPDATE threads SET meta=? WHERE id=?", (dump(meta), meta["id"])
            )

    def read(self, key):
        r = self.db.execute(
            "SELECT meta,native,archived FROM threads WHERE id=?", (key,)
        ).fetchone()
        if r is None:
            raise ValueError("Unknown thread")
        return json.loads(r[0]), r[1], bool(r[2])

    def recent_activity(self):
        for (raw,) in self.db.execute(
            "SELECT meta FROM threads WHERE archived=0 "
            "ORDER BY json_extract(meta,'$.updatedAt') DESC,rowid DESC LIMIT 100"
        ):
            yield json.loads(raw)

    def list(self, archived=False):
        return [
            json.loads(r[0])
            for r in self.db.execute(
                "SELECT meta FROM threads WHERE archived=? ORDER BY json_extract(meta,'$.updatedAt') DESC,rowid DESC",
                (int(archived),),
            )
        ]

    def archive(self, key, value):
        with self.db:
            self.db.execute(
                "UPDATE threads SET archived=? WHERE id=?", (int(value), key)
            )

    def set_native(self, key, value):
        with self.db:
            self.db.execute("UPDATE threads SET native=? WHERE id=?", (value, key))

    def items_revision(self, key):
        # Include in-place rewrites as well as additions and rollbacks.
        digest = hashlib.sha256(key.encode())
        for (body,) in self.db.execute(
            "SELECT CAST(body AS BLOB) FROM turns WHERE thread=? ORDER BY rowid", (key,)
        ):
            digest.update(body)
        return digest.hexdigest()

    def history_head(self, key):
        row = self.db.execute(
            "SELECT id, json_extract(body, '$.items[#-1].id') FROM turns "
            "WHERE thread=? ORDER BY rowid DESC LIMIT 1", (key,)
        ).fetchone()
        return row or (None, None)

    def turn(self, key, turn_id):
        row = self.db.execute(
            "SELECT body FROM turns WHERE thread=? AND id=?", (key, turn_id)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def turns(self, key):
        return [
            json.loads(r[0])
            for r in self.db.execute(
                "SELECT body FROM turns WHERE thread=? ORDER BY rowid", (key,)
            )
        ]

    def duplicate(self, key, client):
        if client:
            r = self.db.execute(
                "SELECT body FROM turns WHERE thread=? AND client=?", (key, client)
            ).fetchone()
            return json.loads(r[0]) if r else None

    def begin(self, meta, turn, client):
        with self.db:
            self.db.execute(
                "INSERT INTO turns VALUES(?,?,?,?)",
                (turn["id"], meta["id"], client or None, dump(turn)),
            )
            self.db.execute(
                "UPDATE threads SET meta=? WHERE id=?", (dump(meta), meta["id"])
            )

    def save_turn(self, turn):
        with self.db:
            self.db.execute(
                "UPDATE turns SET body=? WHERE id=?", (dump(turn), turn["id"])
            )

    @staticmethod
    def _turn_client(turn):
        for item in turn.get("items", ()):
            if item.get("type") == "userMessage":
                value = item.get("clientId")
                return value if isinstance(value, str) and value else None
        return None

    def _save_branch(self, key, reason, turns):
        branch = {
            "id": uid(),
            "threadId": key,
            "reason": reason,
            "createdAt": ms(),
            "turns": turns,
        }
        self.db.execute(
            "INSERT INTO session_branches VALUES(?,?,?,?,?)",
            (branch["id"], key, reason, branch["createdAt"], dump(turns)),
        )
        return branch

    def branches(self, key):
        return [
            {
                "id": row[0],
                "threadId": key,
                "reason": row[1],
                "createdAt": row[2],
                "turns": json.loads(row[3]),
            }
            for row in self.db.execute(
                "SELECT id,reason,created_at,body FROM session_branches WHERE thread=? ORDER BY created_at,rowid",
                (key,),
            )
        ]

    def fork_thread(self, meta, turns):
        """Create an isolated branch with copied, independently identified turns."""
        copies = []
        for source in turns:
            turn = json.loads(dump(source))
            turn["id"] = uid()
            for item in turn.get("items", ()):
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    item["id"] = uid()
            copies.append(turn)
        with self.db:
            self.db.execute(
                "INSERT INTO threads(id,meta,native) VALUES(?,?,NULL)",
                (meta["id"], dump(meta)),
            )
            for turn in copies:
                self.db.execute(
                    "INSERT INTO turns VALUES(?,?,?,?)",
                    (turn["id"], meta["id"], self._turn_client(turn), dump(turn)),
                )
        return copies

    def replace_turns(self, key, turns, *, reason):
        """Archive the current branch and atomically replace its active prefix."""
        previous = self.turns(key)
        with self.db:
            branch = self._save_branch(key, reason, previous)
            self.db.execute("DELETE FROM turns WHERE thread=?", (key,))
            for turn in turns:
                self.db.execute(
                    "INSERT INTO turns VALUES(?,?,?,?)",
                    (turn["id"], key, self._turn_client(turn), dump(turn)),
                )
        return branch

    def delete_thread(self, key):
        with self.db:
            found = self.db.execute(
                "SELECT 1 FROM threads WHERE id=?", (key,)
            ).fetchone()
            if not found:
                return False
            self.db.execute("DELETE FROM turns WHERE thread=?", (key,))
            self.db.execute("DELETE FROM session_branches WHERE thread=?", (key,))
            self.db.execute("DELETE FROM threads WHERE id=?", (key,))
        return True
