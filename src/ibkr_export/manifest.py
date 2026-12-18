"""The export manifest and content schemas: every kind of file ibkr-export writes, for readers that don't run code.

`schemas/` holds them as committed JSON, written by tools/generate_schemas.py; tests fail when
they differ from this module. `ibkr-export datasets --json` prints the manifest. The manifest
format is described by schemas/manifest.schema.json, which is the same in every exporter.

Day files hold IBKR's rows untouched: attribute names as in the Flex XML, every value a string
(amounts are decimal strings, never floats). Which attributes appear depends on the fields
selected in the Flex query, so the schemas name the ones this exporter relies on or derives and
allow any other string attribute.
"""

from __future__ import annotations

import re
from typing import Any

from .datasets import DATASETS, FILE_PREFIX, STATEMENTS, Dataset

MANIFEST_VERSION = 1
SOURCE = FILE_PREFIX.rstrip(".")
DEFAULT_HOMEFOLDER_PREFIX = "finance/brokerage"
DIALECT = "https://json-schema.org/draft/2020-12/schema"

_SRC = re.escape(SOURCE)
_DAY = r"\d{4}-\d{2}-\d{2}"
DAY_REGEX = rf"^{_SRC}\.{_DAY}\.[A-Za-z0-9_-]+\.json$"
STATEMENT_REGEX = rf"^{_SRC}\.{_DAY}_{_DAY}\.[A-Za-z0-9_-]+\.xml$"

FINAL_WHEN_SETTLED = "when_settled"
FINAL_NEVER = "never"

_DATE = "date as IBKR formats it: yyyyMMdd or yyyy-MM-dd, per the query's Date Format"
_AMOUNT = "decimal string, as IBKR wrote it"
COMMON_FIELDS = {
    "accountId": "IBKR account number, e.g. U1234567; also the last part of the file name",
    "currency": "ISO currency of the row's amounts",
    "levelOfDetail": "IBKR's row level; only the level named in the dataset is exported",
}
# Fields per dataset: the ones the exporter reads (dates, filters, P&L inputs) and a few that
# make the rows readable. Everything else the query selects is passed through as a string.
FIELDS: dict[str, dict[str, str]] = {
    "trades": {
        "tradeDate": f"trade {_DATE}; decides the file's day",
        "dateTime": "execution time, yyyyMMdd;HHmmss; the day when tradeDate is absent",
        "symbol": "ticker", "description": "instrument name", "conid": "IBKR contract id",
        "assetCategory": "STK, OPT, FUT, CASH, BOND, ...", "buySell": "BUY or SELL",
        "quantity": _AMOUNT, "tradePrice": _AMOUNT, "ibCommission": _AMOUNT,
        "fxRateToBase": f"{_AMOUNT}; trade currency to base currency",
        "fifoPnlRealized": f"{_AMOUNT}; FIFO realized P&L in trade currency, 0 for opening trades",
        "tradeID": "IBKR trade id", "transactionID": "IBKR transaction id",
    },
    "cash-transactions": {
        "dateTime": f"{_DATE}, optionally ;HHmmss; decides the file's day",
        "reportDate": f"{_DATE}; the day when dateTime is absent",
        "type": "Dividends, Withholding Tax, Broker Interest Received, Deposits/Withdrawals, ...",
        "amount": _AMOUNT, "description": "IBKR's description", "transactionID": "IBKR transaction id",
    },
    "nav": {
        "reportDate": f"{_DATE}; decides the file's day",
        "cash": _AMOUNT, "stock": _AMOUNT, "total": f"{_AMOUNT}; net asset value in base currency",
    },
    "positions": {
        "reportDate": f"{_DATE}; the statement's end when absent",
        "symbol": "ticker", "conid": "IBKR contract id", "assetCategory": "STK, OPT, FUT, ...",
        "position": _AMOUNT, "markPrice": _AMOUNT, "positionValue": _AMOUNT, "fifoPnlUnrealized": _AMOUNT,
    },
    "cash-balances": {
        "fromDate": _DATE, "toDate": f"{_DATE}; decides the file's day (the statement's end when absent)",
        "startingCash": _AMOUNT, "endingCash": _AMOUNT,
    },
}
REALIZED_PNL_FIELDS = {
    "accountId": COMMON_FIELDS["accountId"], "tradeDate": f"trade {_DATE}", "symbol": "ticker",
    "description": "instrument name", "conid": "IBKR contract id", "assetCategory": "STK, OPT, FUT, ...",
    "currency": "trade currency", "fxRateToBase": f"{_AMOUNT}; trade currency to base currency",
    "fifoPnlRealized": f"{_AMOUNT}; FIFO realized P&L in trade currency, never 0 here",
    "fifoPnlRealizedInBase": "decimal string computed with Decimal: fifoPnlRealized x fxRateToBase",
    "tradeID": "IBKR trade id", "transactionID": "IBKR transaction id",
}


