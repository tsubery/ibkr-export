"""schemas/ matches the code, and what a run writes matches schemas/."""

import importlib.util
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from schema_check import check_docs, check_manifest, check_written, local_files
from test_end_to_end import PREFIX, EndToEndCase

from ibkr_export.datasets import DATASETS, folders
from ibkr_export.manifest import manifest

ROOT = Path(__file__).resolve().parent.parent
# Whole environment kept: Windows needs SYSTEMROOT to start Python.
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}


def load_generator():
    spec = importlib.util.spec_from_file_location("generate_schemas", ROOT / "tools" / "generate_schemas.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ManifestTest(unittest.TestCase):
    def test_committed_manifest_matches_the_code(self):
        check_manifest(self, manifest())

    def test_committed_schemas_are_up_to_date(self):
        generator = load_generator()
        self.assertEqual([], generator.stale(generator.files()),
                         "stale files in schemas/; run: PYTHONPATH=src python3 tools/generate_schemas.py")

    def test_datasets_json_prints_the_manifest(self):
        result = subprocess.run([sys.executable, "-m", "ibkr_export", "datasets", "--json"],
                                capture_output=True, text=True, env=ENV, cwd=ROOT)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(manifest(), json.loads(result.stdout))

    def test_every_selection_has_an_entry(self):
        everything = folders({ds.name for ds in DATASETS} | {"statements"})
        self.assertEqual(set(everything), {e["selection"] for e in manifest()["datasets"]})


class WrittenFilesTest(EndToEndCase):
    def test_local_and_homefolder_output_match_the_manifest_and_schemas(self):
        code, output = self.run_cli("--quiet")
        self.assertEqual(code, 0, output)
        local = check_written(self, local_files(self.out))
        remote = check_written(self, self.server.docs, prefix=PREFIX)
        self.assertEqual(local, remote)
        self.assertEqual({e["id"] for e in manifest()["datasets"]}, local, "the fixture covers every dataset")



class DocsTest(unittest.TestCase):
    def test_readme_and_llms_txt_follow_the_shared_layout(self):
        check_docs(self)


if __name__ == "__main__":
    unittest.main()
