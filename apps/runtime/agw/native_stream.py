"""Direct, one-shot native CLI adapters for agents with JSON/text streams.

Each turn owns one bounded child process. This module does not speak ACP and
does not auto-approve native tool requests. Permission decisions remain with
the CLI's own configured mode and the host sandbox.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import signal
import stat
import tempfile
import uuid
from pathlib import Path
from typing import Any

from .backend import Backend, Context, LoginRequired

MAX_OUTPUT = 16 * 1024 * 1024
LINE_LIMIT = 1024 * 1024
LOGIN_SCAN_LIMIT = 64 * 1024
RUN_TIMEOUT = 300
SESSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")


def _session_id(value: object) -> str:
    if not isinstance(value, str) or not SESSION_RE.fullmatch(value) or ".." in value:
        raise RuntimeError("Native CLI returned an invalid session identifier")
    return value


def _text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(
            part.get("text", "")
            for part in value
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    if isinstance(value, dict):
        return value.get("text", "") if isinstance(value.get("text"), str) else ""
    return ""


class NativeStream(Backend):
    """Shared bounded subprocess lifecycle; subclasses own native argv/schema."""

    capabilities = frozenset()
    timeout = RUN_TIMEOUT
    buffered_json = False
    inspect_login_stderr = False

    def __init__(self, ctx: Context):
        super().__init__(ctx)
        self.proc: asyncio.subprocess.Process | None = None
        self._text_seen = False
        self._terminal = False
        self._failed = False
        self._session: str | None = None
        self._item_snapshots: dict[str, str] = {}
        self._stderr_task: asyncio.Task | None = None

    def command(self) -> list[str]:
        command = self.ctx.command
        # The macOS ZCode app ships its CLI as a Node entry file, not a PATH
        # executable. Keep all execution under Context.launch's sandbox prefix.
        if command.endswith(".cjs") or command.endswith(".mjs"):
            node = shutil.which("node", path=self.ctx.env.get("PATH", ""))
            if not node:
                raise RuntimeError("Node.js is required for this native CLI")
            return [node, command]
        return [command]

    def arguments(self, prompt: str) -> list[str]:
        raise NotImplementedError

    def environment(self) -> dict[str, str]:
        return dict(self.ctx.env)

    def stdin_payload(self, prompt: str) -> bytes | None:
        return None

    async def _emit_session(self, ident: object, emit) -> None:
        value = _session_id(ident)
        if self.ctx.session_id and value != self.ctx.session_id:
            raise RuntimeError("Native CLI resumed a different session")
        if self._session and value != self._session:
            raise RuntimeError("Native CLI changed session identifiers mid-turn")
        if not self._session:
            self._session = value
            await emit({"type": "session", "id": value})

    async def on_record(self, record: dict[str, Any], emit) -> None:
        raise NotImplementedError

    async def on_buffered(self, data: bytes, emit) -> None:
        try:
            record = json.loads(data)
        except (ValueError, UnicodeError):
            raise RuntimeError("Native CLI returned invalid JSON") from None
        if not isinstance(record, dict):
            raise RuntimeError("Native CLI returned an invalid result")
        await self.on_record(record, emit)

    async def after_success(self, emit) -> None:
        """Read final metadata after the process has exited successfully."""

    async def _read_stream(self, emit) -> None:
        assert self.proc and self.proc.stdout
        total = 0
        if self.buffered_json:
            chunks = []
            while chunk := await self.proc.stdout.read(64 * 1024):
                total += len(chunk)
                if total > MAX_OUTPUT:
                    raise RuntimeError("Native CLI output exceeded the size limit")
                chunks.append(chunk)
            await self.on_buffered(b"".join(chunks), emit)
            return
        while raw := await self.proc.stdout.readline():
            total += len(raw)
            if total > MAX_OUTPUT or len(raw) > LINE_LIMIT:
                raise RuntimeError("Native CLI output exceeded the size limit")
            try:
                record = json.loads(raw)
            except (ValueError, UnicodeError):
                raise RuntimeError("Native CLI returned invalid JSON stream data") from None
            if not isinstance(record, dict):
                raise RuntimeError("Native CLI returned an invalid event")
            await self.on_record(record, emit)

    async def _read_login_stderr(self) -> bool:
        """Drain stderr while retaining only a rolling window for one safe marker."""
        if self.proc is None or self.proc.stderr is None:
            return False
        marker = b"Sign in to MiniMax to use Agent features."
        tail = b""
        scanned = 0
        matched = False
        while chunk := await self.proc.stderr.read(4096):
            if scanned < LOGIN_SCAN_LIMIT:
                part = chunk[: LOGIN_SCAN_LIMIT - scanned]
                window = tail + part
                if marker in window:
                    matched = True
                tail = window[-(len(marker) - 1) :]
                scanned += len(part)
        return matched

    async def run(self, prompt: str, emit, approve) -> None:
        del approve  # Native process has no documented bidirectional approval seam.
        if self.proc is not None:
            raise RuntimeError("Native CLI turn is already running")
        self._text_seen = self._terminal = self._failed = False
        self._session = None
        self._item_snapshots.clear()
        args = self.arguments(prompt)
        try:
            self.proc = await self.ctx.launch(
                args,
                env=self.environment(),
                stdin=True,
                stdout=True,
                stderr=self.inspect_login_stderr,
                limit=LINE_LIMIT,
            )
            if self.inspect_login_stderr:
                self._stderr_task = asyncio.create_task(self._read_login_stderr())
            if self.proc.stdin:
                payload = self.stdin_payload(prompt)
                if payload:
                    self.proc.stdin.write(payload)
                    await self.proc.stdin.drain()
                self.proc.stdin.close()
            async with asyncio.timeout(self.timeout):
                await self._read_stream(emit)
                code = await self.proc.wait()
                login_required = await self._stderr_task if self._stderr_task else False
                self._stderr_task = None
            if login_required:
                raise LoginRequired("Login required")
            if code != 0:
                raise RuntimeError("Native CLI exited unsuccessfully")
            if self._failed:
                raise RuntimeError("Native CLI reported a failed turn")
            await self.after_success(emit)
            if not self._terminal or not self._text_seen:
                raise RuntimeError("Native CLI ended without a complete response")
            if "resume" in self.capabilities and not self._session:
                raise RuntimeError("Native CLI returned no resumable session identifier")
        except asyncio.CancelledError:
            await self.cancel()
            raise
        except TimeoutError:
            await self.cancel()
            raise RuntimeError("Native CLI turn timed out") from None
        except OSError:
            await self.cancel()
            raise RuntimeError("Could not start native CLI") from None
        except BaseException:
            await self.cancel()
            raise
        finally:
            await self.cancel()

    async def cancel(self) -> None:
        proc, self.proc = self.proc, None
        if proc is None:
            if self._stderr_task:
                self._stderr_task.cancel()
                await asyncio.gather(self._stderr_task, return_exceptions=True)
                self._stderr_task = None
            return
        if proc.stdin and not proc.stdin.is_closing():
            proc.stdin.close()
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGTERM)
        if proc.returncode is None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(proc.wait(), 1.5)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
        if self._stderr_task:
            try:
                await asyncio.wait_for(self._stderr_task, 0.5)
            except TimeoutError:
                self._stderr_task.cancel()
                await asyncio.gather(self._stderr_task, return_exceptions=True)
            finally:
                self._stderr_task = None

    async def close(self) -> None:
        await self.cancel()


class ZCode(NativeStream):
    """ZCode's one-shot `--json` envelope (not an NDJSON stream)."""

    capabilities = frozenset({"resume"})
    buffered_json = True

    def _workspace_alias(self) -> Path:
        try:
            state = Path(self.ctx.state).resolve(strict=True)
            private = state / "native-stream" / "zcode"
            current = state
            for part in ("native-stream", "zcode"):
                current = current / part
                if current.exists() and current.is_symlink():
                    raise RuntimeError("ZCode private state directory is invalid")
                current.mkdir(mode=0o700, exist_ok=True)
                info = current.lstat()
                if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    raise RuntimeError("ZCode private state directory permissions are unsafe")
            target = Path(self.ctx.cwd).resolve(strict=True)
            alias = private / "workspace"
            if alias.is_symlink():
                if alias.resolve(strict=True) != target:
                    raise RuntimeError("ZCode workspace alias points outside the authorized project")
            elif alias.exists():
                raise RuntimeError("ZCode workspace alias is not a symlink")
            else:
                alias.symlink_to(target, target_is_directory=True)
            return alias
        except OSError:
            raise RuntimeError("Could not prepare ZCode workspace alias") from None

    def environment(self) -> dict[str, str]:
        env = super().environment()
        command = Path(self.ctx.command)
        if command.suffix != ".cjs" or command.name != "zcode.cjs" or command.parent.name != "glm":
            return env
        resources = command.parent.parent
        if resources.name != "Resources" or resources.parent.name != "Contents":
            return env
        source_path = resources / "config" / "provider" / "zcode-builtin.json"
        existing = (
            env.get("ZCODE_BUILTIN_PROVIDER_CONFIG_FILE"),
            env.get("ZCODE_BUILTIN_PROVIDER_BUNDLED_CONFIG_FILE"),
        )
        if any(existing):
            if not all(existing):
                raise RuntimeError("ZCode built-in provider paths are incomplete")
            return env
        try:
            resolved_state = Path(self.ctx.state).resolve(strict=True)
            info = source_path.lstat()
            source = source_path.resolve(strict=True)
            resolved_resources = resources.resolve(strict=True)
            if (
                stat.S_ISLNK(info.st_mode)
                or not stat.S_ISREG(info.st_mode)
                or not source.is_relative_to(resolved_resources)
                or source.stat().st_size > 2 * 1024 * 1024
            ):
                raise RuntimeError("ZCode app provider bundle is invalid")
            native_state = resolved_state / "native-stream"
            if native_state.exists() and native_state.is_symlink():
                raise RuntimeError("ZCode private provider directory is invalid")
            native_state.mkdir(mode=0o700, exist_ok=True)
            if native_state.resolve(strict=True) != native_state:
                raise RuntimeError("ZCode private provider directory escaped state")
            private = native_state / "zcode"
            if private.exists() and private.is_symlink():
                raise RuntimeError("ZCode private provider directory is invalid")
            private.mkdir(mode=0o700, exist_ok=True)
            private = private.resolve(strict=True)
            if private.parent != native_state:
                raise RuntimeError("ZCode private provider directory escaped state")
            source_data = source.read_bytes()
            paths = {
                "ZCODE_BUILTIN_PROVIDER_CONFIG_FILE": private / "builtin-active.json",
                "ZCODE_BUILTIN_PROVIDER_BUNDLED_CONFIG_FILE": private / "builtin-bundled.json",
            }
            for target in paths.values():
                if target.exists() or target.is_symlink():
                    info = target.lstat()
                    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_size > 2 * 1024 * 1024:
                        raise RuntimeError("ZCode private provider file is invalid")
                    if info.st_mode & 0o077 or info.st_uid != os.getuid():
                        raise RuntimeError("ZCode private provider file permissions are unsafe")
                    continue
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    view = memoryview(source_data)
                    while view:
                        written = os.write(fd, view)
                        view = view[written:]
                finally:
                    os.close(fd)
            env.update({key: str(value) for key, value in paths.items()})
            return env
        except OSError:
            raise RuntimeError("Could not prepare ZCode app provider data") from None

    def arguments(self, prompt: str) -> list[str]:
        if self.ctx.model:
            raise RuntimeError("ZCode selects its model from its own profile")
        workdir = self._workspace_alias()
        args = self.command() + [
            "--json", "--no-color", "--mode", "plan", "--cwd", str(workdir),
            "--prompt", prompt,
        ]
        if self.ctx.session_id:
            args += ["--resume", _session_id(self.ctx.session_id)]
        return args

    async def on_record(self, record, emit):
        ident = record.get("sessionId")
        response = record.get("response")
        if not isinstance(response, str) or not response.strip():
            raise RuntimeError("ZCode returned no response")
        if ident:
            await self._emit_session(ident, emit)
        self._text_seen = self._terminal = True
        await emit({"type": "text", "delta": response})

    async def on_buffered(self, data, emit):
        try:
            envelope = json.loads(data)
        except (ValueError, UnicodeError):
            raise RuntimeError("ZCode returned invalid JSON") from None
        if not isinstance(envelope, dict):
            raise RuntimeError("ZCode returned an invalid result")
        await self.on_record(envelope, emit)


