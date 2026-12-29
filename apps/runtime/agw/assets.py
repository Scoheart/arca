"""Host-scoped filesystem, attachment, skill and search compatibility.

Remote temporary paths are virtual: upload bytes are stored below the host's
private session directory and are never materialized at the supplied /tmp path.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
import time
import uuid
import weakref

from . import config, workspace
from .store import page


MAX_FILE_BYTES = 5 * 1024 * 1024  # base64 JSON requests stay below transport's 8 MiB line cap
MAX_THREAD_ASSET_BYTES = 50 * 1024 * 1024
MAX_THREAD_ASSET_FILES = 128
MAX_ATTACHMENT_JSON = 256 * 1024
MAX_SEARCH_ROOTS = 32
MAX_SEARCH_ENTRIES = 25_000
MAX_SEARCH_RESULTS = 100
MAX_SEARCH_QUERY = 256
IMAGE_TYPES = {
    ".png": ("image/png", (b"\x89PNG\r\n\x1a\n",)),
    ".jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".jpeg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".gif": ("image/gif", (b"GIF87a", b"GIF89a")),
    ".webp": ("image/webp", (b"RIFF",)),
}
SENSITIVE = re.compile(
    r"(^|/)(\.env(?:\.[^/]*)?|[^/]+\.(?:key|p12|pem|pfx)|id_rsa|"
    r"auth\.json|credentials?\.json)(/|$)",
    re.IGNORECASE,
)
SKIP_SEARCH = frozenset({".git", "node_modules", ".cache", ".env", ".ssh", ".gnupg"})

METHODS = frozenset(
    {
        "fs/readFile",
        "fs/writeFile",
        "fs/copy",
        "fs/remove",
        "fs/watch",
        "fs/unwatch",
        "thread/attachment/add",
        "thread/attachment/list",
        "thread/attachment/remove",
        "thread/attachmentOwner/list",
        "fuzzyFileSearch",
        "fuzzyFileSearch/sessionStart",
        "fuzzyFileSearch/sessionStop",
        "fuzzyFileSearch/sessionUpdate",
        "gitDiffToRemote",
        "skills/list",
        "skills/extraRoots/set",
    }
)


class AssetError(ValueError):
    """Safe error for invalid or unauthorized asset operations."""


class _State:
    def __init__(self):
        self.watches: dict[tuple[object, str], asyncio.Task] = {}
        self.searches: dict[tuple[object, str], dict] = {}
        self.tokens: dict[tuple[object, str], asyncio.Task] = {}
        self.extra_roots: tuple[str, ...] = ()


_STATES: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _state(host) -> _State:
    current = _STATES.get(host)
    if current is None:
        current = _State()
        _STATES[host] = current
    return current


def _db_parent(host) -> Path:
    row = host.store.db.execute("PRAGMA database_list").fetchone()
    if not row or not row[2]:
        raise AssetError("Host asset store unavailable")
    return Path(row[2]).resolve(strict=True).parent


def _private_dir(parent: Path, *parts: str) -> Path:
    """Create a private directory tree without accepting symlink components."""
    parent = parent.resolve(strict=True)
    current = parent
    for part in parts:
        if not part or part in (".", "..") or "/" in part or "\\" in part:
            raise AssetError("Invalid private asset path")
        current = current / part
        try:
            st = current.lstat()
        except FileNotFoundError:
            try:
                current.mkdir(mode=0o700)
            except FileExistsError:
                pass
            st = current.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            raise AssetError("Private asset directory is unsafe")
        with contextlib.suppress(PermissionError):
            current.chmod(0o700)
    return current


def _asset_root(host) -> Path:
    return _private_dir(_db_parent(host), "assets")


def _thread_id(value) -> str:
    if not isinstance(value, str):
        raise AssetError("Invalid thread ID")
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise AssetError("Invalid thread ID") from None


def _thread_meta(host, thread_id: str):
    key = _thread_id(thread_id)
    try:
        return host.store.read(key)[0]
    except (ValueError, KeyError, TypeError):
        raise AssetError("Unknown thread") from None


def _remote_parts(path_value) -> tuple[str, ...] | None:
    if not isinstance(path_value, str) or not path_value or "\0" in path_value:
        return None
    if len(path_value) > 4096 or not Path(path_value).is_absolute():
        return None
    value = PurePosixPath(path_value)
    roots = {
        PurePosixPath("/tmp/codex-remote-attachments"),
        PurePosixPath(tempfile.gettempdir()) / "codex-remote-attachments",
    }
    for root in roots:
        try:
            rel = value.relative_to(root)
        except ValueError:
            continue
        parts = rel.parts
        if any(p in (".", "..") or "\0" in p for p in parts):
            return None
        return tuple(parts)
    return None


def handles_upload(method, params) -> bool:
    """Recognize only remote-upload staging paths, including directory aliases."""
    if not isinstance(params, dict):
        return False
    if method in {
        "fs/createDirectory",
        "fs/createUniqueDirectory",
        "fs/getMetadata",
        "fs/readFile",
        "fs/readDirectory",
        "fs/writeFile",
        "fs/remove",
    }:
        return _remote_parts(params.get("path")) is not None
    if method == "fs/copy":
        return any(
            _remote_parts(params.get(field)) is not None
            for field in ("sourcePath", "destinationPath")
        )
    return False


def _upload_path(host, value, *, allow_root=True) -> tuple[Path, tuple[str, ...]]:
    parts = _remote_parts(value)
    if parts is None or (not allow_root and not parts):
        raise AssetError("Expected a Remote attachment path")
    root = _private_dir(_asset_root(host), "uploads")
    path = root.joinpath(*parts)
    return root, parts


def _checked_private(root: Path, parts: tuple[str, ...], *, parent_must_exist=True) -> Path:
    current = root
    for part in parts[:-1]:
        current = current / part
        try:
            st = current.lstat()
        except FileNotFoundError:
            if parent_must_exist:
                raise
            current.mkdir(mode=0o700)
            st = current.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise AssetError("Symlink or non-directory in attachment path")
    return root.joinpath(*parts)


def _read_regular(path: Path, *, max_bytes=MAX_FILE_BYTES) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        raise AssetError("File is unavailable or linked") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > max_bytes:
            raise AssetError("Only a bounded regular file can be read")
        chunks, remaining = [], st.st_size
        while remaining:
            block = os.read(fd, min(remaining, 128 * 1024))
            if not block:
                break
            chunks.append(block)
            remaining -= len(block)
        data = b"".join(chunks)
        if len(data) != st.st_size:
            raise AssetError("File changed while reading")
        return data
    finally:
        os.close(fd)


def _atomic_write(path: Path, data: bytes) -> None:
    parent = path.parent
    st = parent.lstat()
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise AssetError("Attachment parent is unsafe")
    fd, temporary = tempfile.mkstemp(prefix=".upload-", dir=parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb", closefd=True) as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)


def _project_path(host, value, *, directory=False, existing=True) -> Path:
    root = Path(host.profile.root).resolve(strict=True)
    try:
        candidate = workspace.local_path(root, value, absolute=True)
    except (workspace.WorkspaceError, TypeError, ValueError):
        raise AssetError("Invalid or protected workspace path") from None
    relative = candidate.relative_to(root)
    current = root
    for part in relative.parts:
        current = current / part
        try:
            st = current.lstat()
        except FileNotFoundError:
            if existing:
                raise
            continue
        if stat.S_ISLNK(st.st_mode) or stat.S_ISFIFO(st.st_mode) or stat.S_ISSOCK(st.st_mode):
            raise AssetError("Workspace links and special files are not allowed")
    if existing:
        try:
            st = candidate.lstat()
        except OSError:
            raise AssetError("Workspace file is unavailable") from None
        if stat.S_ISLNK(st.st_mode) or stat.S_ISFIFO(st.st_mode) or stat.S_ISSOCK(st.st_mode):
            raise AssetError("Workspace links and special files are not allowed")
        if directory and not stat.S_ISDIR(st.st_mode):
            raise AssetError("Expected an existing workspace directory")
        if not directory and stat.S_ISREG(st.st_mode) and st.st_nlink != 1:
            raise AssetError("Workspace hard links are not allowed")
        if not directory and not stat.S_ISREG(st.st_mode):
            raise AssetError("Only regular workspace files can be read")
    return candidate


def _metadata(path: Path, *, allow_symlink=False) -> dict:
    link = path.lstat()
    if stat.S_ISLNK(link.st_mode) and not allow_symlink:
        raise AssetError("Workspace links are not allowed")
    info = path.stat() if stat.S_ISLNK(link.st_mode) else link
    return {
        "createdAtMs": int(info.st_birthtime * 1000) if hasattr(info, "st_birthtime") else int(info.st_ctime * 1000),
        "isDirectory": stat.S_ISDIR(info.st_mode),
        "isFile": stat.S_ISREG(info.st_mode),
        "isSymlink": stat.S_ISLNK(link.st_mode),
        "modifiedAtMs": int(info.st_mtime * 1000),
    }


def _upload_metadata(host, value) -> dict:
    root, parts = _upload_path(host, value)
    path = _checked_private(root, parts)
    return _metadata(path)


def _manifest_path(host) -> Path:
    return _asset_root(host) / "index.json"


def _load_manifest(host) -> dict:
    path = _manifest_path(host)
    try:
        st = path.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_size > 16 * 1024 * 1024:
            raise AssetError("Asset index is unsafe")
        value = json.loads(path.read_text())
        if not isinstance(value, dict):
            raise AssetError("Asset index is invalid")
        value.setdefault("attachments", {})
        value.setdefault("turnRefs", {})
        return value
    except FileNotFoundError:
        return {"attachments": {}, "turnRefs": {}}
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise AssetError("Asset index is unavailable") from None


def _save_manifest(host, manifest: dict) -> None:
    encoded = json.dumps(manifest, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    if len(encoded) > 16 * 1024 * 1024:
        raise AssetError("Asset index is full")
    _atomic_write(_manifest_path(host), encoded)


def _json_size(value) -> int:
    try:
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode())
    except (TypeError, ValueError, UnicodeError):
        raise AssetError("Attachment payload must be JSON") from None


def _page(items: list, params: dict, key) -> dict:
    return page(items, params, key=key)


def _worker_asset_dir(host, thread_id: str, generation: str | None = None) -> Path:
    thread_id = _thread_id(thread_id)
    existing = getattr(host, "engines", {}).get(thread_id)
    if existing is not None:
        state = Path(existing.ctx.state)
    else:
        base = _private_dir(Path(config.HOME), "workers", host.profile.key, "threads", host.account, thread_id)
        if generation is None:
            with contextlib.suppress(ValueError, KeyError, TypeError):
                generation = host.store.read(thread_id)[0].get("_workerGeneration")
        if generation is not None:
            if not isinstance(generation, str) or not generation or "/" in generation or "\\" in generation or generation in (".", ".."):
                raise AssetError("Invalid worker generation")
            state = _private_dir(base, "sessions", generation)
        else:
            state = base
    return _private_dir(state, "attachments")


def _image_type(path: Path, data: bytes) -> str:
    ext = path.suffix.lower()
    spec = IMAGE_TYPES.get(ext)
    if spec and any(data.startswith(prefix) for prefix in spec[1]):
        if ext == ".webp" and data[8:12] != b"WEBP":
            raise AssetError("Invalid image file")
        return spec[0]
    raise AssetError("Unsupported or invalid image file")


def _image_bytes(value) -> tuple[bytes, str]:
    if not isinstance(value, dict):
        raise AssetError("Invalid image input")
    if value.get("type") == "localImage":
        raise AssetError("Image must be uploaded to this host first")
    # Remote URLs would turn this operation into a network fetch. Only bounded
    # data URLs are accepted; fileId and ordinary URLs need a host upload first.
    url = value.get("url")
    match = re.fullmatch(r"data:(image/(?:png|jpeg|gif|webp));base64,([A-Za-z0-9+/=]+)", url or "")
    if not match or len(match.group(2)) > ((MAX_FILE_BYTES + 2) // 3) * 4:
        raise AssetError("Image must be uploaded to this host first")
    try:
        data = base64.b64decode(match.group(2), validate=True)
    except (binascii.Error, ValueError):
        raise AssetError("Invalid image data") from None
    mime = match.group(1)
    suffix = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}[mime]
    if len(data) > MAX_FILE_BYTES or _image_type(Path("file" + suffix), data) != mime:
        raise AssetError("Invalid or oversized image")
    return data, mime


def _copy_image(host, thread_id: str, item: dict, generation=None) -> dict:
    if item.get("type") == "localImage":
        root, parts = _upload_path(host, item.get("path"), allow_root=False)
        source = _checked_private(root, parts)
        data = _read_regular(source)
        mime = _image_type(source, data)
    else:
        data, mime = _image_bytes(item)
    if len(data) > MAX_FILE_BYTES:
        raise AssetError("Image is too large")
    ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}[mime]
    ident = uuid.uuid4().hex
    directory = _worker_asset_dir(host, thread_id, generation)
    total, count = 0, 0
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                count += 1
                st = entry.stat(follow_symlinks=False)
                if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                    raise AssetError("Private attachment directory is unsafe")
                total += st.st_size
    except OSError:
        raise AssetError("Private attachment directory is unavailable") from None
    if count >= MAX_THREAD_ASSET_FILES or total + len(data) > MAX_THREAD_ASSET_BYTES:
        raise AssetError("Thread attachment storage limit reached")
    destination = directory / (ident + ext)
    _atomic_write(destination, data)
    # Resolve after writing and retain only a path under the thread worker state.
    resolved = destination.resolve(strict=True)
    engine = getattr(host, "engines", {}).get(thread_id)
    state = Path(engine.ctx.state if engine is not None else directory.parent).resolve(strict=True)
    if not resolved.is_relative_to(state) or destination.is_symlink():
        destination.unlink(missing_ok=True)
        raise AssetError("Private attachment path escaped worker state")
    return {"attachmentId": ident, "mimeType": mime, "path": str(resolved)}


def prepare_input(host, meta, params, *, replace_existing=False) -> dict:
    """Resolve only host-uploaded image refs; keep public input unchanged."""
    if not isinstance(params, dict) or not isinstance(params.get("input"), list):
        raise AssetError("Invalid turn input")
    images = [item for item in params["input"] if isinstance(item, dict) and item.get("type") in ("image", "localImage")]
    if meta.get("ephemeral"):
        if images:
            raise AssetError("Temporary threads do not store image attachments")
        return {k: v for k, v in params.items() if not k.startswith("_agw_")}
    if len(images) > 8:
        raise AssetError("Too many images")
    if not images:
        private_fields = {"_agw_attachment_files", "_agw_prompt_suffix", "_agw_attachment_client_id"}
        cleaned = {key: value for key, value in params.items() if key not in private_fields}
        client_id = params.get("clientUserMessageId")
        if isinstance(client_id, str) and client_id:
            refs = _reference_files(host, meta.get("id"), client_id, meta.get("_workerGeneration"))
            if refs:
                cleaned["_agw_attachment_files"] = refs
                if host.profile.kind not in {"pi", "echo"}:
                    cleaned["_agw_prompt_suffix"] = "\n\nAttached image file(s) are available to this worker at: " + ", ".join(ref["path"] for ref in refs) + ". Image bytes were not included in this text prompt."
        return params if cleaned == params else cleaned
    thread_id = _thread_id(meta.get("id"))
    client_id = params.get("clientUserMessageId")
    if isinstance(client_id, str) and client_id and not replace_existing:
        existing = _reference_files(host, thread_id, client_id, meta.get("_workerGeneration"))
        if existing:
            result = {key: value for key, value in params.items() if key not in {"_agw_attachment_files", "_agw_prompt_suffix", "_agw_attachment_client_id"}}
            result["input"] = [
                {"type": "text", "text": "[Attached image]"} if isinstance(item, dict) and item.get("type") in ("image", "localImage") else item
                for item in params["input"]
            ]
            result["_agw_attachment_files"] = existing
            if host.profile.kind not in {"pi", "echo"}:
                result["_agw_prompt_suffix"] = "\n\nAttached image file(s) are available to this worker at: " + ", ".join(ref["path"] for ref in existing) + ". Image bytes were not included in this text prompt."
            return result
    total = 0
    files = []
    try:
        for item in images:
            ref = _copy_image(host, thread_id, item, meta.get("_workerGeneration"))
            size = Path(ref["path"]).stat().st_size
            total += size
            if total > MAX_FILE_BYTES:
                Path(ref["path"]).unlink(missing_ok=True)
                raise AssetError("Combined image input is too large")
            files.append(ref)
    except Exception:
        for ref in files:
            Path(ref["path"]).unlink(missing_ok=True)
        raise
    result = dict(params)
    result.pop("_agw_attachment_files", None)
    result.pop("_agw_prompt_suffix", None)
    client_id = params.get("clientUserMessageId")
    if not isinstance(client_id, str) or not client_id:
        client_id = uuid.uuid4().hex
        result["clientUserMessageId"] = client_id
    result["input"] = [
        {"type": "text", "text": "[Attached image]"} if isinstance(item, dict) and item.get("type") in ("image", "localImage") else item
        for item in params["input"]
    ]
    result["_agw_attachment_files"] = files
    if host.profile.kind not in {"pi", "echo"}:
        result["_agw_prompt_suffix"] = "\n\nAttached image file(s) are available to this worker at: " + ", ".join(ref["path"] for ref in files) + ". Image bytes were not included in this text prompt."
    return result


def rollback_turn_refs(host, thread_id, client_id, files) -> None:
    """Remove only refs just committed for a failed admission and unreferenced files."""
    thread_id = _thread_id(thread_id)
    manifest = _load_manifest(host)
    by_thread = manifest["turnRefs"].get(thread_id, {})
    current = by_thread.get(client_id)
    wanted = [
        {"attachmentId": item.get("attachmentId"), "mimeType": item.get("mimeType")}
        for item in files if isinstance(item, dict)
    ]
    if current == wanted:
        by_thread.pop(client_id, None)
        if not by_thread:
            manifest["turnRefs"].pop(thread_id, None)
        _save_manifest(host, manifest)
    keep = {
        row.get("attachmentId")
        for refs in manifest["turnRefs"].get(thread_id, {}).values()
        for row in refs
        if isinstance(row, dict)
    }
    directory = _worker_asset_dir(host, thread_id)
    for item in wanted:
        ident = item.get("attachmentId")
        if ident in keep or not isinstance(ident, str) or not re.fullmatch(r"[a-f0-9]{32}", ident):
            continue
        for suffix in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
            target = directory / (ident + suffix)
            with contextlib.suppress(OSError):
                st = target.lstat()
                if stat.S_ISREG(st.st_mode) and not stat.S_ISLNK(st.st_mode) and st.st_nlink == 1:
                    target.unlink()


def discard_uncommitted_files(host, thread_id, files) -> None:
    """Drop staged files only when no durable turn ref names the opaque ID."""
    thread_id = _thread_id(thread_id)
    manifest = _load_manifest(host)
    keep = {
        row.get("attachmentId")
        for refs in manifest["turnRefs"].get(thread_id, {}).values()
        for row in refs
        if isinstance(row, dict)
    }
    directory = _worker_asset_dir(host, thread_id)
    for item in files if isinstance(files, list) else []:
        ident = item.get("attachmentId") if isinstance(item, dict) else None
        if ident in keep or not isinstance(ident, str) or not re.fullmatch(r"[a-f0-9]{32}", ident):
            continue
        for suffix in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
            target = directory / (ident + suffix)
            with contextlib.suppress(OSError):
                st = target.lstat()
                if stat.S_ISREG(st.st_mode) and not stat.S_ISLNK(st.st_mode) and st.st_nlink == 1:
                    target.unlink()


def remove_turn_refs(host, thread_id, client_id) -> None:
    thread_id = _thread_id(thread_id)
    manifest = _load_manifest(host)
    refs = manifest["turnRefs"].get(thread_id, {}).pop(client_id, [])
    if not manifest["turnRefs"].get(thread_id):
        manifest["turnRefs"].pop(thread_id, None)
    _save_manifest(host, manifest)
    rollback_turn_refs(host, thread_id, "", refs)


def _reference_files(host, thread_id, client_id, generation=None):
    manifest = _load_manifest(host)
    refs = manifest["turnRefs"].get(_thread_id(thread_id), {}).get(client_id, [])
    if not isinstance(refs, list):
        return []
    directory = _worker_asset_dir(host, thread_id, generation)
    found = []
    for ref in refs:
        if not isinstance(ref, dict) or not re.fullmatch(r"[a-f0-9]{32}", str(ref.get("attachmentId", ""))):
            continue
        mime = ref.get("mimeType")
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}.get(mime)
        if not ext:
            continue
        path = directory / (ref["attachmentId"] + ext)
        try:
            data = _read_regular(path)
        except (OSError, AssetError):
            continue
        if _image_type(path, data) == mime:
            found.append({"attachmentId": ref["attachmentId"], "mimeType": mime, "path": str(path.resolve())})
    return found


def commit_turn_refs(host, thread_id, client_id, files, *, replace=False):
    """Persist validated sidecar refs after the corresponding input is admitted."""
    thread_id = _thread_id(thread_id)
    _thread_meta(host, thread_id)
    client_id = _valid_string(client_id, "client message ID", 256)
    if not isinstance(files, list) or len(files) > 8:
        raise AssetError("Invalid attachment references")
    refs = []
    directory = _worker_asset_dir(host, thread_id)
    for value in files:
        if not isinstance(value, dict):
            raise AssetError("Invalid attachment reference")
        ident, mime = value.get("attachmentId"), value.get("mimeType")
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}.get(mime)
        if not ext or not isinstance(ident, str) or not re.fullmatch(r"[a-f0-9]{32}", ident):
            raise AssetError("Invalid attachment reference")
        path = directory / (ident + ext)
        data = _read_regular(path)
        if _image_type(path, data) != mime:
            raise AssetError("Invalid attachment reference")
        refs.append({"attachmentId": ident, "mimeType": mime})
    manifest = _load_manifest(host)
    by_thread = manifest["turnRefs"].setdefault(thread_id, {})
    # Idempotent replays cannot replace the image accepted the first time.
    previous = by_thread.get(client_id)
    if replace:
        by_thread[client_id] = refs
    elif previous is None:
        by_thread[client_id] = refs
    else:
        return False
    _save_manifest(host, manifest)
    if replace:
        keep = {
            row.get("attachmentId")
            for values in by_thread.values()
            for row in values
            if isinstance(row, dict)
        }
        for row in previous or []:
            ident = row.get("attachmentId") if isinstance(row, dict) else None
            if ident in keep:
                continue
            if isinstance(ident, str) and re.fullmatch(r"[a-f0-9]{32}", ident):
                for suffix in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                    with contextlib.suppress(OSError):
                        (directory / (ident + suffix)).unlink()
        return previous or []
    return True


def fork_turn_refs(host, source_thread, turn_ids, dest_thread) -> None:
    source_thread, dest_thread = _thread_id(source_thread), _thread_id(dest_thread)
    _thread_meta(host, source_thread)
    _thread_meta(host, dest_thread)
    if not isinstance(turn_ids, (list, tuple, set)) or len(turn_ids) > 5000:
        raise AssetError("Invalid turn reference set")
    kept = set(turn_ids)
    clients = {
        item.get("clientId")
        for turn in host.store.turns(source_thread)
        if turn.get("id") in kept
        for item in turn.get("items", [])
        if item.get("type") == "userMessage" and isinstance(item.get("clientId"), str)
    }
    manifest = _load_manifest(host)
    source_refs = manifest["turnRefs"].get(source_thread, {})
    dest_refs = manifest["turnRefs"].setdefault(dest_thread, {})
    source_dir, dest_dir = _worker_asset_dir(host, source_thread), _worker_asset_dir(host, dest_thread)
    for client in clients:
        refs = source_refs.get(client, [])
        copied = []
        for ref in refs:
            ident, mime = ref.get("attachmentId"), ref.get("mimeType")
            ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}.get(mime)
            if not ext or not re.fullmatch(r"[a-f0-9]{32}", str(ident)):
                continue
            data = _read_regular(source_dir / (ident + ext))
            _atomic_write(dest_dir / (ident + ext), data)
            copied.append(dict(attachmentId=ident, mimeType=mime))
        if copied:
            dest_refs[client] = copied
    _save_manifest(host, manifest)


def retain_turn_refs(host, thread_id, turn_ids) -> None:
    thread_id = _thread_id(thread_id)
    _thread_meta(host, thread_id)
    if not isinstance(turn_ids, (list, tuple, set)):
        raise AssetError("Invalid turn reference set")
    clients = {
        item.get("clientId")
        for turn in host.store.turns(thread_id)
        if turn.get("id") in set(turn_ids)
        for item in turn.get("items", [])
        if item.get("type") == "userMessage" and isinstance(item.get("clientId"), str)
    }
    manifest = _load_manifest(host)
    by_thread = manifest["turnRefs"].get(thread_id, {})
    discarded = [row for client, refs in by_thread.items() if client not in clients for row in refs if isinstance(row, dict)]
    for client in list(by_thread):
        if client not in clients:
            del by_thread[client]
    _save_manifest(host, manifest)
    keep = {
        row.get("attachmentId")
        for refs in by_thread.values()
        for row in refs
        if isinstance(row, dict)
    }
    directory = _worker_asset_dir(host, thread_id)
    for row in discarded:
        ident = row.get("attachmentId")
        if ident in keep or not isinstance(ident, str) or not re.fullmatch(r"[a-f0-9]{32}", ident):
            continue
        for suffix in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
            target = directory / (ident + suffix)
            with contextlib.suppress(OSError):
                st = target.lstat()
                if stat.S_ISREG(st.st_mode) and not stat.S_ISLNK(st.st_mode) and st.st_nlink == 1:
                    target.unlink()


def delete_thread(host, thread_id) -> None:
    """Delete attachment metadata and only this thread's private worker files."""
    thread_id = _thread_id(thread_id)
    manifest = _load_manifest(host)
    manifest["attachments"].pop(thread_id, None)
    manifest["turnRefs"].pop(thread_id, None)
    _save_manifest(host, manifest)
    base = _private_dir(Path(config.HOME), "workers", host.profile.key, "threads", host.account, thread_id)
    targets = [base / "attachments"]
    sessions = base / "sessions"
    try:
        session_st = sessions.lstat()
    except FileNotFoundError:
        session_st = None
    if session_st and stat.S_ISDIR(session_st.st_mode) and not stat.S_ISLNK(session_st.st_mode):
        try:
            for entry in sessions.iterdir():
                entry_st = entry.lstat()
                if stat.S_ISDIR(entry_st.st_mode) and not stat.S_ISLNK(entry_st.st_mode):
                    targets.append(entry / "attachments")
        except OSError:
            pass
    for target in targets:
        try:
            target_st = target.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISDIR(target_st.st_mode) and not stat.S_ISLNK(target_st.st_mode):
            shutil.rmtree(target)


