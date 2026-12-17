# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One pinned upstream file, downloaded and kept only when its bytes match (spec 010, FR-071, FR-075; research R11;
security review S6).

``download_pinned`` fetches the file's URL with the standard library's HTTPS client and streams the bytes through
sha256 into a private folder beside the file, ``.partial-<random>``, which no valid pin name can take. Only a match
is linked to ``<folder>/<name>``, and the link never replaces a file already there. A mismatch, a failed or
interrupted transfer, a file past the byte cap, a passed time limit and a cancel each remove the private folder and
leave nothing under the name. The certificate is checked against the process's default trust roots, which
``SSL_CERT_FILE`` and ``SSL_CERT_DIR`` extend (FR-002). A host that ``https_proxy`` (or ``HTTPS_PROXY``) covers, and
``no_proxy`` doesn't, is reached through an ``http://`` proxy with a CONNECT tunnel; the TLS handshake and the
certificate check then run against the file's host, through the tunnel. A proxy URL of another scheme fails the
download.

The download has one deadline, the earlier of its own time limit and the enclosing build's. Each socket operation,
the connect (to the proxy, when there is one), the CONNECT exchange, the TLS handshake and each read, waits at most ``STEP_SECONDS``, and the deadline and the cancel flag are
checked between them, so a stalled server or a cancel is seen within about a second. A read that times out while
time remains is tried again. Redirects are followed by hand, at most ``MAX_REDIRECTS`` of them, each to an ``https``
URL and under the same deadline; a redirect's body is never read. The cap counts the bytes of the final body as they
arrive, so a server without a ``Content-Length`` is bounded as well, and a body must have exactly the length it
declares.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import io
import math
import os
import re
import selectors
import shutil
import socket
import ssl
import tempfile
import threading
import time
import urllib.request
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import SplitResult, unquote, urljoin, urlsplit

from benchhand_contracts.models.provider.manifest_schema import PinnedFile

from benchhand_core.providers.environments.runner import ToolStopped

if TYPE_CHECKING:
    from _typeshed import WriteableBuffer

READ_BYTES = 65536
STEP_SECONDS = 1.0
"""The longest one socket operation waits before the download's deadline and cancel flag are checked again."""
MAX_REDIRECTS = 5
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
USER_AGENT = "benchhand"
_DIGITS = re.compile(r"[0-9]+")


class DownloadFailed(Exception):
    """A pinned file that wasn't kept, and why. The text names the file, never its URL."""


class DownloadOverCap(DownloadFailed):
    """A file past the byte cap. The cap is a bound, so the build it ends leaves its warm-up state ``stopped``
    (FR-075)."""


class _Stop:
    """The bounds of one download: its deadline on the monotonic clock and the build's cancel flag."""

    def __init__(self, name: str, due: float, cancel: threading.Event) -> None:
        self.name = name
        self.due = due
        self.cancel = cancel

    def check(self) -> float:
        """The seconds left. Raises ``ToolStopped`` when the download was cancelled or passed its deadline."""
        if self.cancel.is_set():
            raise ToolStopped(f"the download of {self.name} was cancelled", b"")
        left = self.due - time.monotonic()
        if left <= 0:
            raise ToolStopped(f"the download of {self.name} passed its time limit", b"")
        return left

    def step(self) -> float:
        """The timeout of the next socket operation, once the download may go on."""
        return min(self.check(), STEP_SECONDS)


def download_pinned(  # noqa: PLR0913 - the file, its folder and its bounds, read by name
    pinned: PinnedFile,
    folder: Path,
    *,
    timeout_s: float,
    max_bytes: int,
    cancel: threading.Event,
    build_due: float = math.inf,
) -> None:
    """Download ``pinned`` to ``folder / pinned.name`` and keep it only when its sha256 matches.

    The download ends by the earlier of ``timeout_s`` from now and ``build_due``, the enclosing build's deadline on
    the monotonic clock. Raises ``DownloadOverCap`` for a file past ``max_bytes``, ``DownloadFailed`` for a mismatch,
    a name already taken or a transfer that failed, and ``ToolStopped`` for a cancel or a passed deadline."""
    stop = _Stop(pinned.name, min(time.monotonic() + timeout_s, build_due), cancel)
    stop.check()
    try:
        staging = Path(tempfile.mkdtemp(prefix=".partial-", dir=folder))
    except OSError as error:
        raise DownloadFailed(f"the file {pinned.name} can't be staged: {error.strerror}") from None
    try:
        partial = staging / pinned.name
        digest = _fetch(pinned, partial, stop, max_bytes)
        if digest != pinned.sha256:
            raise DownloadFailed(f"the file {pinned.name} doesn't hash to its pinned sha256")
        _publish(partial, folder / pinned.name)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _publish(partial: Path, target: Path) -> None:
    """Link the checked file under its name. A link never replaces a file, so a name taken already fails."""
    try:
        os.link(partial, target)
    except FileExistsError:
        raise DownloadFailed(
            f"the file {target.name} would replace a file already in the files folder"
        ) from None
    except OSError as error:
        raise DownloadFailed(f"the file {target.name} can't be kept: {error.strerror}") from None


