import unittest
from datetime import date

from flex_fixture import IRA, TAXABLE, statement_xml

from ibkr_export.datasets import dataset, folders, statement_filename
from ibkr_export.statement import StatementError, parse_date, parse_statements

TO = date(2026, 12, 11)


class ParseTest(unittest.TestCase):
    def setUp(self):
        self.taxable, self.ira = parse_statements(statement_xml(TO))

    def test_statement_per_account(self):
        self.assertEqual((self.taxable.account, self.ira.account), (TAXABLE, IRA))
        self.assertEqual((self.taxable.from_date, self.taxable.to_date), (date(2026, 12, 7), TO))
        self.assertEqual(statement_filename(self.taxable), "ibkr.2026-12-07_2026-12-11.Daily-export.xml")

    def test_empty_sections_are_present_without_rows(self):
        self.assertIn("Trades", self.ira.sections)
        self.assertEqual(dataset("trades").days(self.ira), {})

    def test_trades_keep_executions_only_by_trade_date(self):
        days = dataset("trades").days(self.taxable)
        self.assertEqual(list(days), [date(2026, 12, 7), date(2026, 12, 8)])
        self.assertEqual([r["tradeID"] for rows in days.values() for r in rows], ["111", "112"])
        self.assertEqual(days[date(2026, 12, 7)][0]["tradePrice"], "190.5")

    def test_cash_transactions_skip_summaries(self):
        days = dataset("cash-transactions").days(self.taxable)
        self.assertEqual({d: [r["amount"] for r in rows] for d, rows in days.items()}, {date(2026, 12, 7): ["2.40"]})

    def test_realized_pnl_in_base_is_exact(self):
        days = dataset("realized-pnl").days(self.taxable)
        self.assertEqual(list(days), [date(2026, 12, 8)])
        (entry,) = days[date(2026, 12, 8)]
        self.assertEqual(entry["fifoPnlRealized"], "123.45")
        self.assertEqual(entry["fifoPnlRealizedInBase"], "135.795")
        self.assertNotIn("quantity", entry)

    def test_nav_has_a_file_per_day(self):
        days = dataset("nav").days(self.taxable)
        self.assertEqual(len(days), 5)
        self.assertEqual(days[TO][0]["total"], "2954")

    def test_snapshots_are_dated_by_the_statement_end(self):
        positions = dataset("positions").days(self.taxable)
        self.assertEqual(list(positions), [TO])
        self.assertEqual(len(positions[TO]), 1, "lot rows are left out")
        balances = dataset("cash-balances").days(self.taxable)
        self.assertEqual([r["currency"] for r in balances[TO]], ["BASE_SUMMARY", "EUR"])

    def test_rejects_other_documents(self):
        with self.assertRaisesRegex(StatementError, "FlexQueryResponse"):
            parse_statements(b"<FlexStatementResponse><Status>Fail</Status></FlexStatementResponse>")
        with self.assertRaisesRegex(StatementError, "Activity Flex Query"):
            parse_statements(b'<FlexQueryResponse type="TCF"><FlexStatements/></FlexQueryResponse>')
        with self.assertRaisesRegex(StatementError, "no FlexStatement"):
            parse_statements(b'<FlexQueryResponse type="AF"><FlexStatements count="0"/></FlexQueryResponse>')

    def test_folders_in_table_order(self):
        self.assertEqual(folders({"statements", "nav", "trades"}), ["trades", "nav", "statements"])


class DateTest(unittest.TestCase):
    def test_supported_formats(self):
        for value in ("20261210", "20261210;093001", "2026-12-10", "2026-12-10 09:30:01", "2026-12-10, 09:30:01"):
            self.assertEqual(parse_date(value), date(2026, 12, 10), value)

    def test_ambiguous_formats_explain_the_fix(self):
        for value in ("12/10/2026", "10/12/2026", ""):
            with self.assertRaisesRegex(StatementError, "Date Format"):
                parse_date(value)


if __name__ == "__main__":
    unittest.main()
