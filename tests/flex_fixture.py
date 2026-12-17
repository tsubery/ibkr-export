"""Synthetic Activity Flex statements shaped like IBKR's. Never commit a real one."""

from datetime import date, timedelta

TAXABLE = "U1111111"
IRA = "U2222222"


def ymd(d: date) -> str:
    return d.strftime("%Y%m%d")


def statement_xml(to_date: date, days: int = 5, sections: tuple[str, ...] | None = None) -> bytes:
    """Two accounts over `days` days ending `to_date`. Day 0 has a buy and a dividend, day 1 a
    closing sale with realized P&L in EUR, and every day has an equity summary."""
    start = to_date - timedelta(days=days - 1)
    d0, d1 = start, start + timedelta(days=1)
    parts = {
        "Trades": f"""<Trades>
      <Trade accountId="{TAXABLE}" currency="USD" fxRateToBase="1" assetCategory="STK" symbol="AAPL" description="APPLE INC" conid="265598" tradeID="111" transactionID="901" tradeDate="{ymd(d0)}" dateTime="{ymd(d0)};093001" quantity="10" tradePrice="190.5" ibCommission="-1" fifoPnlRealized="0" buySell="BUY" levelOfDetail="EXECUTION"/>
      <Trade accountId="{TAXABLE}" currency="EUR" fxRateToBase="1.1" assetCategory="STK" symbol="SAP" description="SAP SE" conid="14204" tradeID="112" transactionID="902" tradeDate="{ymd(d1)}" dateTime="{ymd(d1)};101500" quantity="-5" tradePrice="200" ibCommission="-1.25" fifoPnlRealized="123.45" buySell="SELL" levelOfDetail="EXECUTION"/>
      <Trade accountId="{TAXABLE}" currency="EUR" assetCategory="STK" symbol="SAP" tradeDate="" quantity="-5" fifoPnlRealized="123.45" levelOfDetail="SYMBOL_SUMMARY"/>
      <Order accountId="{TAXABLE}" symbol="SAP" tradeDate="{ymd(d1)}" levelOfDetail="ORDER"/>
    </Trades>""",
        "CashTransactions": f"""<CashTransactions>
      <CashTransaction accountId="{TAXABLE}" currency="USD" type="Dividends" amount="2.40" dateTime="{ymd(d0)}" reportDate="{ymd(d0)}" description="AAPL CASH DIVIDEND" transactionID="801" levelOfDetail="DETAIL"/>
      <CashTransaction accountId="{TAXABLE}" currency="USD" type="Dividends" amount="2.40" levelOfDetail="SUMMARY"/>
    </CashTransactions>""",
        "OpenPositions": f"""<OpenPositions>
      <OpenPosition accountId="{TAXABLE}" currency="USD" assetCategory="STK" symbol="AAPL" conid="265598" reportDate="{ymd(to_date)}" position="10" markPrice="195" positionValue="1950" fifoPnlUnrealized="45" levelOfDetail="SUMMARY"/>
      <OpenPosition accountId="{TAXABLE}" currency="USD" assetCategory="STK" symbol="AAPL" conid="265598" reportDate="{ymd(to_date)}" position="10" levelOfDetail="LOT"/>
    </OpenPositions>""",
        "EquitySummaryInBase": "<EquitySummaryInBase>\n" + "".join(
            f'      <EquitySummaryByReportDateInBase accountId="{TAXABLE}" currency="USD" '
            f'reportDate="{ymd(start + timedelta(days=i))}" cash="{1000 + i}" stock="1950" total="{2950 + i}"/>\n'
            for i in range(days)) + "    </EquitySummaryInBase>",
        "CashReport": f"""<CashReport>
      <CashReportCurrency accountId="{TAXABLE}" currency="BASE_SUMMARY" fromDate="{ymd(start)}" toDate="{ymd(to_date)}" startingCash="900" endingCash="1004"/>
      <CashReportCurrency accountId="{TAXABLE}" currency="EUR" fromDate="{ymd(start)}" toDate="{ymd(to_date)}" startingCash="0" endingCash="997.5"/>
    </CashReport>""",
    }
    chosen = parts if sections is None else {k: v for k, v in parts.items() if k in sections}
    body = "\n    ".join(chosen.values())
    empty = "".join(f"<{k} />" for k in chosen)
    return f"""<FlexQueryResponse queryName="Daily export" type="AF">
<FlexStatements count="2">
  <FlexStatement accountId="{TAXABLE}" fromDate="{ymd(start)}" toDate="{ymd(to_date)}" period="LastNCalendarDays" whenGenerated="{ymd(to_date)};235959">
    <AccountInformation accountId="{TAXABLE}" currency="USD" accountType="Individual"/>
    {body}
  </FlexStatement>
  <FlexStatement accountId="{IRA}" fromDate="{ymd(start)}" toDate="{ymd(to_date)}" period="LastNCalendarDays" whenGenerated="{ymd(to_date)};235959">
    {empty}
  </FlexStatement>
</FlexStatements>
</FlexQueryResponse>
""".encode()
