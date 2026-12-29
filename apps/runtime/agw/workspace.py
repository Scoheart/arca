"""Confine mobile workspace setup and navigation to the local profile root."""

from __future__ import annotations

import contextlib
import errno
import os
from pathlib import Path
import re
import shlex
import stat
import uuid

from .catalog import READ_ONLY_PROJECTS as READ_ONLY_PROJECTS

# Child homes, gateway identity stores and transcript indexes must never overlap.
PROTECTED = {
    ".ssh",
    ".aws",
    ".gnupg",
    ".codex",
    ".config",
    ".git",
    ".agent-gateway",
    ".env",
    "beancount",
    "agent-memory",
    "private",
    ".npmrc",
    ".netrc",
    ".claude",
    ".workbuddy",
    ".agents",
    ".kube",
    ".docker",
    "credentials",
}
DENY = r"(^|/)(\.env(\.[^/]*)?|[^/]+\.(key|p12|pem|pfx)|id_rsa|auth\.json|credentials\.json)(/|$)"


PROJECTLESS = Path("Documents/Codex")
GATEWAY = Path(__file__).resolve().parents[1]
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
METHODS = frozenset(
    {
        "fs/createDirectory",
        "fs/createUniqueDirectory",
        "fs/readDirectory",
        "fs/getMetadata",
        "command/exec",
    }
)


class WorkspaceError(ValueError):
    """Only fixed error descriptions may be sent to the phone."""


class DirectoryPreparationError(WorkspaceError):
    """A unique-directory request failed before any exclusive mkdir."""


def valid_name(name, byte_limit):
    return (
        isinstance(name, str)
        and name not in ("", ".", "..")
        and not any(c in name for c in "/\\:\0")
        and len(name.encode("utf-8")) <= byte_limit
    )


def check_relative(path: Path) -> None:
    if any(part == ".." or part.casefold() in PROTECTED for part in path.parts):
        raise WorkspaceError("Protected workspace path")
    if re.search(DENY, str(path), re.I):
        raise WorkspaceError("Protected workspace path")


def local_path(root: Path, value: str | None, *, absolute=False) -> Path:
    """Resolve the mobile client's projectless directory without touching its real home."""
    if value is None and not absolute:
        return root
    if not isinstance(value, str) or not value or chr(0) in value:
        raise WorkspaceError("Invalid workspace path")
    path = Path(value)
    if absolute and not path.is_absolute():
        raise WorkspaceError("Expected an absolute workspace path")
    if not path.is_absolute():
        path = root / path
    if not path.is_relative_to(root):
        # A remote client can derive Documents/Codex from the parent of
        # initialize.codexHome. Map only that namespace, never the home itself.
        for base in (Path.home(), root.parent):
            if path.is_relative_to(base / PROJECTLESS):
                path = root / path.relative_to(base)
                break
        else:
            raise WorkspaceError("Path outside the authorized workspace")
    check_relative(path.relative_to(root))
    return path


def allowed(root: Path, value: str | None = None, *, directory=True) -> Path:
    """Validate an existing path both before and after resolving links."""
    path = local_path(root, value)
    actual = path.resolve(strict=True)
    if not actual.is_relative_to(root):
        raise WorkspaceError("Path outside the authorized workspace")
    check_relative(actual.relative_to(root))
    if directory and not actual.is_dir():
        raise WorkspaceError("Expected an existing workspace directory")
    return actual