class MiniMax(NativeStream):
    capabilities = frozenset({"resume"})
    inspect_login_stderr = True

    def arguments(self, prompt: str) -> list[str]:
        del prompt
        args = self.command() + [
            "exec", "--output-format", "stream-json", "--input", "-", "--input-format", "json",
            "--cwd", str(self.ctx.cwd),
        ]
        if self.ctx.session_id:
            args += ["--session", _session_id(self.ctx.session_id)]
        if self.ctx.model:
            args += ["--model", self.ctx.model]
        return args

    def stdin_payload(self, prompt: str) -> bytes:
        return (json.dumps({"prompt": prompt}, ensure_ascii=False) + "\n").encode()

    async def on_record(self, event, emit):
        if event.get("schemaVersion") != 1 or not isinstance(event.get("type"), str):
            raise RuntimeError("MiniMax returned an unsupported event")
        event_type = event["type"]
        ident = event.get("sessionId")
        if ident:
            await self._emit_session(ident, emit)
        item = event.get("item")
        kind = item.get("type") if isinstance(item, dict) else None
        key = str(item.get("id") or "assistant") if kind == "agent_message" else ""
        delta = event.get("contentDelta")
        if key and isinstance(delta, str) and delta:
            self._item_snapshots[key] = self._item_snapshots.get(key, "") + delta
            self._text_seen = True
            await emit({"type": "text", "delta": delta})
        if isinstance(item, dict):
            item_id = item.get("id")
            if kind == "agent_message":
                text = item.get("text")
                if isinstance(text, str) and text:
                    previous = self._item_snapshots.get(key, "")
                    if text.startswith(previous):
                        suffix = text[len(previous) :]
                        self._item_snapshots[key] = text
                        if suffix:
                            self._text_seen = True
                            await emit({"type": "text", "delta": suffix})
                    elif not previous:
                        self._item_snapshots[key] = text
                        self._text_seen = True
                        await emit({"type": "text", "delta": text})
                    elif text != previous:
                        raise RuntimeError("MiniMax returned inconsistent assistant text")
            elif kind == "tool_call" and event_type == "item.started":
                await emit({
                    "type": "tool_start", "id": str(item_id or ""),
                    "name": str(item.get("name") or "tool"),
                    "parameters": item.get("input") if isinstance(item.get("input"), dict) else {},
                })
            elif kind == "tool_call" and event_type == "item.completed":
                status = item.get("status")
                await emit({
                    "type": "tool_end", "id": str(item_id or ""),
                    "ok": status in {"completed", "success", "succeeded"},
                    "output": _text(item.get("output")),
                })
        if event_type == "turn.failed":
            self._failed = True
        elif event_type == "exec.completed":
            result = event.get("result")
            self._terminal = isinstance(result, dict) and result.get("status") == "succeeded"
            self._failed = not self._terminal


