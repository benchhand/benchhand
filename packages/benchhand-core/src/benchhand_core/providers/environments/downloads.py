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
URL and under the same deadline; a redirect's body is never read, and a malformed redirect fails the download. The cap counts the bytes of the final body as they
arrive, so a server without a ``Content-Length`` is bounded as well, and a body must have exactly the length it
declares.

``open_https`` gives the same bounded stream, redirects and all, to a caller that keeps its own byte cap and digest:
the managed FreeCAD download (spec 015, FR-017).
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import io
import ipaddress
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
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import SplitResult, unquote, urljoin, urlsplit

from benchhand_contracts.models.provider.manifest_schema import PinnedFile

from benchhand_core.providers.environments.runner import ToolStopped

if TYPE_CHECKING:
    from collections.abc import Iterator

    from _typeshed import WriteableBuffer

READ_BYTES = 65536
STEP_SECONDS = 1.0
"""The longest one socket operation waits before the download's deadline and cancel flag are checked again."""
MAX_REDIRECTS = 5
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
USER_AGENT = "benchhand"
_DIGITS = re.compile(r"[0-9]+")
_HOST_NAME = re.compile(r"[A-Za-z0-9.-]+")
_REFUSED = re.compile(r"Tunnel connection failed: ([0-9]{3})")  # the text of ``http.client``'s refusal


class DownloadFailed(Exception):
    """A pinned file that wasn't kept, and why. The text names the file, never its URL."""


class DownloadDigestMismatch(DownloadFailed):
    """A file whose bytes don't hash to its pinned sha256. Nothing is kept under its name."""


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
            raise DownloadDigestMismatch(f"the file {pinned.name} doesn't hash to its pinned sha256")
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
    with _final_response(url, stop) as response:
        return _copy(response, partial, stop, max_bytes)


@contextmanager
def open_https(url: str, *, name: str, due: float) -> Iterator[http.client.HTTPResponse]:
    """The final answer to a GET of the ``https`` ``url``, by the rules of ``download_pinned``: every socket
    operation waits at most ``STEP_SECONDS`` and ends at ``due``, a ``time.monotonic()`` value, redirects are
    followed by hand without reading their bodies, and the answer's reads stay bounded the same way. ``name`` names
    the file in the messages, never its URL.

    For a caller with a byte cap and a digest of its own, such as the managed FreeCAD download. Raises
    ``DownloadFailed`` for a refused or failed answer, ``ToolStopped`` once ``due`` passes, and ``OSError`` or
    ``http.client.HTTPException`` for a transfer that breaks."""
    _check_https(url, name, "has")
    stop = _Stop(name, due, threading.Event())
    stop.check()
    with _final_response(url, stop) as response:
        yield response


@contextmanager
def _final_response(url: str, stop: _Stop) -> Iterator[http.client.HTTPResponse]:
    """The 2xx answer to a GET of ``url``, after at most ``MAX_REDIRECTS`` redirects, each to a well-formed
    ``https`` URL. A redirect's body is never read: its answer and connection are closed as soon as its headers are
    in."""
    for _ in range(MAX_REDIRECTS + 1):
        connection, response = _get(urlsplit(url), stop)
        try:
            location = _redirect_to(response, stop.name)
            if location is None:
                yield response
                return
        finally:
            # Closing a redirect without draining it reads zero of its body's bytes, which keeps within FR-017's
            # bound on the bytes a download reads: a redirect's body is neither counted nor waited for.
            response.close()
            connection.close()
        url = _check_https(_joined(url, location), stop.name, "was redirected to")
    raise DownloadFailed(f"the download of {stop.name} was redirected more than {MAX_REDIRECTS} times")


def _joined(url: str, location: str) -> str:
    """``location`` taken relative to ``url``, or "" when the parser refuses it."""
    try:
        return urljoin(url, location)
    except ValueError:
        return ""


