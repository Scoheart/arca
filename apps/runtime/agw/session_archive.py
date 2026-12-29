"""Opt-in, account-scoped completed-turn archive. No network or native session access."""

import contextlib
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time


MAX_ROW_BYTES = 4 * 1024 * 1024 - 1
MAX_BYTES = 256 * 1024 * 1024
RETENTION_MS = 7 * 86400000
ACCOUNT = re.compile(r"[a-f0-9]{20}")
GENERATION = re.compile(r"[a-f0-9]{32}")
UUID = re.compile(
    r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}"
)
NAME = re.compile(r"[a-z][a-z0-9_-]{0,39}")
# Keep this v1 receiver-compatible rule in sync with AI Gateway session_records.SECRET.
SESSION_SECRET = re.compile(
    r"(?i)(?:"
    r"\b(?:authorization|cookie|password|passwd|secret|token|api[_-]?key|access[_-]?key(?:[_-]?id)?|"
    r"private[_-]?key|pairing[_-]?(?:code|token)|[a-z0-9_]{1,64}_(?:key|token|secret|password))"
    r'["\']?\s*[:=]\s*["\']?[^\s,}]+|'
    r"\bBearer\s+[A-Za-z0-9._~+/-]{6,}|"
    r"\bop://[^\s]+|"
    r"[?&](?:access_token|refresh_token|api_key|token|password|code|client_secret|pairing_code)=[^&#\s]+|"
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|"
    r"\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|aig_|AIza)[\w-]{8,}|"
    r"\beyJ[\w-]{12,}\.[\w-]+\.[\w-]+)"
)

EXTRA_SECRET = re.compile(
    r"(?i)(?:op://|[?&](?:access_token|refresh_token|token|api_key|apikey|key|code|"
    r"auth|authorization|signature|sig|state|client_secret|password)=|"
    r"\b(?:[a-z0-9_]+_)?(?:api[_-]?key|access[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"client[_-]?secret|password|passwd|secret|token|authorization|cookie|"
    r"pairing[_ -]?(?:codes?|tokens?)|authorization[_ -]?code|temporary[_ -]?authorization)"
    r"""["']?\s*[=:]\s*["']?[^\s,;"']{3,}|-----BEGIN [^-]*PRIVATE KEY-----|"""
    r"\b(?:Bearer|Basic)\s+[A-Za-z0-9+/_.=-]{8,}|"
    r"(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|aig_|AIza)[\w-]{8,}|"
    r"\beyJ[\w-]{12,}\.[\w-]{8,}\.[\w-]{8,})"
)


def sensitive_text(value):
    """Whole-field suppression for recognizable credential material."""
    return isinstance(value, str) and bool(
        SESSION_SECRET.search(value) or EXTRA_SECRET.search(value)
    )


def scope(account):
    if not isinstance(account, str) or not ACCOUNT.fullmatch(account):
        raise ValueError("Invalid archive account")
    return hashlib.sha256(("agw.session.v1:" + account).encode()).hexdigest()


def select_account(home, requested=None):
    sessions = Path(home).absolute() / "sessions"
    if requested is not None:
        scope(requested)
        if not _directory(sessions / requested):
            raise ValueError("Unknown archive account")
        return requested
    if not _directory(sessions):
        raise ValueError("No archive account available")
    accounts = [
        p.name
        for p in sessions.iterdir()
        if ACCOUNT.fullmatch(p.name) and not p.is_symlink() and p.is_dir()
    ]
    if len(accounts) != 1:
        raise ValueError("Select one existing account with --account")
    return accounts[0]