def _attachment_list(host, thread_id) -> list[dict]:
    _thread_meta(host, thread_id)
    rows = _load_manifest(host)["attachments"].get(_thread_id(thread_id), [])
    if not isinstance(rows, list):
        raise AssetError("Attachment index is invalid")
    return rows


def _valid_string(value, label, limit=512):
    if not isinstance(value, str) or not value or len(value.encode()) > limit or "\0" in value:
        raise AssetError("Invalid " + label)
    return value


def _attachment(host, conn, method, params, delivery):
    if method == "thread/attachment/owner/list" or method == "thread/attachmentOwner/list":
        attachment_type = _valid_string(params.get("attachmentType"), "attachment type", 128)
        identity_key = _valid_string(params.get("identityKey"), "attachment identity", 512)
        archived = params.get("archived")
        if archived not in (None, True, False):
            raise AssetError("Invalid archived filter")
        candidates = host.store.list(False) + host.store.list(True)
        owners = []
        for meta in candidates:
            is_archived = bool(host.store.read(meta["id"])[2])
            if archived is not None and archived != is_archived:
                continue
            if any(row.get("attachmentType") == attachment_type and row.get("identityKey") == identity_key for row in _attachment_list(host, meta["id"])):
                owners.append({"threadId": meta["id"], "archived": is_archived})
        return _page(owners, params, key=lambda row: row["threadId"])

    thread_id = _thread_id(params.get("threadId"))
    rows = _attachment_list(host, thread_id)
    if method == "thread/attachment/list":
        return _page(rows, params, key=lambda row: row["id"])
    attachment_type = _valid_string(params.get("attachmentType"), "attachment type", 128)
    identity_key = _valid_string(params.get("identityKey"), "attachment identity", 512)
    found = next((row for row in rows if row.get("attachmentType") == attachment_type and row.get("identityKey") == identity_key), None)
    if method == "thread/attachment/add":
        payload = params.get("payload")
        if _json_size(payload) > MAX_ATTACHMENT_JSON:
            raise AssetError("Attachment payload is too large")
        if found:
            return {"outcome": "existing", "attachment": found}
        entry = {"attachmentType": attachment_type, "createdAt": int(time.time()), "id": str(uuid.uuid4()), "identityKey": identity_key, "payload": payload}
        manifest = _load_manifest(host)
        manifest["attachments"].setdefault(thread_id, []).append(entry)
        _save_manifest(host, manifest)
        delivery.notify(thread_id, "thread/attachment/updated", attachmentId=entry["id"], attachmentType=attachment_type, identityKey=identity_key, operation="created", threadId=thread_id)
        return {"outcome": "created", "attachment": entry}
    if method == "thread/attachment/remove":
        if found:
            manifest = _load_manifest(host)
            manifest["attachments"][thread_id] = [row for row in rows if row.get("id") != found["id"]]
            _save_manifest(host, manifest)
            delivery.notify(thread_id, "thread/attachment/updated", attachmentId=found["id"], attachmentType=attachment_type, identityKey=identity_key, operation="deleted", threadId=thread_id)
        return {}
    raise NotImplementedError


