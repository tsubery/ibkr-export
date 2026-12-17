"""Client for IBKR's Flex Web Service (version 3).

A statement takes two calls: SendRequest asks IBKR to generate it and returns a
reference code, then GetStatement is polled with that code until it is ready.
Both answer HTTP 200 even on failure; the outcome is in a FlexStatementResponse
XML body with a Status and an ErrorCode.
"""

from __future__ import annotations

import logging
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import date
from urllib.parse import urlencode, urlsplit

from .http import request

log = logging.getLogger(__name__)

DEFAULT_SEND_URL = "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/SendRequest"
API_VERSION = "3"
# IBKR's documented "try again" codes: still generating (1019), busy or rate
# limited (1001, 1009, 1018, 1021), and P/L or settlement data not ready yet (1004-1008).
RETRY_CODES = {"1001", "1004", "1005", "1006", "1007", "1008", "1009", "1018", "1019", "1021"}
HINTS = {
    "1010": "Legacy Flex queries are no longer supported: create the query again under Flex Queries.",
    "1011": "The Flex Web Service is inactive for this account.",
    "1012": "The Flex token has expired: generate a new one under Flex Web Service Configuration.",
    "1013": "The token is restricted to other IP addresses (Flex Web Service Configuration).",
    "1014": "The query id is invalid: use the id shown next to the query under Flex Queries.",
    "1015": "The Flex token is invalid: copy it again from Flex Web Service Configuration.",
    "1016": "The token's account cannot run this query.",
}
# IBKR allows one request per second and ten per minute per token.
MIN_REQUEST_INTERVAL = 1.1
SEND_ATTEMPTS = 6


class FlexError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        hint = HINTS.get(code)
        super().__init__(f"IBKR Flex error {code}: {message}" + (f"\n{hint}" if hint else ""))


class FlexClient:
    def __init__(self, token: str, query_id: str, *, send_url: str = DEFAULT_SEND_URL,
                 poll_timeout: float = 600, sleep: Callable[[float], None] | None = None,
                 clock: Callable[[], float] | None = None):
        self._token = token
        self.query_id = query_id
        self.send_url = send_url
        self.poll_timeout = poll_timeout
        self._sleep = sleep or time.sleep
        self._clock = clock or time.monotonic
        self._last_request: float | None = None

    def statement(self, since: date | None = None, until: date | None = None) -> bytes:
        """The FlexQueryResponse XML for the query, over its own period unless since/until are given."""
        reference, get_url = self._send(since, until)
        return self._poll(get_url, reference)

    def _send(self, since: date | None, until: date | None) -> tuple[str, str]:
        params = {"t": self._token, "q": self.query_id, "v": API_VERSION}
        if since:
            params["fd"] = since.strftime("%Y%m%d")
        if until:
            params["td"] = until.strftime("%Y%m%d")
        delay = 5.0
        for attempt in range(SEND_ATTEMPTS):
            root = self._get(self.send_url, params)
            if _status(root) == "Success":
                reference = _text(root, "ReferenceCode")
                get_url = _text(root, "Url")
                if not reference or not get_url:
                    raise FlexError("", "SendRequest succeeded without a ReferenceCode and Url")
                self._check_get_url(get_url)
                log.debug("Statement requested (reference %s)", reference)
                return reference, get_url
            code, message = _error(root)
            if code not in RETRY_CODES or attempt == SEND_ATTEMPTS - 1:
                raise FlexError(code, message)
            log.warning("IBKR is not ready to generate the statement (%s: %s); retrying in %.0fs", code, message, delay)
            self._sleep(delay)
            delay = min(delay * 2, 60)
        raise AssertionError("unreachable")

    def _poll(self, get_url: str, reference: str) -> bytes:
        deadline = self._clock() + self.poll_timeout
        delay = 2.0
        while True:
            response = self._request(get_url, {"t": self._token, "q": reference, "v": API_VERSION})
            root = _parse(response)
            if root.tag == "FlexQueryResponse":
                return response
            code, message = _error(root)
            if code not in RETRY_CODES:
                raise FlexError(code, message)
            if self._clock() + delay > deadline:
                raise FlexError(code, f"{message} (gave up after {self.poll_timeout:.0f}s)")
            log.debug("Statement not ready (%s); polling again in %.0fs", code, delay)
            self._sleep(delay)
            delay = min(delay * 1.5, 30)

    def _get(self, url: str, params: dict[str, str]) -> ET.Element:
        return _parse(self._request(url, params))

    def _request(self, url: str, params: dict[str, str]) -> bytes:
        if self._last_request is not None:
            wait = MIN_REQUEST_INTERVAL - (self._clock() - self._last_request)
            if wait > 0:
                self._sleep(wait)
        separator = "&" if "?" in url else "?"
        try:
            return request("GET", f"{url}{separator}{urlencode(params)}", timeout=120).body
        finally:
            self._last_request = self._clock()

    def _check_get_url(self, url: str) -> None:
        """The token is sent to the GetStatement URL that IBKR returns, so it must stay on IBKR's hosts."""
        send, get = urlsplit(self.send_url), urlsplit(url)
        same_host = get.hostname == send.hostname
        ibkr = (get.hostname or "").endswith(".interactivebrokers.com") and get.scheme == "https"
        if not (same_host or ibkr):
            raise FlexError("", f"SendRequest returned a statement URL on an unexpected host: {get.hostname}")


def _parse(body: bytes) -> ET.Element:
    try:
        return ET.fromstring(body)
    except ET.ParseError:
        raise FlexError("", f"IBKR answered with something other than XML: {body[:200]!r}") from None


def _status(root: ET.Element) -> str:
    if root.tag != "FlexStatementResponse":
        raise FlexError("", f"expected a FlexStatementResponse, got <{root.tag}>")
    return _text(root, "Status")


def _error(root: ET.Element) -> tuple[str, str]:
    _status(root)
    return _text(root, "ErrorCode"), _text(root, "ErrorMessage") or "no message"


def _text(root: ET.Element, tag: str) -> str:
    return (root.findtext(tag) or "").strip()
