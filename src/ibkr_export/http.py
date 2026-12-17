"""Minimal urllib wrapper that retries transient failures and keeps the Flex token out of logs."""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from email.message import Message
from typing import Any
from urllib.parse import urlsplit

from . import __version__

log = logging.getLogger(__name__)

# IBKR's Flex Web Service rejects requests without a User-Agent.
USER_AGENT = f"ibkr-export/{__version__}"
RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_RETRY_AFTER_SECONDS = 300
# The Flex Web Service only accepts its token as the `t` query parameter.
_TOKEN_PARAM = re.compile(r"([?&]t=)[^&#]*")


class HttpError(Exception):
    def __init__(self, status: int, method: str, url: str, body: str):
        self.status = status
        self.method = method
        self.url = redact(url)
        self.body = body
        super().__init__(f"{method} {self.url} -> HTTP {status}: {body[:500]}")


@dataclass
class Response:
    status: int
    headers: Message
    body: bytes

    def json(self) -> Any:
        if not self.body.strip():
            return None
        return json.loads(self.body)


def redact(url: str) -> str:
    return _TOKEN_PARAM.sub(r"\1***", url)


def request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    auth: str | None = None,
    data: bytes | None = None,
    timeout: float = 60,
    retries: int = 4,
) -> Response:
    assert url.startswith(("https://", "http://")), f"absolute URL expected: {redact(url)!r}"
    assert not any(k.lower() == "authorization" for k in headers or {}), "pass credentials as auth="
    all_headers = {"User-Agent": USER_AGENT, **(headers or {})}
    for attempt in range(retries + 1):
        started = time.monotonic()
        req = urllib.request.Request(url, data=data, headers=all_headers, method=method)
        if auth:
            req.add_unredirected_header("Authorization", auth)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                response = Response(resp.status, resp.headers, resp.read())
            log.debug("%s %s -> %d, %s, %.2fs", method, redact(url), response.status, _size(len(response.body)),
                      time.monotonic() - started)
            return response
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            log.debug("%s %s -> %d, %.2fs: %s", method, redact(url), e.code, time.monotonic() - started, body[:200])
            if e.code not in RETRY_STATUSES or attempt == retries:
                raise HttpError(e.code, method, url, body) from None
            delay = _retry_after(e.headers) or 2**attempt
            reason = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == retries:
                raise
            delay = 2**attempt
            reason = str(e)
        log.warning("%s to %s failed (%s); retrying in %ss", method, urlsplit(url).netloc, reason, delay)
        time.sleep(delay)
    raise AssertionError("unreachable")


def _size(n: int) -> str:
    return f"{n} B" if n < 1024 else f"{n / 1024:.1f} KiB"


def _retry_after(headers: Message) -> int | None:
    value = headers.get("Retry-After", "")
    if not value.strip().isdigit():
        return None
    return min(max(int(value), 1), MAX_RETRY_AFTER_SECONDS)