def _match(relative: str, query: str) -> list[int] | None:
    indices, position = [], 0
    for char in query:
        index = relative.find(char, position)
        if index < 0:
            return None
        indices.append(index)
        position = index + len(char)
    return indices


def _search(root: Path, query: str) -> list[dict]:
    pending = [root]
    hits, visited = [], 0
    term = query.casefold()
    while pending and visited < MAX_SEARCH_ENTRIES:
        directory = pending.pop(0)
        try:
            with os.scandir(directory) as entries:
                children = sorted(entries, key=lambda entry: entry.name.casefold())
        except OSError:
            continue
        for entry in children:
            visited += 1
            if visited > MAX_SEARCH_ENTRIES:
                break
            if entry.name in SKIP_SEARCH or entry.is_symlink():
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
            except OSError:
                continue
            if not is_dir and not is_file:
                continue
            if SENSITIVE.search(entry.name):
                continue
            full = Path(entry.path)
            if is_dir:
                pending.append(full)
            relative = full.relative_to(root).as_posix()
            indices = _match(relative.casefold(), term)
            if indices is None:
                continue
            score = max(0, 10_000 - len(relative) - (indices[-1] if indices else 0) + (2000 if entry.name.casefold().startswith(term) else 0))
            hits.append({"file_name": entry.name, "indices": indices, "match_type": "directory" if is_dir else "file", "path": relative, "root": str(root), "score": score})
    hits.sort(key=lambda row: (-row["score"], row["path"].casefold(), row["path"]))
    return hits[:MAX_SEARCH_RESULTS]


