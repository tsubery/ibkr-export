"""Runs the CLI against one local HTTP server that fakes both IBKR's Flex Web Service and Homefolder."""

import contextlib
import gzip
import io
import json
import os
import tempfile
import threading
import unittest
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

from flex_fixture import IRA, TAXABLE, statement_xml

from ibkr_export.cli import main
from ibkr_export.datasets import DATASETS, folders

FLEX_TOKEN = "flex-token-123456789"
QUERY_ID = "987654"
HF_TOKEN = "test-hf-token"
PREFIX = "finance/brokerage"
TODAY = date.today()
# Every day of the default statement is at least 10 days old, so sealing depends only on the statement end.
TO = TODAY - timedelta(days=10)


def flex_response(status, **fields):
    inner = "".join(f"<{k}>{v}</{k}>" for k, v in fields.items())
    return f'<FlexStatementResponse timestamp="x"><Status>{status}</Status>{inner}</FlexStatementResponse>'.encode()


class FakeServer(BaseHTTPRequestHandler):
    log_message = lambda *a: None  # noqa: E731

    def do_GET(self):
        srv = self.server
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        srv.requests.append((url.path, q))
        if q.get("t") != FLEX_TOKEN:
            return self.xml(flex_response("Fail", ErrorCode="1015", ErrorMessage="Token is invalid."))
        if url.path == "/flex/SendRequest":
            assert q["v"] == "3"
            if q["q"] != QUERY_ID:
                return self.xml(flex_response("Fail", ErrorCode="1014", ErrorMessage="Query is invalid."))
            if srv.send_errors:
                return self.xml(flex_response("Warn", ErrorCode=srv.send_errors.pop(0), ErrorMessage="Too many."))
            srv.reference += 1
            srv.periods[str(srv.reference)] = (q.get("fd"), q.get("td"))
            get_url = f"{srv.origin}/flex/GetStatement"
            return self.xml(flex_response("Success", ReferenceCode=srv.reference, Url=get_url))
        if url.path == "/flex/GetStatement":
            if srv.pending:
                srv.pending -= 1
                return self.xml(flex_response("Warn", ErrorCode="1019", ErrorMessage="Generation in progress."))
            fd, td = srv.periods[q["q"]]
            if td:
                to_date = date(int(td[:4]), int(td[4:6]), int(td[6:]))
                days = (to_date - date(int(fd[:4]), int(fd[4:6]), int(fd[6:]))).days + 1
                return self.xml(statement_xml(to_date, days))
            return self.xml(statement_xml(TO, sections=srv.sections))
        self.reply(404, b"")

    def do_PUT(self):
        srv = self.server
        srv.requests.append(("PUT", self.path))
        if self.headers["Authorization"] != f"Bearer {HF_TOKEN}":
            return self.reply(401, b"")
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        folder, filename = self.path[len("/v1/documents/"):].rsplit("/", 1)
        if folder not in srv.hf_folders:
            return self.reply(404, b'{"title":"Not Found","status":404}')
        key = (folder, filename)
        previous = srv.docs.get(key)
        final = self.headers.get("Final") == "true"
        if key in srv.final_docs:
            if previous != body:
                return self.reply(409, b'{"title":"Conflict","status":409}')
            status = "unchanged"
        elif previous == body:
            status = "finalized" if final else "unchanged"
        else:
            status = "created" if previous is None else "replaced"
        if final:
            srv.final_docs.add(key)
        srv.docs[key] = body
        self.reply(201 if status == "created" else 200, json.dumps({"status": status}).encode())

    def xml(self, body):
        self.reply(200, body, "text/xml")

    def reply(self, status, body, content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class EndToEndCase(unittest.TestCase):
    """The fake server and CLI runner, without tests, so other modules can reuse them."""

    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeServer)
        srv = self.server
        srv.origin = f"http://127.0.0.1:{srv.server_address[1]}"
        srv.requests, srv.docs, srv.final_docs, srv.periods = [], {}, set(), {}
        srv.send_errors, srv.pending, srv.reference, srv.sections = [], 0, 0, None
        srv.hf_folders = {f"{PREFIX}/{f}" for f in folders({ds.name for ds in DATASETS} | {"statements"})}
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.out = self.tmp / "out"
        env = {"IBKR_FLEX_TOKEN": FLEX_TOKEN, "IBKR_FLEX_QUERY_ID": QUERY_ID, "HOMEFOLDER_TOKEN": HF_TOKEN,
               "IBKR_FLEX_SEND_URL": f"{srv.origin}/flex/SendRequest"}
        patches = [mock.patch.dict(os.environ, env), mock.patch("time.sleep")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def run_cli(self, *args, homefolder=True):
        argv = ["sync", "--out", str(self.out), "--log-file", str(self.tmp / "debug.log"), *args]
        if homefolder:
            argv += ["--homefolder-origin", self.server.origin]
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = main(argv)
        return code, stderr.getvalue()

    def doc(self, folder, filename):
        return self.server.docs[(f"{PREFIX}/{folder}", filename)]


class EndToEndTest(EndToEndCase):
    def test_sync_writes_day_files_to_both_destinations(self):
        code, output = self.run_cli("--quiet")
        self.assertEqual(code, 0, output)
        d0, d1 = TO - timedelta(days=4), TO - timedelta(days=3)
        trades = json.loads((self.out / "trades" / f"ibkr.{d0}.{TAXABLE}.json").read_text())
        self.assertEqual([t["tradeID"] for t in trades], ["111"])
        pnl = json.loads(self.doc("realized-pnl", f"ibkr.{d1}.{TAXABLE}.json"))
        self.assertEqual(pnl[0]["fifoPnlRealizedInBase"], "135.795")
        self.assertEqual(len(list((self.out / "nav").iterdir())), 5)
        self.assertTrue((self.out / "positions" / f"ibkr.{TO}.{TAXABLE}.json").is_file())
        self.assertTrue((self.out / "cash-balances" / f"ibkr.{TO}.{TAXABLE}.json").is_file())
        self.assertTrue((self.out / "cash-transactions" / f"ibkr.{d0}.{TAXABLE}.json").is_file())
        raw = self.out / "statements" / f"ibkr.{d0}_{TO}.Daily-export.xml"
        self.assertIn(b"FlexQueryResponse", raw.read_bytes())
        self.assertFalse(any(IRA in p.name for p in self.out.rglob("*.json")), "the IRA had no activity")
        local = {(p.parent.name, p.name) for p in self.out.rglob("*") if p.is_file()}
        self.assertEqual(local, {(folder.rsplit("/", 1)[1], name) for folder, name in self.server.docs})
        self.assertNotIn(TAXABLE, output, "quiet output names no account")
        self.assertIn("Done: 12 file(s) (24 created)", output)

    def test_old_days_are_sealed_but_not_the_statement_end_or_snapshots(self):
        self.assertEqual(self.run_cli()[0], 0)
        final = {(folder.rsplit("/", 1)[1], name) for folder, name in self.server.final_docs}
        self.assertIn(("nav", f"ibkr.{TO - timedelta(days=1)}.{TAXABLE}.json"), final)
        self.assertIn(("trades", f"ibkr.{TO - timedelta(days=4)}.{TAXABLE}.json"), final)
        self.assertNotIn(("nav", f"ibkr.{TO}.{TAXABLE}.json"), final)
        self.assertFalse(any(folder in ("positions", "cash-balances", "statements") for folder, _ in final))

    def test_rerun_is_unchanged(self):
        self.assertEqual(self.run_cli()[0], 0)
        code, output = self.run_cli("--quiet", "-x", "statements")
        self.assertEqual(code, 0)
        self.assertIn("(22 unchanged)", output)

    def test_revised_sealed_day_is_kept(self):
        self.assertEqual(self.run_cli()[0], 0)
        key = (f"{PREFIX}/trades", f"ibkr.{TO - timedelta(days=4)}.{TAXABLE}.json")
        self.server.docs[key] = b"[]\n"
        code, output = self.run_cli("--quiet", "-d", "trades", homefolder=True)
        self.assertEqual(code, 0, output)
        self.assertEqual(self.server.docs[key], b"[]\n")
        self.assertIn("1 kept-sealed", output)

    def test_waits_for_generation_and_rate_limits(self):
        self.server.send_errors = ["1018"]
        self.server.pending = 2
        code, output = self.run_cli("--quiet", homefolder=False)
        self.assertEqual(code, 0, output)
        paths = [p for p, _ in self.server.requests]
        self.assertEqual(paths, ["/flex/SendRequest"] * 2 + ["/flex/GetStatement"] * 3)

    def test_flex_errors_explain_the_fix_and_never_log_the_token(self):
        with mock.patch.dict(os.environ, {"IBKR_FLEX_QUERY_ID": "1"}):
            code, output = self.run_cli("--debug", "--verbose")
        self.assertEqual(code, 1)
        self.assertIn("1014", output)
        self.assertIn("Flex Queries", output)
        log = (self.tmp / "debug.log").read_text()
        self.assertIn("t=***", log)
        for secret in (FLEX_TOKEN, HF_TOKEN):
            self.assertNotIn(secret, log + output)

    def test_missing_sections_are_reported(self):
        self.server.sections = ("Trades", "EquitySummaryInBase")
        code, output = self.run_cli("--quiet", "-x", "statements", homefolder=False)
        self.assertEqual(code, 1)
        self.assertIn("no CashReport, CashTransactions, OpenPositions section(s)", output)
        self.assertIn("-x cash-balances,cash-transactions,positions", output)
        self.assertTrue((self.out / "trades").is_dir())

    def test_backfill_is_split_into_windows_ibkr_accepts(self):
        since, until = TODAY - timedelta(days=400), TODAY - timedelta(days=1)
        code, output = self.run_cli("--quiet", "--since", str(since), "--until", str(until), "-d", "nav",
                                    homefolder=False)
        self.assertEqual(code, 0, output)
        sends = [q for p, q in self.server.requests if p == "/flex/SendRequest"]
        middle = since + timedelta(days=364)
        self.assertEqual([(q["fd"], q["td"]) for q in sends], [
            (since.strftime("%Y%m%d"), middle.strftime("%Y%m%d")),
            ((middle + timedelta(days=1)).strftime("%Y%m%d"), until.strftime("%Y%m%d")),
        ])
        self.assertEqual(len(list((self.out / "nav").iterdir())), 400)

    def test_statement_file(self):
        path = self.tmp / "statement.xml"
        path.write_bytes(statement_xml(TO))
        code, output = self.run_cli("--quiet", "--statement-file", str(path), "-d", "positions", homefolder=False)
        self.assertEqual(code, 0, output)
        self.assertEqual(self.server.requests, [])
        self.assertEqual([p.name for p in (self.out / "positions").iterdir()], [f"ibkr.{TO}.{TAXABLE}.json"])

    def test_missing_homefolder_folder_points_to_the_setup_link(self):
        self.server.hf_folders.discard(f"{PREFIX}/nav")
        with self.assertRaises(SystemExit) as raised:
            self.run_cli("--quiet")
        message = str(raised.exception)
        self.assertIn(f"Homefolder has no folder '{PREFIX}/nav'", message)
        self.assertIn("https://homefolder.ai/dashboard/permissions/request?name=", message)

    def test_missing_homefolder_token_points_to_the_setup_link(self):
        with mock.patch.dict(os.environ, {"HOMEFOLDER_TOKEN": ""}), self.assertRaises(SystemExit) as raised:
            self.run_cli()
        self.assertIn("/dashboard/permissions/request?name=", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
