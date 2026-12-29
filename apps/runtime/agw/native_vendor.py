"""Conservative structured-CLI adapters for Cursor, Amp and Auggie.

These adapters use each vendor's native non-ACP command mode. They never pass
force/auto-approve options. Amp and Auggie additionally disable tools except
the explicit read-only file-query set. Cursor's print mode retains its own
permission prompts and is still inside the gateway's read-only sandbox.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
from pathlib import Path

from .backend import Backend, Context, Emit, Approve


class VendorCLI(Backend):
    """Common NDJSON streaming and owned-process lifecycle."""

    capabilities = frozenset({"resume"})

    def __init__(self, ctx: Context):
        super().__init__(ctx)
        self.proc: asyncio.subprocess.Process | None = None
        self.sid = ctx.session_id
        self.active = False
        self.cancelled = False
        self._terminal = False
        self._full_text = ""

    def command(self, prompt: str) -> tuple[list[str], bool]:
        raise NotImplementedError

    def child_env(self) -> dict[str, str]:
        return self.ctx.env

    def _session(self, event: dict) -> str | None:
        for key in ("session_id", "sessionId", "thread_id", "threadId", "chat_id", "chatId"):
            value = event.get(key)
            if isinstance(value, str) and value:
                return value
        message = event.get("message")
        if isinstance(message, dict):
            for key in ("session_id", "sessionId", "thread_id", "threadId"):
                value = message.get(key)
                if isinstance(value, str) and value:
                    return value
        return None

    async def _text(self, event: dict, emit: Emit) -> None:
        kind = event.get("type")
        if kind in ("text", "text_delta", "assistant_delta"):
            text = event.get("text", event.get("delta"))
            if isinstance(text, str) and text:
                await self._delta_text(text, emit)
            return
        if kind == "stream_event":
            nested = event.get("event")
            if isinstance(nested, dict):
                delta = nested.get("delta")
                if isinstance(delta, dict) and delta.get("type") == "text_delta":
                    text = delta.get("text")
                    if isinstance(text, str) and text:
                        await self._delta_text(text, emit)
            return
        if kind in ("assistant", "result"):
            message = event.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        text = block.get("text")
                        if isinstance(text, str) and text:
                            await self._full_text_delta(text, emit)
                return
            text = event.get("result", event.get("text"))
            if isinstance(text, str) and text:
                await self._full_text_delta(text, emit)

    async def _full_text_delta(self, text: str, emit: Emit) -> None:
        """Claude-compatible assistant/result events repeat the whole answer."""
        if text.startswith(self._full_text):
            delta = text[len(self._full_text) :]
            self._full_text = text
        elif self._full_text.startswith(text):
            delta = ""
        else:
            # A different full transcript after assistant output is ambiguous;
            # fail closed instead of duplicating or splicing answers.
            raise RuntimeError("Native CLI changed its final transcript")
        if delta:
            await emit({"type": "text", "delta": delta})

    async def _delta_text(self, text: str, emit: Emit) -> None:
        await emit({"type": "text", "delta": text})
        self._full_text += text

    async def _complete_session(self, emit: Emit) -> None:
        if not self.sid:
            raise RuntimeError("Native CLI did not report a session ID")

    async def run(self, prompt: str, emit: Emit, approve: Approve) -> None:
        if self.active:
            raise RuntimeError("Native CLI turn already active")
        self.active = True
        self.cancelled = False
        self._terminal = False
        self._full_text = ""
        try:
            args, prompt_on_stdin = self.command(prompt)
            self.proc = await self.ctx.launch(
                args,
                env=self.child_env(),
                stdin=prompt_on_stdin,
                stdout=True,
                stderr=False,
                limit=8 * 1024 * 1024,
            )
            if prompt_on_stdin:
                assert self.proc.stdin is not None
                self.proc.stdin.write(prompt.encode("utf-8"))
                await self.proc.stdin.drain()
                self.proc.stdin.close()
            assert self.proc.stdout is not None
            decoder = json.JSONDecoder()
            buffer = ""
            while chunk := await self.proc.stdout.read(4096):
                buffer += chunk.decode("utf-8", "replace")
                buffer = await self._drain_json(buffer, decoder, emit, final=False)
            buffer = await self._drain_json(buffer, decoder, emit, final=True)
            code = await self.proc.wait()
            if self.cancelled:
                return
            if code != 0:
                raise RuntimeError("Native CLI turn failed")
            if not self._terminal:
                raise RuntimeError("Native CLI stream ended before completion")
            await self._complete_session(emit)
        except asyncio.CancelledError:
            await self.cancel()
            raise
        finally:
            self.active = False
            proc = self.proc
            if proc is not None and proc.returncode is None:
                await self._stop_process(proc)
            self.proc = None

    async def _drain_json(self, buffer: str, decoder: json.JSONDecoder, emit: Emit, *, final: bool) -> str:
        position = 0
        while position < len(buffer):
            while position < len(buffer) and buffer[position].isspace():
                position += 1
            if position >= len(buffer):
                return ""
            try:
                event, end = decoder.raw_decode(buffer, position)
            except json.JSONDecodeError as exc:
                if final:
                    raise RuntimeError("Native CLI returned invalid stream data") from None
                if buffer[position] not in "{[":
                    raise RuntimeError("Native CLI returned invalid stream data") from None
                # Keep a potentially incomplete JSON value for the next chunk.
                if position:
                    return buffer[position:]
                return buffer
            position = end
            if not isinstance(event, dict):
                continue
            sid = self._session(event)
            if sid and self.sid and sid != self.sid:
                raise RuntimeError("Native CLI switched conversation")
            if sid and not self.sid:
                self.sid = sid
                await emit({"type": "session", "id": sid})
            kind = event.get("type")
            if kind in {"result", "done", "completed", "turn.completed", "session.completed"}:
                if (
                    event.get("is_error") is True
                    or event.get("subtype") in {"error", "failed"}
                    or event.get("status") in {"error", "failed"}
                ):
                    raise RuntimeError("Native CLI turn failed")
                self._terminal = True
            await self._text(event, emit)
        return ""

    async def _stop_process(self, proc: asyncio.subprocess.Process) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(proc.wait(), 3)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            await proc.wait()

    async def cancel(self) -> None:
        proc = self.proc
        if proc is None or proc.returncode is not None:
            return
        self.cancelled = True
        await self._stop_process(proc)

    async def close(self) -> None:
        await self.cancel()


class Cursor(VendorCLI):
    def child_env(self) -> dict[str, str]:
        config_dir = self.ctx.state / "cursor-config"
        data_dir = self.ctx.state / "cursor-data"
        for directory in (config_dir, data_dir):
            if directory.is_symlink():
                raise RuntimeError("Unsafe Cursor state directory")
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            st = directory.lstat()
            if (
                not directory.is_dir()
                or st.st_uid != os.getuid()
                or st.st_mode & 0o077
                or not directory.resolve().is_relative_to(self.ctx.state.resolve())
            ):
                raise RuntimeError("Unsafe Cursor state directory")
        settings = config_dir / "cli-config.json"
        if settings.is_symlink():
            raise RuntimeError("Unsafe Cursor settings file")
        settings.write_text(
            json.dumps(
                {
                    "version": 1,
                    "editor": {"vimMode": False},
                    "permissions": {
                        "allow": [],
                        "deny": ["Shell(*)", "Bash(*)", "Write(*)"],
                    },
                },
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )
        settings.chmod(0o600)
        root = (self.ctx.workspace_root or self.ctx.cwd).resolve()
        cwd = self.ctx.cwd.resolve()
        if not cwd.is_relative_to(root):
            raise RuntimeError("Cursor workspace escaped authorized root")
        for directory in (root, *reversed(cwd.parents)):
            if not directory.is_relative_to(root):
                continue
            project_settings = directory / ".cursor" / "cli.json"
            if not project_settings.exists():
                continue
            if project_settings.is_symlink():
                raise RuntimeError("Unsafe Cursor project settings")
            try:
                project_config = json.loads(project_settings.read_text(encoding="utf-8"))
                permissions = project_config["permissions"]
                denied = permissions["deny"]
                allowed = permissions["allow"]
                if (
                    not isinstance(denied, list)
                    or not isinstance(allowed, list)
                    or not all(value in denied for value in ("Shell(*)", "Bash(*)", "Write(*)"))
                ):
                    raise RuntimeError("Cursor project permissions conflict with gateway policy")
            except (OSError, ValueError, KeyError, TypeError):
                raise RuntimeError("Invalid Cursor project permissions") from None
        env = dict(self.ctx.env)
        env["CURSOR_CONFIG_DIR"] = str(config_dir)
        env["CURSOR_DATA_DIR"] = str(data_dir)
        return env

    def command(self, prompt: str):
        args = [self.ctx.command, "--print", "--output-format", "stream-json"]
        if self.ctx.model:
            args.extend(("--model", self.ctx.model))
        if self.sid:
            args.extend(("--resume", self.sid))
        args.append("--")
        args.append(prompt)
        return args, False


class Amp(VendorCLI):
    MODES = frozenset({"low", "medium", "high", "ultra"})

    def command(self, prompt: str):
        settings = self.ctx.state / "amp-settings.json"
        if settings.is_symlink():
            raise RuntimeError("Unsafe Amp settings path")
        settings.write_text(
            json.dumps(
                {
                    "amp.dangerouslyAllowAll": False,
                    "amp.remoteThreadCreation.enabled": False,
                    "amp.runner.autoUpdate.enabled": False,
                    "amp.runner.env.enabled": False,
                    "amp.mcpServers": {},
                    "amp.tools.enable": [
                        "builtin:read", "builtin:grep", "builtin:find", "builtin:ls"
                    ],
                    "amp.tools.disable": [
                        "builtin:bash", "builtin:edit", "builtin:write",
                        "builtin:web", "builtin:mcp"
                    ],
                },
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )
        settings.chmod(0o600)
        args = [self.ctx.command, "--settings-file", str(settings)]
        if self.ctx.model:
            if self.ctx.model not in self.MODES:
                raise RuntimeError("Unsupported Amp model mode")
            args.extend(("--mode", self.ctx.model))
        if self.sid:
            args.extend(("threads", "continue", self.sid, "--execute", "--stream-json"))
        else:
            args.extend(("--execute", "--stream-json"))
        args.append("--no-archive-after-execute")
        return args, True


class Auggie(VendorCLI):
    def _session(self, event: dict) -> str | None:
        # Auggie's supported resume handle is the native session-file path,
        # never a selected session ID or an invented UUID.
        return None

    def command(self, prompt: str):
        sessions = self.ctx.state / "sessions"
        cache = self.ctx.state / "augment-cache"
        for directory in (sessions, cache):
            if directory.is_symlink():
                raise RuntimeError("Unsafe Auggie state directory")
        sessions.mkdir(mode=0o700, parents=True, exist_ok=True)
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        for directory in (sessions, cache):
            st = directory.lstat()
            if (
                not directory.is_dir()
                or st.st_uid != os.getuid()
                or st.st_mode & 0o077
                or not directory.resolve().is_relative_to(self.ctx.state.resolve())
            ):
                raise RuntimeError("Unsafe Auggie state directory")
        self.session_path = sessions / "native-session.json"
        if self.ctx.session_id:
            if self.ctx.session_id != str(self.session_path):
                raise RuntimeError("Invalid Auggie session path")
            if self.session_path.is_symlink() or not self.session_path.is_file():
                raise RuntimeError("Auggie session file unavailable")
            st = self.session_path.lstat()
            if st.st_uid != os.getuid() or st.st_mode & 0o077:
                raise RuntimeError("Unsafe Auggie session file")
        args = [
            self.ctx.command,
            "--print",
            "--mode", "json",
            "--workspace-root", str(self.ctx.cwd),
            "--augment-cache-dir", str(cache),
            "--session", str(self.session_path),
            "--tools", "read,grep,find,ls",
            "--no-extensions", "--no-skills", "--no-rules",
        ]
        if self.ctx.model:
            args.extend(("--model", self.ctx.model))
        args.append(prompt)
        return args, False

    async def _complete_session(self, emit: Emit) -> None:
        path = self.session_path
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_uid != os.getuid()
            or path.stat().st_mode & 0o077
            or not path.resolve().is_relative_to(self.ctx.state.resolve())
        ):
            raise RuntimeError("Auggie session file unavailable")
        session_path = str(path)
        if self.sid and self.sid != session_path:
            raise RuntimeError("Native CLI switched conversation")
        if not self.sid:
            self.sid = session_path
            await emit({"type": "session", "id": session_path})
