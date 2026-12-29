"""Native vendor CLI tests use local NDJSON fixtures, never real providers."""

import asyncio
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agw import catalog, native_vendor
from agw.backend import Context
from agw import config
from agw.engine import Host


class NativeVendorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agw-native-vendor-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def ctx(self, kind, command, *, session_id=None, model="fixture-model"):
        state = self.root / kind
        state.mkdir(exist_ok=True)
        return Context(
            kind,
            self.root,
            state,
            str(command),
            {"PATH": os.environ.get("PATH", ""), "HOME": str(self.root)},
            model=model,
            session_id=session_id,
        )

    def script(self, body):
        path = self.root / "native-cli"
        path.write_text("#!" + sys.executable + "\n" + body, encoding="utf-8")
        path.chmod(0o700)
        return path

    def test_fixed_full_catalogue_contains_all_twenty_seven_kinds(self):
        expected = {
            "opencode", "freehand", "kimi", "claude", "qoder", "codebuddy",
            "pi", "gemini", "antigravity", "droid", "copilot", "qwen", "kilo",
            "grok", "cursor", "amp", "auggie", "codex", "dsh", "cline",
            "zcode", "minimax", "junie", "goose", "vibe", "kiro", "devin",
        }
        self.assertEqual(set(catalog.ADAPTERS) - {"echo"}, expected)

    def test_auggie_private_command_fallback_is_scoped_and_explicit_choice_wins(self):
        command = self.root / ".build/native-tools/auggie/node_modules/@augmentcode/auggie/auggie-v2.mjs"
        command.parent.mkdir(parents=True)
        command.write_text("#!/bin/sh\nexit 0\n")
        command.chmod(0o700)
        with patch.object(config, "BASE", self.root), patch.object(config, "binary_path", return_value=""):
            self.assertEqual(config.resolve_command("auggie", {}), str(command))
            self.assertEqual(config.resolve_command("auggie", {"command": "missing-auggie"}), "")

    def test_fixed_private_fallback_paths_cover_only_approved_missing_clis(self):
        root = self.root / "repo"
        native_tools = root / ".build" / "native-tools"
        files = {
            "kiro": native_tools / "bin" / "kiro-cli",
            "devin": native_tools / "bin" / "devin",
            "minimax": native_tools / "minimax" / "node_modules" / "@minimax-ai" / "code" / "cli.js",
            "auggie": native_tools / "auggie" / "node_modules" / "@augmentcode" / "auggie" / "auggie-v2.mjs",
        }
        for path in files.values():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("#!/bin/sh\nexit 0\n")
            path.chmod(0o700)
        with patch.object(config, "BASE", root), patch.object(config, "binary_path", return_value=""):
            for kind, path in files.items():
                with self.subTest(kind=kind):
                    self.assertEqual(config.resolve_command(kind, {}), str(path))
                    self.assertEqual(config.resolve_command(kind, {"command": "missing-explicit"}), "")
        explicit = "/configured/command"
        with patch.object(config, "BASE", root), patch.object(
            config, "binary_path", side_effect=lambda value: explicit if value == "custom-cli" else ""
        ):
            self.assertEqual(config.resolve_command("auggie", {"command": "custom-cli"}), explicit)

    def test_junie_resolves_only_its_owned_current_version_and_isolates_data(self):
        home = self.root / "junie-home"
        version = home / ".local/share/junie/versions/3893.6"
        version.mkdir(mode=0o700, parents=True)
        executable = version / "junie"
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o700)
        current = home / ".local/share/junie/current"
        current.symlink_to(version)
        with patch.object(Path, "home", return_value=home), patch.object(config, "binary_path", return_value=""):
            self.assertEqual(config.resolve_command("junie", {}), str(executable))
            profile = config.Profile("junie", "junie", "Junie", str(executable), self.root, ("",), {})
            with patch.object(config, "HOME", self.root / "agw-home"), patch.object(
                config, "sandbox", return_value=()
            ):
                state = self.root / "agw-home" / "sessions" / "thread"
                state.mkdir(mode=0o700, parents=True)
                ctx = profile.context({"cwd": str(self.root), "model": ""}, state, None)
        self.assertEqual(ctx.env["JUNIE_DATA"], str(state / "junie-data"))
        self.assertEqual(ctx.env["JUNIE_SKIP_UPDATE_CHECK"], "true")
        self.assertEqual(ctx.env["JUNIE_LOG_PROMPT_USAGE"], "false")

    def test_junie_rejects_current_symlink_outside_fixed_versions_root(self):
        home = self.root / "junie-home"
        versions = home / ".local/share/junie/versions"
        versions.mkdir(mode=0o700, parents=True)
        external = self.root / "outside"
        external.mkdir()
        binary = external / "junie"
        binary.write_text("#!/bin/sh\nexit 0\n")
        binary.chmod(0o700)
        (home / ".local/share/junie/current").symlink_to(external)
        with patch.object(Path, "home", return_value=home), patch.object(config, "binary_path", return_value=""):
            self.assertEqual(config.resolve_command("junie", {}), "")

    def test_dotenv_metadata_denial_is_scoped_to_zcode(self):
        if sys.platform != "darwin":
            self.skipTest("macOS sandbox profile only")
        root = self.root / "protected-workspace"
        root.mkdir()
        for kind in ("zcode", "pi", "gemini"):
            profile = config.Profile(kind, kind, kind, "/fixture", root, ("",), {})
            policy = config.sandbox(profile, self.root / "thread", self.root / "worker", None)[2]
            protected_rule = next(line for line in policy.splitlines() if ".env" in line)
            self.assertIn("file-read-data", protected_rule)
            self.assertNotIn("file-read-metadata", protected_rule)
            parent_rule = next(
                (line for line in policy.splitlines()
                 if line.startswith("(deny file-read-data file-read-metadata (regex #\"")
                 and r"/\.env" in line),
                None,
            )
            self.assertEqual(parent_rule is not None, kind == "zcode")
            if parent_rule:
                self.assertIn("file-read-data", parent_rule)
            project_metadata_rule = next(
                (line for line in policy.splitlines()
                 if f"^{re.escape(str(root))}/" in line and "file-read-metadata" in line),
                None,
            )
            self.assertEqual(project_metadata_rule is not None, kind == "zcode")
            if project_metadata_rule:
                self.assertIn(r"\.env", project_metadata_rule)

    def test_private_tool_resolver_rejects_symlinks_and_external_targets(self):
        with tempfile.TemporaryDirectory(prefix="agw-private-tool-root-") as temporary:
            root = Path(temporary) / ".build/native-tools"
            root.mkdir(parents=True)
            external = Path(temporary) / "outside"
            external.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            external.chmod(0o700)
            link = root / "tool"
            link.symlink_to(external)
            with patch.object(config, "BASE", Path(temporary)):
                self.assertEqual(config._private_native_command("kiro"), "")
            self.assertEqual(config._trusted_executable(link, root=root), "")

    def test_cursor_amp_and_auggie_commands_are_native_and_read_only(self):
        cursor = catalog.create(self.ctx("cursor", "/cursor-agent", session_id="cursor-native-id"))
        cursor_args, cursor_stdin = cursor.command("fixture")
        self.assertEqual(cursor_args[:4], ["/cursor-agent", "--print", "--output-format", "stream-json"])
        self.assertIn("--model", cursor_args)
        self.assertIn("--resume", cursor_args)
        self.assertNotIn("--force", cursor_args)
        self.assertFalse(cursor_stdin)

        amp = catalog.create(self.ctx("amp", "/amp", session_id="amp-native-id", model="high"))
        amp_args, amp_stdin = amp.command("fixture")
        self.assertIn("--stream-json", amp_args)
        self.assertIn("threads", amp_args)
        self.assertIn("amp-native-id", amp_args)
        self.assertIn("--mode", amp_args)
        self.assertTrue(amp_stdin)
        settings = json.loads((self.root / "amp" / "amp-settings.json").read_text())
        self.assertFalse(settings["amp.dangerouslyAllowAll"])
        self.assertEqual(settings["amp.mcpServers"], {})
        self.assertTrue(all("bash" not in tool.lower() and "write" not in tool.lower() for tool in settings["amp.tools.enable"]))

        session_path = self.root / "auggie" / "sessions" / "native-session.json"
        session_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        session_path.write_text("{}", encoding="utf-8")
        session_path.chmod(0o600)
        auggie = catalog.create(self.ctx("auggie", "/auggie", session_id=str(session_path)))
        auggie_args, auggie_stdin = auggie.command("fixture")
        self.assertIn("--mode", auggie_args)
        self.assertIn("json", auggie_args)
        self.assertIn("--session", auggie_args)
        self.assertNotIn("--resume", auggie_args)
        self.assertIn("--tools", auggie_args)
        self.assertIn("read,grep,find,ls", auggie_args)
        self.assertNotIn("--acp", auggie_args)
        self.assertFalse(auggie_stdin)

    def test_cursor_permissions_are_denied_in_private_thread_config(self):
        cursor = native_vendor.Cursor(self.ctx("cursor", "/cursor-agent"))
        env = cursor.child_env()
        self.assertEqual(env["CURSOR_CONFIG_DIR"], str(self.root / "cursor" / "cursor-config"))
        settings = json.loads((self.root / "cursor" / "cursor-config" / "cli-config.json").read_text())
        self.assertEqual(settings["permissions"]["allow"], [])
        self.assertEqual(settings["permissions"]["deny"], ["Shell(*)", "Bash(*)", "Write(*)"])
        self.assertEqual((self.root / "cursor" / "cursor-config" / "cli-config.json").stat().st_mode & 0o777, 0o600)

        project_settings = self.root / ".cursor" / "cli.json"
        project_settings.parent.mkdir()
        project_settings.write_text(json.dumps({"permissions": {"allow": ["Shell(*)"], "deny": []}}))
        with self.assertRaisesRegex(RuntimeError, "permissions conflict"):
            cursor.child_env()

    def test_installed_cli_versions_start_with_isolated_home_and_network_denied(self):
        if not sys.platform == "darwin" or not Path("/usr/bin/sandbox-exec").is_file():
            self.skipTest("macOS sandbox-exec unavailable")
        commands = {
            "cursor-agent": shutil.which("cursor-agent"),
            "amp": shutil.which("amp"),
            "auggie": config.resolve_command("auggie", {}),
            "kiro-cli": config.resolve_command("kiro", {}),
            "devin": config.resolve_command("devin", {}),
            "mcode": config.resolve_command("minimax", {}),
        }
        policy = "(version 1) (allow default) (deny network-outbound)"
        with tempfile.TemporaryDirectory(prefix="agw-vendor-cli-home-") as isolated_home:
            env = {"HOME": isolated_home, "PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8", "NO_PROXY": "*"}
            for name, command in commands.items():
                with self.subTest(command=name):
                    if not command:
                        self.skipTest(f"{name} CLI not installed")
                    result = subprocess.run(
                        ["/usr/bin/sandbox-exec", "-p", policy, command, "--version"],
                        cwd=isolated_home,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr[:300])
                    self.assertTrue((result.stdout + result.stderr).strip())

    async def test_all_three_parse_native_stream_session_text_and_resume(self):
        script = self.script(
            "import json, sys\n"
            "if '--hang' in sys.argv:\n"
            " print(json.dumps({'type':'system','subtype':'init','session_id':'fixture-id'}), flush=True)\n"
            " import time; time.sleep(20)\n"
            "else:\n"
            " if '--session' in sys.argv:\n"
            "  p=sys.argv[sys.argv.index('--session')+1]; open(p,'w').write('{}'); __import__('os').chmod(p,0o600)\n"
            " else: sys.stdout.write(json.dumps({'type':'system','subtype':'init','session_id':'fixture-id'})+' '); sys.stdout.flush()\n"
            " sys.stdout.write(json.dumps({'type':'assistant','message':{'content':[{'type':'text','text':'hello fixture'}]}})+' '); sys.stdout.flush()\n"
            " sys.stdout.write(json.dumps({'type':'result','result':'hello fixture','is_error':False})+' '); sys.stdout.flush()\n"
        )
        for kind, cls in (("cursor", native_vendor.Cursor), ("amp", native_vendor.Amp), ("auggie", native_vendor.Auggie)):
            with self.subTest(kind=kind):
                backend = cls(self.ctx(kind, script, model="high" if kind == "amp" else "fixture-model"))
                events = []

                async def emit(event):
                    events.append(event)

                await backend.run("fixture prompt", emit, lambda _request: asyncio.sleep(0, result=False))
                if kind == "auggie":
                    self.assertEqual(events[-1], {"type": "session", "id": str(self.root / "auggie" / "sessions" / "native-session.json")})
                else:
                    self.assertIn({"type": "session", "id": "fixture-id"}, events)
                self.assertEqual([event for event in events if event.get("type") == "text"], [{"type": "text", "delta": "hello fixture"}])
                self.assertEqual(backend.sid, "fixture-id" if kind != "auggie" else str(self.root / "auggie" / "sessions" / "native-session.json"))

    async def _host_turns_reach_vendor_cli_fixture(self, kind):
        args_log = self.root / "argv.jsonl"
        script = self.script(
            "import json, sys\n"
            f"with open({json.dumps(str(args_log))},'a') as f: f.write(json.dumps(sys.argv[1:])+'\\n')\n"
            "if '--session' in sys.argv:\n"
            " p=sys.argv[sys.argv.index('--session')+1]; open(p,'w').write('{}'); __import__('os').chmod(p,0o600)\n"
            "else: sys.stdout.write(json.dumps({'type':'system','subtype':'init','session_id':'fixture-native-id'})+' '); sys.stdout.flush()\n"
            "sys.stdout.write(json.dumps({'type':'assistant','message':{'content':[{'type':'text','text':'fixture reply'}]}})+' '); sys.stdout.flush()\n"
            "sys.stdout.write(json.dumps({'type':'result','result':'fixture reply','is_error':False})+' '); sys.stdout.flush()\n"
        )
        project = self.root / f"project-{kind}"
        project.mkdir()
        (project / "source.txt").write_text("unchanged", encoding="utf-8")
        home = self.root / f"gateway-{kind}"
        home.mkdir()
        profile = config.Profile(
            kind, kind, kind, str(script), project,
            ("high",) if kind == "amp" else ("fixture-model",), {},
        )

        class Client:
            def __init__(self):
                self.messages = []

            async def __call__(self, message):
                self.messages.append(message)

        client = Client()
        with patch.object(config, "HOME", home), patch.object(
            __import__("agw.engine", fromlist=["HOME"]), "HOME", home
        ), patch.object(config, "sandbox", return_value=()):
            host = Host(SimpleNamespace(limit=4, approval=1, idle=60), profile, "test", {}, catalog.create)
            try:
                thread = await host.request(client, "thread/start", {"cwd": str(project), "model": profile.models[0]})
                thread_id = thread["thread"]["id"]
                native_ids = []
                for index, text in enumerate(("first", "second")):
                    meta = next(row for row in host.store.list() if row["id"] == thread_id)
                    old_count = len(host.view(meta, include=True)["turns"])
                    await host.request(client, "turn/start", {
                        "threadId": thread_id,
                        "input": [{"type": "text", "text": text}],
                        "clientUserMessageId": f"{kind}-{text}",
                    })
                    async with asyncio.timeout(3):
                        while True:
                            meta = next(row for row in host.store.list() if row["id"] == thread_id)
                            view = host.view(meta, include=True)
                            if len(view["turns"]) > old_count and view["status"].get("type") in {"idle", "systemError"}:
                                break
                            await asyncio.sleep(0.001)
                    turn = view["turns"][-1]
                    self.assertEqual(view["status"].get("type"), "idle", client.messages[-4:])
                    self.assertEqual(turn.get("status"), "completed", turn)
                    self.assertIn("fixture reply", json.dumps(turn))
                    native_id = host.store.db.execute(
                        "SELECT native FROM threads WHERE id=?", (thread_id,)
                    ).fetchone()[0]
                    self.assertTrue(native_id)
                    native_ids.append(native_id)
                    if index == 0:
                        await host.release(thread_id)
                self.assertEqual(native_ids[0], native_ids[1])
                argv = [json.loads(line) for line in args_log.read_text().splitlines()[-2:]]
                if kind == "cursor":
                    self.assertEqual(native_ids[0], "fixture-native-id")
                    self.assertIn("--resume", argv[1])
                    self.assertIn("fixture-native-id", argv[1])
                elif kind == "amp":
                    self.assertEqual(native_ids[0], "fixture-native-id")
                    self.assertIn("continue", argv[1])
                    self.assertIn("fixture-native-id", argv[1])
                else:
                    expected_session = argv[0][argv[0].index("--session") + 1]
                    self.assertEqual(native_ids[0], expected_session)
                    self.assertIn("--session", argv[1])
                    self.assertIn(expected_session, argv[1])
                self.assertEqual((project / "source.txt").read_text(), "unchanged")
            finally:
                await host.close()

    async def test_host_cursor_first_turn_and_cold_resume(self):
        await self._host_turns_reach_vendor_cli_fixture("cursor")

    async def test_host_amp_first_turn_and_cold_resume(self):
        await self._host_turns_reach_vendor_cli_fixture("amp")

    async def test_host_auggie_first_turn_and_cold_resume(self):
        await self._host_turns_reach_vendor_cli_fixture("auggie")

    async def test_cancel_stops_owned_cli_without_turn_error(self):
        script = self.script(
            "import json, sys, time\n"
            "print(json.dumps({'type':'system','subtype':'init','session_id':'cancel-fixture'}), flush=True)\n"
            "time.sleep(20)\n"
        )
        backend = native_vendor.Cursor(self.ctx("cursor", script))
        events = []

        async def emit(event):
            events.append(event)

        task = asyncio.create_task(backend.run("fixture prompt", emit, lambda _request: asyncio.sleep(0, result=False)))
        async with asyncio.timeout(2):
            while not events:
                await asyncio.sleep(0.001)
        await backend.cancel()
        await asyncio.wait_for(task, 3)
        self.assertEqual(events, [{"type": "session", "id": "cancel-fixture"}])

    async def test_nonzero_and_invalid_structured_output_fail_closed(self):
        for body in (
            "import sys; print('not-json'); sys.exit(0)\n",
            "import sys; print('{}'); sys.exit(4)\n",
        ):
            backend = native_vendor.Cursor(self.ctx("cursor", self.script(body)))
            with self.assertRaises(RuntimeError):
                await backend.run("fixture prompt", lambda _event: asyncio.sleep(0), lambda _request: asyncio.sleep(0, result=False))

    async def test_native_error_switch_and_missing_terminal_are_not_success(self):
        scripts = (
            "import json; print(json.dumps({'type':'system','session_id':'expected'})); print(json.dumps({'type':'result','is_error':True}))\n",
            "import json; print(json.dumps({'type':'system','session_id':'other'})); print(json.dumps({'type':'result','is_error':False}))\n",
            "import json; print(json.dumps({'type':'system','session_id':'expected'}))\n",
        )
        for index, body in enumerate(scripts):
            backend = native_vendor.Cursor(self.ctx("cursor", self.script(body), session_id="expected"))
            with self.subTest(index=index), self.assertRaises(RuntimeError):
                await backend.run("fixture prompt", lambda _event: asyncio.sleep(0), lambda _request: asyncio.sleep(0, result=False))

    async def test_parser_failure_kills_owned_process_group(self):
        pid_file = self.root / "owned-pid"
        script = self.script(
            f"import json, os, time\nopen({json.dumps(str(pid_file))},'w').write(str(os.getpid()))\n"
            "print(json.dumps({'type':'system','session_id':'cleanup'}), flush=True)\n"
            "print('invalid-json', flush=True)\n"
            "time.sleep(20)\n"
        )
        backend = native_vendor.Cursor(self.ctx("cursor", script))
        with self.assertRaises(RuntimeError):
            await asyncio.wait_for(
                backend.run("fixture prompt", lambda _event: asyncio.sleep(0), lambda _request: asyncio.sleep(0, result=False)),
                3,
            )
        self.assertIsNone(backend.proc)
        pid = int(pid_file.read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    async def test_amp_rejects_unknown_mode_before_process_launch(self):
        backend = native_vendor.Amp(self.ctx("amp", "/missing-amp", model="arbitrary-model"))
        with self.assertRaisesRegex(RuntimeError, "Unsupported Amp model mode"):
            await backend.run("fixture prompt", lambda _event: asyncio.sleep(0), lambda _request: asyncio.sleep(0, result=False))
        self.assertIsNone(backend.proc)
        self.assertFalse(backend.active)


class NativeVendorAcceptance(unittest.TestCase):
    """Installed CLI probes only; no account, prompt, model, or API request."""

    def _probe_then_skip(self, kind):
        command = config.resolve_command(kind, {})
        if not command:
            self.skipTest(f"{kind} CLI not installed")
        if sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file():
            self.skipTest("isolated no-network native CLI probe unavailable")
        policy = "(version 1) (allow default) (deny network-outbound)"
        with tempfile.TemporaryDirectory(prefix=f"agw-{kind}-acceptance-") as isolated_home:
            env = {"HOME": isolated_home, "PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8", "NO_PROXY": "*"}
            result = subprocess.run(
                ["/usr/bin/sandbox-exec", "-p", policy, command, "--version"],
                cwd=isolated_home,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode != 0:
                self.fail(f"{kind} isolated version probe failed: {result.stderr[:240]}")
        self.skipTest("CLI startup verified; authenticated conversation intentionally untested")

    def test_cursor_native_conversation_requires_provider(self):
        self._probe_then_skip("cursor")

    def test_amp_native_conversation_requires_provider(self):
        self._probe_then_skip("amp")

    def test_auggie_native_conversation_requires_provider(self):
        self._probe_then_skip("auggie")
