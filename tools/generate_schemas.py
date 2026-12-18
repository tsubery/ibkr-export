"""Writes schemas/ from the code: the manifest and a JSON Schema (draft 2020-12) per JSON file kind.

    PYTHONPATH=src python3 tools/generate_schemas.py          # rewrite schemas/
    PYTHONPATH=src python3 tools/generate_schemas.py --check  # exit 1 if schemas/ is stale

The definitions live in src/ibkr_export/manifest.py (`schema_files()`); schemas/manifest.schema.json
is shared by every exporter and not generated.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

from ibkr_export.manifest import schema_files

log = logging.getLogger("generate_schemas")

OUT = Path(__file__).resolve().parent.parent / "schemas"
SHARED = {"manifest.schema.json"}


def files() -> dict[str, Any]:
    return schema_files()


def render(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def stale(files: dict[str, Any]) -> list[str]:
    """Names under schemas/ that differ from `files`, are missing, or are left over."""
    present = {p.name for p in OUT.glob("*.json")} - SHARED
    problems = [n for n, v in files.items() if not (OUT / n).exists() or (OUT / n).read_text() != render(v)]
    return sorted(problems + list(present - set(files)))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--check", action="store_true", help="report stale files instead of writing")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(message)s")
    files = schema_files()
    assert "datasets.json" in files and not SHARED & set(files), sorted(files)
    if args.check:
        problems = stale(files)
        for name in problems:
            log.error("schemas/%s is stale; run tools/generate_schemas.py", name)
        return 1 if problems else 0
    OUT.mkdir(exist_ok=True)
    for name in set(stale(files)) - set(files):
        log.info("removing schemas/%s", name)
        (OUT / name).unlink()
    for name, value in sorted(files.items()):
        (OUT / name).write_text(render(value))
        log.debug("wrote schemas/%s", name)
    log.info("wrote %d files to schemas/", len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
