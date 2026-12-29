import sqlite3
import unittest
from types import SimpleNamespace

from agw import diagnostics, library
from agw.engine import Host


def record(number, created, updated, **extra):
    return dict(
        id=f"00000000-0000-0000-0000-{number:012d}",
        sessionId=f"00000000-0000-0000-0000-{number:012d}",
        projectId="project",
        preview="example",
        cwd="/example",
        model="model",
        modelProvider="provider",
        createdAt=created,
        updatedAt=updated,
        source="appServer",
        cliVersion="test",
        ephemeral=False,
        _effort="high",
        **extra,
    )


class ThreadListingTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            record(1, 1, 30),
            record(2, 3, 20),
            record(3, 2, 20, recencyAt=40, forkedFromId="parent"),
        ]
        self.host = Host.__new__(Host)
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE turns(id TEXT,thread TEXT,client TEXT,body TEXT)")
        self.addCleanup(db.close)
        self.host.store = SimpleNamespace(
            db=db,
            list=lambda archived=False: [] if archived else self.rows,
            read=lambda key: (
                next(row for row in self.rows if row["id"] == key),
                None,
                False,
            ),
        )
        self.host.active = {}
        self.host.failed = set()
        self.host.workspace = SimpleNamespace(cwd=lambda value, **_: value)
        self.host.profile = SimpleNamespace(key="test", root="/example")
        self.host.account = "test"

    def ids(self, **params):
        return [r["id"] for r in self.host.list_threads(params)["data"]]

    def test_legacy_projection_preserves_history(self):
        view = self.host.view(self.rows[0])
        self.assertEqual(view["recencyAt"], 30)
        self.assertEqual(view["reasoningEffort"], "high")
        for key in (
            "parentThreadId",
            "forkedFromId",
            "section",
            "sectionEnteredAt",
            "originator",
            "attachedToThreadId",
        ):
            self.assertIsNone(view[key])
        self.assertEqual(self.host.view(self.rows[2])["forkedFromId"], "parent")
        self.assertEqual(self.host.view(self.rows[2])["recencyAt"], 40)
        self.assertEqual(view["threadSource"], "user")
        self.assertNotIn("_effort", view)
        self.assertNotIn("recencyAt", self.rows[0])

    def test_mobile_indexes_and_scratch_project(self):
        m = self.rows[0]
        default = library._default_project_id(self.host)
        m.update(projectId=default, cwd="/Documents/Codex/2026-12-28/hi-2",
                 historyMode="paginated", preview="hi", name=None)
        before = m.copy()
        for rel in ("attachedToThreadId", "ancestorThreadId", "parentThreadId"):
            self.assertEqual(self.ids(**{rel: self.rows[1]["id"]}), [])
        self.assertEqual(self.ids(sourceKinds=["subAgent", "subAgentThreadSpawn"]), [])
        self.assertEqual(self.ids(sourceKinds=["appServer"], attachedToThreadId=None), self.ids())
        self.assertEqual(self.ids(projectId=None), [m["id"]])
        self.assertEqual(self.ids(projectId=default), [])
        self.assertEqual(self.host.view(m)["name"], "hi")
        self.assertIsNone(self.host.view(m)["projectId"])
        self.assertEqual(before, m)
        library.finish_start(self.host, {"projectId": default}, m)
        self.assertEqual(self.ids(projectId=default), [m["id"]])
        self.assertEqual(self.host.view(m)["projectId"], default)

    def test_fork_relations(self):
        a, b, c = self.rows
        b["parentThreadId"] = a["id"]
        c["parentThreadId"] = b["id"]
        self.assertEqual(self.ids(parentThreadId=a["id"]), [b["id"]])
        self.assertEqual(set(self.ids(ancestorThreadId=a["id"])), {b["id"], c["id"]})
        a["parentThreadId"] = c["id"]
        self.assertEqual(self.ids(ancestorThreadId=a["id"], parentThreadId=b["id"]), [c["id"]])

    def test_sort_and_bidirectional_pagination(self):
        ids = [r["id"] for r in self.rows]
        self.assertEqual(self.ids(), ids)
        self.assertEqual(self.ids(sortKey="created_at"), [ids[1], ids[2], ids[0]])
        self.assertEqual(self.ids(sortKey="recency_at"), [ids[2], ids[0], ids[1]])
        first = self.host.list_threads({"limit": 2, "sortKey": "updated_at"})
        second = self.host.list_threads(
            {"limit": 2, "sortKey": "updated_at", "cursor": first["nextCursor"]}
        )
        back = self.host.list_threads(
            {
                "limit": 2,
                "sortKey": "updated_at",
                "sortDirection": "asc",
                "cursor": second["backwardsCursor"],
            }
        )
        self.assertEqual([r["id"] for r in back["data"]], [ids[1], ids[0]])
        self.assertIsNone(second["nextCursor"])
        self.assertTrue(first["backwardsCursor"])

    def test_id_filters_and_isolation(self):
        ids = [r["id"] for r in self.rows]
        self.assertEqual(self.ids(includedThreadIds=[]), [])
        self.assertEqual(
            self.ids(includedThreadIds=ids, excludedThreadIds=[ids[1]]),
            [ids[0], ids[2]],
        )
        self.assertEqual(self.ids(excludedThreadIds=[]), ids)
        self.assertEqual(self.ids(cwd="/elsewhere"), [])
        self.assertEqual(self.ids(projectId="other"), [])
        self.assertEqual(self.ids(archived=True), [])
        self.assertEqual(self.ids(searchTerm="absent"), [])
        for params in (
            {"includedThreadIds": ids * 34},
            {"excludedThreadIds": ["invalid"]},
        ):
            with self.assertRaises(ValueError):
                self.ids(**params)

    def test_diagnostics_only_counts_and_fixed_flags(self):
        row = {}
        token = diagnostics.CURRENT.set(row)
        try:
            self.host.list_threads(
                {"cwd": "/private", "searchTerm": "private", "includedThreadIds": []}
            )
        finally:
            diagnostics.CURRENT.reset(token)
        self.assertEqual(
            row["threadList"],
            {
                "candidates": 3,
                "matched": 0,
                "returned": 0,
                "filters": ["cwd", "includedThreadIds", "searchTerm"],
            },
        )
        output = {}
        diagnostics.project_fields(row, output)
        self.assertEqual(output["threadList"], row["threadList"])
        diagnostics.project_fields(
            {
                "threadList": {
                    "candidates": 3,
                    "matched": 0,
                    "returned": 0,
                    "filters": ["/private"],
                }
            },
            output := {},
        )
        self.assertNotIn("/private", str(output))
        self.assertNotIn("threadList", output)

    def test_section_filter_and_unsectioned_sort(self):
        ids = [r["id"] for r in self.rows]
        self.rows[1]["section"] = {
            "id": "section",
            "name": "Example",
            "appearance": None,
        }
        library._db(self.host)
        key = library._host_key(self.host)
        self.host.store.db.execute(
            "INSERT INTO agw_library_sections(host,id,name,appearance,position,is_default) VALUES(?,?,?,?,0,0)",
            (key, "section", "Example", None),
        )
        self.host.store.db.execute(
            "INSERT INTO agw_library_memberships(host,thread_id,section_id,entered_at,position,manual_order) VALUES(?,?,?,?,?,1)",
            (key, ids[1], "section", 1, 20),
        )
        self.assertEqual(self.ids(sectionId=None), [ids[0], ids[2]])
        self.assertEqual(self.ids(sectionId="section"), [ids[1]])
        self.assertEqual(self.ids(sectionId="other"), [])
        self.assertEqual(self.ids(sortKey="section_position"), ids)
        self.assertEqual(
            self.ids(sortKey="section_position", sortDirection="asc"), ids[::-1]
        )

    def test_section_and_cursor_diagnostics_are_presence_only(self):
        row = {}
        token = diagnostics.CURRENT.set(row)
        try:
            self.host.list_threads({"sectionId": None, "cursor": None})
        finally:
            diagnostics.CURRENT.reset(token)
        self.assertEqual(row["threadList"]["filters"], ["cursor", "sectionId"])


if __name__ == "__main__":
    unittest.main()
