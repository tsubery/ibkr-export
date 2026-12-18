# ibkr-export

[![CI](https://github.com/tsubery/ibkr-export/actions/workflows/ci.yml/badge.svg)](https://github.com/tsubery/ibkr-export/actions/workflows/ci.yml)

**Keep your Interactive Brokers history as plain files you own, updated every day.**

> [!IMPORTANT]
> Interactive Brokers and IBKR are trademarks of Interactive Brokers LLC. This project is an independent,
> open-source tool and is not affiliated with, endorsed by, or sponsored by Interactive Brokers.

ibkr-export fetches an Activity Flex statement through IBKR's Flex Web Service and splits it into one JSON file per dataset, day and account:

| Dataset | What | One file per |
| --- | --- | --- |
| `trades` | Executions | trade date |
| `cash-transactions` | Dividends, interest, fees, withholding, deposits and withdrawals | day |
| `realized-pnl` | FIFO realized P&L of each closing execution, in trade and base currency | trade date |
| `nav` | Net asset value and cash in base currency | day |
| `positions` | Open positions | statement end |
| `cash-balances` | Cash per currency | statement end |
| `statements` | The statement XML exactly as IBKR returned it | request |

Write them wherever you want:

- **A local folder:** plain files, safe to run again: identical files aren't rewritten.
- **[Homefolder](https://homefolder.ai):** a personal data store where the apps and AI assistants
  you choose can read your portfolio, each with its own scoped token. One link sets it up.

Both at once works too. It signs in with a read-only Flex token, not your password, so it can't trade,
move money or break when IBKR changes its website login.

- **Zero dependencies:** Python 3.10+ standard library only.
- **Exact:** amounts stay the decimal strings IBKR sent. The only computed field, realized P&L in base
  currency, uses `Decimal`.
- **Private logs:** outside a terminal it logs only totals, so CI logs never name an account, day or
  symbol. Neither token is ever logged.

## Quick start

```sh
pip install git+https://github.com/tsubery/ibkr-export
export IBKR_FLEX_TOKEN=...      # see Setup: Flex Web Service token
export IBKR_FLEX_QUERY_ID=...   # see Setup: Activity Flex Query
ibkr-export sync --out ~/ibkr
```

## Setup

### 1. Create an Activity Flex Query

In Client Portal, open **Performance & Reports → Flex Queries** and create an **Activity Flex Query**:

- **Sections:** Trades (Executions), Cash Transactions, Open Positions (Summary), Net Asset Value (NAV)
  in Base, and Cash Report. Select all fields in each, or at least the dates, `accountId`, `currency`,
  `fxRateToBase` and `fifoPnlRealized`.
- **Accounts:** every account you want exported, e.g. both your taxable account and your IRA.
- **Period:** Last 7 Calendar Days, for a daily run.
- **Delivery configuration:** Format XML, Date Format `yyyyMMdd` (the default) or `yyyy-MM-dd`.

Save it and note the **Query ID** shown next to it.

### 2. Get a Flex Web Service token

On the same page, open **Flex Web Service Configuration**, enable it and generate a token. Tokens expire
(you choose when, at most a year) and can be restricted to IP addresses. Store it in
`~/.config/ibkr/flex-token` (mode 600) or as the `IBKR_FLEX_TOKEN` environment variable.

### 3. Install

```sh
pip install git+https://github.com/tsubery/ibkr-export
```

or run a checkout directly with `PYTHONPATH=src python3 -m ibkr_export`.

## Export to local files

```sh
export IBKR_FLEX_QUERY_ID=123456
ibkr-export sync --out ~/ibkr
```

See [Output](#output) for the files it writes.

Run it daily from cron and the folder becomes your history. `positions` and `cash-balances` only
describe the end of each statement's period, so their history starts when you start running it.

## Export to Homefolder

1. **[Approve a token for ibkr-export](https://homefolder.ai/dashboard/permissions/request?name=IBKR+export&authorization_details=%5B%7B%22type%22%3A%22homefolder_folder%22%2C%22folder%22%3A%22finance%2Fbrokerage%2Ftrades%22%2C%22actions%22%3A%5B%22create%22%2C%22modify%22%5D%7D%2C%7B%22type%22%3A%22homefolder_folder%22%2C%22folder%22%3A%22finance%2Fbrokerage%2Fcash-transactions%22%2C%22actions%22%3A%5B%22create%22%2C%22modify%22%5D%7D%2C%7B%22type%22%3A%22homefolder_folder%22%2C%22folder%22%3A%22finance%2Fbrokerage%2Frealized-pnl%22%2C%22actions%22%3A%5B%22create%22%2C%22modify%22%5D%7D%2C%7B%22type%22%3A%22homefolder_folder%22%2C%22folder%22%3A%22finance%2Fbrokerage%2Fnav%22%2C%22actions%22%3A%5B%22create%22%2C%22modify%22%5D%7D%2C%7B%22type%22%3A%22homefolder_folder%22%2C%22folder%22%3A%22finance%2Fbrokerage%2Fpositions%22%2C%22actions%22%3A%5B%22create%22%2C%22modify%22%5D%7D%2C%7B%22type%22%3A%22homefolder_folder%22%2C%22folder%22%3A%22finance%2Fbrokerage%2Fcash-balances%22%2C%22actions%22%3A%5B%22create%22%2C%22modify%22%5D%7D%2C%7B%22type%22%3A%22homefolder_folder%22%2C%22folder%22%3A%22finance%2Fbrokerage%2Fstatements%22%2C%22actions%22%3A%5B%22create%22%2C%22modify%22%5D%7D%5D)** on Homefolder. Approving it creates the folders
   `finance/brokerage/trades`, `finance/brokerage/nav` and so on, and shows the token once.
2. Set `HOMEFOLDER_ORIGIN` to your tenant origin (e.g. `https://you.homefolder.ai`) and
   `HOMEFOLDER_TOKEN` to the token.

```sh
ibkr-export sync --homefolder-origin https://you.homefolder.ai
ibkr-export sync --homefolder-origin https://you.homefolder.ai --out ~/ibkr   # both
```

The link requests `create` and `modify` on each selected folder. The token cannot list or read
documents. It can replace, finalize or delete provisional documents. Final documents stay protected.
If you skip datasets or use another parent folder, generate a matching link:

```sh
ibkr-export homefolder-link -x statements --homefolder-prefix finance/ibkr
```

If the token is missing, rejected, or lacks a folder, sync stops and prints the link.

**Sealing.** Days IBKR has finished with are sent with `Final: true`, which makes them immutable in
Homefolder, so neither a leaked token nor a buggy run can rewrite your history. A day is sealed once it
is 7 days old (`--seal-after-days`) and the statement reaches past it. `positions`, `cash-balances`
and `statements` are never sealed. If IBKR revises a sealed day, the sealed version is kept and the
summary counts it as `kept-sealed`. `--no-seal` turns sealing off.

## Backfill

A Flex query covers its own period. To export older history, pass a range; it is fetched in
365-day requests, the most IBKR serves at once:

```sh
ibkr-export sync --out ~/ibkr --since 2019-01-01 --until 2026-12-15
```

You can also download a statement in Client Portal (run the query with a custom date range, XML format)
and export the file:

```sh
ibkr-export sync --out ~/ibkr --statement-file ~/Downloads/statement.xml
```

## GitHub Actions

[`.github/workflows/sync.yml`](.github/workflows/sync.yml) runs `sync` every weekday evening (US
Eastern), after IBKR has closed the day. It does nothing until `HOMEFOLDER_ORIGIN` is set. In your fork:

1. Enable Actions in the Actions tab.
2. Under Settings → Secrets and variables → Actions, add the secrets `IBKR_FLEX_TOKEN`,
   `IBKR_FLEX_QUERY_ID`, `HOMEFOLDER_ORIGIN` and `HOMEFOLDER_TOKEN`.
3. Optional variables: `IBKR_EXCLUDE` (datasets to skip), `HOMEFOLDER_PREFIX` (default
   `finance/brokerage`).

If the token is IP-restricted, GitHub's runners won't be allowed: leave it unrestricted or run
from your own machine.

## Output

```
trades/ibkr.2026-12-10.U1234567.json
cash-transactions/ibkr.2026-12-10.U1234567.json
realized-pnl/ibkr.2026-12-10.U1234567.json
nav/ibkr.2026-12-10.U1234567.json
positions/ibkr.2026-12-15.U1234567.json
cash-balances/ibkr.2026-12-15.U1234567.json
statements/ibkr.2026-12-09_2026-12-15.Daily-export.xml
```

Each JSON file is a list of the statement's rows for that day, with IBKR's field names and values
untouched. `realized-pnl` rows carry the identifying fields of the closing trade plus
`fifoPnlRealizedInBase`. A day without rows gets no file.

[`schemas/datasets.json`](schemas/datasets.json) lists every kind of file with its folder, file name
pattern and when it becomes final, and links a JSON Schema per dataset (for example
[`schemas/trades.schema.json`](schemas/trades.schema.json)) naming the fields ibkr-export relies on.
Tools and LLMs can read them without running anything.

## Behaviour

- **Requests:** a statement is requested, then polled until IBKR has generated it (up to 10 minutes).
  IBKR's "try again" answers (generation in progress, rate limit, P&L not ready) are retried with
  backoff. Requests are at least 1.1 seconds apart, within IBKR's limit of one per second.
- **Errors:** an expired or invalid token, an unknown query id or an IP restriction stops with the fix.
  A selected dataset whose section the query lacks is reported with the section to add; the other
  datasets are still written.
- **Exit codes:** 0 complete, 1 a statement failed or the query lacks a section, 2 a destination
  failed.
- **Output:** `-v` (the default in a terminal) logs every file. `-q` (the default elsewhere) logs
  totals only. `--log-file FILE` writes a debug log with every request; the Flex token is replaced
  with `***`.

## Development

```sh
pip install -e '.[test,coverage,lint]'
python -m unittest discover -s tests
coverage run -m unittest discover -s tests && coverage report   # CI fails below 85% branch coverage
ruff check .
```

The end-to-end tests run the CLI against one local server that fakes both the Flex Web Service and
Homefolder, with synthetic statements from [`tests/flex_fixture.py`](tests/flex_fixture.py).
`.gitignore` keeps XML files out of the repository: real statements hold your account numbers and
balances. CI runs lint, then the tests on Python 3.15 against the installed package with the coverage
gate; Dependabot keeps the pinned tools and actions current. `schemas/` is generated: after changing what
is written, run `PYTHONPATH=src python3 tools/generate_schemas.py`, and the tests check the end-to-end
output against it. [llms.txt](llms.txt) maps the code, its invariants and its output for coding
assistants, and is useful to people too.

## License

[MIT](LICENSE)