def _check_https(url: str, name: str, how: str) -> str:
    """``url``, once it is an ``https`` URL with a host and a valid port. Any other fails the download with a
    message that never quotes it, not with the parser's ``ValueError``, whose text does: ``how`` says how the
    download came to it."""
    parts = _parts(url)
    if parts is None:
        raise DownloadFailed(f"the download of {name} {how} a malformed URL")
    if parts.scheme != "https" or not parts.hostname:
        raise DownloadFailed(f"the download of {name} {how} a URL that isn't https")
    return url


def _parts(url: str) -> SplitResult | None:
    """``url``'s parts, or None when it is empty or the parser refuses its host or its port."""
    try:
        parts = urlsplit(url)
        _ = parts.port  # raises for a port that isn't a number from 0 to 65535
    except ValueError:
        return None
    return parts if url else None


def _get(parts: SplitResult, stop: _Stop) -> tuple[http.client.HTTPSConnection, http.client.HTTPResponse]:
    """The answer to a GET of ``parts``, on a connection of its own."""
    host, port = parts.hostname or "", parts.port or 443
    connection = _Connection(host, port, stop, _proxy_for(host, port))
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
    """The ``http://`` proxy a download's CONNECT goes to, and the headers of that CONNECT. The headers can hold the
    proxy's credentials, so they stay out of the ``repr``."""

    host: str
    port: int
    headers: dict[str, str] = field(repr=False)


BAD_PROXY = "the proxy in https_proxy is not a valid http:// URL"


def _proxy_for(host: str, port: int) -> _Proxy | None:
    """The proxy ``https_proxy`` names for ``host:port``, or None when none is set or ``no_proxy`` covers it.

    The system's proxy settings aren't read, only the environment's. A value that isn't a valid ``http://`` URL
    fails the download with a fixed message, raised outside the parser's handler so that neither the message nor the
    exception's context carries the value, which may hold credentials."""
    proxies = urllib.request.getproxies_environment()
    value = proxies.get("https")
    if not value or _bypasses(host, port, proxies.get("no", "")):
        return None
    try:
        proxy = _parse_proxy(value)
    except ValueError:
        proxy = None
    if proxy is None:
        raise DownloadFailed(BAD_PROXY)
    return proxy


def _parse_proxy(value: str) -> _Proxy | None:
    """The proxy ``value`` names, or None when it isn't a plain ``http://[user:password@]host[:port]`` URL: no
    space or control character, fragment, query or path, a host that is an IP address or a name of letters, digits,
    dots and hyphens, and a port above 0. A bad port raises ``ValueError``, whose text quotes the value."""
    parts = urlsplit(value if "://" in value else f"http://{value}")
    port = 80 if parts.port is None else parts.port
    plain = not (parts.fragment or parts.query or parts.path not in ("", "/"))
    if not (plain and parts.scheme == "http" and port != 0 and _is_proxy_host(parts.hostname)):
        return None
    if any(char.isspace() or not char.isprintable() for char in value):
        return None
    headers: dict[str, str] = {}
    if parts.username is not None:
        login = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
        headers["Proxy-Authorization"] = "Basic " + base64.b64encode(login.encode()).decode("ascii")
    return _Proxy(parts.hostname or "", port, headers)


def _is_proxy_host(host: str | None) -> bool:
    if not host:
        return False
    if ":" in host:
        return isinstance(_address(host), ipaddress.IPv6Address)
    return _HOST_NAME.fullmatch(host) is not None


def _address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def _bypasses(host: str, port: int, no_proxy: str) -> bool:
    """Whether ``no_proxy`` (comma-separated entries) covers ``host:port``. A bare ``*`` covers everything. Any
    other entry is a name or an IP address, an IPv6 one in brackets (or bare when it has no port), with an optional
    ``:port`` that must be the destination's. IP addresses match by address, names by themselves or as a parent
    domain at a label boundary. An entry that isn't one of these covers nothing."""
    host = host.strip("[]").lower()
    destination = _address(host)
    for entry in no_proxy.lower().split(","):
        entry = entry.strip()
        if entry == "*":
            return True
        if (parsed := _split_entry(entry)) is None or parsed[1] not in (None, port):
            continue
        name = parsed[0]
        named = _address(name)
        if destination is None and named is None and _within(host, name):
            return True
        if destination is not None and destination == named:
            return True
    return False