def _fetch(pinned: PinnedFile, partial: Path, stop: _Stop, max_bytes: int) -> str:
    """Stream the URL's final body into ``partial`` and give the sha256 of the bytes written."""
    try:
        return _follow(pinned.url, partial, stop, max_bytes)
    except (OSError, http.client.HTTPException, ValueError) as error:
        stop.check()
        raise DownloadFailed(f"the download of {pinned.name} failed: {_describe(error)}") from None


def _follow(url: str, partial: Path, stop: _Stop, max_bytes: int) -> str:
    for _ in range(MAX_REDIRECTS + 1):
        connection, response = _get(urlsplit(url), stop)
        try:
            location = _redirect_to(response, stop.name)
            if location is None:
                return _copy(response, partial, stop, max_bytes)
        finally:
            response.close()
            connection.close()
        url = urljoin(url, location)
        if urlsplit(url).scheme != "https" or not urlsplit(url).hostname:
            raise DownloadFailed(f"the download of {stop.name} was redirected to a URL that isn't https")
    raise DownloadFailed(f"the download of {stop.name} was redirected more than {MAX_REDIRECTS} times")


def _get(parts: SplitResult, stop: _Stop) -> tuple[http.client.HTTPSConnection, http.client.HTTPResponse]:
    """The answer to a GET of ``parts``, on a connection of its own."""
    host = parts.hostname or ""
    connection = _Connection(host, parts.port or 443, stop, _proxy_for(host, stop.name))
    try:
        target = f"{parts.path or '/'}?{parts.query}" if parts.query else parts.path or "/"
        connection.request("GET", target, headers={"User-Agent": USER_AGENT})
        return connection, connection.getresponse()
    except BaseException:
        connection.close()
        raise


def _redirect_to(response: http.client.HTTPResponse, name: str) -> str | None:
    """Where a redirect points, or None for a body to keep. Any other answer fails the download."""
    if response.status in REDIRECT_STATUSES:
        if not (location := response.getheader("Location")):
            raise DownloadFailed(f"the download of {name} was redirected without a Location")
        return location
    if not 200 <= response.status < 300:  # noqa: PLR2004 - HTTP's success range
        raise DownloadFailed(f"the download of {name} failed: the server answered {response.status}")
    return None


def _copy(response: http.client.HTTPResponse, partial: Path, stop: _Stop, max_bytes: int) -> str:
    declared = _declared_length(response, stop.name, max_bytes)
    digest = hashlib.sha256()
    received = 0
    with partial.open("xb") as out:
        while chunk := response.read1(READ_BYTES):
            received += len(chunk)
            if received > max_bytes:
                raise DownloadOverCap(f"the file {stop.name} is larger than the {max_bytes}-byte cap")
            digest.update(chunk)
            out.write(chunk)
    stop.check()
    if declared is not None and received != declared:
        raise DownloadFailed(f"the download of {stop.name} ended after {received} of its {declared} bytes")
    return digest.hexdigest()


def _declared_length(response: http.client.HTTPResponse, name: str, max_bytes: int) -> int | None:
    """The body's ``Content-Length``, or None for a chunked body or one that ends with the connection. A length
    past the cap fails before the body is read."""
    values = response.headers.get_all("Content-Length") or []
    if response.chunked or not values:
        return None
    if len(set(values)) != 1 or not _DIGITS.fullmatch(values[0].strip()):
        raise DownloadFailed(f"the download of {name} failed: the server sent a malformed Content-Length")
    digits = values[0].strip().lstrip("0") or "0"
    cap = str(max_bytes)
    if (len(digits), digits) > (len(cap), cap):  # compared as text: a long one is past what int() takes
        raise DownloadOverCap(f"the file {name} is larger than the {max_bytes}-byte cap")
    return int(digits)


def _describe(error: BaseException) -> str:
    return str(error) or type(error).__name__


@dataclass(frozen=True)
class _Proxy:
    """The ``http://`` proxy a download's CONNECT goes to, and the headers of that CONNECT."""

    host: str
    port: int
    headers: dict[str, str]


def _proxy_for(host: str, name: str) -> _Proxy | None:
    """The proxy ``https_proxy`` names for ``host``, or None when none is set or ``no_proxy`` covers ``host``.

    The system's proxy settings aren't read, only the environment's. A value that isn't an ``http://`` URL fails
    the download; the failure never quotes the value, which may carry credentials."""
    proxies = urllib.request.getproxies_environment()
    value = proxies.get("https")
    if not value or urllib.request.proxy_bypass_environment(host, proxies):  # pyright: ignore[reportAttributeAccessIssue]
        return None
    parts = urlsplit(value if "://" in value else f"http://{value}")
    if parts.scheme != "http" or not parts.hostname:
        raise DownloadFailed(f"the download of {name} failed: https_proxy doesn't name an http:// proxy")
    headers: dict[str, str] = {}
    if parts.username is not None:
        login = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
        headers["Proxy-Authorization"] = "Basic " + base64.b64encode(login.encode()).decode("ascii")
    return _Proxy(parts.hostname, parts.port or 80, headers)


