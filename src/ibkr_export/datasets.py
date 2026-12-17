"""What gets exported from a statement: which rows, and which day each row belongs to."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from .statement import Row, Statement, StatementError, parse_date

FILE_PREFIX = "ibkr."
STATEMENTS = "statements"


@dataclass(frozen=True)
class Dataset:
    name: str
    # The Flex query section this dataset needs; its absence is reported, not treated as "no data".
    section: str
    description: str
    days: Callable[[Statement], dict[date, list[Row]]]
    # Dated by the statement's end rather than by an event, and never sealed: a later
    # statement ending on the same day replaces it.
    snapshot: bool = False


def _by_day(rows: list[Row], date_of: Callable[[Row], str], what: str) -> dict[date, list[Row]]:
    days: dict[date, list[Row]] = {}
    for row in rows:
        value = date_of(row)
        if not value:
            raise StatementError(f"a {what} row has no date; include its date fields in the Flex query")
        days.setdefault(parse_date(value), []).append(row)
    return dict(sorted(days.items()))


def _detail(rows: list[Row], *levels: str) -> list[Row]:
    """Rows at the given level of detail. Queries can add summary and lot rows under the same tag."""
    return [r for r in rows if r.get("levelOfDetail", "").upper() in ("", *levels)]


def trades(s: Statement) -> dict[date, list[Row]]:
    return _by_day(_detail(s.rows_of("Trade"), "EXECUTION"),
                   lambda r: r.get("tradeDate") or r.get("dateTime", ""), "Trade")


def cash_transactions(s: Statement) -> dict[date, list[Row]]:
    return _by_day(_detail(s.rows_of("CashTransaction"), "DETAIL"),
                   lambda r: r.get("dateTime") or r.get("reportDate", ""), "CashTransaction")


def positions(s: Statement) -> dict[date, list[Row]]:
    to_date = s.to_date.isoformat()
    return _by_day(_detail(s.rows_of("OpenPosition"), "SUMMARY"),
                   lambda r: r.get("reportDate") or to_date, "OpenPosition")


def nav(s: Statement) -> dict[date, list[Row]]:
    return _by_day(s.rows_of("EquitySummaryByReportDateInBase"), lambda r: r.get("reportDate", ""),
                   "EquitySummaryByReportDateInBase")


def cash_balances(s: Statement) -> dict[date, list[Row]]:
    to_date = s.to_date.isoformat()
    return _by_day(s.rows_of("CashReportCurrency"), lambda r: r.get("toDate") or to_date, "CashReportCurrency")


REALIZED_FIELDS = ("accountId", "tradeDate", "symbol", "description", "conid", "assetCategory", "currency",
                   "fxRateToBase", "fifoPnlRealized", "tradeID", "transactionID")


def realized_pnl(s: Statement) -> dict[date, list[Row]]:
    """Closing executions with their FIFO realized P&L, in trade currency and in base currency.

    Amounts stay decimal strings: the base amount is computed with Decimal, never float.
    """
    days: dict[date, list[Row]] = {}
    for day, rows in trades(s).items():
        for row in rows:
            realized = _decimal(row.get("fifoPnlRealized") or "0", "fifoPnlRealized")
            if realized == 0:
                continue
            entry = {k: row[k] for k in REALIZED_FIELDS if k in row}
            rate = _decimal(row.get("fxRateToBase") or "1", "fxRateToBase")
            entry["fifoPnlRealizedInBase"] = str(realized * rate)
            days.setdefault(day, []).append(entry)
    return days


def _decimal(value: str, name: str) -> Decimal:
    try:
        return Decimal(value.replace(",", ""))
    except InvalidOperation:
        raise StatementError(f"{name} is not a number: {value!r}") from None


DATASETS = [
    Dataset("trades", "Trades", "executions, one file per trade date", trades),
    Dataset("cash-transactions", "CashTransactions",
            "dividends, interest, fees, withholding, deposits and withdrawals", cash_transactions),
    Dataset("realized-pnl", "Trades", "FIFO realized P&L of closing executions, per trade date", realized_pnl),
    Dataset("nav", "EquitySummaryInBase", "net asset value and cash in base currency, one file per day", nav),
    Dataset("positions", "OpenPositions", "open positions at the end of the statement period", positions,
            snapshot=True),
    Dataset("cash-balances", "CashReport", "cash per currency at the end of the statement period",
            cash_balances, snapshot=True),
]
EXTRA_SELECTIONS = {STATEMENTS: "the Flex statement XML as IBKR returned it, one file per request"}
_BY_NAME = {ds.name: ds for ds in DATASETS}


def dataset(name: str) -> Dataset:
    return _BY_NAME[name]


def folders(selection: set[str]) -> list[str]:
    """Folder names for a selection, in table order so setup links are stable."""
    names = [ds.name for ds in DATASETS] + list(EXTRA_SELECTIONS)
    return [name for name in names if name in selection]


def day_filename(day: date, account: str) -> str:
    return f"{FILE_PREFIX}{day.isoformat()}.{account}.json"


def statement_filename(s: Statement) -> str:
    label = re.sub(r"[^A-Za-z0-9_-]+", "-", s.query_name).strip("-") or "statement"
    return f"{FILE_PREFIX}{s.from_date.isoformat()}_{s.to_date.isoformat()}.{label}.xml"
