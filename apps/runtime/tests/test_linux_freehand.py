"""Exercise the Linux boundary independently of the phone or account."""

import asyncio
import os
import shutil
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agw import config, protocol
from agw import freehand_worker as worker
from agw.freehand_worker import check_controller
from agw.linux_worker import local_port, omni_binding
from agw.native import freehand_options


class LocalPicker(unittest.TestCase):
    def setUp(self):
        self.budgets = {
            "none": 0,
            "low": 128,
            "medium": 384,
            "high": 1024,
            "xhigh": 2048,
            "max": 4096,
        }
        self.options = {
            "provider": "openai-chat",
            "api_base": "http://127.0.0.1:9999/v1",
            "auth": "none",
            "local_model_switch": True,
            "max_output_tokens": 8192,
            "model_capabilities": {
                k: {"thinking_budgets": self.budgets, "default_effort": "low"}
                for k in ("q4", "q8")
            },
        }

    def profile(self):
        return config.Profile(
            "freehand",
            "freehand",
            "test",
            "/unused",
            Path("/tmp"),
            ("q4", "q8"),
            self.options,
        )

    def test_explicit_budget_list_and_per_turn_route(self):
        profile = self.profile()
        published = protocol.published_models(profile, None)
        self.assertEqual([m["model"] for m in published], ["q4", "q8"])
        for model in published:
            levels = [v["reasoningEffort"] for v in model["supportedReasoningEfforts"]]
            self.assertEqual(levels, list(self.budgets))
            self.assertEqual(model["defaultReasoningEffort"], "low")
        agent = SimpleNamespace(provider=SimpleNamespace(name="openai-chat"), cfg={})
        for level in ("max", "none", "medium"):
            worker.apply_effort(agent, level, self.budgets)
            extra = agent.cfg["request_extra"]
            self.assertEqual(extra["thinking_budget"], self.budgets[level])
            self.assertEqual(
                extra["chat_template_kwargs"]["enable_thinking"], level != "none"
            )
        with self.assertRaises(ValueError):
            worker.apply_effort(agent, "minimal", self.budgets)
        with self.assertRaises(ValueError):
            worker.apply_effort(agent, "high", None)

    def test_fail_closed_on_bad_budgets_and_other_endpoints(self):
        spec = self.options["model_capabilities"]["q4"]
        for value in (
            {},
            {"none": 5},
            {"low": True},
            {"low": 0},
            {"high": 8192},
            {"low": 100, "medium": 50},
            {"custom": 75},
            "auto",
        ):
            with self.subTest(budgets=value), self.assertRaises(ValueError):
                spec["thinking_budgets"] = value
                self.profile().choice()
        spec["thinking_budgets"] = self.budgets
        for key, value in (
            ("auth", "api_key"),
            ("provider", "openai-responses"),
            ("api_base", "https://example.org/v1"),
            ("api_key_env", "KEY"),
        ):
            with patch.dict(self.options, {key: value}), self.assertRaises(ValueError):
                self.profile().choice()
        spec["efforts"] = ["high"]
        with self.assertRaises(ValueError):
            self.profile().choice()

    def test_switch_local_models_only_between_turns_with_opt_in(self):
        profile = self.profile()
        meta = {"model": "q4", "_effort": "high"}
        pick = {"model": "q8", "effort": "none"}
        with self.assertRaises(ValueError):
            protocol.apply_model_settings(profile, meta, pick, native="s", running=True)
        with (
            patch.dict(self.options, local_model_switch=False),
            self.assertRaises(ValueError),
        ):
            protocol.apply_model_settings(profile, meta, pick, native="s")
        self.assertEqual(meta["model"], "q4")
        protocol.apply_model_settings(profile, meta, pick, native="s")
        self.assertEqual(profile.route(meta), ("q8", "none"))
        cfg = {"model": "q4", "api_base": self.options["api_base"], "auth": "none"}
        agent = SimpleNamespace(provider=SimpleNamespace(name="openai-chat"), cfg=cfg)
        ctrl = SimpleNamespace(agent=agent, configure=cfg.__setitem__)
        worker.bind_local_model(ctrl, dict(cfg, model="q8"))
        self.assertEqual(cfg["model"], "q8")
        with self.assertRaises(ValueError):
            worker.bind_local_model(
                ctrl, dict(cfg, model="q4", api_base="http://other")
            )
        self.assertEqual(cfg["model"], "q8")


