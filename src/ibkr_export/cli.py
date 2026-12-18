"""ibkr-export: export your Interactive Brokers activity to plain files.

  sync             fetch a Flex statement and write it to a directory and/or Homefolder
  homefolder-link  the link that creates the Homefolder folders and token sync needs
  datasets         list what can be exported
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import date, timedelta
from pathlib import Path

from . import __version__
from .datasets import DATASETS, EXTRA_SELECTIONS, folders
from .exporter import Exporter, SinkError
from .flex import DEFAULT_SEND_URL, FlexClient, FlexError
from .manifest import manifest
from .sinks import DEFAULT_HOMEFOLDER_BASE, HomefolderSink, LocalSink, setup_link
from .statement import StatementError, parse_statements

log = logging.getLogger("ibkr_export")

FLEX_TOKEN_FILE = Path("~/.config/ibkr/flex-token")
DEFAULT_PREFIX = "finance/brokerage"
# IBKR serves at most 365 days per Flex request.
MAX_WINDOW_DAYS = 365


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_logging(args)
    return run(args)


def configure_logging(args: argparse.Namespace) -> None:
    """Replaces the ibkr_export logger's handlers on every call, so repeated main() calls don't stack them."""
    if getattr(args, "verbose", None) is None:
        args.verbose = sys.stderr.isatty()
    console = logging.StreamHandler(sys.stderr)
    console.setLevel(logging.DEBUG if getattr(args, "debug", False) else logging.INFO)
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
    handlers: list[logging.Handler] = [console]
    log_file = getattr(args, "log_file", None)
    if log_file:
        file = logging.FileHandler(log_file.expanduser(), encoding="utf-8")
        file.setLevel(logging.DEBUG)
        file.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        handlers.append(file)
    root = logging.getLogger("ibkr_export")
    for handler in root.handlers[:]:
        root.removeHandler(handler)
        handler.close()
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(min(h.level for h in handlers))
    root.propagate = False
    if args.command == "sync":
        log.debug("ibkr-export %s on Python %s, args %s", __version__, sys.version.split()[0],
                  {k: v for k, v in vars(args).items() if "token" not in k})


def run(args: argparse.Namespace) -> int:
    if args.command == "datasets":
        print_datasets(as_json=args.json)
        return 0
    selection = resolve_selection(args.datasets) - resolve_selection(args.exclude)
    if not selection:
        raise SystemExit("No datasets selected.")
    if args.command == "homefolder-link":
        print(homefolder_setup_link(args, selection))
        return 0

    if args.until and not args.since:
        raise SystemExit("--until needs --since")
    if args.since and args.statement_file:
        raise SystemExit("--since/--until apply to the Flex Web Service, not to --statement-file")
    today = date.today()
    sinks = build_sinks(args, selection)
    seal_after_days = None if args.no_seal else args.seal_after_days
    exporter = Exporter(sinks, today=today, seal_after_days=seal_after_days, verbose=args.verbose)
    if args.verbose:
        log.info("Writing to %s", ", ".join(map(str, sinks)))

    missing: set[str] = set()
    failed = False
    try:
        for label, fetch, requested in statement_sources(args, today):
            try:
                xml = fetch()
                statements = parse_statements(xml)
            except (FlexError, StatementError) as e:
                log.error("%s: %s", label, e)
                failed = True
                continue
            if requested and requested != (statements[0].from_date, statements[0].to_date):
                log.warning("Asked IBKR for %s .. %s but the statement covers %s .. %s", *requested,
                            statements[0].from_date, statements[0].to_date)
            log.info("%s: %d account(s), %s .. %s", label, len(statements), statements[0].from_date,
                     statements[0].to_date)
            try:
                missing |= exporter.export(xml, statements, selection)
            except StatementError as e:
                log.error("%s: %s", label, e)
                failed = True
    except SinkError as e:
        log.error("Stopped: could not write %s", e)
        return 2

    statuses = ", ".join(f"{n} {status}" for status, n in sorted(exporter.counts.items()))
    log.info("Done: %s", f"{exporter.files_written} file(s) ({statuses})" if statuses else "nothing written")
    if missing:
        sections = sorted({next(ds.section for ds in DATASETS if ds.name == name) for name in missing})
        log.error("The Flex query has no %s section(s), needed for %s. Add them to the query, or skip "
                  "these datasets with -x %s.", ", ".join(sections), ", ".join(sorted(missing)),
                  ",".join(sorted(missing)))
    return 1 if failed or missing else 0


def statement_sources(args: argparse.Namespace, today: date):
    """(label, fetch, requested period) per statement: files as given, or Flex requests,
    split into windows IBKR accepts when a period is requested."""
    if args.statement_file:
        for path in args.statement_file:
            yield path.name, (lambda p=path: p.expanduser().read_bytes()), None
        return
    client = FlexClient(read_flex_token(args), read_query_id(args), send_url=args.flex_send_url)
    if not args.since:
        yield "Flex statement", client.statement, None
        return
    end = args.until or today
    if args.since > end:
        raise SystemExit("--since is after --until")
    start = args.since
    while start <= end:
        window_end = min(start + timedelta(days=MAX_WINDOW_DAYS - 1), end)
        yield (f"Flex statement {start} .. {window_end}",
               lambda s=start, e=window_end: client.statement(s, e), (start, window_end))
        start = window_end + timedelta(days=1)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    selecting = argparse.ArgumentParser(add_help=False)
    sel = selecting.add_argument_group("what to export")
    sel.add_argument("-d", "--datasets", default="all",
                     help="comma-separated names to export (default: all); see the datasets command")
    sel.add_argument("-x", "--exclude", default="", help="comma-separated names to skip, e.g. statements")

    homefolder = argparse.ArgumentParser(add_help=False)
    hf = homefolder.add_argument_group("homefolder")
    hf.add_argument("--homefolder-prefix", default=os.environ.get("HOMEFOLDER_PREFIX", DEFAULT_PREFIX),
                    help=f"parent folder (default: {DEFAULT_PREFIX}, env HOMEFOLDER_PREFIX)")
    hf.add_argument("--homefolder-base-origin",
                    default=os.environ.get("HOMEFOLDER_BASE_ORIGIN", DEFAULT_HOMEFOLDER_BASE),
                    help=f"deployment that hosts the setup link (default: {DEFAULT_HOMEFOLDER_BASE}, "
                         f"env HOMEFOLDER_BASE_ORIGIN)")

    p = argparse.ArgumentParser(prog="ibkr-export",
                                description="Export your Interactive Brokers activity (Flex Web Service) "
                                            "to plain files.")
    p.add_argument("--version", action="version", version=f"ibkr-export {__version__}")
    commands = p.add_subparsers(dest="command", required=True)

    sync = commands.add_parser(
        "sync", parents=[selecting, homefolder],
        help="fetch a Flex statement and write it to the destinations (for cron / GitHub Actions)",
        description="Fetch an Activity Flex statement and write one file per dataset, day and account. "
                    "Stateless: every run rewrites the whole period, which both destinations absorb.",
    )
    source = sync.add_argument_group("source")
    source.add_argument("--flex-token-file", type=Path,
                        help=f"file holding the Flex Web Service token "
                             f"(default: env IBKR_FLEX_TOKEN, then {FLEX_TOKEN_FILE})")
    source.add_argument("--query-id", default=os.environ.get("IBKR_FLEX_QUERY_ID"),
                        help="Activity Flex Query id (env IBKR_FLEX_QUERY_ID)")
    source.add_argument("--since", type=parse_date,
                        help="first day instead of the query's own period (backfill; split into 365-day requests)")
    source.add_argument("--until", type=parse_date, help="last day, with --since (default: today)")
    source.add_argument("--statement-file", type=Path, action="append",
                        help="export a Flex statement XML downloaded from Client Portal instead (repeatable)")
    source.add_argument("--flex-send-url", default=os.environ.get("IBKR_FLEX_SEND_URL", DEFAULT_SEND_URL),
                        help=argparse.SUPPRESS)
    dest = sync.add_argument_group("destinations (at least one)")
    dest.add_argument("-o", "--out", type=Path, help="local directory")
    dest.add_argument("--homefolder-origin", default=os.environ.get("HOMEFOLDER_ORIGIN"),
                      help="tenant origin, e.g. https://you.homefolder.ai (env HOMEFOLDER_ORIGIN)")
    dest.add_argument("--homefolder-token-file", type=Path,
                      help="file holding the Homefolder bearer token (default: env HOMEFOLDER_TOKEN)")
    sync.add_argument("--seal-after-days", type=positive_int, default=7,
                      help="mark a day's files final at destinations that support it (Homefolder) once the day is "
                           "this old and the statement reaches past it (default: 7)")
    sync.add_argument("--no-seal", action="store_true", help="never mark files final")
    out = sync.add_argument_group("output")
    detail = out.add_mutually_exclusive_group()
    detail.add_argument("-v", "--verbose", action="store_const", const=True, default=None,
                        help="log every file with its day and account; the default when stderr is a terminal")
    detail.add_argument("-q", "--quiet", dest="verbose", action="store_const", const=False,
                        help="log only totals, so CI logs (public in public repositories) name no account or day; "
                             "the default otherwise")
    out.add_argument("--debug", action="store_true", help="debug logging on stderr")
    out.add_argument("--log-file", type=Path, help="also write a debug log here (requests, timing; no secrets)")

    commands.add_parser(
        "homefolder-link", parents=[selecting, homefolder],
        help="print the link that creates the Homefolder folders and token for sync",
        description="Print a link to Homefolder where you approve a token for sync. Approving it "
                    "creates the folders for the selected datasets.",
    )
    listing = commands.add_parser("datasets", help="list dataset names",
                                  description="List dataset names, or print the manifest of every file kind "
                                              "(committed as schemas/datasets.json) with --json.")
    listing.add_argument("--json", action="store_true",
                         help="print the manifest: folders, file name patterns, finality and schema files")
    return p.parse_args(argv)


def resolve_selection(spec: str) -> set[str]:
    known = {ds.name for ds in DATASETS} | set(EXTRA_SELECTIONS)
    selection: set[str] = set()
    for name in (part.strip() for part in spec.split(",")):
        if name == "all":
            selection |= known
        elif name in known:
            selection.add(name)
        elif name:
            raise SystemExit(f"Unknown dataset '{name}'. Run 'ibkr-export datasets' to list them.")
    return selection


def homefolder_setup_link(args: argparse.Namespace, selection: set[str]) -> str:
    return setup_link(args.homefolder_base_origin, args.homefolder_prefix, folders(selection))


def build_sinks(args: argparse.Namespace, selection: set[str]) -> list:
    sinks: list = []
    if args.out:
        sinks.append(LocalSink(args.out.expanduser()))
    if args.homefolder_origin:
        if args.homefolder_token_file:
            token = args.homefolder_token_file.expanduser().read_text().strip()
        else:
            token = os.environ.get("HOMEFOLDER_TOKEN", "").strip()
        link = homefolder_setup_link(args, selection)
        if not token:
            raise SystemExit(f"Homefolder needs a token. Approve one at\n  {link}\n"
                             f"and set it as HOMEFOLDER_TOKEN (or pass --homefolder-token-file).")
        sinks.append(HomefolderSink(args.homefolder_origin, token, args.homefolder_prefix, link))
    if not sinks:
        raise SystemExit("Nothing to write to: pass --out DIR and/or --homefolder-origin URL.")
    return sinks


def read_flex_token(args: argparse.Namespace) -> str:
    if args.flex_token_file:
        token = args.flex_token_file.expanduser().read_text().strip()
    elif os.environ.get("IBKR_FLEX_TOKEN"):
        token = os.environ["IBKR_FLEX_TOKEN"].strip()
    elif FLEX_TOKEN_FILE.expanduser().is_file():
        token = FLEX_TOKEN_FILE.expanduser().read_text().strip()
    else:
        token = ""
    if not token:
        raise SystemExit("No Flex Web Service token. Generate one in Client Portal under Performance & Reports -> "
                         f"Flex Queries -> Flex Web Service Configuration, and put it in IBKR_FLEX_TOKEN or "
                         f"{FLEX_TOKEN_FILE}.")
    return token


def read_query_id(args: argparse.Namespace) -> str:
    query_id = (args.query_id or "").strip()
    if not query_id.isdigit():
        raise SystemExit("No Flex query id. Pass --query-id or set IBKR_FLEX_QUERY_ID to the number shown "
                         "next to your Activity Flex Query in Client Portal.")
    return query_id


def print_datasets(as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(manifest(), indent=2, ensure_ascii=False))
        return
    rows = [(ds.name, ds.description) for ds in DATASETS] + list(EXTRA_SELECTIONS.items())
    width = max(len(name) for name, _ in rows)
    for name, desc in rows:
        print(f"{name:<{width}}  {desc}")


def parse_date(value: str) -> date:
    if value == "today":
        return date.today()
    if value == "yesterday":
        return date.today() - timedelta(days=1)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got '{value}'") from None


def positive_int(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return n


if __name__ == "__main__":
    sys.exit(main())
