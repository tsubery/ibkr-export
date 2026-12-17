"""Splits Flex statements into day files and writes them to every sink."""

from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import date

from .datasets import DATASETS, STATEMENTS, Dataset, day_filename, statement_filename
from .statement import Statement

log = logging.getLogger(__name__)


class SinkError(Exception):
    pass


class Exporter:
    def __init__(self, sinks: list, *, today: date, seal_after_days: int | None = None, verbose: bool = False):
        self.sinks = sinks
        self.today = today
        self.seal_after_days = seal_after_days
        self.verbose = verbose
        self.counts: Counter[str] = Counter()
        self.files_written = 0

    def export(self, xml: bytes, statements: list[Statement], selection: set[str]) -> set[str]:
        """Writes the selected datasets; returns those the Flex query has no section for."""
        missing: set[str] = set()
        if STATEMENTS in selection:
            self._write(STATEMENTS, statement_filename(statements[0]), xml, "application/xml", final=False)
        for statement in statements:
            for ds in DATASETS:
                if ds.name not in selection:
                    continue
                if ds.section not in statement.sections:
                    missing.add(ds.name)
                    continue
                for day, rows in ds.days(statement).items():
                    data = json.dumps(rows, indent=2, ensure_ascii=False).encode() + b"\n"
                    self._write(ds.name, day_filename(day, statement.account), data, "application/json",
                                final=self.sealed(ds, statement, day))
        return missing

    def sealed(self, ds: Dataset, statement: Statement, day: date) -> bool:
        """A day is final once it is old enough and the statement reaches past it, so IBKR had
        the chance to settle and correct it. Snapshots are replaced by later statements instead."""
        if self.seal_after_days is None or ds.snapshot:
            return False
        return day < statement.to_date and (self.today - day).days >= self.seal_after_days

    def _write(self, folder: str, filename: str, data: bytes, content_type: str, final: bool) -> None:
        for sink in self.sinks:
            try:
                status = sink.put(folder, filename, data, content_type, final=final)
            except (SystemExit, AssertionError):
                raise
            except Exception as e:
                log.debug("writing %s/%s to %s failed", folder, filename, sink, exc_info=True)
                # Filenames name a day and an account, and the Homefolder origin names the owner:
                # only verbose output may reveal them.
                if self.verbose:
                    raise SinkError(f"{folder}/{filename} to {sink}: {e}") from e
                raise SinkError(f"a file in {folder} to {type(sink).__name__}: {type(e).__name__}") from e
            self.counts[status] += 1
            if self.verbose:
                log.info("%s/%s -> %s: %s%s", folder, filename, sink, status, " (final)" if final else "")
        self.files_written += 1
