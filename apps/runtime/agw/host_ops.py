"""Bounded, connection-scoped host process operations.

Only a small read-only command vocabulary is available. No arbitrary shell or
environment overrides are accepted; PTYs are limited to a fixed /bin/cat.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import os
import shlex
import stat
import struct
import time
import weakref
from pathlib import Path

from . import diagnostics, history_page

try:
    import fcntl
    import termios
except ImportError:  # pragma: no cover - platform-specific
    fcntl = termios = None

METHODS = frozenset(
    {
        "process/spawn",
        "process/writeStdin",
        "process/resizePty",
        "process/kill",
        "command/exec",
        "command/exec/write",
        "command/exec/resize",
        "command/exec/terminate",
        "thread/shellCommand",
        "thread/backgroundTerminals/list",
        "thread/backgroundTerminals/clean",
        "thread/backgroundTerminals/terminate",
    }
)

MAX_OUTPUT = 1024 * 1024
MAX_STDIN = 64 * 1024
MAX_SECONDS = 5
_HOSTS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


class _State:
    def __init__(self):
        self.processes: dict[tuple[int, str], dict] = {}
        self.shell_threads: set[str] = set()
        self.shell_processes: dict[str, tuple[object, asyncio.subprocess.Process]] = {}


def _state(host):
    value = _HOSTS.get(host)
    if value is None:
        value = _State()
        _HOSTS[host] = value
    return value


def handles_command(method, params):
    return isinstance(method, str) and method in {
        "command/exec",
        "command/exec/write",
        "command/exec/resize",
        "command/exec/terminate",
    }


def parallel_class(method, params):
    """Classify requests that must run alongside a pending interactive command."""
    if not isinstance(method, str):
        return None
    if method in {"command/exec", "process/spawn", "thread/shellCommand"}:
        return "long"
    if method in {
        "command/exec/write",
        "command/exec/terminate",
        "process/writeStdin",
        "process/kill",
    }:
        return "control"
    return None


def shell_busy(host, thread_id):
    return thread_id in _state(host).shell_threads


def _command(params, host):
    command = params.get("command")
    if not isinstance(command, list) or not command or len(command) > 8:
        raise ValueError("Unsupported command")
    if any(
        not isinstance(arg, str) or len(arg) > 2048 or "\0" in arg for arg in command
    ):
        raise ValueError("Unsupported command")
    if Path(command[0]).name in {"sh", "bash", "zsh"}:
        if len(command) != 3 or command[1] not in {"-c", "-lc"}:
            raise ValueError("Shell execution is unavailable")
        try:
            command = shlex.split(command[2])
        except ValueError:
            raise ValueError("Unsupported command") from None
        if not command:
            raise ValueError("Unsupported command")
    name, args = command[0], command[1:]
    cwd = params.get("cwd")
    directory = host.workspace.cwd(cwd, existing=True) if cwd else host.profile.root
    if name == "pwd" and not args:
        return ["/bin/pwd"], str(directory)
    if name == "ls" and all(isinstance(arg, str) for arg in args):
        paths = [arg for arg in args if not arg.startswith("-")]
        if len(paths) > 1:
            raise ValueError("Unsupported command")
        from .workspace import folder_query

        listing = folder_query(
            host.profile.root,
            {"command": ["ls", *args], "cwd": str(directory)},
        )
        return ["/bin/echo", listing.rstrip("\n")], str(directory)
    if name == "echo" and args in (["$HOME"], ["~"]):
        from .workspace import folder_query

        value = folder_query(
            host.profile.root,
            {"command": ["echo", args[0]], "cwd": str(directory)},
        ).rstrip("\n")
        return ["/bin/echo", value], str(directory)
    if name == "echo" and len(args) <= 16 and not params.get("streamStdin"):
        if sum(len(arg.encode("utf-8")) for arg in args) > MAX_STDIN:
            raise ValueError("Command input is too large")
        return ["/bin/echo", *args], str(directory)
    if name in ("cat", "/bin/cat") and not args:
        return ["/bin/cat"], str(directory)
    raise ValueError("Command is outside the read-only host subset")


def _desktop_probe(host, params):
    """Translate fixed desktop capability probes. Never pass a script to a process."""
    cmd = params.get("command")
    if (cmd == ["/usr/bin/uname", "-m"] and not params.get("tty")
            and params.get("cwd") == str(host.profile.root)):
        host.workspace.project.check_root()
        diagnostics.detail(commandShape="architecture")
        return ["/usr/bin/uname", "-m"], str(host.profile.root)
    if (not isinstance(cmd, list) or len(cmd) != 3 or cmd[:2] != ["/bin/sh", "-c"]
            or not isinstance(cmd[2], str) or len(cmd[2]) > 1024
            or params.get("tty") or params.get("cwd") != "/"):
        return None
    root = host.profile.root
    host.workspace.project.check_root()
    # Some desktop clients request an open stdin for every process. The
    # fixed executables below take no input and never receive a shell script.
    words = shlex.split(cmd[2])
    if words == ["printf", "%s", "$HOME"]:
        diagnostics.detail(commandShape="home")
        return ["/usr/bin/printf", "%s", str(root)], str(root)
    if (cmd[2].lstrip().startswith(("git=$(command -v git)", 'git="$(command -v git)"'))
            and words[-3:] == ["exec", "$git", "--version"] and Path("/usr/bin/git").is_file()):
        diagnostics.detail(commandShape="gitVersion")
        return ["/usr/bin/git", "--version"], str(root)
    return None


def _git_location(host, params):
    """Answer desktop repository discovery from directory metadata only."""
    cmd = params.get("command")
    if (not isinstance(cmd, list) or cmd[:8] != [
            "git", "-c", "safe.bareRepository=explicit", "-c",
            "core.hooksPath=/dev/null", "-c", "core.fsmonitor=", "rev-parse"]
            or params.get("tty")):
        return None
    args = cmd[8:]
    combined = ["--path-format=absolute", "--show-toplevel", "--git-common-dir"]
    if args not in (combined, ["--show-toplevel"], ["--absolute-git-dir"], ["--show-prefix"]):
        return None
    safe = {"LC_MESSAGES": "C", "LANGUAGE": "C", "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0"}
    env = params.get("env")
    if env is not None and (not isinstance(env, dict) or any(
            k not in safe or safe[k] != v for k, v in env.items())):
        raise ValueError("Environment overrides are unavailable")
    cwd = params.get("cwd")
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        raise ValueError("Invalid workspace directory")
    bound, directory = host.workspace.locate(cwd)
    _, parts = bound._path(str(directory))
    diagnostics.detail(commandShape="gitLocation")
    # Do not inspect the user's real home or resolve scratch aliases on disk.
    with bound._walk(parts):
        pass
    missing = (128, "stderr", b"fatal: not a git repository\n")
    if bound is not host.workspace.project:
        return missing
    for depth in range(len(parts), -1, -1):
        try:
            with bound._walk((*parts[:depth], ".git")) as fd:
                def kind(name):
                    return os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode

                # No linked worktrees, gitfiles, redirected common dirs or
                # symbolic links. Never read config, refs, hooks or remotes.
                try:
                    kind("commondir")
                except FileNotFoundError:
                    pass
                else:
                    raise ValueError("Unsupported Git directory")
                if not (stat.S_ISREG(kind("HEAD")) and stat.S_ISDIR(kind("objects"))
                        and stat.S_ISDIR(kind("refs"))):
                    raise ValueError("Unsupported Git directory")
        except FileNotFoundError:
            continue
        top = bound.root.joinpath(*parts[:depth])
        if args == combined:
            text = f"{top}\n{top / '.git'}"
        elif args == ["--absolute-git-dir"]:
            text = str(top / ".git")
        elif args == ["--show-prefix"]:
            text = "".join(part + "/" for part in parts[depth:])
        else:
            text = str(top)
        return 0, "stdout", (text + "\n").encode()
    return missing


async def _spawn(host, conn, params, *, command_mode=False):
    location = _git_location(host, params)
    if "env" in params and location is None:
        raise ValueError("Environment overrides are unavailable")
    if params.get("disableTimeout") or params.get("disableOutputCap"):
        raise ValueError("Unbounded process options are unavailable")
    probe = _desktop_probe(host, params)
    timeout = params.get("timeoutMs")
    if (probe or location) and type(timeout) is int and 0 < timeout <= 60000:
        timeout = min(timeout, MAX_SECONDS * 1000)
    if timeout is not None and (
        type(timeout) is not int or not 1 <= timeout <= MAX_SECONDS * 1000
    ):
        raise ValueError("Invalid process timeout")
    tty = params.get("tty") is True
    if params.get("size") is not None and not tty:
        raise ValueError("PTY is unavailable on this host")
    if not location:
        command, cwd = probe or _command(params, host)
    cap = params.get("outputBytesCap", 1024 * 1024)
    if cap is None:
        cap = MAX_OUTPUT
    if type(cap) is not int or cap < 0:
        raise ValueError("Invalid output cap")
    cap = min(cap, MAX_OUTPUT)
    if tty and params.get("size") is not None:
        _validate_size(params.get("size"))
    handle = params.get("processHandle") or params.get("processId")
    if not isinstance(handle, str) or not handle or len(handle) > 128:
        raise ValueError("Invalid process handle")
    state = _state(host)
    key = (id(conn), handle)
    if key in state.processes:
        raise ValueError("Process handle is already in use")
    if len(state.processes) >= 8:
        raise ValueError("Process limit reached")
    stream_stdin = params.get("streamStdin") is True
    if not location and command[0] == "/bin/cat" and not stream_stdin and not tty:
        raise ValueError("cat requires streamed stdin")
    entry = {
        "proc": None,
        "conn": conn,
        "remaining": {"stdout": cap, "stderr": cap},
        "task": None,
        "stdout": [],
        "stderr": [],
        "stdoutCapReached": False,
        "stderrCapReached": False,
        "commandMode": command_mode,
        "stream": params.get("streamStdoutStderr") is True or tty,
        "state": state,
        "key": key,
        "starting": True,
    }
    state.processes[key] = entry
    if location:
        async def deliver_location():
            try:
                code, stream, data = location
                await _capture(entry, handle, stream, data)
                await _finish(entry, handle, code)
            finally:
                state.processes.pop(key, None)

        entry["task"] = asyncio.create_task(deliver_location())
        return entry
    try:
        if tty:
            if command != ["/bin/cat"]:
                raise ValueError("PTY is limited to /bin/cat")
            if os.name != "posix" or fcntl is None or termios is None:
                raise NotImplementedError("PTY is unavailable on this platform")
            import pty

            master, slave = pty.openpty()
            try:
                proc = await asyncio.create_subprocess_exec(
                    "/bin/cat",
                    cwd=cwd,
                    env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                    stdin=slave,
                    stdout=slave,
                    stderr=slave,
                    start_new_session=True,
                )
            except BaseException:
                os.close(master)
                os.close(slave)
                raise
            os.close(slave)
            os.set_blocking(master, False)
            entry.update(proc=proc, ptyFd=master, tty=True, exitCode=None)
            entry.pop("starting", None)
            size = params.get("size")
            if size is not None:
                _resize(entry, size)
            entry["task"] = asyncio.create_task(_collect_pty(entry, handle, params))
            return entry
        proc = await asyncio.create_subprocess_exec(
            *command,
            cwd=cwd,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        entry["proc"] = proc
        entry.pop("starting", None)
        if state.processes.get(key) is not entry:
            proc.kill()
            await proc.wait()
            raise ValueError("Process connection closed")
    except BaseException:
        state.processes.pop(key, None)
        raise
    if not stream_stdin:
        proc.stdin.close()

    duration = (timeout or MAX_SECONDS * 1000) / 1000

    async def collect():
        async def pump(stream_name, reader):
            while data := await reader.read(32768):
                await _capture(entry, handle, stream_name, data)

        try:
            try:
                async with asyncio.timeout(duration):
                    await asyncio.gather(
                        pump("stdout", proc.stdout), pump("stderr", proc.stderr)
                    )
                    code = await proc.wait()
            except TimeoutError:
                if proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                await proc.wait()
                diagnostics.detail(timedOut=True)
                code = -1
            await _finish(entry, handle, code)
        finally:
            state.processes.pop(key, None)

    entry["task"] = asyncio.create_task(collect())
    return entry


async def _capture(entry, handle, stream, data):
    # Each stream owns its cap. Keep draining after truncation so a full pipe
    # cannot block exit. Never send the same bytes in both delta and exit.
    remaining = entry["remaining"][stream]
    if entry[stream + "CapReached"]:
        return
    chunk = data[:remaining]
    entry["remaining"][stream] -= len(chunk)
    capped = len(data) > remaining
    entry[stream + "CapReached"] = capped
    if entry["stream"]:
        await _notify_output(entry, handle, stream, chunk, capped)
    elif chunk:
        entry[stream].append(chunk)


async def _finish(entry, handle, code):
    entry["exitCode"] = code
    if not entry["commandMode"]:
        await entry["conn"]({
            "method": "process/exited",
            "params": {
                "processHandle": handle,
                "exitCode": code,
                "stdout": b"".join(entry["stdout"]).decode("utf-8", "replace"),
                "stderr": b"".join(entry["stderr"]).decode("utf-8", "replace"),
                "stdoutCapReached": entry["stdoutCapReached"],
                "stderrCapReached": entry["stderrCapReached"],
            },
        })


async def _notify_output(entry, handle, stream_name, chunk, capped=False):
    method = (
        "command/exec/outputDelta" if entry["commandMode"] else "process/outputDelta"
    )
    field = "processId" if entry["commandMode"] else "processHandle"
    await entry["conn"](
        {
            "method": method,
            "params": {
                field: handle,
                "stream": stream_name,
                "deltaBase64": base64.b64encode(chunk).decode(),
                "capReached": capped,
            },
        }
    )


def _resize(entry, size):
    rows, cols = _validate_size(size)
    if not entry.get("tty") or "ptyFd" not in entry:
        raise ValueError("Unknown PTY process handle")
    fcntl.ioctl(
        entry["ptyFd"], termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0)
    )


def _validate_size(size):
    if not isinstance(size, dict):
        raise TypeError("Invalid terminal size")
    rows, cols = size.get("rows"), size.get("cols")
    if (
        type(rows) is not int
        or type(cols) is not int
        or not 1 <= rows <= 500
        or not 1 <= cols <= 500
    ):
        raise ValueError("Invalid terminal size")
    return rows, cols


async def _pty_write(fd, value):
    remaining = memoryview(value)
    loop = asyncio.get_running_loop()
    while remaining:
        try:
            written = os.write(fd, remaining)
            remaining = remaining[written:]
        except BlockingIOError:
            ready = loop.create_future()

            def writable(ready=ready):
                if not ready.done():
                    ready.set_result(None)

            loop.add_writer(fd, writable)
            try:
                await ready
            finally:
                loop.remove_writer(fd)


async def _pty_read(fd):
    loop = asyncio.get_running_loop()
    ready = loop.create_future()

    def receive():
        if ready.done():
            return
        try:
            ready.set_result(os.read(fd, 32768))
        except BlockingIOError:
            return
        except OSError:
            ready.set_result(b"")

    loop.add_reader(fd, receive)
    try:
        return await ready
    finally:
        loop.remove_reader(fd)


async def _collect_pty(entry, handle, params):
    fd = entry["ptyFd"]
    timeout = params.get("timeoutMs") or MAX_SECONDS * 1000
    deadline = asyncio.get_running_loop().time() + timeout / 1000
    try:
        while True:
            data = await asyncio.wait_for(
                _pty_read(fd),
                max(0.01, deadline - asyncio.get_running_loop().time()),
            )
            if not data:
                break
            await _capture(entry, handle, "stdout", data)
        entry["exitCode"] = await entry["proc"].wait()
    except TimeoutError:
        if entry["proc"].returncode is None:
            entry["proc"].kill()
        await entry["proc"].wait()
        diagnostics.detail(timedOut=True)
        entry["exitCode"] = -1
    except asyncio.CancelledError:
        if entry["proc"].returncode is None:
            entry["proc"].kill()
        await entry["proc"].wait()
        raise
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)
        if entry["exitCode"] is not None:
            with contextlib.suppress(Exception):
                await _finish(entry, handle, entry["exitCode"])
        entry["state"].processes.pop(entry["key"], None)


def _picker_script(params):
    """Recognize the iOS directory-picker envelope. Never run either script."""
    argv = params.get("command")
    if not (isinstance(argv, list) and len(argv) == 7
            and argv[:2] == ["/bin/sh", "-c"] and argv[4:6] == ["/bin/sh", "-lc"]
            and all(isinstance(s, str) and len(s) <= 4096 and "\0" not in s for s in argv)
            and shlex.split(argv[2]) == ["printf", r"\0;", "exec", "$@"]):
        return None
    return argv[6].strip()


async def _picker(host, conn, params, script):
    # The outer printf emits the client's NUL frame delimiter. cwd=/ and
    # environment hints are transport metadata, never worker inputs.
    pid = params.get("processId")
    timeout = params.get("timeoutMs")
    cap = params.get("outputBytesCap")
    if (params.get("streamStdoutStderr") is not True or not isinstance(pid, str)
            or not 0 < len(pid) <= 128 or params.get("tty") or params.get("streamStdin")
            or params.get("disableTimeout") or params.get("disableOutputCap")
            or params.get("size") is not None or type(timeout) is not int or not 0 < timeout <= 60000
            or type(cap) is not int or not 0 < cap <= MAX_OUTPUT):
        raise ValueError("Invalid picker options")
    if (id(conn), pid) in _state(host).processes:
        raise ValueError("Process handle is already in use")
    root = host.profile.root
    host.workspace.project.check_root()
    if shlex.split(script) == ["cd", "$HOME", "&&", "pwd", "-P"]:
        diagnostics.detail(commandShape="home")
        output = str(root) + "\n"
    else:
        diagnostics.detail(commandShape="unsupported")
        raise ValueError("Unsupported folder query")
    payload = b"\0" + output.encode("utf-8")
    diagnostics.detail(outputBytes=min(len(payload), cap), capped=len(payload) > cap)
    await _notify_output({"commandMode": True, "conn": conn}, pid, "stdout",
                         payload[:cap], len(payload) > cap)
    return {"exitCode": 0, "stdout": "", "stderr": ""}



async def _exec(host, conn, params):
    script = _picker_script(params)
    if script is not None:
        return await _picker(host, conn, params, script)
    if (
        params.get("streamStdin")
        or params.get("streamStdoutStderr")
        or params.get("tty")
    ) and not params.get("processId"):
        raise ValueError("Streaming commands require a process ID")
    if params.get("size") and not params.get("tty"):
        raise ValueError("Terminal size requires PTY mode")
    process_id = params.get("processId")
    if process_id is None:
        process_id = "exec-" + str(id(params))
        params = dict(params, processId=process_id)
    entry = await _spawn(host, conn, params, command_mode=True)
    await entry["task"]
    return {
        "exitCode": entry["exitCode"],
        "stdout": ""
        if entry["stream"]
        else b"".join(entry["stdout"]).decode("utf-8", "replace"),
        "stderr": ""
        if entry["stream"]
        else b"".join(entry["stderr"]).decode("utf-8", "replace"),
    }


async def _shell_command(host, conn, params, delivery):
    from .protocol import user_item
    from .store import uid
    from .submissions import client_id

    thread_id = params.get("threadId")
    if not isinstance(thread_id, str) or thread_id in host.active:
        raise ValueError("Thread is busy or unknown")
    meta, _native, archived = host.store.read(thread_id)
    if archived:
        raise ValueError("Thread is archived")
    client = client_id(params)
    if client and host.store.duplicate(thread_id, client):
        return {}
    command = params.get("command")
    if not isinstance(command, str):
        raise TypeError("Shell command must be text")
    try:
        command_args = shlex.split(command)
    except ValueError:
        raise ValueError("Unsupported command") from None
    argv, cwd = _command({**params, "command": command_args}, host)
    if len(_state(host).shell_threads) > 4:
        raise ValueError("Shell command limit reached")
    started_ms = time.time_ns() // 1_000_000
    started_at = started_ms // 1000
    started_ns = time.monotonic_ns()
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    state = _state(host)
    state.shell_processes[thread_id] = (conn, proc)
    try:
        async with asyncio.timeout(MAX_SECONDS):
            stdout, stderr = await proc.communicate()
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise ValueError("Safe command timed out") from None
    except asyncio.CancelledError:
        proc.kill()
        await proc.wait()
        raise
    finally:
        state.shell_processes.pop(thread_id, None)
    output = stdout[:MAX_OUTPUT].decode("utf-8", "replace")
    err = stderr[: MAX_OUTPUT - len(stdout[:MAX_OUTPUT])].decode("utf-8", "replace")
    command_text = "Safe host command: " + command
    answer = output + ("\n" + err if err else "")
    if not answer:
        answer = f"Command exited with status {proc.returncode}."
    now = int(time.time())
    turn = {
        "id": uid(),
        "items": [
            user_item(command_text, client),
            {"type": "agentMessage", "id": uid(), "text": answer},
        ],
        "itemsView": "full",
        "status": "completed",
        "startedAt": started_at,
        "completedAt": now,
        "durationMs": max(0, (time.monotonic_ns() - started_ns) // 1_000_000),
        "error": None,
    }
    if thread_id in host.active:
        raise ValueError("Thread is busy")
    meta.update(updatedAt=now, preview=meta.get("preview", "") or command_text[:180])
    completed_ms = max(started_ms, time.time_ns() // 1_000_000)
    for item in turn["items"]:
        item.update(startedAtMs=started_ms, completedAtMs=completed_ms)
    host.store.begin(meta, turn, client)
    host.attach(thread_id, conn)
    started = turn
    if meta.get("historyMode") == "paginated":
        started = dict(turn, items=[], itemsView="notLoaded", status="inProgress",
                       completedAt=None, durationMs=None)
    delivery.notify(thread_id, "turn/started", threadId=thread_id, turn=started)
    for item in turn["items"]:
        delivery.notify(
            thread_id,
            "item/started",
            threadId=thread_id,
            turnId=turn["id"],
            item={k: v for k, v in item.items() if k != "completedAtMs"},
            startedAtMs=started_ms,
        )
        delivery.notify(
            thread_id,
            "item/completed",
            completedAtMs=completed_ms,
            threadId=thread_id,
            turnId=turn["id"],
            item=item,
        )
    delivery.notify(thread_id, "turn/completed", threadId=thread_id,
                    turn=history_page.completion_view(meta, turn))
    return {}


async def handle(host, conn, method, params, delivery):
    if method in {
        "thread/backgroundTerminals/list",
        "thread/backgroundTerminals/clean",
    }:
        if method.endswith("/list"):
            thread_id = params.get("threadId")
            if not isinstance(thread_id, str):
                raise ValueError("Invalid thread ID")
            host.store.read(thread_id)
            return {"data": [], "nextCursor": None}
        return {}
    if method == "thread/shellCommand":
        thread_id = params.get("threadId")
        if not isinstance(thread_id, str):
            raise ValueError("Invalid thread ID")
        state = _state(host)
        if thread_id in state.shell_threads:
            raise ValueError("Thread is busy")
        state.shell_threads.add(thread_id)
        try:
            return await _shell_command(host, conn, params, delivery)
        finally:
            state.shell_threads.discard(thread_id)
    if method == "thread/backgroundTerminals/terminate":
        thread_id = params.get("threadId")
        if not isinstance(thread_id, str):
            raise ValueError("Invalid thread ID")
        host.store.read(thread_id)
        return {"terminated": False}
    if method in {"process/resizePty", "command/exec/resize"}:
        handle = params.get(
            "processHandle" if method.startswith("process/") else "processId"
        )
        entry = _state(host).processes.get((id(conn), handle))
        if entry is None or not entry.get("tty"):
            raise ValueError("Unknown PTY process handle")
        _resize(entry, params.get("size"))
        return {}
    if method in {"process/spawn", "command/exec"}:
        if method == "command/exec":
            return await _exec(host, conn, params)
        await _spawn(host, conn, params)
        return {}
    key_name = "processId" if method.startswith("command/") else "processHandle"
    handle = params.get(key_name)
    entry = _state(host).processes.get((id(conn), handle))
    if entry is None:
        raise ValueError("Unknown process handle")
    if entry.get("starting"):
        raise ValueError("Process is not ready")
    proc = entry["proc"]
    if method in {"process/kill", "command/exec/terminate"}:
        if proc is not None:
            proc.kill()
            return {}
        raise ValueError("Process is not ready")
    delta = params.get("deltaBase64")
    if delta is None and params.get("closeStdin"):
        if entry.get("tty"):
            await _pty_write(entry["ptyFd"], b"\x04")
            return {}
        if proc is not None and proc.stdin and not proc.stdin.is_closing():
            proc.stdin.close()
            return {}
        raise ValueError("Process stdin is unavailable")
    if not isinstance(delta, str) or len(delta) > ((MAX_STDIN + 2) // 3) * 4:
        raise ValueError("Invalid stdin data")
    try:
        data = base64.b64decode(delta, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("Invalid stdin data") from None
    if len(data) > MAX_STDIN:
        raise ValueError("Invalid stdin data")
    if entry.get("tty"):
        if data:
            await _pty_write(entry["ptyFd"], data)
    else:
        if proc is None or proc.stdin.is_closing():
            raise ValueError("Invalid stdin data")
        proc.stdin.write(data)
        await proc.stdin.drain()
    if params.get("closeStdin"):
        if entry.get("tty"):
            await _pty_write(entry["ptyFd"], b"\x04")
        else:
            proc.stdin.close()
    return {}


def disconnect(host, conn):
    state = _HOSTS.get(host)
    if state is None:
        return
    for thread_id, (owner, proc) in tuple(state.shell_processes.items()):
        if conn is None or owner is conn:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
            state.shell_threads.discard(thread_id)
    entries = list(state.processes.items())
    for key, entry in entries:
        if conn is not None and entry["conn"] is not conn:
            continue
        proc = entry["proc"]
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        task = entry.get("task")
        if task and not task.done():
            task.cancel()
        state.processes.pop(key, None)
