import shutil
import subprocess
import unittest
from pathlib import Path


class GmailQuotaTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "requires Node")
    def test_gmail_budget(self):
        subprocess.run(["node", "--test", str(Path(__file__).with_name("pi_gmail.test.mjs"))],
                       check=True, timeout=25)
