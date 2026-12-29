"""Offline protocol and persistence tests for the multi-backend thread library."""

import asyncio
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agw import config, dispatch, engine, library, protocol
from agw.backend import Backend


EXPECTED_METHODS = frozenset(
    {
        "thread/search",
        "thread/search/cancel",
        "thread/search/stream",
        "thread/search/stream/cancel",
        "thread/searchOccurrences",
        "thread/timeline/list",
        "thread/metadata/list",
        "thread/metadata/update",
        "thread/readState/update",
        "getConversationSummary",
        "threadSection/list",
        "threadSection/create",
        "threadSection/update",
        "threadSection/delete",
        "thread/section/move",
        "project/list",
        "project/read",
        "project/create",
        "project/import",
        "project/update",
        "project/delete",
        "project/move",
    }
)


class Client:
    def __init__(self):
        self.messages = []

    async def __call__(self, message):
        self.messages.append(json.loads(json.dumps(message)))


class SyntheticBackend(Backend):
    capabilities = frozenset({"steer", "resume"})

    async def run(self, prompt, emit, approve):
        await emit({"type": "text", "delta": "answer " + prompt})

    async def steer(self, prompt):
        return None


class RoutedHost(engine.Host):
    async def dispatch(self, conn, method, params, delivery):
        if method in library.METHODS:
            return await library.handle(self, conn, method, params, delivery)
        return await super().dispatch(conn, method, params, delivery)


class LibraryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "state"
        self.projects = self.root / "projects"
        self.projects.mkdir()
        self.hosts = []
        self.patches = [
            patch.object(config, "HOME", self.home),
            patch.object(engine, "HOME", self.home),
            patch.dict(os.environ, {"AGW_HOME": str(self.home)}),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    async def asyncTearDown(self):
        for host in self.hosts:
            if not host.closed:
                await host.close()

    def make_host(self, kind="echo", account="library-test", host_type=RoutedHost, project_root=None):
        project = project_root or (self.projects / f"{kind}-{len(self.hosts)}")
        project.mkdir(exist_ok=True)
        profile = config.Profile(kind, kind, kind, "/unused", project, ("",), {})
        host = host_type(
            SimpleNamespace(limit=4, global_limit=16, approval=1, idle=60),
            profile,
            account,
            {},
            SyntheticBackend,
        )
        self.hosts.append(host)
        return host

    async def call(self, host, conn, method, params=None, request_id=None):
        delivery = dispatch.Delivery(host)
        delivery.request_id = request_id
        async with delivery:
            return await library.handle(host, conn, method, params or {}, delivery)

    async def start_thread(self, host, conn, text="searchable text"):
        result = await host.request(conn, "thread/start", {})
        thread_id = result["thread"]["id"]
        started = await host.request(
            conn,
            "turn/start",
            {
                "threadId": thread_id,
                "clientUserMessageId": "message-" + thread_id,
                "input": [{"type": "text", "text": text}],
            },
        )
        async with asyncio.timeout(3):
            while host.active:
                await asyncio.sleep(0.005)
        return result["thread"], started["turn"]

    def test_method_surface_is_exact_and_module_has_the_shared_interface(self):
        self.assertEqual(library.METHODS, EXPECTED_METHODS)
        self.assertTrue(callable(library.handle))
        self.assertTrue(callable(library.disconnect))
        self.assertTrue(callable(library.decorate))
        self.assertTrue(callable(library.prepare_start))
        self.assertTrue(callable(library.finish_start))
        self.assertTrue(callable(library.thread_filter))
        self.assertTrue(callable(library.thread_sort_position))

    async def test_sections_projects_and_thread_metadata_survive_restart(self):
        host = self.make_host()
        conn = Client()
        initial, _turn = await self.start_thread(host, conn, "needle one")
        default_id = protocol.project_id(host.profile)
        default_projects = await self.call(host, conn, "project/list", {})
        self.assertEqual([p["id"] for p in default_projects["data"]], [default_id])
        self.assertEqual(default_projects["data"][0]["roots"], [{"path": str(host.profile.root)}])

        custom_root = host.profile.root / "registered"
        custom_root.mkdir()
        created = await self.call(
            host,
            conn,
            "project/create",
            {
                "name": "Research",
                "roots": [{"path": str(custom_root)}],
                "metadata": {"color": "violet"},
                "idempotencyKey": "project-create-1",
            },
        )
        project_id = created["project"]["id"]
        self.assertNotEqual(project_id, default_id)
        self.assertEqual(
            (await self.call(host, conn, "project/create", {
                "name": "ignored retry", "roots": [{"path": str(custom_root)}],
                "idempotencyKey": "project-create-1",
            }))[
                "project"
            ]["id"],
            project_id,
        )
        params = {"projectId": project_id}
        prepared = library.prepare_start(host, params)
        self.assertIsNot(prepared, params)
        self.assertEqual(prepared.get("projectId"), default_id)
        self.assertEqual(prepared["cwd"], str(custom_root))
        self.assertEqual(params, {"projectId": project_id})
        meta = dict(initial, id="new-thread", cwd=str(custom_root), projectId=default_id)
        library.finish_start(host, params, meta)
        self.assertEqual(meta["projectId"], project_id)

        imported = await self.call(
            host,
            conn,
            "project/import",
            {
                "name": "Imported",
                "roots": [{"path": str(custom_root)}],
                "threads": [initial["id"]],
                "idempotencyKey": "project-import-1",
            },
        )
        imported_id = imported["project"]["id"]
        self.assertEqual(
            await self.call(host, conn, "thread/metadata/update", {
                "threadId": initial["id"], "projectId": imported_id,
                "gitInfo": {"branch": "main", "originUrl": "https://example.invalid/repo", "sha": "abc"},
                "daybreakEnabled": True,
            }),
            {"thread": unittest.mock.ANY},
        )
        section = (await self.call(host, conn, "threadSection/create", {
            "name": "Pinned", "appearance": {"icon": "star", "color": "gold"},
        }))[
            "section"
        ]
        await self.call(host, conn, "thread/section/move", {
            "threadId": initial["id"], "sectionId": section["id"],
        })
        current_meta = host.store.read(initial["id"])[0]
        self.assertTrue(library.thread_filter(host, {"sectionId": section["id"]}, current_meta))
        self.assertFalse(library.thread_filter(host, {"projectId": default_id}, current_meta))
        self.assertEqual(library.thread_sort_position(host, current_meta), 0)

        metadata_update = await self.call(host, conn, "thread/readState/update", {
            "threadId": initial["id"],
            "expectedRevision": library.read_state(host, initial)["revision"],
            "operation": {"type": "unread"},
        })
        self.assertEqual(metadata_update["readState"]["firstUnread"], {"type": "threadStart"})
        before = host.view(current_meta)
        library.decorate(host, current_meta, before)
        self.assertEqual(before["section"], section)
        self.assertTrue(before["daybreakEnabled"])
        self.assertEqual(before["projectId"], imported_id)

        section_id, project_id_saved = section["id"], imported_id
        await host.close()
        host.closed = True
        reopened = self.make_host(account=host.account, project_root=host.profile.root)
        persisted_sections = await self.call(reopened, conn, "threadSection/list", {})
        self.assertIn(section_id, [item["id"] for item in persisted_sections["data"]])
        self.assertEqual(
            (await self.call(reopened, conn, "project/read", {"projectId": project_id_saved}))[
                "project"
            ]["id"],
            project_id_saved,
        )

    async def test_import_legacy_pins_once_and_preserve_owner(self):
        host = self.make_host(host_type=engine.Host)
        c = Client()
        pin = library.PINNED_ID
        ids = [(await host.request(c, "thread/start", {}))["thread"]["id"] for _ in range(5)]
        first, archived, last, removed, existing = ids
        await host.request(c, "thread/archive", {"threadId": archived})
        await host.request(c, "thread/section/move", {"threadId": removed, "sectionId": None})
        await host.request(c, "thread/section/move", {"threadId": existing, "sectionId": pin})
        db = host.store.db
        with db:
            db.execute("CREATE TABLE pinned_threads(thread TEXT PRIMARY KEY, position INTEGER, entered_at INTEGER)")
            db.executemany("INSERT INTO pinned_threads VALUES(?,?,?)", [
                (last, 5, 100), (archived, 3, 110), (first, 2, 120),
                (removed, 6, 130), (existing, 7, 140), ("orphan", 8, 150),
            ])
        root = host.profile.root
        await host.close()
        query = {"sectionId": pin, "sortKey": "section_position", "useStateDbOnly": True}
        async def pins(h, **params):
            rows = (await h.request(c, "thread/list", {**query, **params}))["data"]
            return [r["id"] for r in rows]

        owner = self.make_host(project_root=root, host_type=engine.Host)
        self.assertEqual(await pins(owner), [existing, first, last])
        self.assertEqual(await pins(owner, archived=True), [archived])
        view = (await owner.request(c, "thread/read", {"threadId": first}))["thread"]
        self.assertEqual(view["sectionEnteredAt"], 120)
        await owner.request(c, "thread/section/move", {"threadId": first, "sectionId": None})
        await owner.close()
        other = self.make_host(host_type=engine.Host)
        self.assertEqual(await pins(other), [])
        await other.close()
        reopened = self.make_host(project_root=root, host_type=engine.Host)
        self.assertEqual(await pins(reopened), [existing, last])
        self.assertEqual(reopened.store.db.execute(
            "SELECT COUNT(*) FROM agw_library_memberships WHERE thread_id='orphan'"
        ).fetchone()[0], 0)

    async def test_builtin_pin_round_trip_and_notifications(self):
        host = self.make_host(host_type=engine.Host)
        one, two = Client(), Client()
        pin = {"id": "01984de2-8f74-7c91-a3b2-5c5e937cf318", "name": "Pinned", "appearance": None}
        # Existing hosts can have the default section explicitly removed.
        db = library._db(host)
        with db:
            db.execute("INSERT INTO agw_library_settings VALUES(?, ?, 'null')",
                       (library._host_key(host), "default-section"))
        thread = (await host.request(one, "thread/start", {}))["thread"]
        key = thread["id"]
        await host.request(two, "thread/list", {})
        params = {"threadId": key, "sectionId": pin["id"]}
        one.messages.clear()
        two.messages.clear()
        code = await host.handle(one, {"id": 71, "method": "thread/section/move", "params": params})
        self.assertEqual(code, 0, one.messages)
        notice = {"method": "thread/section/changed", "params": params}
        self.assertEqual(one.messages, [{"id": 71, "result": {}}, notice])
        self.assertEqual(two.messages, [notice])
        self.assertIn(pin, (await host.request(one, "threadSection/list", {}))["data"])
        await host.close()
        reopened = self.make_host(account=host.account, project_root=host.profile.root, host_type=engine.Host)
        query = dict(sectionId=pin["id"], sortKey="section_position",
                     sourceKinds=["appServer"], useStateDbOnly=True)
        rows = (await reopened.request(one, "thread/list", query))["data"]
        self.assertEqual([row["id"] for row in rows], [key])
        self.assertEqual(rows[0]["section"], pin)
        self.assertIsInstance(rows[0]["sectionEnteredAt"], int)
        self.assertEqual((await reopened.request(one, "thread/read", {"threadId": key}))["thread"]["section"], pin)
        await reopened.request(one, "thread/section/move", dict(params, sectionId=None))
        self.assertEqual(one.messages[-1]["params"], dict(params, sectionId=None))
        self.assertFalse((await reopened.request(one, "thread/list", query))["data"])
        row = (await reopened.request(one, "thread/read", {"threadId": key}))["thread"]
        self.assertIsNone(row["section"])
        self.assertIsNone(row["sectionEnteredAt"])

    async def test_fork_can_pin_before_its_archived_source(self):
        host = self.make_host(host_type=engine.Host)
        c = Client()
        pin = library.PINNED_ID
        parent = (await host.request(c, "thread/start", {}))["thread"]["id"]
        await host.request(c, "thread/section/move", dict(threadId=parent, sectionId=pin))
        await host.request(c, "thread/archive", dict(threadId=parent))
        child = (await host.request(c, "thread/fork", dict(threadId=parent)))["thread"]["id"]
        move = dict(threadId=child, sectionId=pin, beforeThreadId=parent)
        await host.request(c, "thread/section/move", move)
        query = dict(sectionId=pin, sortKey="section_position")
        rows = (await host.request(c, "thread/list", query))["data"]
        self.assertEqual([row["id"] for row in rows], [child])
        await host.request(c, "thread/unarchive", dict(threadId=parent))
        rows = (await host.request(c, "thread/list", query))["data"]
        self.assertEqual([row["id"] for row in rows], [child, parent])

    async def test_pin_order_isolation_validation_and_custom_sections(self):
        host = self.make_host(host_type=engine.Host)
        other = self.make_host(account="second", host_type=engine.Host)
        c, remote = Client(), Client()
        pin = "01984de2-8f74-7c91-a3b2-5c5e937cf318"
        first = (await host.request(c, "thread/start", {}))["thread"]["id"]
        second = (await host.request(c, "thread/start", {}))["thread"]["id"]
        await other.request(remote, "threadSection/list", {})
        custom = (await host.request(c, "threadSection/create", {"name": "My section"}))["section"]
        self.assertNotEqual(pin, custom["id"])
        await host.request(c, "thread/section/move", {"threadId": first, "sectionId": pin})
        move = dict(threadId=second, sectionId=pin, beforeThreadId=first)
        await host.request(c, "thread/section/move", move)
        query = dict(sectionId=pin, sortKey="section_position")
        for direction, expected in [(None, [second, first]), ("asc", [second, first]), ("desc", [first, second])]:
            items = (await host.request(c, "thread/list", dict(query, sortDirection=direction)))["data"]
            self.assertEqual([row["id"] for row in items], expected)
        self.assertFalse(remote.messages)
        self.assertFalse((await other.request(remote, "thread/list", query))["data"])
        before = len(c.messages)
        for bad in ({"threadId": first}, dict(move, sectionId="no-such-section"),
                    dict(move, beforeThreadId=second), dict(move, sectionId=custom["id"]),
                    dict(move, sectionId=None)):
            with self.assertRaises(ValueError):
                await host.request(c, "thread/section/move", bad)
        self.assertEqual(len(c.messages), before)
        with self.assertRaises(ValueError):
            await host.request(c, "threadSection/delete", {"sectionId": pin})
        await host.request(c, "thread/section/move", {"threadId": second, "sectionId": custom["id"]})
        self.assertEqual((await host.request(c, "thread/read", {"threadId": second}))["thread"]["section"], custom)


    async def test_search_stream_cancel_is_connection_and_request_scoped(self):
        host = self.make_host()
        first, second = Client(), Client()
        for index in range(96):
            meta = {
                "id": f"thread-{index:03}",
                "name": None,
                "preview": "needle" if index % 3 == 0 else "other",
                "createdAt": index + 1,
                "updatedAt": index + 1,
                "recencyAt": index + 1,
                "projectId": protocol.project_id(host.profile),
                "cwd": str(host.profile.root),
            }
            host.store.new(meta)
        started = asyncio.Event()

        async def search():
            delivery = dispatch.Delivery(host)
            delivery.request_id = "search-1"
            started.set()
            async with delivery:
                return await library.handle(
                    host, first, "thread/search/stream", {"searchTerm": "needle"}, delivery
                )

        task = asyncio.create_task(search())
        await started.wait()
        async with asyncio.timeout(1):
            while not any(
                message.get("method") == "thread/search/partial" for message in first.messages
            ):
                await asyncio.sleep(0)
        await self.call(host, second, "thread/search/stream/cancel", {"requestId": "search-1"})
        self.assertFalse(task.cancelled())
        self.assertEqual(second.messages, [])
        self.assertTrue(first.messages)
        await self.call(host, first, "thread/search/stream/cancel", {"requestId": "search-1"})
        with self.assertRaises(ValueError):
            await asyncio.wait_for(task, 2)
        self.assertTrue(all(
            message["params"]["requestId"] == "search-1"
            for message in first.messages
            if message.get("method") == "thread/search/partial"
        ))

        plain = await self.call(
            host, first, "thread/search", {"searchTerm": "needle", "limit": 2},
            request_id="plain-1",
        )
        self.assertEqual(len(plain["data"]), 2)
        self.assertIsNotNone(plain["nextCursor"])
        next_page = await self.call(host, first, "thread/search", {
            "searchTerm": "needle", "limit": 2, "cursor": plain["nextCursor"],
        }, request_id="plain-2")
        self.assertEqual(len(next_page["data"]), 2)
        with self.assertRaises(ValueError):
            await self.call(host, first, "thread/search", {
                "searchTerm": "different", "cursor": plain["nextCursor"],
            }, request_id="plain-3")

    async def test_search_occurrences_timeline_metadata_and_summary_are_stable(self):
        host = self.make_host()
        conn = Client()
        thread, turn = await self.start_thread(host, conn, "unique phrase")
        occurrences = await self.call(host, conn, "thread/searchOccurrences", {
            "threadId": thread["id"], "searchTerm": "unique", "limit": 1,
        })
        self.assertEqual(len(occurrences["data"]), 1)
        self.assertEqual(occurrences["data"][0]["turnId"], turn["id"])
        self.assertEqual(occurrences["data"][0]["snippetMatchRange"]["start"], 0)
        timeline = await self.call(host, conn, "thread/timeline/list", {
            "threadId": thread["id"], "limit": 20,
        })
        self.assertEqual(timeline["activeRealtimeSessionAtPageStart"], None)
        self.assertIn("turnStarted", [entry["type"] for entry in timeline["data"]])
        metadata = await self.call(host, conn, "thread/metadata/list", {
            "threadId": thread["id"], "turnId": turn["id"],
        })
        self.assertEqual(metadata["unavailableTurnIds"], [])
        self.assertEqual(metadata["data"], [])
        summary = await self.call(host, conn, "getConversationSummary", {
            "conversationId": thread["id"],
        })
        self.assertEqual(summary["summary"]["conversationId"], thread["id"])
        self.assertEqual(summary["summary"]["modelProvider"], host.profile.model_provider)
        with self.assertRaises(ValueError):
            await self.call(host, conn, "getConversationSummary", {"rolloutPath": "/private/arbitrary.jsonl"})

    async def test_unicode_occurrence_range_and_turn_cursor_are_usable_and_scoped(self):
        snippet = library._snippet("x😀汉 needle", "needle")
        self.assertEqual(snippet["snippetMatchRange"], {"start": 5, "end": 11})
        host = self.make_host()
        conn = Client()
        thread, turn = await self.start_thread(host, conn, "needle after emoji 😀")
        result = await self.call(host, conn, "thread/searchOccurrences", {
            "threadId": thread["id"], "searchTerm": "needle",
        })
        cursor = result["data"][0]["turnCursor"]
        self.assertEqual(
            library.decode_turn_cursor(thread["id"], cursor),
            {"itemId": turn["id"], "inclusive": True},
        )
        with self.assertRaises(ValueError):
            library.decode_turn_cursor("other-thread", cursor)

    async def test_schema_is_initialized_once_and_read_revision_tracks_same_second_turns(self):
        host = self.make_host()
        conn = Client()
        thread, turn = await self.start_thread(host, conn, "revision")
        statements = []
        host.store._agw_library_ready = False
        host.store.db.set_trace_callback(statements.append)
        library._db(host)
        library.decorate(host, host.store.read(thread["id"])[0], {})
        library.read_state(host, host.store.read(thread["id"])[0])
        creates = [sql for sql in statements if sql.lstrip().upper().startswith("CREATE TABLE")]
        self.assertEqual(len(creates), 7)
        meta = host.store.read(thread["id"])[0]
        before = library.read_state(host, meta)["revision"]
        next_turn = {
            "id": "same-second-new-turn", "status": "completed", "startedAt": 1,
            "completedAt": 2, "durationMs": 1, "items": [],
        }
        host.store.begin(meta, next_turn, None)
        after = library.read_state(host, meta)["revision"]
        self.assertEqual(meta["updatedAt"], host.store.read(thread["id"])[0]["updatedAt"])
        self.assertNotEqual(before, after)

    async def test_read_receipt_marks_same_second_new_turn_unread_until_acknowledged(self):
        host = self.make_host()
        conn = Client()
        thread, _ = await self.start_thread(host, conn, "read receipt")
        meta = host.store.read(thread["id"])[0]
        initial = library.read_state(host, meta)
        read = await self.call(host, conn, "thread/readState/update", {
            "threadId": thread["id"], "expectedRevision": initial["revision"],
            "operation": {"type": "read"},
        })
        self.assertIsNone(read["readState"]["firstUnread"])
        same_timestamp_meta = host.store.read(thread["id"])[0]
        host.store.begin(same_timestamp_meta, {
            "id": "same-second-message", "status": "completed", "startedAt": 1,
            "completedAt": 2, "durationMs": 1, "items": [],
        }, None)
        unread = library.read_state(host, same_timestamp_meta)
        self.assertEqual(unread["firstUnread"], {"type": "threadStart"})
        self.assertNotEqual(unread["revision"], read["readState"]["revision"])
        acknowledged = await self.call(host, conn, "thread/readState/update", {
            "threadId": thread["id"], "expectedRevision": unread["revision"],
            "operation": {"type": "read"},
        })
        self.assertIsNone(acknowledged["readState"]["firstUnread"])

    async def test_projects_are_logical_and_confined_to_authorized_existing_directories(self):
        host = self.make_host()
        conn = Client()
        outside = self.root / "outside"
        with self.assertRaises(ValueError):
            await self.call(host, conn, "project/create", {
                "name": "outside", "roots": [{"path": str(outside)}],
                "idempotencyKey": "outside-1",
            })
        self.assertFalse(outside.exists())
        default = protocol.project_id(host.profile)
        with self.assertRaises(ValueError):
            await self.call(host, conn, "project/delete", {"projectId": default})

    async def test_project_and_section_crud_paging_and_safe_import_validation(self):
        host = self.make_host()
        conn = Client()
        root_a = host.profile.root / "a"
        root_b = host.profile.root / "b"
        root_a.mkdir()
        root_b.mkdir()
        first = (await self.call(host, conn, "project/create", {
            "name": "First", "roots": [{"path": str(root_a)}], "metadata": {},
            "idempotencyKey": "crud-first",
        })) ["project"]
        second = (await self.call(host, conn, "project/create", {
            "name": "Second", "roots": [{"path": str(root_b)}], "metadata": {},
            "idempotencyKey": "crud-second",
        })) ["project"]
        updated = (await self.call(host, conn, "project/update", {
            "projectId": first["id"], "name": "Renamed", "metadata": {"tag": "x"},
        })) ["project"]
        self.assertEqual(updated["name"], "Renamed")
        await self.call(host, conn, "project/move", {
            "projectId": second["id"], "beforeProjectId": first["id"],
        })
        projects = await self.call(host, conn, "project/list", {"limit": 1})
        self.assertEqual(projects["data"][0]["id"], protocol.project_id(host.profile))
        self.assertIsNotNone(projects["nextCursor"])
        page_two = await self.call(host, conn, "project/list", {
            "limit": 1, "cursor": projects["nextCursor"],
        })
        self.assertEqual(page_two["data"][0]["id"], second["id"])
        self.assertEqual(
            (await self.call(host, conn, "project/read", {"projectId": first["id"]}))[
                "project"
            ]["metadata"],
            {"tag": "x"},
        )
        with self.assertRaises(ValueError):
            await self.call(host, conn, "project/import", {
                "name": "Invalid import", "roots": [{"path": str(root_a)}],
                "threads": ["missing-thread"], "idempotencyKey": "invalid-import",
            })
        with self.assertRaises(ValueError):
            await self.call(host, conn, "project/read", {
                "projectId": "not-created-by-invalid-import",
            })

        section = (await self.call(host, conn, "threadSection/create", {
            "name": "To edit", "appearance": {"icon": "dot"},
        })) ["section"]
        changed = (await self.call(host, conn, "threadSection/update", {
            "sectionId": section["id"], "name": "Edited", "appearance": {"color": "blue"},
        })) ["section"]
        self.assertEqual(changed["name"], "Edited")
        self.assertEqual(changed["appearance"], {"color": "blue"})
        await self.call(host, conn, "threadSection/delete", {"sectionId": section["id"]})
        self.assertNotIn(section["id"], [
            item["id"] for item in (await self.call(host, conn, "threadSection/list", {}))["data"]
        ])

    async def test_project_delete_resets_archived_and_active_threads(self):
        host = self.make_host()
        conn = Client()
        active, _ = await self.start_thread(host, conn, "active")
        archived, _ = await self.start_thread(host, conn, "archived")
        custom_root = host.profile.root / "project-root"
        custom_root.mkdir()
        project = (await self.call(host, conn, "project/create", {
            "name": "Temporary", "roots": [{"path": str(custom_root)}],
            "idempotencyKey": "delete-project",
        })) ["project"]
        for thread in (active, archived):
            meta = host.store.read(thread["id"])[0]
            meta["projectId"] = project["id"]
            host.store.save(meta)
        host.store.archive(archived["id"], True)
        await self.call(host, conn, "project/delete", {"projectId": project["id"]})
        expected = protocol.project_id(host.profile)
        self.assertEqual(host.store.read(active["id"])[0]["projectId"], expected)
        self.assertEqual(host.store.read(archived["id"])[0]["projectId"], expected)

    async def test_deleted_thread_cleanup_removes_all_library_rows(self):
        host = self.make_host()
        conn = Client()
        thread, _ = await self.start_thread(host, conn, "cleanup")
        section = (await self.call(host, conn, "threadSection/create", {"name": "Cleanup"}))[
            "section"
        ]
        await self.call(host, conn, "thread/section/move", {
            "threadId": thread["id"], "sectionId": section["id"],
        })
        await self.call(host, conn, "thread/metadata/update", {
            "threadId": thread["id"], "gitInfo": {"branch": "main"},
        })
        await self.call(host, conn, "thread/readState/update", {
            "threadId": thread["id"],
            "expectedRevision": library.read_state(host, host.store.read(thread["id"])[0])["revision"],
            "operation": {"type": "read"},
        })
        library.delete_thread(host, thread["id"])
        key = library._host_key(host)
        for table in (
            "agw_library_memberships", "agw_library_thread_metadata", "agw_library_read_state",
        ):
            self.assertEqual(
                host.store.db.execute(
                    f"SELECT count(*) FROM {table} WHERE host=? AND thread_id=?",
                    (key, thread["id"]),
                ).fetchone()[0],
                0,
            )

    async def test_all_twenty_seven_backend_profiles_use_shared_module_on_host_handle(self):
        kinds = (
            "opencode", "freehand", "kimi", "claude", "qoder", "codebuddy", "pi",
            "gemini", "antigravity", "droid", "copilot", "qwen", "kilo", "grok",
            "cursor", "amp", "auggie", "codex", "dsh", "cline", "zcode",
            "minimax", "junie", "goose", "vibe", "kiro", "devin",
        )
        self.assertEqual(set(kinds), {
            "opencode", "freehand", "kimi", "claude", "qoder", "codebuddy",
            "pi", "gemini", "antigravity", "droid", "copilot", "qwen", "kilo",
            "grok", "cursor", "amp", "auggie", "codex", "dsh", "cline",
            "zcode", "minimax", "junie", "goose", "vibe", "kiro", "devin",
        })
        for kind in kinds:
            with self.subTest(kind=kind):
                host = self.make_host(kind)
                client = Client()
                status = await host.handle(client, {
                    "id": 1, "method": "project/list", "params": {},
                })
                self.assertEqual(status, 0)
                response = client.messages[-1]
                self.assertNotIn("error", response)
                self.assertEqual(response["result"]["data"][0]["id"], protocol.project_id(host.profile))
                request_id = 10

                async def host_request(method, params=None):
                    nonlocal request_id
                    request_id += 1
                    before = len(client.messages)
                    code = await host.handle(client, {
                        "id": request_id, "method": method, "params": params or {},
                    })
                    reply = next(
                        item for item in client.messages[before:]
                        if item.get("id") == request_id
                    )
                    self.assertEqual(code, 0, (kind, method, reply))
                    self.assertNotIn("error", reply, (kind, method))
                    return reply["result"]

                started = await host_request("thread/start", {})
                thread = started["thread"]
                thread_id = thread["id"]
                turn_result = await host_request("turn/start", {
                    "threadId": thread_id,
                    "clientUserMessageId": f"cross-backend-{kind}",
                    "input": [{"type": "text", "text": "shared marker"}],
                })
                async with asyncio.timeout(3):
                    while host.active:
                        await asyncio.sleep(0.005)
                created_section = await host_request("threadSection/create", {
                    "name": f"Section {kind}",
                })
                custom_project = await host_request("project/create", {
                    "name": f"Project {kind}",
                    "roots": [{"path": str(host.profile.root)}],
                    "idempotencyKey": f"project-{kind}",
                })
                await host_request("thread/metadata/update", {
                    "threadId": thread_id, "projectId": custom_project["project"]["id"],
                })
                await host_request("thread/section/move", {
                    "threadId": thread_id,
                    "sectionId": created_section["section"]["id"],
                })
                listed_sections = await host_request("threadSection/list", {})
                self.assertIn(
                    created_section["section"]["id"],
                    [row["id"] for row in listed_sections["data"]],
                )
                project_threads = await host_request("thread/list", {
                    "projectId": custom_project["project"]["id"], "limit": 50,
                })
                self.assertIn(thread_id, [row["id"] for row in project_threads["data"]])
                section_threads = await host_request("thread/list", {
                    "sectionId": created_section["section"]["id"], "limit": 50,
                })
                self.assertIn(thread_id, [row["id"] for row in section_threads["data"]])
                metadata = await host_request("thread/metadata/update", {
                    "threadId": thread_id,
                    "gitInfo": {"branch": "parity"},
                    "daybreakEnabled": True,
                })
                self.assertEqual(metadata["thread"]["gitInfo"]["branch"], "parity")
                search = await host_request("thread/search", {
                    "searchTerm": "shared marker", "limit": 5,
                })
                self.assertIn(thread_id, [hit["thread"]["id"] for hit in search["data"]])
                thread_read = await host_request("thread/read", {"threadId": thread_id})
                self.assertIn("readState", thread_read)
                listed_threads = await host_request("thread/list", {"limit": 50})
                self.assertIn("readStates", listed_threads)
                self.assertIn(thread_id, listed_threads["readStates"])
                await host_request("thread/readState/update", {
                    "threadId": thread_id,
                    "expectedRevision": thread_read["readState"]["revision"],
                    "operation": {"type": "read"},
                })
                metadata_page = await host_request("thread/metadata/list", {
                    "threadId": thread_id, "turnId": turn_result["turn"]["id"],
                })
                self.assertIn("unavailableTurnIds", metadata_page)
                library.disconnect(host, client)


if __name__ == "__main__":
    unittest.main()