def _search_roots(host, roots) -> list[Path]:
    if not isinstance(roots, list) or len(roots) > MAX_SEARCH_ROOTS:
        raise AssetError("Expected up to 32 authorized search roots")
    found = []
    for raw in roots:
        path = _project_path(host, raw, directory=True)
        if path not in found:
            found.append(path)
    return found


async def _fuzzy(host, conn, method, params):
    state = _state(host)
    if method == "fuzzyFileSearch":
        query = params.get("query")
        token = params.get("cancellationToken")
        if not isinstance(query, str) or len(query) > MAX_SEARCH_QUERY or "\0" in query:
            raise AssetError("Invalid search query")
        roots = _search_roots(host, params.get("roots"))
        key = (conn, token) if isinstance(token, str) and token else None
        if key:
            old = state.tokens.get(key)
            if old:
                old.cancel()
        task = asyncio.create_task(asyncio.to_thread(lambda: [hit for root in roots for hit in _search(root, query)]))
        if key:
            state.tokens[key] = task
        try:
            files = await task
            files.sort(key=lambda row: (-row["score"], row["path"].casefold(), row["path"]))
            return {"files": files[:MAX_SEARCH_RESULTS]}
        finally:
            if key and state.tokens.get(key) is task:
                del state.tokens[key]

    ident = _valid_string(params.get("sessionId"), "search session", 256)
    key = (conn, ident)
    if method == "fuzzyFileSearch/sessionStart":
        old = state.searches.pop(key, None)
        if old and old.get("task"):
            old["task"].cancel()
        state.searches[key] = {"roots": _search_roots(host, params.get("roots")), "task": None}
        return {}
    if method == "fuzzyFileSearch/sessionStop":
        old = state.searches.pop(key, None)
        if old and old.get("task"):
            old["task"].cancel()
        return {}
    session = state.searches.get(key)
    if not session:
        raise AssetError("Unknown file search session")
    query = params.get("query")
    if not isinstance(query, str) or len(query) > MAX_SEARCH_QUERY or "\0" in query:
        raise AssetError("Invalid search query")
    if session.get("task"):
        session["task"].cancel()

    async def update():
        try:
            files = await asyncio.to_thread(lambda: [hit for root in session["roots"] for hit in _search(root, query)])
            files.sort(key=lambda row: (-row["score"], row["path"].casefold(), row["path"]))
            if state.searches.get(key) is session:
                await conn({"method": "fuzzyFileSearch/sessionUpdated", "params": {"files": files[:MAX_SEARCH_RESULTS], "query": query, "sessionId": ident}})
        except asyncio.CancelledError:
            return
        except Exception:
            if state.searches.get(key) is session:
                await conn({"method": "warning", "params": {"message": "File search failed", "threadId": None}})
        finally:
            if state.searches.get(key) is session:
                await conn({"method": "fuzzyFileSearch/sessionCompleted", "params": {"sessionId": ident}})

    session["task"] = asyncio.create_task(update())
    return {}


