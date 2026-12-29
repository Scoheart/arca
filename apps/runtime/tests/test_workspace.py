import asyncio
from dataclasses import replace
import errno
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agw import config, engine
from agw.config import Profile
from agw.engine import Host


class Client:
    def __init__(self):
        self.events = []

    async def __call__(self, message):
        self.events.append(message)


class WorkspaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base / "home"
        self.root = self.base / "project"
        self.state = self.base / "state"
        self.outside = self.base / "outside"
        for p in (self.home, self.root, self.state, self.outside):
            p.mkdir()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.home), AGW_HOME=str(self.state))
        )
        for module in (config, engine):
            self.enterContext(patch.object(module, "HOME", self.state))
        self.cfg = SimpleNamespace(limit=4, approval=30, idle=600)
        self.profile = Profile("test", "echo", "Test", "", self.root, ("",), {})
        self.client = Client()
        self.host = Host(self.cfg, self.profile, "local", {})
        self.addAsyncCleanup(self.host.close)

    async def ask(self, method, **params):
        return await self.host.request(self.client, method, params)

    async def rejected(self, method, **params):
        with self.assertRaises((ValueError, OSError, TypeError, KeyError)):
            await self.ask(method, **params)

    async def unique_preclaim_error(self, **params):
        await self.host.handle(
            self.client,
            {
                "id": "unique-error",
                "method": "fs/createUniqueDirectory",
                "params": params,
            },
        )
        reply = next(
            e for e in reversed(self.client.events) if e.get("id") == "unique-error"
        )
        self.assertIn("error", reply)
        self.assertIs(reply["error"]["data"]["directoryClaimAttempted"], False)
        self.assertNotIn(str(self.base), json.dumps(reply))

    async def test_unique_invalid_names_and_equal_symlink_ancestor_preflight(self):
        for leaf in ("bad:name", r"bad\name"):
            with self.subTest(leaf=leaf):
                await self.unique_preclaim_error(path=str(self.root / leaf))
                self.assertFalse((self.root / leaf).exists())
        await self.unique_preclaim_error(path=str(self.root / "leaf") + "/.")
        self.assertFalse((self.root / "leaf").exists())
        target = self.root / "target"
        await self.unique_preclaim_error(
            path=str(target), resolveSymlinksThrough=str(target)
        )
        self.assertFalse(target.exists())
        for child in ("bad:name", r"bad\name", "bad/."):
            with self.subTest(child=child):
                await self.unique_preclaim_error(
                    path=str(self.root / "uncreated" / "leaf"), subdirectories=[child]
                )
                self.assertFalse((self.root / "uncreated").exists())

    async def test_unique_parent_failures_report_no_claim(self):
        await self.unique_preclaim_error(path=str(self.root / "bad:parent" / "leaf"))
        self.assertFalse((self.root / "bad:parent").exists())
        link = self.root / "linked"
        link.symlink_to(self.outside, target_is_directory=True)
        await self.unique_preclaim_error(path=str(link / "leaf"))
        self.assertFalse((self.outside / "leaf").exists())

        mkdir = os.mkdir

        def fail_middle(name, *args, **kwargs):
            if name == "middle":
                raise OSError(errno.EACCES, "synthetic failure")
            return mkdir(name, *args, **kwargs)

        with patch("agw.workspace.os.mkdir", side_effect=fail_middle):
            await self.unique_preclaim_error(
                path=str(self.root / "parent" / "middle" / "leaf")
            )
        self.assertFalse((self.root / "parent" / "middle" / "leaf").exists())

    async def test_git_metadata_is_limited_to_marker_and_never_follows_links(self):
        marker = self.root / ".git"
        marker.mkdir()
        self.assertTrue((await self.ask("fs/getMetadata", path=str(marker)))["isDirectory"])
        await self.rejected("fs/getMetadata", path=str(marker / "config"))
        await self.rejected("fs/readDirectory", path=str(marker))
        await self.rejected("fs/getMetadata", path=str(self.outside / ".git"))
        marker.rmdir()
        marker.symlink_to(self.outside)
        await self.rejected("fs/getMetadata", path=str(marker))

    async def test_create_recursive_metadata_listing_and_thread(self):
        for i, options in enumerate(({}, {"recursive": True}, {"recursive": None})):
            path = self.root / str(i) / "nested"
            for _ in range(2):
                self.assertEqual(
                    await self.ask("fs/createDirectory", path=str(path), **options), {}
                )
            self.assertTrue(path.is_dir())
            metadata = await self.ask("fs/getMetadata", path=str(path))
            self.assertTrue(metadata["isDirectory"])
            self.assertFalse(metadata["isFile"])
            entries = (await self.ask("fs/readDirectory", path=str(path.parent)))[
                "entries"
            ]
            self.assertEqual(
                [(x["fileName"], x["isDirectory"]) for x in entries], [("nested", True)]
            )
            thread = (await self.ask("thread/start", cwd=str(path)))["thread"]
            self.assertEqual(thread["cwd"], str(path))

    async def test_nonrecursive_and_file_collisions(self):
        path = self.root / "leaf"
        self.assertEqual(
            await self.ask("fs/createDirectory", path=str(path), recursive=False), {}
        )
        await self.rejected("fs/createDirectory", path=str(path), recursive=False)
        await self.rejected(
            "fs/createDirectory",
            path=str(self.root / "missing" / "leaf"),
            recursive=False,
        )
        file = self.root / "file"
        file.write_text("synthetic")
        for recursive in (False, True, None):
            await self.rejected(
                "fs/createDirectory", path=str(file), recursive=recursive
            )
        self.assertEqual(file.read_text(), "synthetic")

    async def test_reject_invalid_protected_and_outside_paths(self):
        for path in (
            str(self.outside / "new"),
            str(self.base / "new"),
            str(self.root / ".." / "outside" / "new"),
            str(self.root / ".ssh" / "new"),
            str(self.root / ".env" / "new"),
            str(self.root / "private" / "new"),
            str(self.root / "auth.json"),
            str(self.root / "secret.pem"),
            "relative",
            "",
            None,
            12,
            [],
            "bad\x00path",
        ):
            with self.subTest(path=path):
                await self.rejected("fs/createDirectory", path=path)
        self.assertEqual(list(self.outside.iterdir()), [])
        self.assertEqual(list(self.root.iterdir()), [])
        await self.host.handle(
            self.client,
            {
                "id": 1,
                "method": "fs/createDirectory",
                "params": {"path": str(self.outside / "new")},
            },
        )
        self.assertNotIn(str(self.base), json.dumps(self.client.events))

    async def test_symlinks_and_root_replacement_cannot_create(self):
        internal = self.root / "internal"
        internal.mkdir()
        (self.root / "inside-link").symlink_to(internal, target_is_directory=True)
        (self.root / "outside-link").symlink_to(self.outside, target_is_directory=True)
        for link in ("inside-link", "outside-link"):
            await self.rejected(
                "fs/createDirectory", path=str(self.root / link / "new")
            )
            await self.rejected(
                "fs/createUniqueDirectory", path=str(self.root / link / "new")
            )
        self.assertFalse((internal / "new").exists())
        self.assertFalse((self.outside / "new").exists())
        saved = self.base / "saved"
        self.root.rename(saved)
        self.root.symlink_to(self.outside, target_is_directory=True)
        try:
            await self.rejected(
                "fs/createDirectory", path=str(self.root / "replacement")
            )
            await self.rejected(
                "fs/createUniqueDirectory", path=str(self.root / "replacement")
            )
            self.assertFalse((self.outside / "replacement").exists())
        finally:
            self.root.unlink()
            saved.rename(self.root)

    async def test_unique_children_and_collisions(self):
        path = self.root / "parent" / "work"
        first = await self.ask(
            "fs/createUniqueDirectory", path=str(path), subdirectories=["src", "tests"]
        )
        second = await self.ask("fs/createUniqueDirectory", path=str(path))
        self.assertEqual(first, {"path": str(path), "subdirectoriesCreated": True})
        self.assertEqual(
            second,
            {"path": str(path.with_name("work-2")), "subdirectoriesCreated": True},
        )
        self.assertTrue((path / "src").is_dir())
        self.assertTrue((path / "tests").is_dir())
        self.assertEqual(
            (await self.ask("fs/getMetadata", path=second["path"]))["isDirectory"], True
        )

    async def test_unique_invalid_children_and_limit(self):
        for children in (
            [".."],
            ["../escape"],
            ["/absolute"],
            [".ssh"],
            [".env"],
            ["a/b"],
            ["same", "same"],
            [str(i) for i in range(17)],
            [None],
            "bad",
        ):
            with self.subTest(children=children):
                await self.rejected(
                    "fs/createUniqueDirectory",
                    path=str(self.root / "uncreated" / "parent" / "work"),
                    subdirectories=children,
                )
                self.assertFalse((self.root / "uncreated").exists())
        result = await self.ask(
            "fs/createUniqueDirectory",
            path=str(self.root / "ok"),
            subdirectories=[str(i) for i in range(16)],
        )
        self.assertTrue(result["subdirectoriesCreated"])
        self.assertEqual(len(list((self.root / "ok").iterdir())), 16)

    async def test_existing_directory_permissions_are_unchanged(self):
        parent = self.root / "existing"
        parent.mkdir()
        parent.chmod(0o751)
        child = parent / "child"
        child.mkdir()
        child.chmod(0o750)
        for path, mode in ((parent, 0o751), (child, 0o750)):
            await self.ask("fs/createDirectory", path=str(path), recursive=True)
            self.assertEqual(path.stat().st_mode & 0o777, mode)
        await self.ask("fs/createUniqueDirectory", path=str(parent / "new"))
        self.assertEqual(parent.stat().st_mode & 0o777, 0o751)

    async def test_recursive_requires_boolean_or_null(self):
        for value in (0, 1, "true", "false", [], {}):
            with self.subTest(recursive=value):
                await self.rejected(
                    "fs/createDirectory",
                    path=str(self.root / "uncreated" / "child"),
                    recursive=value,
                )
                self.assertFalse((self.root / "uncreated").exists())

    async def test_unique_reservations_under_threaded_contention(self):
        path = self.root / "contended"

        def reserve():
            return asyncio.run(
                self.host.request(
                    self.client, "fs/createUniqueDirectory", {"path": str(path)}
                )
            )["path"]

        results = await asyncio.gather(*(asyncio.to_thread(reserve) for _ in range(32)))
        expected = {
            str(path),
            *(str(path.with_name(f"contended-{i}")) for i in range(2, 33)),
        }
        self.assertEqual(set(results), expected)
        self.assertTrue(all(Path(p).is_dir() for p in results))

    async def test_concurrent_unique_and_nonrecursive_claims(self):
        path = self.root / "concurrent"
        results = await asyncio.gather(
            *(self.ask("fs/createUniqueDirectory", path=str(path)) for _ in range(8))
        )
        paths = {r["path"] for r in results}
        self.assertEqual(len(paths), 8)
        self.assertEqual(
            paths,
            {str(path), *(str(path.with_name(f"concurrent-{i}")) for i in range(2, 9))},
        )
        target = self.root / "single"
        results = await asyncio.gather(
            *(
                self.ask("fs/createDirectory", path=str(target), recursive=False)
                for _ in range(8)
            ),
            return_exceptions=True,
        )
        self.assertEqual(sum(r == {} for r in results), 1)

    async def test_readonly_backends_cannot_create(self):
        for kind in ("gemini", "pi", "antigravity"):
            host = Host(
                self.cfg, replace(self.profile, key=kind, kind=kind), "local", {}
            )
            try:
                for method in ("fs/createDirectory", "fs/createUniqueDirectory"):
                    with self.subTest(kind=kind, method=method):
                        with self.assertRaises(
                            (ValueError, OSError, NotImplementedError)
                        ):
                            await host.request(
                                self.client, method, {"path": str(self.root / kind)}
                            )
                self.assertFalse((self.root / kind).exists())
            finally:
                await host.close()

    async def test_default_codex_alias_is_confined_to_root(self):
        alias = self.home / "Documents" / "Codex"
        mapped = self.root / "Documents" / "Codex"
        self.assertFalse(alias.exists())
        await self.ask("fs/createDirectory", path=str(alias))
        self.assertTrue(mapped.is_dir())
        self.assertFalse(alias.exists())
        thread = (await self.ask("thread/start", cwd=str(alias)))["thread"]
        self.assertEqual(thread["cwd"], str(mapped))
        self.assertTrue(
            (await self.ask("fs/getMetadata", path=str(alias)))["isDirectory"]
        )
        await self.rejected(
            "fs/createDirectory", path=str(self.home / "Documents" / "Other")
        )
        self.assertFalse((self.home / "Documents").exists())
