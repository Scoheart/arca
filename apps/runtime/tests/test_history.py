import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from agw.history import History, MAX_ROWS, RETENTION_MS


NOW = 1_800_000_000_000


def row(n, stamp=NOW, **fields):
    return dict(
        atMs=stamp,
        eventRef=f"{n:016x}",
        agent="freehand",
        event="worker/completed",
        **fields,
    )


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.history = History(self.home)

    def test_private_file_order_update_and_filters(self):
        trace, flow, selection = "a" * 16, "b" * 16, "c" * 16
        first = row(1, trace=trace, flow=flow, selectionRef=selection)
        second = row(2, trace=trace, flow=flow)
        third = row(3, NOW - 1, trace="d" * 16)
        self.assertEqual(self.history.query(now=NOW), [])
        self.assertFalse(self.history.path.exists())
        self.history.append([first, second, third], NOW)
        self.assertEqual(stat.S_IMODE(self.history.path.stat().st_mode), 0o600)
        updated = {**first, "durationMs": 42}
        self.history.append([updated], NOW)
        self.assertEqual(self.history.query(now=NOW), [third, updated, second])
        self.assertEqual(self.history.query(now=NOW, limit=1), [second])
        self.assertEqual(self.history.query(now=NOW, before=NOW), [third])
        self.assertEqual(self.history.query(now=NOW, since=NOW), [updated, second])
        self.assertEqual(self.history.query(now=NOW, agent="other"), [])
        self.assertEqual(
            self.history.query(now=NOW, trace=trace, flow=flow), [updated, second]
        )
        self.assertEqual(self.history.query(now=NOW, selectionRef=selection), [updated])
        self.assertEqual(self.history.query(now=NOW, agent="x' OR 1=1 --"), [])

    def test_retention_on_empty_append_and_future_rows(self):
        old = row(1, NOW - RETENTION_MS)
        fresh = row(2, NOW)
        self.history.append([old, fresh, row(3, NOW + 1001)], NOW)
        self.assertEqual(self.history.query(now=NOW), [old, fresh])
        self.history.append([], NOW + 1)
        self.assertEqual(self.history.query(now=NOW + 1), [fresh])
        with sqlite3.connect(self.history.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone()[0], 1)

    def test_row_cap_keeps_latest_and_original_ties(self):
        rows = [row(i) for i in range(MAX_ROWS + 2)]
        self.history.append(rows, NOW)
        found = self.history.query(now=NOW, limit=MAX_ROWS + 10)
        self.assertEqual(len(found), MAX_ROWS)
        self.assertEqual(found[0], rows[2])
        self.assertEqual(found[-1], rows[-1])

    def test_rejects_invalid_input_and_unsafe_files(self):
        for bad in (
            {"atMs": NOW},
            {**row(1), "eventRef": "../bad"},
            {**row(1), "trace": "not-a-ref"},
        ):
            with self.assertRaises(ValueError):
                self.history.append([bad], NOW)
        for args in (
            {"limit": -1},
            {"trace": "' OR 1=1"},
            {"flow": "x"},
            {"selectionRef": "x"},
            {"before": True},
        ):
            with self.assertRaises(ValueError):
                self.history.query(now=NOW, **args)
        victim = self.home / "victim"
        victim.write_text("unchanged")
        victim.chmod(0o600)
        self.history.path.symlink_to(victim)
        with self.assertRaises(OSError):
            self.history.append([row(1)], NOW)
        with self.assertRaises(OSError):
            self.history.query(now=NOW)
        self.assertEqual(victim.read_text(), "unchanged")
        self.history.path.unlink()
        os.link(victim, self.history.path)
        with self.assertRaises(OSError):
            self.history.append([row(1)], NOW)
        self.history.path.unlink()
        self.history.path.write_text("not a database")
        self.history.path.chmod(0o644)
        with self.assertRaises(OSError):
            self.history.append([row(1)], NOW)
        self.history.path.chmod(0o600)
        with self.assertRaises(sqlite3.DatabaseError):
            self.history.append([row(1)], NOW)

    def test_locked_database_fails_boundedly_and_rolls_back(self):
        self.history.append([row(1)], NOW)
        with sqlite3.connect(self.history.path) as lock:
            lock.execute("BEGIN EXCLUSIVE")
            with self.assertRaises(sqlite3.OperationalError):
                self.history.append([row(2)], NOW)
            with self.assertRaises(sqlite3.OperationalError):
                self.history.query(now=NOW)
        self.assertEqual(self.history.query(now=NOW), [row(1)])


if __name__ == "__main__":
    unittest.main()