def _skills(host, method, params, delivery):
    state = _state(host)
    if method == "skills/extraRoots/set":
        roots = params.get("extraRoots")
        if not isinstance(roots, list) or len(roots) > MAX_SEARCH_ROOTS:
            raise AssetError("Invalid skill roots")
        checked = []
        for raw in roots:
            path = _project_path(host, raw, directory=True)
            if path not in checked:
                checked.append(path)
        state.extra_roots = tuple(str(path) for path in checked)
        for thread_id in tuple(host.listeners):
            delivery.notify(thread_id, "skills/changed")
        return {}
    cwds = params.get("cwds") or [str(host.profile.root)]
    # An isolated mobile scratch alias is not a real path in the project.
    # Never scan another workspace or expose the worker's private directory.
    scratch = []
    workspace_map = getattr(host, "workspace", None)
    if workspace_map and getattr(workspace_map, "scratch", None) is not None:
        if not isinstance(cwds, list) or len(cwds) > MAX_SEARCH_ROOTS:
            raise AssetError("Expected up to 32 authorized search roots")
        project_cwds = []
        for raw in cwds:
            if not isinstance(raw, str) or not Path(raw).is_absolute():
                raise AssetError("Expected an absolute workspace path")
            bound, path = workspace_map.locate(raw)
            if bound is workspace_map.scratch:
                bound.check_root()
                workspace.allowed(bound.root, str(path))
                if raw not in scratch:
                    scratch.append(raw)
            else:
                project_cwds.append(raw)
        cwds = project_cwds
    roots = _search_roots(host, cwds)
    all_roots = []
    for cwd in roots:
        for relative in ("skills",):
            try:
                candidate = _project_path(host, str(cwd / relative), directory=True, existing=False)
            except AssetError:
                continue
            try:
                if candidate.is_dir() and not candidate.is_symlink():
                    all_roots.append(candidate)
            except OSError:
                continue
    for raw in state.extra_roots:
        path = _project_path(host, raw, directory=True)
        if path not in all_roots:
            all_roots.append(path)
    data = []
    for cwd in roots:
        skills = []
        errors = []
        skill_roots = [root for root in all_roots if root == cwd or root.is_relative_to(cwd)]
        seen = set()
        for root in skill_roots:
            try:
                children = sorted(root.iterdir(), key=lambda path: path.name.casefold())
            except OSError:
                continue
            for directory in children:
                if directory.is_symlink() or not directory.is_dir():
                    continue
                file = directory / "SKILL.md"
                try:
                    st = file.lstat()
                    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > 128 * 1024:
                        continue
                    content = file.read_text(encoding="utf-8")
                except (OSError, UnicodeError):
                    continue
                if SENSITIVE.search(str(file.relative_to(cwd))):
                    continue
                match = re.match(r"\A---\s*\n(.*?)\n---\s*(?:\n|$)", content, re.S)
                front = match.group(1) if match else ""
                name_match = re.search(r"(?m)^name:\s*['\"]?(.+?)['\"]?\s*$", front)
                desc_match = re.search(r"(?m)^description:\s*['\"]?(.+?)['\"]?\s*$", front)
                name = (name_match.group(1).strip() if name_match else directory.name)
                description = desc_match.group(1).strip() if desc_match else ""
                if not name or len(name) > 128 or name in seen:
                    errors.append({"message": "Invalid or duplicate skill", "path": str(file)})
                    continue
                seen.add(name)
                skills.append({"name": name, "description": description[:2048], "path": str(file.resolve()), "scope": "repo", "enabled": True, "pluginId": None})
        data.append({"cwd": str(cwd), "skills": skills, "errors": errors})
    data.extend({"cwd": raw, "skills": [], "errors": []} for raw in scratch)
    return {"data": data}