class Junie(NativeStream):
    capabilities = frozenset({"resume"})

    def arguments(self, prompt: str) -> list[str]:
        args = self.command() + [
            "--task", prompt, "--project", str(self.ctx.cwd), "--output-format", "json-stream",
            "--skip-update-check", "--config-default-locations=false",
            "--model-default-locations=false",
        ]
        if self.ctx.model:
            args += ["--model", self.ctx.model]
        if self.ctx.session_id:
            args += ["--session-id", _session_id(self.ctx.session_id), "--resume"]
        return args

    def environment(self) -> dict[str, str]:
        env = super().environment()
        env["JUNIE_SKIP_UPDATE_CHECK"] = "true"
        env["JUNIE_LOG_PROMPT_USAGE"] = "false"
        return env

    async def on_record(self, event, emit):
        kind = event.get("type")
        ident = event.get("sessionId") or event.get("session_id")
        if kind == "session" and ident:
            await self._emit_session(ident, emit)
        if kind == "step":
            text = _text(event.get("text") or event.get("content"))
            if text:
                self._text_seen = True
                await emit({"type": "text", "delta": text})
        elif kind == "result":
            if event.get("errors"):
                self._failed = True
            result = event.get("result")
            if isinstance(result, str) and result:
                if not self._text_seen:
                    self._text_seen = True
                    await emit({"type": "text", "delta": result})
                self._terminal = not self._failed
            else:
                self._failed = True