def _strings(fields: dict[str, str]) -> dict[str, Any]:
    return {name: {"type": "string", "description": desc} for name, desc in fields.items()}


def content_schema(ds: Dataset) -> dict[str, Any]:
    if ds.name == "realized-pnl":
        row = {"type": "object", "properties": _strings(REALIZED_PNL_FIELDS),
               "required": ["accountId", "fifoPnlRealized", "fifoPnlRealizedInBase"],
               "additionalProperties": False}
    else:
        assert ds.name in FIELDS, f"{ds.name}: add its fields to manifest.FIELDS"
        row = {"type": "object", "properties": _strings({**COMMON_FIELDS, **FIELDS[ds.name]}),
               "required": ["accountId"], "additionalProperties": {"type": "string"}}
    return {
        "$schema": DIALECT,
        "title": f"ibkr-export {ds.name}",
        "description": f"{ds.description}. The rows of one account and day, in statement order. "
                       f"From the Flex query section {ds.section}.",
        "type": "array",
        "minItems": 1,
        "items": row,
    }


def _entry(**fields: Any) -> dict[str, Any]:
    entry = {"id": fields["id"], "selection": fields["id"], "folder": fields["id"], "direction": "output",
             **{k: fields[k] for k in ("kind", "description", "media_type", "filename_pattern", "filename_regex",
                                       "example_filename", "final", "schema")}}
    assert re.fullmatch(entry["filename_regex"], entry["example_filename"]), entry["id"]
    return entry


def manifest() -> dict[str, Any]:
    entries = [
        _entry(id=ds.name, kind="snapshot" if ds.snapshot else "daily", description=ds.description,
               media_type="application/json",
               filename_pattern="{source}.{date:YYYY-MM-DD}.{account}.json", filename_regex=DAY_REGEX,
               example_filename=f"{FILE_PREFIX}2026-12-10.U1234567.json",
               final=FINAL_NEVER if ds.snapshot else FINAL_WHEN_SETTLED, schema=f"{ds.name}.schema.json")
        for ds in DATASETS
    ]
    entries.append(_entry(
        id=STATEMENTS, kind="original", description="The Flex statement XML as IBKR returned it, one file per "
        "request, named by its period and the query name; it holds every account in the query",
        media_type="application/xml", filename_pattern="{source}.{from:YYYY-MM-DD}_{to:YYYY-MM-DD}.{query}.xml",
        filename_regex=STATEMENT_REGEX, example_filename=f"{FILE_PREFIX}2026-12-04_2026-12-10.Daily-export.xml",
        final=FINAL_NEVER, schema=None))
    return {
        "manifest_version": MANIFEST_VERSION,
        "exporter": "ibkr-export",
        "source": SOURCE,
        "description": "Interactive Brokers Activity Flex statements, split into one JSON file per dataset, day "
                       "and account. Rows keep IBKR's attribute names and string values.",
        "homefolder": {"default_prefix": DEFAULT_HOMEFOLDER_PREFIX, "folder_template": "{prefix}/{folder}"},
        "local": {"folder_template": "{out}/{folder}"},
        "final_values": {
            FINAL_NEVER: "always provisional; a later statement replaces it",
            FINAL_WHEN_SETTLED: "final once the day is --seal-after-days old and before the statement's end "
                                "(sync only)",
        },
        "datasets": entries,
    }


def schema_files() -> dict[str, Any]:
    """Every generated file under schemas/, by name (manifest.schema.json is shared and hand-written)."""
    files: dict[str, Any] = {"datasets.json": manifest()}
    for ds in DATASETS:
        files[f"{ds.name}.schema.json"] = content_schema(ds)
    return files