async def _git_diff(host, params):
    cwd = _project_path(host, params.get("cwd"), directory=True)
    root = Path(host.profile.root).resolve(strict=True)
    command = shutil.which("git")
    if not command:
        raise AssetError("Local Git is unavailable")
    env = {
        "PATH": os.defpath,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_PAGER": "cat",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_EXTERNAL_DIFF": "",
        "GIT_CONFIG_COUNT": "0",
    }

    try:
        proc = await asyncio.create_subprocess_exec(
            command, "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "diff.external=", "-C", str(cwd), "rev-parse", "--show-toplevel",
            cwd=cwd, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            top_raw = await asyncio.wait_for(proc.stdout.read(4097), 10)
            await asyncio.wait_for(proc.wait(), 10)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise AssetError("Local Git operation timed out") from None
        if proc.returncode or len(top_raw) > 4096:
            raise AssetError("A local Git checkout with an upstream is required")
        top = Path(top_raw.decode("utf-8", "strict").strip()).resolve(strict=True)
        proc = await asyncio.create_subprocess_exec(
            command, "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "diff.external=", "-C", str(cwd), "rev-parse", "--absolute-git-dir",
            cwd=cwd, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            git_raw = await asyncio.wait_for(proc.stdout.read(4097), 10)
            await asyncio.wait_for(proc.wait(), 10)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise AssetError("Local Git operation timed out") from None
        if proc.returncode or len(git_raw) > 4096:
            raise AssetError("Invalid local Git metadata")
        git_dir = Path(git_raw.decode("utf-8", "strict").strip()).resolve(strict=True)
    except (UnicodeError, OSError):
        raise AssetError("A local Git checkout with an upstream is required") from None
    if not top.is_relative_to(root) or not git_dir.is_relative_to(root):
        raise AssetError("Git checkout is outside the authorized workspace")
    dot_git = top / ".git"
    try:
        git_meta = dot_git.lstat()
    except OSError:
        raise AssetError("Invalid local Git metadata") from None
    # Worktree/submodule .git files can redirect Git outside the authorized tree.
    if stat.S_ISLNK(git_meta.st_mode) or not stat.S_ISDIR(git_meta.st_mode):
        raise AssetError("Invalid local Git metadata")

    config_file = dot_git / "config"
    try:
        raw_config = _read_regular(config_file, max_bytes=1024 * 1024)
    except (OSError, AssetError):
        raise AssetError("Invalid local Git metadata") from None
    dangerous_config = re.compile(rb"(?im)^\s*\[(?:include(?:if)?(?:\s|])|filter(?:\s|])|diff\.[^]]*(?:\s|]))|^\s*(?:command|textconv)\s*=")
    if dangerous_config.search(raw_config):
        raise AssetError("Git filters and includes are not allowed")
    # Attribute files can select repository-defined filters, including ignored
    # files and .git/info/attributes. Walk names only and never follow links.
    info_attributes = dot_git / "info" / "attributes"
    try:
        info_attributes.lstat()
    except FileNotFoundError:
        pass
    else:
        raise AssetError("Git attributes and filters are not allowed")
    pending, visited = [top], 0
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                children = list(entries)
        except OSError:
            continue
        for entry in children:
            visited += 1
            if visited > MAX_SEARCH_ENTRIES:
                raise AssetError("Git checkout is too large to inspect safely")
            if entry.name == ".gitattributes":
                raise AssetError("Git attributes and filters are not allowed")
            if entry.name == ".git" or entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                pending.append(Path(entry.path))

    async def run(args, *, size=MAX_FILE_BYTES):
        try:
            proc = await asyncio.create_subprocess_exec(
                command, "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "diff.external=", "-C", str(cwd), *args,
                cwd=cwd, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )
            chunks, remaining = [], size + 1
            async with asyncio.timeout(10):
                while remaining:
                    block = await proc.stdout.read(min(65536, remaining))
                    if not block:
                        break
                    chunks.append(block)
                    remaining -= len(block)
                if remaining == 0:
                    proc.kill()
                    await proc.wait()
                    raise AssetError("Git diff exceeds the supported size")
                await proc.wait()
            if proc.returncode:
                raise AssetError("A local Git checkout with an upstream is required")
            return b"".join(chunks)
        except asyncio.TimeoutError:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise AssetError("Local Git operation timed out") from None
        except OSError:
            raise AssetError("A local Git checkout with an upstream is required") from None

    base = (await run(["merge-base", "HEAD", "@{upstream}"], size=1024)).decode("ascii", "strict").strip()
    if not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", base):
        raise AssetError("Invalid local Git base")
    names = await run(["diff", "--name-only", "-z", base, "--"])
    changed = [part.decode("utf-8", "replace") for part in names.split(b"\0") if part]
    if any(SENSITIVE.search(name) or any(part.casefold() in workspace.PROTECTED for part in PurePosixPath(name).parts) for name in changed):
        raise AssetError("Diff contains protected files")
    diff = (await run(["diff", "--no-ext-diff", "--no-textconv", "--no-color", "--ignore-submodules=all", base, "--"])).decode("utf-8", "replace")
    return {"sha": base, "diff": diff}


async def _watch(host, conn, params):
    state = _state(host)
    ident = _valid_string(params.get("watchId"), "watch ID", 256)
    raw = params.get("path")
    if not isinstance(raw, str) or not Path(raw).is_absolute():
        raise AssetError("Expected an absolute workspace path")
    locations = getattr(host, "workspace", None)
    if locations:
        bound, path = locations.locate(raw)
    else:
        bound, path = workspace.Workspace(host.profile.root), Path(raw)
    _, parts = bound._path(str(path))
    initial = _stat_signature(bound, parts)
    key = (conn, ident)
    if key not in state.watches and len(state.watches) >= 128:
        raise AssetError("Too many watches")
    old = state.watches.pop(key, None)
    if old:
        old.cancel()

    async def poll():
        previous = initial
        try:
            while True:
                await asyncio.sleep(0.2)
                current = _stat_signature(bound, parts)
                if current != previous:
                    previous = current
                    if state.watches.get(key) is asyncio.current_task():
                        await conn({"method": "fs/changed", "params": {"changedPaths": [raw], "watchId": ident}})
        except (asyncio.CancelledError, OSError, ValueError, RuntimeError):
            return
        finally:
            if state.watches.get(key) is asyncio.current_task():
                state.watches.pop(key)

    task = asyncio.create_task(poll())
    state.watches[key] = task
    return {"path": raw}


def _stat_signature(bound, parts):
    # Missing optional files can appear or be atomically replaced. Resolve
    # each poll through the same no-follow directory walk as getMetadata.
    try:
        with bound._walk(parts[:-1]) as parent:
            st = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False) if parts else os.fstat(parent)
            if not (stat.S_ISDIR(st.st_mode) or (stat.S_ISREG(st.st_mode) and st.st_nlink == 1)):
                raise AssetError("Invalid watch target")
            signature = st.st_ino, st.st_mtime_ns, st.st_size, st.st_mode
            if not stat.S_ISDIR(st.st_mode):
                return signature
            # Directory mtime alone misses in-place changes to existing files.
            with bound._walk(parts) as directory, os.scandir(directory) as entries:
                children = []
                for entry in entries:
                    if entry.is_symlink() or SENSITIVE.search(entry.name):
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    children.append((entry.name, info.st_mtime_ns, info.st_size))
                return signature, tuple(sorted(children))
    except FileNotFoundError:
        return None


def _upload_remove(host, value, recursive, force):
    root, parts = _upload_path(host, value, allow_root=False)
    path = _checked_private(root, parts)
    try:
        st = path.lstat()
    except FileNotFoundError:
        if force:
            return {}
        raise
    if stat.S_ISLNK(st.st_mode):
        raise AssetError("Upload symlinks are not allowed")
    if stat.S_ISDIR(st.st_mode):
        if recursive:
            # rmtree does not traverse symlink entries; reject them anyway.
            for current, dirs, files in os.walk(path, followlinks=False):
                if any((Path(current) / name).is_symlink() for name in dirs + files):
                    raise AssetError("Upload symlinks are not allowed")
            shutil.rmtree(path)
        else:
            path.rmdir()
    else:
        path.unlink()
    return {}


async def handle(host, conn, method, params, delivery) -> dict:
    if method in {"thread/attachment/add", "thread/attachment/list", "thread/attachment/remove", "thread/attachmentOwner/list"}:
        return _attachment(host, conn, method, params, delivery)
    if method.startswith("fuzzyFileSearch"):
        return await _fuzzy(host, conn, method, params)
    if method in {"skills/list", "skills/extraRoots/set"}:
        return _skills(host, method, params, delivery)
    if method == "gitDiffToRemote":
        return await _git_diff(host, params)
    if method == "fs/watch":
        return await _watch(host, conn, params)
    if method == "fs/unwatch":
        ident = _valid_string(params.get("watchId"), "watch ID", 256)
        task = _state(host).watches.pop((conn, ident), None)
        if task:
            task.cancel()
        return {}
    if method in {"fs/createDirectory", "fs/createUniqueDirectory", "fs/getMetadata", "fs/readDirectory", "fs/readFile", "fs/writeFile", "fs/copy", "fs/remove"}:
        is_upload = handles_upload(method, params)
        if method == "fs/writeFile":
            if not is_upload:
                raise NotImplementedError
            root, parts = _upload_path(host, params.get("path"), allow_root=False)
            data64 = params.get("dataBase64")
            if not isinstance(data64, str) or len(data64) > ((MAX_FILE_BYTES + 2) // 3) * 4:
                raise AssetError("Invalid or oversized upload")
            try:
                data = base64.b64decode(data64, validate=True)
            except (binascii.Error, ValueError):
                raise AssetError("Invalid base64 file content") from None
            if base64.b64encode(data).decode("ascii") != data64 or len(data) > MAX_FILE_BYTES:
                raise AssetError("Invalid or oversized upload")
            path = _checked_private(root, parts)
            _atomic_write(path, data)
            return {}
        if method == "fs/copy":
            source_root, source_parts = _upload_path(host, params.get("sourcePath"), allow_root=False)
            destination_root, destination_parts = _upload_path(host, params.get("destinationPath"), allow_root=False)
            source = _checked_private(source_root, source_parts)
            destination = _checked_private(destination_root, destination_parts)
            data = _read_regular(source)
            _atomic_write(destination, data)
            return {}
        if method == "fs/remove":
            if not is_upload:
                raise NotImplementedError
            return _upload_remove(host, params.get("path"), params.get("recursive", True) is True, params.get("force", True) is True)
        if method == "fs/readFile":
            if is_upload:
                root, parts = _upload_path(host, params.get("path"), allow_root=False)
                data = _read_regular(_checked_private(root, parts))
            else:
                path = _project_path(host, params.get("path"))
                data = _read_regular(path)
            return {"dataBase64": base64.b64encode(data).decode("ascii")}
        if method == "fs/readDirectory":
            if is_upload:
                root, parts = _upload_path(host, params.get("path"))
                directory = _checked_private(root, parts)
            else:
                directory = _project_path(host, params.get("path"), directory=True)
            entries = []
            with os.scandir(directory) as iterator:
                for entry in iterator:
                    if entry.is_symlink() or SENSITIVE.search(entry.name):
                        continue
                    entries.append({"fileName": entry.name, "isDirectory": entry.is_dir(follow_symlinks=False), "isFile": entry.is_file(follow_symlinks=False)})
            entries.sort(key=lambda row: row["fileName"].casefold())
            return {"entries": entries}
        if method == "fs/getMetadata":
            if is_upload:
                return _upload_metadata(host, params.get("path"))
            return _metadata(_project_path(host, params.get("path")))
        if method == "fs/createDirectory":
            if not is_upload:
                raise NotImplementedError
            root, parts = _upload_path(host, params.get("path"))
            recursive = params.get("recursive", True)
            if recursive is not True and recursive is not False:
                raise AssetError("Invalid recursive option")
            if not parts:
                return {}
            if recursive:
                _private_dir(root, *parts)
            else:
                parent = _checked_private(root, parts[:-1])
                target = parent / parts[-1]
                target.mkdir(mode=0o700)
            return {}
        if method == "fs/createUniqueDirectory":
            if not is_upload:
                raise NotImplementedError
            value = params.get("path")
            root, parts = _upload_path(host, value, allow_root=False)
            prefix = parts[-1]
            if len(prefix.encode()) > 218:
                raise AssetError("Unique directory name is too long")
            if params.get("resolveSymlinksThrough") is not None:
                through = params.get("resolveSymlinksThrough")
                through_parts = _remote_parts(through)
                if through_parts is None or parts[: len(through_parts)] != through_parts:
                    raise AssetError("Invalid upload ancestor")
            subdirectories = params.get("subdirectories") or []
            if not isinstance(subdirectories, list) or len(subdirectories) > 16:
                raise AssetError("Invalid subdirectories")
            for name in subdirectories:
                _valid_string(name, "subdirectory", 255)
                if "/" in name or "\\" in name or name in (".", ".."):
                    raise AssetError("Invalid subdirectory")
            parent = _private_dir(root, *parts[:-1])
            target = None
            for suffix in [""] + [f"-{index}" for index in range(2, 101)] + ["-" + uuid.uuid4().hex for _ in range(4)]:
                candidate = parent / (prefix + suffix)
                try:
                    candidate.mkdir(mode=0o700)
                    target = candidate
                    break
                except FileExistsError:
                    continue
            if target is None:
                raise AssetError("Could not claim a unique upload directory")
            try:
                for name in subdirectories:
                    (target / name).mkdir(mode=0o700)
            except OSError:
                shutil.rmtree(target, ignore_errors=True)
                raise AssetError("Could not prepare upload directory") from None
            rel = tuple(parts[:-1]) + (target.name,)
            return {"path": str(PurePosixPath("/tmp/codex-remote-attachments").joinpath(*rel))}
    raise NotImplementedError


def disconnect(host, conn) -> None:
    """Cancel host/connection scoped watches, searches and pending operations."""
    state = _STATES.get(host)
    if state is None:
        return
    def selected(key):
        return conn is None or key[0] is conn

    for mapping in (state.watches, state.searches, state.tokens):
        for key, value in list(mapping.items()):
            if not selected(key):
                continue
            del mapping[key]
            task = value if isinstance(value, asyncio.Task) else value.get("task")
            if task:
                task.cancel()
    if conn is None:
        _STATES.pop(host, None)