class Goose(NativeStream):
    capabilities = frozenset({"resume"})

    def _thread_name(self) -> str:
        expected = re.compile(r"goose-thread-[0-9a-f]{32}\Z")
        state = Path(self.ctx.state).resolve(strict=True)
        parent = state / "native-stream"
        if parent.exists() and parent.is_symlink():
            raise RuntimeError("Goose private state directory is invalid")
        parent.mkdir(mode=0o700, exist_ok=True)
        private = parent / "goose"
        if private.exists() and private.is_symlink():
            raise RuntimeError("Goose private state directory is invalid")
        private.mkdir(mode=0o700, exist_ok=True)
        for directory in (parent, private):
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise RuntimeError("Goose private state directory permissions are unsafe")
        path = private / "session-name"
        supplied = _session_id(self.ctx.session_id) if self.ctx.session_id else None
        if supplied and not expected.fullmatch(supplied):
            raise RuntimeError("Goose resume handle is invalid")
        if path.exists() or path.is_symlink():
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                raise RuntimeError("Goose resume handle file is invalid")
            if info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > 128:
                raise RuntimeError("Goose resume handle file permissions are unsafe")
            value = path.read_text(encoding="ascii").strip()
            if not expected.fullmatch(value) or supplied and value != supplied:
                raise RuntimeError("Goose resume handle does not match this thread")
            return value
        value = supplied or f"goose-thread-{uuid.uuid4().hex}"
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(fd, (value + "\n").encode("ascii"))
            finally:
                os.close(fd)
        except FileExistsError:
            return self._thread_name()
        return value

    async def run(self, prompt, emit, approve):
        self._resume_name = self._thread_name()
        try:
            await super().run(prompt, emit, approve)
        finally:
            self._resume_name = None

    def arguments(self, prompt: str) -> list[str]:
        if not self._resume_name:
            self._resume_name = self._thread_name()
        args = self.command() + [
            "run", "--text", prompt, "--output-format", "stream-json", "--no-profile",
            "--quiet", "--name", self._resume_name,
        ]
        if self.ctx.session_id:
            args += ["--resume"]
        if self.ctx.model:
            args += ["--model", self.ctx.model]
        return args

    async def after_success(self, emit) -> None:
        if not self._resume_name:
            raise RuntimeError("Goose native session name is unavailable")
        await self._emit_session(self._resume_name, emit)

    async def on_record(self, event, emit):
        kind = event.get("type")
        if kind == "message":
            message = event.get("message")
            if not isinstance(message, dict) or message.get("role") != "assistant":
                return
            body = message.get("content")
            if isinstance(body, str):
                text = body
            elif isinstance(body, list):
                text = "".join(
                    part["text"]
                    for part in body
                    if isinstance(part, dict)
                    and part.get("type") == "text"
                    and isinstance(part.get("text"), str)
                )
            else:
                text = ""
            if text:
                self._text_seen = True
                await emit({"type": "text", "delta": text})
        elif kind == "error":
            self._failed = True
        elif kind == "complete":
            self._terminal = not self._failed and event.get("status", "success") in ("success", "completed", "complete")
            self._failed = not self._terminal