def canonical(row):
    return json.dumps(
        row, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def project(turn, meta, profile, account, started, completed, outputs=None):
    """Project only public, published items. outputs contains pre-tail-limit card text."""
    outputs = outputs or {}
    omitted = 0

    def clean(value):
        nonlocal omitted
        if not isinstance(value, str):
            return None
        if sensitive_text(value):
            omitted += 1
            return None
        return value

    if not NAME.fullmatch(profile.key) or not NAME.fullmatch(profile.kind):
        raise ValueError("Invalid archive agent")
    if not UUID.fullmatch(turn["id"]) or not UUID.fullmatch(meta["id"]):
        raise ValueError("Invalid archive identity")
    items = []
    for item in turn["items"]:
        typ, ident = item.get("type"), item.get("id")
        if typ not in ("userMessage", "agentMessage", "commandExecution"):
            continue
        if not isinstance(ident, str) or not UUID.fullmatch(ident):
            raise ValueError("Invalid archive item")
        if typ in ("userMessage", "agentMessage"):
            # Codex userMessage uses content text blocks, while synthetic/public
            # projections may already carry text.
            value = item.get("text")
            if value is None and typ == "userMessage":
                content = item.get("content")
                if isinstance(content, list):
                    value = "".join(
                        x["text"]
                        for x in content
                        if isinstance(x, dict)
                        and x.get("type") == "text"
                        and isinstance(x.get("text"), str)
                    )
            items.append(dict(type=typ, id=ident, text=clean(value)))
        else:
            status = item.get("status")
            if status == "inProgress":
                status = "interrupted"
            if status not in ("completed", "failed", "declined", "interrupted"):
                raise ValueError("Invalid archive tool status")
            code = item.get("exitCode")
            duration = item.get("durationMs")
            items.append(
                dict(
                    type=typ,
                    id=ident,
                    command=clean(item.get("command")),
                    output=clean(outputs.get(ident, item.get("aggregatedOutput"))),
                    status=status,
                    exitCode=code if type(code) is int else None,
                    durationMs=duration
                    if type(duration) is int and duration >= 0
                    else None,
                )
            )
    error = turn.get("error")
    row = dict(
        schema="agw.session.v1",
        scope=scope(account),
        time=completed,
        startedAtMs=started,
        durationMs=max(0, completed - started),
        agent=profile.key,
        backend=profile.kind,
        threadId=meta["id"],
        turnId=turn["id"],
        status=turn["status"],
        title=clean(meta.get("name")),
        model=clean(meta.get("model")),
        provider=clean(meta.get("modelProvider")),
        effort=clean(meta.get("_effort")),
        cwd=clean(meta.get("cwd")),
        error=clean(error.get("message") if isinstance(error, dict) else None),
        items=items,
        omitted=0,
    )
    row["omitted"] = omitted
    return row


def _directory(path, create=False, private=False):
    # Check each existing ancestor without following symlinks.
    for part in reversed((path, *path.parents)):
        try:
            s = part.lstat()
        except FileNotFoundError:
            if not create:
                return False
            part.mkdir(mode=0o700)
            s = part.lstat()
        if not stat.S_ISDIR(s.st_mode):
            raise ValueError("Unsafe archive directory")
    s = path.lstat()
    if s.st_uid != os.getuid() or (private and s.st_mode & 0o077):
        raise ValueError("Unsafe archive directory")
    return True


def _file(path, create=False, write=False):
    flags = os.O_NOFOLLOW | os.O_NONBLOCK | (os.O_RDWR if write else os.O_RDONLY)
    if create:
        flags |= os.O_CREAT
    fd = os.open(path, flags, 0o600)
    s = os.fstat(fd)
    if (
        not stat.S_ISREG(s.st_mode)
        or s.st_uid != os.getuid()
        or s.st_nlink != 1
        or s.st_mode & 0o077
    ):
        os.close(fd)
        raise ValueError("Unsafe archive file")
    return fd


class SessionArchive:
    def __init__(self, home, account):
        scope(account)
        self.home = Path(home).absolute()
        self.account = account
        self.base = self.home / "sessions" / account / ".archive"

    def _exists(self):
        return _directory(self.base, private=True)

    def generation(self):
        if not self._exists():
            return None
        try:
            fd = _file(self.base / "enabled")
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as f:
            value = f.read(33)
        try:
            value = value.decode("ascii")
        except UnicodeError:
            raise ValueError("Invalid archive generation") from None
        if not GENERATION.fullmatch(value):
            raise ValueError("Invalid archive generation")
        return value

    @contextlib.contextmanager
    def _lock(self):
        fd = _file(self.base / "archive.lock", create=True, write=True)
        try:
            deadline = time.monotonic() + 2
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Archive lock timed out") from None
                    time.sleep(0.025)
            yield
        finally:
            os.close(fd)

    @contextlib.contextmanager
    def _db(self, create=False):
        path = self.base / "events.sqlite"
        fd = _file(path, create=create, write=create)
        try:
            s = os.fstat(fd)
            db = sqlite3.connect(
                path.as_uri() + ("?mode=rw" if create else "?mode=ro"), uri=True
            )
            try:
                t = path.lstat()
                if (s.st_dev, s.st_ino) != (t.st_dev, t.st_ino):
                    raise ValueError("Archive changed")
                db.execute("PRAGMA trusted_schema=OFF")
                if create:
                    db.executescript("""
                        CREATE TABLE IF NOT EXISTS events(digest TEXT PRIMARY KEY,time INTEGER NOT NULL,data TEXT NOT NULL);
                        CREATE INDEX IF NOT EXISTS events_time ON events(time,digest);
                        CREATE TABLE IF NOT EXISTS archive_stats(id INTEGER PRIMARY KEY CHECK(id=1),dropped INTEGER NOT NULL,expired INTEGER NOT NULL,bytes INTEGER NOT NULL);
                        CREATE TABLE IF NOT EXISTS archive_turns(turn_id TEXT PRIMARY KEY,digest TEXT NOT NULL UNIQUE);
                        INSERT OR IGNORE INTO archive_stats VALUES(1,0,0,0);
                    """)
                yield db
            finally:
                db.close()
        finally:
            os.close(fd)

    def enable(self):
        # Only an existing account may be enabled.
        if not _directory(self.base.parent):
            raise ValueError("Unknown archive account")
        _directory(self.base, create=True, private=True)
        with self._lock():
            current = self.generation()
            if current:
                return current
            with self._db(create=True):
                pass
            generation = secrets.token_hex(16)
            fd = os.open(
                self.base / "enabled",
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
            )
            with os.fdopen(fd, "w", encoding="ascii") as f:
                f.write(generation)
                f.flush()
                os.fsync(f.fileno())
            return generation

    def disable(self):
        if not self._exists():
            return
        with self._lock():
            if self.generation():
                (self.base / "enabled").unlink()

    def status(self):
        enabled = bool(self.generation())
        result = dict(enabled=enabled, events=0, bytes=0, dropped=0, expired=0)
        if not self._exists() or not (self.base / "events.sqlite").exists():
            return result
        with self._db() as db:
            result["events"] = db.execute("SELECT count(*) FROM events").fetchone()[0]
            result["dropped"], result["expired"], result["bytes"] = db.execute(
                "SELECT dropped,expired,bytes FROM archive_stats WHERE id=1"
            ).fetchone()
        return result

    def record(self, generation, row):
        if not generation or not self._exists():
            return False
        with self._lock():
            if self.generation() != generation:
                return False
            data = canonical(row) if row is not None else None
            raw = data.encode() if data is not None else b""
            with self._db(create=True) as db, db:
                if row is None or len(raw) > MAX_ROW_BYTES:
                    db.execute("UPDATE archive_stats SET dropped=dropped+1 WHERE id=1")
                    return False
                if row.get("scope") != scope(self.account):
                    raise ValueError("Archive scope mismatch")
                turn_id = row.get("turnId")
                if not isinstance(turn_id, str) or not UUID.fullmatch(turn_id):
                    raise ValueError("Invalid archive turn")
                if db.execute(
                    "SELECT 1 FROM archive_turns WHERE turn_id=?", (turn_id,)
                ).fetchone():
                    return False
                digest = hashlib.sha256(raw).hexdigest()
                db.execute(
                    "INSERT INTO events VALUES(?,?,?)", (digest, row["time"], data)
                )
                db.execute("INSERT INTO archive_turns VALUES(?,?)", (turn_id, digest))
                db.execute(
                    "UPDATE archive_stats SET bytes=bytes+? WHERE id=1", (len(raw),)
                )
                cutoff = max(time.time_ns() // 1000000, row["time"]) - RETENTION_MS
                expired = db.execute(
                    "SELECT digest,length(CAST(data AS BLOB)) FROM events WHERE time<?",
                    (cutoff,),
                ).fetchall()
                for old_digest, size in expired:
                    db.execute("DELETE FROM events WHERE digest=?", (old_digest,))
                    db.execute(
                        "DELETE FROM archive_turns WHERE digest=?", (old_digest,)
                    )
                    db.execute(
                        "UPDATE archive_stats SET expired=expired+1,bytes=bytes-? WHERE id=1",
                        (size,),
                    )
                size = db.execute(
                    "SELECT bytes FROM archive_stats WHERE id=1"
                ).fetchone()[0]
                while size > MAX_BYTES:
                    old_digest, n = db.execute(
                        "SELECT digest,length(CAST(data AS BLOB)) FROM events ORDER BY time,digest LIMIT 1"
                    ).fetchone()
                    db.execute("DELETE FROM events WHERE digest=?", (old_digest,))
                    db.execute(
                        "DELETE FROM archive_turns WHERE digest=?", (old_digest,)
                    )
                    db.execute(
                        "UPDATE archive_stats SET expired=expired+1,bytes=bytes-? WHERE id=1",
                        (n,),
                    )
                    size -= n
                return True


# One bounded background writer. Message delivery never waits for archive I/O.
import asyncio
from collections import deque

_jobs = deque()
_drops = {}
_writer = None
# The default host can run 30 workers at once. Leave room for one ordinary
# completion per active worker while keeping the background snapshot queue
# bounded (each persisted row is capped separately by MAX_ROW_BYTES).
QUEUE_LIMIT = 32
DROP_KEYS_LIMIT = 64


def snapshot(turn):
    items = []
    for item in turn["items"]:
        typ = item.get("type")
        if typ in ("userMessage", "agentMessage"):
            value = item.get("text")
            if typ == "userMessage" and value is None:
                value = "".join(
                    x["text"]
                    for x in item.get("content", ())
                    if isinstance(x, dict)
                    and x.get("type") == "text"
                    and isinstance(x.get("text"), str)
                )
            items.append(dict(type=typ, id=item.get("id"), text=value))
        elif typ in ("mcpToolCall", "dynamicToolCall"):
            # The opt-in archive v1 reader accepts only the old tool shape.
            # Preserve the previous name/output projection, never arguments.
            name = item["tool"]
            if typ == "mcpToolCall":
                name = f"mcp__{item['server']}__{name}"
                blocks = (item.get("result") or {}).get("content")
            else:
                blocks = item.get("contentItems")
            text = (item.get("error") or {}).get("message") or "\n".join(
                b["text"] for b in blocks or () if isinstance(b.get("text"), str)
            )
            items.append(dict(type="commandExecution", id=item["id"], command=name,
                              aggregatedOutput=text, status=item.get("status"),
                              durationMs=item.get("durationMs")))
        elif typ == "commandExecution":
            items.append(
                {
                    k: item.get(k)
                    for k in (
                        "type",
                        "id",
                        "command",
                        "aggregatedOutput",
                        "status",
                        "exitCode",
                        "durationMs",
                    )
                }
            )
    error = turn.get("error")
    return dict(
        id=turn["id"],
        status=turn["status"],
        items=items,
        error={"message": error.get("message")} if isinstance(error, dict) else None,
    )


def _save(archive, generation, args, outputs, overflow):
    try:
        row = (
            None
            if overflow
            else project(
                *args, outputs={key: "".join(parts) for key, parts in outputs.items()}
            )
        )
        archive.record(generation, row)
    except Exception:
        with contextlib.suppress(OSError, ValueError, sqlite3.Error):
            archive.record(generation, None)


def _drop_many(archive, generation, count):
    if not archive._exists():
        return
    with archive._lock():
        if archive.generation() == generation:
            with archive._db(create=True) as db, db:
                db.execute(
                    "UPDATE archive_stats SET dropped=dropped+? WHERE id=1", (count,)
                )


async def _drain():
    global _writer
    try:
        while _jobs or _drops:
            if _jobs:
                job = _jobs.popleft()
                try:
                    await asyncio.to_thread(_save, *job)
                except Exception:
                    logging.warning("Session archive write failed")
            else:
                (_, _, generation), (archive, count) = _drops.popitem()
                with contextlib.suppress(OSError, ValueError, sqlite3.Error):
                    await asyncio.to_thread(_drop_many, archive, generation, count)
    finally:
        _writer = None


def submit(archive, generation, args, outputs, overflow=False):
    global _writer
    if not generation:
        return
    if len(_jobs) >= QUEUE_LIMIT:
        key = (archive.base, archive.account, generation)
        if key in _drops:
            _drops[key][1] += 1
        elif len(_drops) < DROP_KEYS_LIMIT:
            _drops[key] = [archive, 1]
        else:
            logging.warning(
                "Session archive queue overflow; some gaps could not be recorded"
            )
    else:
        _jobs.append((archive, generation, args, outputs, overflow))
    if _writer is None:
        _writer = asyncio.create_task(_drain())


async def drain(timeout=10):
    """Wait a bounded time for pending local writes during graceful shutdown."""
    task = _writer
    if task is None:
        return True
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout)
        return True
    except Exception:
        logging.warning("Session archive drain did not complete")
        return False