def _split_entry(entry: str) -> tuple[str, int | None] | None:
    """A ``no_proxy`` entry as its name, brackets removed, and its port if it has one; None for a malformed entry."""
    if entry.startswith("["):
        name, closer, rest = entry[1:].partition("]")
        if not closer or not isinstance(_address(name), ipaddress.IPv6Address):
            return None
        return _entry_port(name, rest[1:] if rest.startswith(":") else (None if rest == "" else "?"))
    if entry.count(":") == 1:
        name, _, port_text = entry.partition(":")
        return _entry_port(name, port_text)
    if entry.count(":") > 1 and not isinstance(_address(entry), ipaddress.IPv6Address):
        return None  # a bare IPv6 address has no port
    return _entry_port(entry, None)


def _entry_port(name: str, port_text: str | None) -> tuple[str, int | None] | None:
    if not name:
        return None
    if port_text is None:
        return name, None
    return (name, int(port_text)) if re.fullmatch(r"[0-9]{1,5}", port_text) else None


def _within(host: str, name: str) -> bool:
    name = name.lstrip(".")
    return host == name or host.endswith(f".{name}")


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

    def _open_tunnel(self) -> None:
        """Run the CONNECT exchange. A refusal, or an answer that isn't HTTP, fails with the status code only, never
        the proxy's reason phrase or status line. Other errors, a stop among them, are raised as they are.

        The exchange is ``http.client``'s private ``_tunnel``, relied on as it is in Python 3.12 and later: it sends
        through ``send`` and reads through ``response_class``, so the download's bounds apply to it."""
        failure: DownloadFailed | None = None
        try:
            self._tunnel()  # pyright: ignore[reportAttributeAccessIssue]
        except OSError as error:
            if not (refused := _REFUSED.match(str(error))):
                raise
            failure = DownloadFailed(f"the proxy refused the tunnel ({refused[1]})")
        except http.client.HTTPException:
            failure = DownloadFailed("the proxy's answer to the tunnel request isn't an HTTP response")
        if failure is not None:
            raise failure  # raised outside the handler, so no context keeps the proxy's words

    def connect(self) -> None:
        raw = _connect(self.host, self.port, self._stop)
        try:
            if self._through:
                self.sock = raw
                self._open_tunnel()
            tls = self._tls.wrap_socket(
                raw, server_hostname=self._through or self.host, do_handshake_on_connect=False
            )
            self.sock = tls  # from here, closing the connection closes it
            _handshake(tls, self._stop)
        except BaseException:
            raw.close()
            raise


def _connect(host: str, port: int, stop: _Stop) -> socket.socket:
    """A TCP connection to the first of ``host``'s addresses that answers, the lookup of them bounded as well."""
    stop.check()
    failure = OSError("the host has no address")
    for family, kind, proto, _name, address in _addresses(host, port, stop):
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


def _addresses(host: str, port: int, stop: _Stop) -> list[Any]:
    """``host``'s addresses, by a DNS lookup bounded by ``stop``. ``getaddrinfo`` can't be interrupted, so it runs in
    a daemon thread that this one waits for a step at a time: a resolver that stalls ends the download at its
    deadline or its cancel, with ``ToolStopped``, and the thread ends on its own when the resolver answers."""
    found: list[Any] = []
    failed: list[Exception] = []
    done = threading.Event()

    def resolve() -> None:
        try:
            found.extend(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except Exception as error:  # raised again in the waiting thread, as the lookup would raise it
            failed.append(error)
        finally:
            done.set()

    threading.Thread(target=resolve, name="benchhand-dns", daemon=True).start()
    while not done.wait(stop.step()):
        pass
    if failed:
        raise failed[0]
    return found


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