class Vibe(NativeStream):
    capabilities = frozenset({"resume"})

    def _output_directory(self) -> Path:
        try:
            state = Path(self.ctx.state).resolve(strict=True)
            parent = state / "native-stream"
            if parent.exists() and parent.is_symlink():
                raise RuntimeError("Vibe private state directory is invalid")
            parent.mkdir(mode=0o700, exist_ok=True)
            private = parent / "vibe"
            if private.exists() and private.is_symlink():
                raise RuntimeError("Vibe private state directory is invalid")
            private.mkdir(mode=0o700, exist_ok=True)
            for directory in (parent, private):
                info = directory.lstat()
                if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    raise RuntimeError("Vibe private state directory permissions are unsafe")
            return Path(tempfile.mkdtemp(prefix="turn-", dir=private))
        except OSError:
            raise RuntimeError("Could not prepare Vibe private output directory") from None

    async def on_record(self, event, emit):
        ident = event.get("session_id") or event.get("sessionId")
        if ident:
            await self._emit_session(ident, emit)
        kind = event.get("type")
        if event.get("role") == "assistant" or kind == "assistant":
            text = _text(event.get("content") or event.get("text"))
            if text:
                self._text_seen = True
                await emit({"type": "text", "delta": text})
        if kind == "result":
            if event.get("is_error") or event.get("error"):
                self._failed = True
            else:
                self._terminal = True

    async def after_success(self, emit) -> None:
        if self._output_dir is None:
            raise RuntimeError("Vibe output directory was not prepared")
        export = self._output_dir / "export.json"
        try:
            directory_info = self._output_dir.lstat()
            private = self._output_dir.parent
            private_info = private.lstat()
            if (
                not stat.S_ISDIR(directory_info.st_mode)
                or stat.S_ISLNK(directory_info.st_mode)
                or directory_info.st_uid != os.getuid()
                or directory_info.st_mode & 0o077
                or not stat.S_ISDIR(private_info.st_mode)
                or stat.S_ISLNK(private_info.st_mode)
                or private_info.st_uid != os.getuid()
                or private_info.st_mode & 0o077
                or not self._output_dir.resolve(strict=True).is_relative_to(private.resolve(strict=True))
            ):
                raise RuntimeError("Vibe output directory is invalid")
            info = export.lstat()
            if (
                stat.S_ISLNK(info.st_mode)
                or not stat.S_ISREG(info.st_mode)
                or info.st_size > 1024 * 1024
                or info.st_uid != os.getuid()
            ):
                raise RuntimeError("Vibe export is invalid")
            result = json.loads(export.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            raise RuntimeError("Vibe did not produce a valid session export") from None
        ident = result.get("session_id") if isinstance(result, dict) else None
        if not isinstance(result, dict) or result.get("outcome") != "finished":
            raise RuntimeError("Vibe did not finish the native turn")
        await self._emit_session(ident, emit)
        self._terminal = True

    async def run(self, prompt, emit, approve):
        self._output_dir = None
        try:
            await super().run(prompt, emit, approve)
        finally:
            output_dir, self._output_dir = self._output_dir, None
            if output_dir is not None:
                try:
                    info = output_dir.lstat()
                    if stat.S_ISLNK(info.st_mode):
                        output_dir.unlink()
                    elif stat.S_ISDIR(info.st_mode):
                        shutil.rmtree(output_dir)
                except OSError:
                    pass

    def arguments(self, prompt: str) -> list[str]:
        if self.ctx.model:
            raise RuntimeError("Vibe selects its model from its own profile")
        self._output_dir = self._output_directory()
        args = self.command() + [
            "--prompt", prompt, "--output", "streaming", "--workdir", str(self.ctx.cwd),
            "--agent", "ask", "--output-dir", str(self._output_dir),
        ]
        if self.ctx.session_id:
            args += ["--resume", _session_id(self.ctx.session_id)]
        return args


class Kiro(NativeStream):
    capabilities = frozenset({"resume"})

    def arguments(self, prompt: str) -> list[str]:
        args = self.command() + [
            "chat", "--v3", "--no-interactive", "--output-format", "stream-json",
            "--workspace-trust", "untrusted",
        ]
        if self.ctx.model:
            args += ["--model", self.ctx.model]
        if self.ctx.session_id:
            args += ["--resume-id", _session_id(self.ctx.session_id)]
        return args + ["--", prompt]

    async def on_record(self, event, emit):
        kind = event.get("type")
        data = event.get("data") if isinstance(event.get("data"), dict) else event
        ident = data.get("sessionId") or event.get("sessionId") or event.get("session_id")
        if ident:
            await self._emit_session(ident, emit)
        if kind == "runError":
            self._failed = True
            self._terminal = True
            return
        if kind in {"assistant", "assistantResponse", "assistantMessage", "message"}:
            content = event.get("content", data.get("content"))
            text = _text(content)
            if text:
                self._text_seen = True
                await emit({"type": "text", "delta": text})
        if kind in {"runComplete", "runCompleted", "result", "turnComplete"}:
            self._terminal = not bool(event.get("error") or data.get("error"))
            self._failed = not self._terminal


class Devin(NativeStream):
    """Devin print mode with its private per-turn ATIF session export."""

    capabilities = frozenset({"resume"})

    def __init__(self, ctx: Context):
        super().__init__(ctx)
        self._export: Path | None = None
        self._stdout = bytearray()

    def arguments(self, prompt: str) -> list[str]:
        if self._export is None:
            raise RuntimeError("Devin export is not initialized")
        args = self.command() + ["--permission-mode", "normal", "--export", str(self._export)]
        if self.ctx.model:
            args += ["--model", self.ctx.model]
        if self.ctx.session_id:
            args += ["--resume", _session_id(self.ctx.session_id)]
        args += ["--print", "--", prompt]
        return args

    async def run(self, prompt, emit, approve):
        self._stdout.clear()
        fd, filename = tempfile.mkstemp(prefix="devin-turn-", suffix=".json", dir=self.ctx.state)
        os.close(fd)
        self._export = Path(filename)
        try:
            await super().run(prompt, emit, approve)
        finally:
            self._export.unlink(missing_ok=True)
            self._export = None
            self._stdout.clear()

    async def _read_stream(self, emit):
        assert self.proc and self.proc.stdout
        total = 0
        while chunk := await self.proc.stdout.read(64 * 1024):
            total += len(chunk)
            if total > MAX_OUTPUT:
                raise RuntimeError("Native CLI output exceeded the size limit")
            self._stdout.extend(chunk)
        self._text_seen = bool(self._stdout.strip())
        self._terminal = self._text_seen

    async def after_success(self, emit) -> None:
        if self._export is None:
            raise RuntimeError("Devin export is unavailable")
        try:
            fd = os.open(self._export, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_OUTPUT:
                    raise RuntimeError("Devin export is invalid")
                contents = bytearray()
                while len(contents) <= info.st_size:
                    block = os.read(fd, min(128 * 1024, info.st_size - len(contents)))
                    if not block:
                        break
                    contents.extend(block)
                if len(contents) != info.st_size:
                    raise RuntimeError("Devin export is incomplete")
            finally:
                os.close(fd)
            exported = json.loads(contents)
        except (OSError, ValueError, UnicodeError):
            raise RuntimeError("Devin returned no usable session export") from None
        if not isinstance(exported, dict):
            raise RuntimeError("Devin returned an invalid session export")
        await self._emit_session(exported.get("session_id"), emit)
        text = self._stdout.decode("utf-8", errors="replace")
        await emit({"type": "text", "delta": text})
        self._stdout.clear()


__all__ = ["ZCode", "MiniMax", "Junie", "Goose", "Vibe", "Kiro", "Devin"]
