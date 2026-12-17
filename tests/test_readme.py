import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

from ibkr_export.cli import DEFAULT_PREFIX
from ibkr_export.datasets import DATASETS, EXTRA_SELECTIONS, folders
from ibkr_export.sinks import DEFAULT_HOMEFOLDER_BASE, setup_link

README = Path(__file__).resolve().parent.parent / "README.md"


class ReadmeTest(unittest.TestCase):
    def test_readme_matches_default_homefolder_link_command(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("HOMEFOLDER_")}
        output = subprocess.check_output(
            [sys.executable, "-m", "ibkr_export", "homefolder-link"], env=env, text=True
        )
        readme = README.read_text(encoding="utf-8")
        links = re.findall(r"\((https://homefolder\.ai/dashboard/permissions/request\?[^)]+)\)", readme)
        self.assertEqual(links, output.splitlines(), "regenerate the README link with ibkr-export homefolder-link")
        self.assertEqual(len(links), 1)

    def test_setup_link_covers_every_folder(self):
        everything = {ds.name for ds in DATASETS} | set(EXTRA_SELECTIONS)
        expected = setup_link(DEFAULT_HOMEFOLDER_BASE, DEFAULT_PREFIX, folders(everything))
        links = re.findall(r"\((https://homefolder\.ai/dashboard/permissions/request\?[^)]+)\)", README.read_text())
        self.assertEqual(links, [expected], "regenerate it with: ibkr-export homefolder-link")

    def test_every_dataset_is_documented(self):
        text = README.read_text()
        for name in [ds.name for ds in DATASETS] + list(EXTRA_SELECTIONS):
            self.assertIn(f"| `{name}` |", text)


if __name__ == "__main__":
    unittest.main()