class Workspace:
    """Directory writes never follow a client-selected symlink or chmod a parent."""

    def __init__(self, root, *, read_only=False):
        self.root = root
        self.identity = self.root.lstat()
        self.read_only = read_only

    def check_root(self):
        if (
            not os.path.samestat(self.root.lstat(), self.identity)
            or self.root.resolve(strict=True) != self.root
        ):
            raise WorkspaceError("Workspace root changed")

    def _path(self, value):
        path = local_path(self.root, value, absolute=True)
        parts = path.relative_to(self.root).parts
        if len(parts) > 64 or any(len(p.encode("utf-8")) > 255 for p in parts):
            raise WorkspaceError("Invalid workspace path")
        if self.root in GATEWAY.parents and Path(str(path).casefold()).is_relative_to(
            str(GATEWAY).casefold()
        ):
            raise WorkspaceError("Protected workspace path")
        return path, parts

    @contextlib.contextmanager
    def _walk(self, parts, *, create=False):
        # Validate the full relative path before creating even the first parent.
        # Each next component is relative to the already opened directory.
        self.check_root()
        fd = os.open(self.root, DIRECTORY_FLAGS)
        try:
            if not os.path.samestat(self.identity, os.fstat(fd)):
                raise WorkspaceError("Workspace root changed")
            for name in parts:
                try:
                    child = os.open(name, DIRECTORY_FLAGS, dir_fd=fd)
                except FileNotFoundError:
                    if not create:
                        raise
                    if self.read_only:
                        raise WorkspaceError("Workspace is read-only")
                    with contextlib.suppress(FileExistsError):
                        os.mkdir(name, mode=0o700, dir_fd=fd)
                    child = os.open(name, DIRECTORY_FLAGS, dir_fd=fd)
                os.close(fd)
                fd = child
            yield fd
        finally:
            os.close(fd)

    def create(self, params):
        _, parts = self._path(params.get("path"))
        recursive = params.get("recursive")
        if recursive is None:
            recursive = True
        if not isinstance(recursive, bool):
            raise WorkspaceError("Invalid recursive option")
        if recursive:
            with self._walk(parts, create=True):
                return {}
        # Exclusive create is a reservation: the client picks another name
        # on EEXIST. Reporting success on collision could mix two conversations.
        if not parts:
            raise FileExistsError(errno.EEXIST, "File exists")
        if self.read_only:
            raise WorkspaceError("Workspace is read-only")
        with self._walk(parts[:-1]) as fd:
            os.mkdir(parts[-1], mode=0o700, dir_fd=fd)
        return {}

    def _reservation(self, params):
        raw = params.get("path")
        path, parts = self._path(raw)
        leaf = raw.rstrip("/").rsplit("/", 1)[-1]
        if (
            not parts
            or not valid_name(leaf, 218)
            or self.read_only
            or any(not valid_name(part, 255) for part in parts[:-1])
        ):
            raise WorkspaceError("Cannot reserve workspace directory")
        through = params.get("resolveSymlinksThrough")
        if through is not None:
            # A client can name an ancestor of its virtual Documents/Codex.
            # Treat the prefix as a constraint only. Never dereference it.
            if (
                not isinstance(through, str)
                or not Path(through).is_absolute()
                or ".." in Path(through).parts
                or not Path(raw).parent.is_relative_to(through)
            ):
                raise WorkspaceError("Invalid workspace ancestor")
        children = params.get("subdirectories")
        if children is None:
            children = []
        if not isinstance(children, list) or len(children) > 16:
            raise WorkspaceError("Invalid workspace subdirectories")
        for child in children:
            if not valid_name(child, 255):
                raise WorkspaceError("Invalid workspace subdirectories")
            check_relative(Path(child))
        if len(set(children)) != len(children):
            raise WorkspaceError("Duplicate workspace subdirectory")
        return path, parts, children

    def create_unique(self, params):
        with contextlib.ExitStack() as stack:
            try:
                path, parts, children = self._reservation(params)
                parent = stack.enter_context(self._walk(parts[:-1], create=True))
            except (OSError, ValueError) as exc:
                raise DirectoryPreparationError("Could not prepare workspace") from exc
            for i in range(1, 106):
                suffix = (
                    "" if i == 1 else f"-{i}" if i <= 100 else "-" + str(uuid.uuid4())
                )
                name = path.name + suffix
                try:
                    os.mkdir(name, mode=0o700, dir_fd=parent)
                    break
                except FileExistsError:
                    continue
            else:
                raise WorkspaceError("Cannot reserve workspace directory")
            fd = os.open(name, DIRECTORY_FLAGS, dir_fd=parent)
            complete = True
            try:
                for child in children:
                    try:
                        os.mkdir(child, mode=0o700, dir_fd=fd)
                        if not stat.S_ISDIR(
                            os.stat(child, dir_fd=fd, follow_symlinks=False).st_mode
                        ):
                            complete = False
                    except OSError:
                        complete = False
                if not os.path.samestat(
                    os.fstat(fd), os.stat(name, dir_fd=parent, follow_symlinks=False)
                ):
                    raise WorkspaceError("Workspace moved")
            finally:
                os.close(fd)
        return {"path": str(path.with_name(name)), "subdirectoriesCreated": complete}

    def metadata(self, params):
        from . import diagnostics

        try:
            return self._metadata(params)
        except FileNotFoundError as exc:
            diagnostics.detail(missingPart="leaf" if exc.filename == Path(params["path"]).name else "parent")
            raise

    def _metadata(self, params):
        value = params.get("path")
        # Desktop tests the existence of the repository marker. Permit only
        # lstat of that single leaf, never a walk, read, or write inside it.
        if isinstance(value, str) and Path(value).name == ".git":
            _, parent_parts = self._path(str(Path(value).parent))
            parts = (*parent_parts, ".git")
        else:
            _, parts = self._path(value)
        with self._walk(parts[:-1]) as parent:
            st = (
                os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
                if parts
                else os.fstat(parent)
            )
        if stat.S_ISLNK(st.st_mode):
            raise WorkspaceError("Workspace link not allowed")
        regular = stat.S_ISREG(st.st_mode)
        return dict(
            isDirectory=stat.S_ISDIR(st.st_mode),
            isFile=regular,
            isSymlink=False,
            createdAtMs=int(getattr(st, "st_birthtime", 0) * 1000),
            modifiedAtMs=st.st_mtime_ns // 1_000_000,
            sizeBytes=st.st_size if regular else None,
        )

    def request(self, method, params):
        if method == "fs/createDirectory":
            return self.create(params)
        if method == "fs/createUniqueDirectory":
            return self.create_unique(params)
        if method == "fs/getMetadata":
            return self.metadata(params)
        self.check_root()
        if method == "fs/readDirectory":
            return {
                "entries": entries(self.root, allowed(self.root, params.get("path")))
            }
        if method == "command/exec":
            return {
                "stdout": folder_query(self.root, params),
                "stderr": "",
                "exitCode": 0,
            }
        raise NotImplementedError