class _Connection(http.client.HTTPSConnection):
    """An HTTPS connection whose connect, CONNECT exchange, TLS handshake and reads each wait at most a step of the
    download. With a proxy, the TCP connection is the proxy's and the TLS session runs through its tunnel to the host."""

    def __init__(self, host: str, port: int, stop: _Stop, proxy: _Proxy | None) -> None:
        self._tls = ssl.create_default_context()
        self._through: str | None = None  # the host a proxy tunnels to
        if proxy is None:
            super().__init__(host, port, context=self._tls)
        else:
            super().__init__(proxy.host, proxy.port, context=self._tls)
            self.set_tunnel(host, port, proxy.headers)
            self._through = host
        self._stop = stop
        self.response_class = _patient_response(stop)

    def send(self, data: Any) -> None:
        """Send ``data`` once the download may go on, with a timeout of the time left, not the handshake's."""
        if self.sock is None:
            self.connect()
        if self.sock is not None:
            self.sock.settimeout(self._stop.step())
        super().send(data)

    def connect(self) -> None:
        raw = _connect(self.host, self.port, self._stop)
        try:
            if self._through:
                self.sock = raw
                self._tunnel()  # pyright: ignore[reportAttributeAccessIssue] - http.client's CONNECT exchange
            tls = self._tls.wrap_socket(
                raw, server_hostname=self._through or self.host, do_handshake_on_connect=False
            )
            self.sock = tls  # from here, closing the connection closes it
            _handshake(tls, self._stop)
        except BaseException:
            raw.close()
            raise


def _connect(host: str, port: int, stop: _Stop) -> socket.socket:
    """A TCP connection to the first of ``host``'s addresses that answers.

    The DNS lookup can't be interrupted: a resolver that stalls holds the download past its deadline or a cancel
    until it answers. That gap is accepted; every later operation is bounded."""
    stop.check()
    failure = OSError("the host has no address")
    for family, kind, proto, _name, address in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        sock = socket.socket(family, kind, proto)
        try:
            _wait_connected(sock, address, stop)
        except OSError as error:
            sock.close()
            failure = error
            continue
        except BaseException:
            sock.close()
            raise
        return sock
    raise failure


def _wait_connected(
    sock: socket.socket, address: tuple[str, int] | tuple[str, int, int, int] | tuple[int, bytes], stop: _Stop
) -> None:
    sock.setblocking(False)
    with suppress(BlockingIOError):  # the connect goes on in the background
        sock.connect(address)
    with selectors.DefaultSelector() as selector:
        selector.register(sock, selectors.EVENT_WRITE)
        while not selector.select(stop.step()):
            pass
    if error := sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR):
        raise OSError(error, os.strerror(error))


def _handshake(tls: ssl.SSLSocket, stop: _Stop) -> None:
    while True:
        tls.settimeout(stop.step())
        with suppress(TimeoutError):  # time remains: go on with the handshake
            tls.do_handshake()
            return


def _patient_response(stop: _Stop) -> type[http.client.HTTPResponse]:
    """An ``HTTPResponse`` that reads its socket through a ``_PatientReader`` of ``stop``."""

    class PatientResponse(http.client.HTTPResponse):
        def __init__(
            self, sock: socket.socket, debuglevel: int = 0, method: str | None = None, url: str | None = None
        ) -> None:
            super().__init__(sock, debuglevel, method, url)
            self.fp = io.BufferedReader(_PatientReader(sock, stop, self.fp), READ_BYTES)

    return PatientResponse


class _PatientReader(io.RawIOBase):
    """A socket's bytes, each read waiting at most a step. A read that times out while time remains is tried again;
    ``http.client``'s own reader refuses any read after a timeout.

    It holds ``http.client``'s reader, unread, until it closes: the connection closes its socket as soon as an
    answer that ends the connection arrives, and the socket stays open only while a reader of it is."""

    def __init__(self, sock: socket.socket, stop: _Stop, held: io.BufferedIOBase) -> None:
        super().__init__()
        self._sock = sock
        self._stop = stop
        self._held = held

    def readable(self) -> bool:
        return True

    def close(self) -> None:
        self._held.close()
        super().close()

    def readinto(self, buffer: WriteableBuffer) -> int:
        while True:
            self._sock.settimeout(self._stop.step())
            with suppress(TimeoutError):
                return self._sock.recv_into(buffer)
