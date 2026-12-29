import tempfile
import unittest
from pathlib import Path
from distribution import activate


class DistributionTests(unittest.TestCase):
    def test_rollback_on_failed_start(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            current, stage = base / "runtime", base / "stage"
            current.mkdir()
            (current / "managed-v2").touch()
            stage.mkdir()
            (stage / "managed-v2").touch()
            (stage / "new").touch()
            def start():
                if (current / "new").exists():
                    raise RuntimeError("Failed readiness")
            with self.assertRaises(RuntimeError):
                activate(current, stage, start)
            self.assertTrue((current / "managed-v2").exists())
            self.assertFalse((current / "new").exists())

    def test_unmanaged_directory_is_never_replaced(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            (base / "runtime").mkdir()
            (base / "stage").mkdir()
            (base / "stage/managed-v2").touch()
            with self.assertRaises(ValueError):
                activate(base / "runtime", base / "stage", lambda: None)
