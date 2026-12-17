"""Parses a Flex Query response (Activity statement XML) into rows per section."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date

Row = dict[str, str]


class StatementError(Exception):
    pass


@dataclass
class Statement:
    account: str
    from_date: date
    to_date: date
    query_name: str = ""
    # Section element names present in the statement, e.g. "Trades", even when empty.
    sections: set[str] = field(default_factory=set)
    # Row element name -> rows in statement order, e.g. "Trade" -> [...].
    rows: dict[str, list[Row]] = field(default_factory=dict)

    def rows_of(self, tag: str) -> list[Row]:
        return self.rows.get(tag, [])


def parse_statements(xml: bytes) -> list[Statement]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise StatementError(f"not a Flex statement: {e}") from None
    if root.tag != "FlexQueryResponse":
        raise StatementError(f"expected <FlexQueryResponse>, got <{root.tag}>")
    if root.get("type") not in (None, "AF"):
        raise StatementError(f"expected an Activity Flex Query (type AF), got type {root.get('type')!r}; "
                             "Trade Confirmation queries are not supported")
    statements = [_statement(el) for el in root.iter("FlexStatement")]
    if not statements:
        raise StatementError("the response contains no FlexStatement")
    for statement in statements:
        statement.query_name = root.get("queryName", "")
    return statements


def _statement(el: ET.Element) -> Statement:
    account = el.get("accountId", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", account):
        raise StatementError(f"FlexStatement has an unusable accountId {account!r}")
    statement = Statement(account, parse_date(el.get("fromDate", "")), parse_date(el.get("toDate", "")))
    for section in el:
        statement.sections.add(section.tag)
        children = list(section)
        # Single-row sections such as ChangeInNAV are one element with attributes and no children.
        for row in children or ([section] if section.attrib else []):
            statement.rows.setdefault(row.tag, []).append(dict(row.attrib))
    return statement


def parse_date(value: str) -> date:
    """A Flex date or date-time. Only yyyyMMdd (IBKR's default) and yyyy-MM-dd are unambiguous."""
    day = re.split(r"[;, T]", value.strip(), maxsplit=1)[0]
    if re.fullmatch(r"\d{8}", day):
        return date(int(day[:4]), int(day[4:6]), int(day[6:]))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return date.fromisoformat(day)
    raise StatementError(f"unsupported date {value!r}: set the Flex query's Date Format to yyyyMMdd "
                         "or yyyy-MM-dd (Edit query -> Delivery Configuration)")