def entries(root, directory):
    result = []
    for node in sorted(directory.iterdir(), key=lambda p: p.name.casefold()):
        if node.is_symlink() or node.name.startswith("."):
            continue
        try:
            checked = allowed(root, str(node), directory=False)
        except (OSError, ValueError, RuntimeError):
            continue
        result.append(
            dict(
                fileName=checked.name,
                isDirectory=checked.is_dir(),
                isFile=checked.is_file(),
            )
        )
        if len(result) >= 500:
            break
    return result


def folder_query(root, params):
    """Emulate directory picker queries, never fork a shell or accept a script."""
    args = params.get("command")
    if (
        not isinstance(args, list)
        or not args
        or not all(isinstance(a, str) for a in args)
    ):
        raise ValueError("Expected command arguments")
    if params.get("env") or params.get("tty") or params.get("streamStdin"):
        raise ValueError("Interactive shell is not available")
    if (
        Path(args[0]).name in {"sh", "zsh", "bash"}
        and len(args) == 3
        and args[1] in {"-c", "-lc"}
    ):
        args = shlex.split(args[2])
    if not args:
        raise ValueError("Empty directory command")
    cmd = Path(args[0]).name
    directory = allowed(root, params.get("cwd"))
    if (
        cmd == "pwd"
        and len(args) == 1
        or cmd == "echo"
        and args[1:] in (["$HOME"], ["~"])
    ):
        result = str(directory if cmd == "pwd" else root) + "\n"
    elif cmd == "ls" and all(
        not a.startswith("-") or set(a) <= set("-1aplAFd") for a in args[1:]
    ):
        paths = [a for a in args[1:] if not a.startswith("-")]
        if len(paths) > 1:
            raise ValueError("Only a single directory may be listed")
        folder = allowed(root, str(directory / paths[0])) if paths else directory
        result = "".join(
            e["fileName"] + ("/" if e["isDirectory"] else "") + "\n"
            for e in entries(root, folder)
        )
    else:
        raise ValueError("Only directory listing is available")
    return result
