"""Runtime command contract. Tests never load the system LaunchAgent."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from agw import __main__ as cli


class CommandTests(unittest.TestCase):
    def test_one_launcher(self):
        self.assertFalse((cli.BASE / "agwctl").exists())
        result = subprocess.run(
            [cli.BASE / "agrctl", "--help"], text=True, capture_output=True, check=True
        )
        self.assertTrue(result.stdout.startswith("usage: agrctl "))

    def test_install_removes_only_owned_old_link(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            binary = root / ".local/bin"
            binary.mkdir(parents=True)
            old = binary / "agw"
            (root / "agrctl").touch()
            with patch.object(Path, "home", return_value=root), patch.object(cli, "BASE", root):
                old.symlink_to(root / "agwctl")
                cli.install_command()
                self.assertFalse(os.path.lexists(old))
                self.assertEqual((binary / "agrctl").resolve(), root / "agrctl")
                old.symlink_to(root / "foreign")
                cli.install_command()
                self.assertEqual(old.readlink(), root / "foreign")
