"""Private, bounded storage for already-projected diagnostic events."""

from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import stat


RETENTION_MS = 7 * 24 * 60 * 60 * 1000
MAX_ROWS = 50_000
_REF = re.compile(r"[0-9a-f]{16}\Z")


def _integer(value):
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise ValueError("Invalid history timestamp")
    return value


def _reference(value):
    if not isinstance(value, str) or not _REF.fullmatch(value):
        raise ValueError("Invalid history reference")
    return value


class History:
    """No persistent connection. Callers handle storage failures at the boundary."""

    def __init__(self, home: Path):
        self.path = home / "history.sqlite"

    def _open(self, create):
        directory = self.path.parent.lstat()
        if (
            not stat.S_ISDIR(directory.st_mode)
            or directory.st_uid != os.getuid()
            or directory.st_mode & 0o077
        ):
            raise OSError("Unsafe history directory")
        flags = os.O_NOFOLLOW | os.O_CLOEXEC
        if create:
            try:
                fd = os.open(
                    self.path, flags | os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600
                )
                os.fchmod(fd, 0o600)
            except FileExistsError:
                fd = os.open(self.path, flags | os.O_RDWR)
        else:
            try:
                fd = os.open(self.path, flags | os.O_RDWR)
            except FileNotFoundError:
                return None
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or info.st_nlink != 1
            ):
                raise OSError("Unsafe history file")
            # SQLite needs a pathname. The enclosing private directory prevents
            # other users from replacing it while SQLite opens its own handle.
            db = sqlite3.connect(
                self.path.absolute().as_uri() + "?mode=rw",
                uri=True,
                timeout=0.05,
            )
            try:
                current = self.path.lstat()
                if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
                    raise OSError("History file changed")
                db.enable_load_extension(False)
                db.execute("PRAGMA trusted_schema=OFF")
                return db
            except BaseException:
                db.close()
                raise
        finally:
            os.close(fd)

    def append(self, rows: list[dict], now: int):
        now = _integer(now)
        cutoff = max(0, now - RETENTION_MS)
        values = []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Invalid history row")
            stamp = _integer(row.get("atMs"))
            ref = _reference(row.get("eventRef"))
            agent = row.get("agent")
            trace = row.get("trace")
            flow = row.get("flow")
            selection = row.get("selectionRef")
            if not isinstance(agent, str) or not 1 <= len(agent) <= 128:
                raise ValueError("Invalid history agent")
            for reference in (trace, flow, selection):
                if reference is not None:
                    _reference(reference)
            if not cutoff <= stamp <= now + 1000:
                continue
            data = json.dumps(row, separators=(",", ":"), allow_nan=False)
            if len(data) > 65536:
                raise ValueError("History row too large")
            values.append((ref, stamp, agent, trace, flow, selection, data))
        with closing(self._open(True)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY,
                ref TEXT NOT NULL UNIQUE,
                at_ms INTEGER NOT NULL,
                agent TEXT NOT NULL,
                trace TEXT,
                flow TEXT,
                selection_ref TEXT,
                data TEXT NOT NULL
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS events_time ON events(at_ms, id)")
            db.execute(
                "CREATE INDEX IF NOT EXISTS events_agent ON events(agent, at_ms, id)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS events_trace ON events(trace, at_ms, id)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS events_flow ON events(flow, at_ms, id)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS events_selection ON events(selection_ref, at_ms, id)"
            )
            db.executemany(
                """INSERT INTO events(ref, at_ms, agent, trace, flow, selection_ref, data)
                VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(ref) DO UPDATE SET
                at_ms=excluded.at_ms, agent=excluded.agent,
                trace=excluded.trace, flow=excluded.flow,
                selection_ref=excluded.selection_ref, data=excluded.data""",
                values,
            )
            db.execute("DELETE FROM events WHERE at_ms < ?", (cutoff,))
            count = db.execute("SELECT count(*) FROM events").fetchone()[0]
            if count > MAX_ROWS:
                db.execute(
                    """DELETE FROM events WHERE id IN (
                    SELECT id FROM events ORDER BY at_ms, id LIMIT ?
                )""",
                    (count - MAX_ROWS,),
                )

    def query(
        self,
        *,
        now,
        agent=None,
        trace=None,
        flow=None,
        selectionRef=None,
        limit=300,
        before=None,
        since=None,
    ):
        now = _integer(now)
        if type(limit) is not int or limit < 0:
            raise ValueError("Invalid history limit")
        if agent is not None and (
            not isinstance(agent, str) or not 1 <= len(agent) <= 128
        ):
            raise ValueError("Invalid history agent")
        for reference in (trace, flow, selectionRef):
            if reference is not None:
                _reference(reference)
        lower = max(0, now - RETENTION_MS, _integer(since) if since is not None else 0)
        upper = _integer(before) if before is not None else min(2**63 - 1, now + 1001)
        where = ["at_ms >= ?", "at_ms < ?"]
        args = [lower, upper]
        for field, value in (
            ("agent", agent),
            ("trace", trace),
            ("flow", flow),
            ("selection_ref", selectionRef),
        ):
            if value is not None:
                where.append(field + " = ?")
                args.append(value)
        if not limit:
            return []
        db = self._open(False)
        if db is None:
            return []
        with closing(db):
            rows = db.execute(
                "SELECT data FROM events WHERE "
                + " AND ".join(where)
                + " ORDER BY at_ms DESC, id DESC LIMIT ?",
                (*args, min(limit, MAX_ROWS)),
            ).fetchall()
        return [json.loads(row[0]) for row in reversed(rows)]