class Omni(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "linux", "Linux broker only")
    def test_socket_private_and_owned(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            folder = Path(tmp) / ".local/state/freehand-omni"
            folder.mkdir(mode=0o700, parents=True)
            path = folder / "omni.sock"
            path.touch(mode=0o600)
            with self.assertRaises(ValueError):
                omni_binding()
            path.unlink()
            with socket.socket(socket.AF_UNIX) as sock:
                sock.bind(str(path))
                path.chmod(0o600)
                self.assertEqual(
                    omni_binding(), ["--ro-bind", str(path), "/run/omni.sock"]
                )
                path.chmod(0o666)
                with self.assertRaises(ValueError):
                    omni_binding()

    def test_per_thread_registration_preserves_unrelated_servers(self):
        other = {"other": {"command": "local"}}
        data = {"mcp_servers": other}
        session = SimpleNamespace(
            load_settings=lambda: data, save_setting=data.__setitem__
        )
        worker.configure_omni(session, True)
        self.assertEqual(
            data["mcp_servers"]["omni"],
            {
                "command": "/usr/bin/socat",
                "args": ["STDIO", "UNIX-CONNECT:/run/omni.sock"],
            },
        )
        worker.configure_omni(session, False)
        self.assertEqual(data["mcp_servers"], other)
        data["mcp_servers"] = {"omni": {"command": "other"}}
        with self.assertRaises(ValueError):
            worker.configure_omni(session, True)
        self.assertEqual(data["mcp_servers"]["omni"]["command"], "other")


class Controls(unittest.TestCase):
    def test_missing_approval_hook_is_fatal(self):
        agent = SimpleNamespace(
            _send_request=lambda token, kind: None,
            _check_cancel=lambda: None,
            _backoff=lambda: None,
        )
        controller = SimpleNamespace(
            agent=agent,
            listeners=[],
            interrupt=lambda: None,
            send=lambda text, mode: None,
            suggestions=SimpleNamespace(cancel=lambda: None),
            snaps=SimpleNamespace(disabled=False, _permanent_disabled=False),
        )
        with self.assertRaises(RuntimeError):
            check_controller(controller)
        agent.pre_bash_hook = None
        check_controller(controller)

    def test_local_endpoint_only(self):
        ctx = SimpleNamespace(
            options={"auth": "none", "provider": "openai-chat"}, model="local", env={}
        )
        for address in (
            "https://example.org/v1",
            "http://127.0.0.1.example.org:80",
            "http://user@127.0.0.1:80",
        ):
            ctx.options["api_base"] = address
            with self.assertRaises(ValueError):
                freehand_options(ctx)
            with self.assertRaises(ValueError):
                local_port(ctx.options)
        ctx.options["api_base"] = "http://127.0.0.1:9001/v1"
        self.assertEqual(local_port(freehand_options(ctx)), 9001)
        ctx.options["max_output_tokens"] = -1
        with self.assertRaises(ValueError):
            freehand_options(ctx)


@unittest.skipUnless(
    sys.platform == "linux" and shutil.which("bwrap") and shutil.which("socat"),
    "Linux bubblewrap and socat required",
)
class LinuxIsolation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.enterContext(patch.object(config, "HOME", base / "gateway"))
        self.state = config.mkdir(config.HOME / "workers/freehand/threads/one")
        self.root = config.mkdir(base / "workspace")
        self.hidden = base / "unrelated"
        self.hidden.write_text("private")
        venv = base / "tool"
        (venv / "bin").mkdir(parents=True)
        (venv / "bin/python").symlink_to("/usr/bin/python3")
        (venv / "pyvenv.cfg").touch()
        (venv / "bin/freehand").touch()
        self.profile = config.Profile(
            "freehand",
            "freehand",
            "test",
            str(venv / "bin/freehand"),
            self.root,
            ("fake",),
            {"provider": "openai-chat", "api_base": "http://127.0.0.1:9999/v1"},
        )

    def context(self):
        return self.profile.context(
            {"cwd": str(self.root), "model": "fake"}, self.state, None
        )

    async def test_private_files_network_and_state(self):
        ctx = self.context()
        listener = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        async with listener:
            port = listener.sockets[0].getsockname()[1]
            proc = await ctx.launch(
                [
                    "/usr/bin/python3",
                    "-I",
                    "-c",
                    """
from pathlib import Path
import os, sys, socket
assert not any(Path(p).exists() for p in (sys.argv[1], "/mnt/c", "/run/WSL", "/init"))
assert not any(k in os.environ for k in ("CODEX_HOME", "WSL_INTEROP"))
assert socket.socket().connect_ex(("127.0.0.1", int(sys.argv[2]))) != 0
assert not os.access(sys.argv[3], os.W_OK)
Path("ok").touch()
Path.home().joinpath("worker-only").touch()
""",
                    str(self.hidden),
                    str(port),
                    str(config.BASE / "agw"),
                ],
                stderr=True,
            )
            _, err = await asyncio.wait_for(proc.communicate(), timeout=8)
            self.assertEqual(proc.returncode, 0, err)
            self.assertTrue((self.root / "ok").exists())
            self.assertTrue((self.state / "home/worker-only").exists())

    async def test_protected_project_rejected(self):
        for filename in (".env.local", "credentials.json", ".git"):
            p = self.root / filename
            p.touch()
            with self.assertRaises(ValueError):
                self.context()
            p.unlink()
        os.link(self.hidden, self.root / "link")
        with self.assertRaises(ValueError):
            self.context()
