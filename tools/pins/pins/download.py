# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Download a pinned file and hash it, streaming, with a bound on the wait and on the size."""

from __future__ import annotations

import hashlib
import http.client
import time
import urllib.request
from typing import Any
from urllib.parse import urljoin, urlsplit

from .entries import PinsError

TIMEOUT_SECONDS = 60  # per socket operation, and so the most a stalled read can run past the deadline
DEADLINE_SECONDS = 45 * 60  # per file, across the connection, the redirects and the reads
MAX_BYTES = 8 * 1024**3  # the largest archive is about a gigabyte
MAX_REDIRECTS = 5
_CHUNK = 1024 * 1024


class Deadline:
    """One wall-clock budget for a file's whole download."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.seconds = DEADLINE_SECONDS
        self.end = time.monotonic() + self.seconds

    def expired(self) -> bool:
        return time.monotonic() >= self.end

    def check(self) -> None:
        if self.expired():
            raise PinsError(f"{self.url}: the download took longer than {self.seconds} s")

    def socket_timeout(self) -> float:
        """The timeout for the next connection: a socket operation's, or what's left of the deadline."""
        self.check()
        return min(TIMEOUT_SECONDS, self.end - time.monotonic())


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Follow at most ``MAX_REDIRECTS`` redirects, only to https, without reading a redirect's body."""

    def __init__(self, deadline: Deadline) -> None:
        self._deadline = deadline

    def http_error_302(self, req: Any, fp: Any, code: int, msg: str, headers: Any) -> Any:
        try:  # urllib's own handler drains the body here, which has no bound
            hops = getattr(req, "pins_hops", 0) + 1
            if hops > MAX_REDIRECTS:
                raise PinsError(f"{self._deadline.url}: more than {MAX_REDIRECTS} redirects")
            location = headers.get("Location") or headers.get("URI")
            if not location:
                raise PinsError(f"{req.full_url}: a redirect without a Location")
            target = urljoin(req.full_url, location)
            if urlsplit(target).scheme != "https":
                raise PinsError(
                    f"{req.full_url}: redirected to {target}, and a pinned download must use https"
                )
            new = self.redirect_request(req, fp, code, msg, headers, target)
            if new is None:
                raise PinsError(f"{req.full_url}: a redirect that can't be followed")
        finally:
            fp.close()
        new.pins_hops = hops  # type: ignore[attr-defined]
        return self.parent.open(new, timeout=self._deadline.socket_timeout())

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def _open(url: str, deadline: Deadline) -> Any:
    opener = urllib.request.build_opener(_Redirects(deadline))
    return opener.open(url, timeout=deadline.socket_timeout())


def _digest(url: str, response: Any, deadline: Deadline) -> str:
    declared = response.headers.get("Content-Length")
    digest = hashlib.sha256()
    total = 0
    while True:
        deadline.check()
        chunk = response.read1(_CHUNK)  # at most one socket read, so one timeout
        deadline.check()
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_BYTES:
            raise PinsError(f"{url}: more than {MAX_BYTES} bytes")
        digest.update(chunk)
    if declared is not None and declared.strip() != str(total):
        raise PinsError(f"{url}: the server announced {declared} bytes and sent {total}")
    return digest.hexdigest()


def sha256_of_url(url: str) -> str:
    if not url.startswith("https://"):
        raise PinsError(f"{url}: a pinned download must use https")
    deadline = Deadline(url)
    try:
        with _open(url, deadline) as response:
            return _digest(url, response, deadline)
    except (
        OSError,
        http.client.HTTPException,
    ) as exc:  # URLError, HTTPError, timeouts, resets, a cut-short body
        if deadline.expired():
            raise PinsError(f"{url}: the download took longer than {deadline.seconds} s") from exc
        raise PinsError(f"{url}: download failed: {exc}") from exc
