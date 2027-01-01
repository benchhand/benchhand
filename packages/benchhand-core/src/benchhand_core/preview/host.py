# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The preview host of ``benchhand serve`` (spec 009, FR-003; bead bhn-dvcjf.10).

:func:`start` inspects the project folder as an earlier open recorded it, with nothing written
(:func:`~benchhand_core.project.open.inspect_project`): a folder that doesn't open is refused with the open's refusal.
Then it binds the standard library's HTTP server to ``127.0.0.1`` only, on the port given, or on a free one the
system picks; a port it can't bind is ``cli.port_unavailable``. :meth:`PreviewHost.serve` answers each request in a
thread of its own until a ``KeyboardInterrupt``, Ctrl-C, then closes the socket and returns. Each read of a connection waits at
most :data:`REQUEST_TIMEOUT_S`, so a client that stops sending can't hold the host, and the request line and the
headers together must be in within :data:`HEADER_DEADLINE_S` of the connection's start, so a client that sends a
byte at a time can't keep its place either (bead bhn-asfud). At most :data:`MOST_HANDLERS` connections are answered at once, event streams
included; the host closes one past them with a bare 503 before it reads a byte, so no client, however many
connections it opens, makes the host start more threads (bead bhn-a4rv2).

- ``GET /`` (or ``/index.html``) is the companion page, and the files it loads (``/app.js``, ``/css/...``,
  ``/vendor/...``) are the files of :mod:`~benchhand_core.preview.companion`, the page ``task companion`` built into
  the package. Each carries a content security policy that allows its own origin only. A path the page holds no file
  at is 404.
- ``GET /builds`` is the index of the builds, which the page took ``/`` from: each saved version, newest first, with
  its kept build, attached or a job directory, and a link to that build's ``viewer/index.html`` and
  ``report/index.html`` when its receipt lists them; a version with none says why
  (:mod:`~benchhand_core.preview.kept`).
- ``GET /v/<version>/<role>`` is the output ``role`` of that version's kept build, its exact bytes, once read again
  and held to its receipt row. The role must be one its receipt lists, exactly, after percent-decoding, so a path
  with ``..``, an absolute path or a link names nothing that is served.
- ``GET /api/events`` is the event stream (:mod:`~benchhand_core.preview.events`), Server-Sent Events of
  ``serve/events``, at most 8 at once; a ninth is 503 ``serve.too_many_clients``. Ctrl-C ends every stream.
- ``GET /api/...`` is the read API (:mod:`~benchhand_core.preview.api`): JSON bodies of ``contracts/serve/`` over the
  saved versions, their kept builds and the record. Each answer of it is JSON, an error as ``serve/error``'s body, and
  a method other than ``GET`` and ``HEAD`` is its 405. It writes nothing and takes no project lock.
- Everything else, and a file that doesn't hold or can't be read, is 404 with a line of text that says why. A
  request target that isn't a path, one that doesn't start with ``/`` or that can't be split, is 400. ``HEAD``
  answers as ``GET`` with no body; any other method is the read API's 405 on an ``/api/`` path and the server's 501
  elsewhere.
- A request whose ``Host`` or ``Origin`` header names another site than ``127.0.0.1`` or ``localhost`` on the bound
  port, or gives either header twice, is 400 and reads nothing: ``serve.other_site`` as ``serve/error`` on an
  ``/api/`` path, a line of text elsewhere. So a page of another site, or one reached through a DNS name that
  resolves to this host, reads no record.

Each answer carries ``Cache-Control: no-store``, so a browser shows the build as it is now, and
``X-Content-Type-Options: nosniff``. A file's type is guessed from its name, but a ``.glb`` is always
``model/gltf-binary``, whatever the system's types say. The host writes nothing and takes no lock."""

from __future__ import annotations

import contextlib
import html
import io
import json
import logging
import mimetypes
import select
import socket
import sys
import threading
import time
from collections.abc import Callable, Sequence
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote, unquote, urlsplit

from benchhand_contracts import Finding

from benchhand_core.config import in_force
from benchhand_core.config.limits import ResolvedLimits
from benchhand_core.kernel import estimate
from benchhand_core.preview import companion
from benchhand_core.preview.api import API_PREFIX, answer, method_not_allowed
from benchhand_core.preview.api_diff import Kernel
from benchhand_core.preview.api_reply import BAD_REQUEST, Reply, error_reply
from benchhand_core.preview.events import HEARTBEAT_S, EventSource, Stream
from benchhand_core.preview.kept import ATTACHED, KeptBuild, KeptBuilds, SavedVersion
from benchhand_core.project.open import Opened, Refused, inspect_project
from benchhand_core.record.finding import error

_LOG = logging.getLogger(__name__)

__all__ = [
    "HEADER_DEADLINE_S",
    "LOOPBACK",
    "OTHER_SITE",
    "PORT_UNAVAILABLE",
    "REPORT_PAGE",
    "VIEWER_PAGE",
    "PreviewHost",
    "start",
    "version_url",
]

LOOPBACK: Final = "127.0.0.1"
PORT_UNAVAILABLE: Final = "cli.port_unavailable"
REQUEST_TIMEOUT_S: Final = 10
"""The most seconds each read of a connection waits, so one stalled client can't hold the host: a timeout on each
read of the socket, not a deadline on the whole request; the request line and headers have :data:`HEADER_DEADLINE_S`
besides."""
HEADER_DEADLINE_S: Final = 10.0
"""The most seconds a connection takes to send its request line and its headers, all of them, counted from when the
host starts to read it: a client that sends a byte at a time, each inside :data:`REQUEST_TIMEOUT_S`, is closed at it,
so it can't keep a place of :data:`MOST_HANDLERS` for long (bead bhn-asfud)."""
MOST_HANDLERS: Final = 32
"""The most connections the host answers at once, each in a thread of its own: room for the
:data:`~benchhand_core.preview.events.MOST_CLIENTS` event streams and a browser's page loads beside them."""
_BUSY_TEXT: Final = b"serve answers its most connections at once; try it again\n"
_BUSY: Final = (
    b"HTTP/1.0 503 Service Unavailable\r\nContent-Type: text/plain; charset=utf-8\r\n"
    + f"Content-Length: {len(_BUSY_TEXT)}\r\n".encode()
    + b"Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n"
    + _BUSY_TEXT
)
"""The answer to a connection past :data:`MOST_HANDLERS`, sent whole before the host reads anything of it."""
VIEWER_PAGE: Final = "viewer/index.html"
REPORT_PAGE: Final = "report/index.html"
_VERSIONS: Final = "/v/"
_HTML: Final = "text/html; charset=utf-8"
_TEXT: Final = "text/plain; charset=utf-8"
_OCTETS: Final = "application/octet-stream"
_PINNED_TYPES: Final = {".glb": "model/gltf-binary"}
"""The types the host gives by a file's suffix, before the system's guess: a viewer's GLB loads as glTF everywhere."""
_LOCAL_NAMES: Final = (LOOPBACK, "localhost")
"""The names of this host a request's ``Host`` and ``Origin`` may give."""
OTHER_SITE: Final = "serve.other_site"
EVENTS_PATH: Final = "/api/events"
_EVENT_STREAM: Final = "text/event-stream"
_TOO_MANY = "serve.too_many_clients"
_START_WAIT_S: Final = 10.0
"""The longest :meth:`PreviewHost.stop` waits for :meth:`PreviewHost.serve` to begin."""
_STOP_WAIT_S: Final = 10.0
"""The longest :meth:`PreviewHost.stop` waits for the serving loop to end before it closes the socket under it."""
_DRAIN_WAIT_S: Final = estimate.LONG_CALL_S + 5.0
"""The longest :meth:`PreviewHost.stop` waits for the requests in flight once the host takes no more: the 30 s call
a compare's partition runs within, and the time to write its answer (an estimate)."""
_SHUTDOWN_POLL_S: Final = 0.1
"""How often the serving loop looks whether :meth:`PreviewHost.stop` asked it to end."""
_GONE_CHECK_S: Final = 0.25
"""How often a stream with nothing to send looks whether its client closed its end."""


class PreviewHost:
    """The HTTP server on ``127.0.0.1``, bound at construction (an ``OSError`` when the port can't be bound)."""

    def __init__(
        self, kept: KeptBuilds, port: int, kernel: Kernel | None = None, limits: ResolvedLimits | None = None
    ) -> None:
        self.kept = kept
        self.events = EventSource(kept)
        self._serving = threading.Event()
        bound = {"kept": kept, "kernel": kernel, "limits": limits, "events": self.events}
        handler = type("_BoundHandler", (_Handler,), bound)
        self._server = _BoundedServer((LOOPBACK, port), handler)
        self._server.daemon_threads = True
        handler.port = self.port

    @property
    def port(self) -> int:
        """The port bound."""
        return int(self._server.server_address[1])

    @property
    def url(self) -> str:
        """The companion page's URL, with the port bound."""
        return f"http://{LOOPBACK}:{self.port}/"

    def serve(self) -> None:
        """Answer requests, each in a thread of its own, until Ctrl-C, a ``KeyboardInterrupt``, then end every event
        stream and close the socket."""
        self.events.start()
        self._serving.set()
        try:
            self._server.serve_forever(poll_interval=_SHUTDOWN_POLL_S)
        except KeyboardInterrupt:
            pass
        finally:
            self.events.stop()
            self._server.server_close()

    def stop(self) -> None:
        """Stop :meth:`serve` from another thread, waiting at most :data:`_STOP_WAIT_S` for its serving loop to end,
        which then ends every event stream and closes the socket. A loop that hasn't ended by then, or a :meth:`serve`
        that never began within :data:`_START_WAIT_S`, has its event streams ended and its socket closed here, so its
        URL no longer answers either way. ``socketserver``'s ``shutdown`` alone waits for the loop with no limit.

        Then it drains: it waits up to :data:`_DRAIN_WAIT_S` for each request in flight, such as a compare, to end,
        and shuts down the connections still open after that, so no request of this host runs on once it returns
        (bead bhn-bwoeb)."""
        ended = False
        if self._serving.wait(_START_WAIT_S):
            ending = threading.Thread(
                target=self._server.shutdown, name=f"benchhand-serve-stop-{self.port}", daemon=True
            )
            ending.start()
            ending.join(_STOP_WAIT_S)
            ended = not ending.is_alive()
        self.events.stop()
        if not ended:
            self._server.server_close()
        self._server.drain(_DRAIN_WAIT_S)


class _BoundedServer(ThreadingHTTPServer):
    """The standard library's threading server, answering at most :data:`MOST_HANDLERS` connections at once, and
    knowing which it answers, so a stop can wait for them (:meth:`drain`)."""

    def __init__(self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler]) -> None:
        super().__init__(address, handler)
        self._slots = threading.BoundedSemaphore(MOST_HANDLERS)
        self._active: set[socket.socket] = set()
        self._idle = threading.Condition()

    def drain(self, wait_s: float) -> None:
        """Wait up to ``wait_s`` for every connection's thread to end; then shut each one left down, so its thread
        ends at its next read or write, and wait as long as a read waits for those."""
        with self._idle:
            if self._idle.wait_for(lambda: not self._active, wait_s):
                return
            for each in self._active:
                with contextlib.suppress(OSError):
                    each.shutdown(socket.SHUT_RDWR)
            self._idle.wait_for(lambda: not self._active, REQUEST_TIMEOUT_S)

    def process_request(self, request: socket.socket, client_address: object) -> None:  # type: ignore[override]
        """Start the connection's thread when a place is free, else answer 503 and close it, with no thread."""
        if not self._slots.acquire(blocking=False):
            with contextlib.suppress(OSError):
                request.setblocking(False)
                request.send(_BUSY)
            with contextlib.suppress(OSError):  # what the client sent already, so the close is no reset
                request.recv(64 * 1024)
            self.shutdown_request(request)
            return
        with self._idle:
            self._active.add(request)
        try:
            super().process_request(request, client_address)  # type: ignore[arg-type]
        except BaseException:
            self._ended(request)
            raise

    def handle_error(self, request: object, client_address: object) -> None:  # type: ignore[override]
        """A client that left mid-answer (a closed tab, a dropped stream) ends its connection quietly. Any other error
        goes to the log with its traceback, in place of the standard library's direct print to stderr. With no handler
        configured, logging's last resort still shows it on stderr, so a real handler bug stays visible."""
        if isinstance(sys.exception(), (BrokenPipeError, ConnectionResetError, TimeoutError)):
            return
        _LOG.warning("serve: a connection from %s ended with an error", client_address, exc_info=True)

    def process_request_thread(self, request: socket.socket, client_address: object) -> None:  # type: ignore[override]
        try:
            super().process_request_thread(request, client_address)  # type: ignore[arg-type]
        finally:
            self._ended(request)

    def _ended(self, request: socket.socket) -> None:
        """Give back the connection's place, once: a Ctrl-C that lands while ``process_request`` starts the thread ends
        the connection there, and the thread that did start ends it again."""
        with self._idle:
            if request in self._active:
                self._active.remove(request)
                self._slots.release()
            self._idle.notify_all()


def start(
    folder: Path, port: int = 0, *, kernel: Kernel | None = None, limits: ResolvedLimits | None = None
) -> PreviewHost | Refused | Finding:
    """The host of the project at ``folder``, bound to ``port`` on ``127.0.0.1``, a free port for 0; else the open's
    refusal, or ``cli.port_unavailable``. The compare route's exact partition runs on ``kernel`` under the budget
    ``limits`` give, the run's limits in force; with none each part it would need is unknown. Nothing is written."""
    opened = inspect_project(folder)
    if not isinstance(opened, Opened):
        return opened
    try:
        return PreviewHost(KeptBuilds(opened), port, kernel, limits)
    except OSError as failure:
        message = f"the preview host can't listen on {LOOPBACK} port {port}: {failure.strerror or failure}"
        action = "give another port with --port N, or leave --port out for a free one"
        return error(PORT_UNAVAILABLE, "--port", message, subject="--port", action=action)


def version_url(version: str, role: str) -> str:
    """The path the host serves the output ``role`` of ``version``'s kept build at."""
    return f"{_VERSIONS}{quote(version, safe='')}/{quote(role)}"


class _DeadlineReader(io.RawIOBase):
    """The raw read side of a connection: each read waits at most the handler's ``timeout``, and, while a
    ``deadline`` (a ``time.monotonic`` instant) is set, no longer than what is left of it; past it the read is a
    ``TimeoutError``, which the request handler ends the connection on."""

    def __init__(self, connection: socket.socket, timeout: float | None) -> None:
        super().__init__()
        self._connection = connection
        self._timeout = timeout
        self.deadline: float | None = None

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        wait = self._timeout
        if self.deadline is not None:
            left = self.deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("the request's line and headers weren't all in within their deadline")
            wait = left if wait is None else min(wait, left)
        self._connection.settimeout(wait)
        return self._connection.recv_into(buffer)


class _Handler(BaseHTTPRequestHandler):
    kept: KeptBuilds
    kernel: Kernel | None
    limits: ResolvedLimits | None
    events: EventSource
    port: int
    timeout = REQUEST_TIMEOUT_S
    server_version = "benchhand-serve"

    def setup(self) -> None:
        """The connection's streams, with the read side under :data:`HEADER_DEADLINE_S` until the headers are in."""
        super().setup()
        self.rfile.close()  # the makefile one, so the socket closes when this connection does
        self._reader = _DeadlineReader(self.connection, self.timeout)
        self.rfile = io.BufferedReader(self._reader)

    def handle_one_request(self) -> None:
        self._reader.deadline = time.monotonic() + HEADER_DEADLINE_S
        try:
            super().handle_one_request()
        finally:
            self._end_deadline()

    def parse_request(self) -> bool:
        """The request line and the headers, once read, end the deadline: the rest is each read's own timeout."""
        try:
            return super().parse_request()
        finally:
            self._end_deadline()

    def _end_deadline(self) -> None:
        self._reader.deadline = None
        with contextlib.suppress(OSError):
            self.connection.settimeout(self.timeout)

    def do_GET(self) -> None:  # noqa: N802  (http.server's name)
        self._respond(head=False)

    def do_HEAD(self) -> None:  # noqa: N802  (http.server's name)
        self._respond(head=True)

    def __getattr__(self, name: str) -> Callable[[], None]:
        """``do_<METHOD>`` of every other method, which http.server looks up by name: the read API's 405, so no
        method gets the server's own 501 page on an ``/api/`` path."""
        if name.startswith("do_"):
            return self._refuse_method
        raise AttributeError(name)

    def _refuse_method(self) -> None:
        """The read API's 405 for a method it doesn't take; any other path is the server's 501 as before."""
        refused = self._other_site()
        if refused is not None:
            self._send(refused, head=False)
        elif _is_api(self.path):
            self._send(method_not_allowed(self.command), head=False)
        else:
            self.send_error(HTTPStatus.NOT_IMPLEMENTED, f"Unsupported method ({self.command!r})")

    def _respond(self, *, head: bool) -> None:
        refused = self._other_site()
        if refused is None and _is_events(self.path):
            self._stream(head=head)
            return
        if refused is None:
            with in_force.in_force(self.limits):
                refused = _answered(self.kept, self.path, self.kernel)
        self._send(refused, head=head)

    def _other_site(self) -> Reply | None:
        """The 400 for a request whose ``Host`` or ``Origin`` header names another site, else None."""
        why = _foreign_site(self.headers.get_all("Host"), self.headers.get_all("Origin"), self.port)
        if why is None:
            return None
        if _is_api(self.path):
            return error_reply(HTTPStatus.BAD_REQUEST, [error(OTHER_SITE, ".", why)])
        return Reply(HTTPStatus.BAD_REQUEST, f"{why}\n".encode(), _TEXT)

    def _stream(self, *, head: bool) -> None:
        """``/api/events``: Server-Sent Events until the client goes or the host stops (:mod:`.events`)."""
        if urlsplit(self.path).query:
            message = "the event stream takes no argument: resume with the Last-Event-ID header"
            self._send(error_reply(HTTPStatus.BAD_REQUEST, [error(BAD_REQUEST, ".", message)]), head=head)
            return
        with self.events.stream(self.headers.get("Last-Event-ID")) as stream:
            if stream is None:
                message = "the event stream holds its most clients open; close one and connect again"
                refused = error_reply(HTTPStatus.SERVICE_UNAVAILABLE, [error(_TOO_MANY, ".", message)])
                self._send(refused, head=head)
                return
            self.send_response(HTTPStatus.OK)
            for name, value in (
                ("Content-Type", _EVENT_STREAM),
                ("Cache-Control", "no-store"),
                ("X-Content-Type-Options", "nosniff"),
                ("Connection", "close"),
            ):
                self.send_header(name, value)
            self.end_headers()
            if not head:
                self._events(stream)

    def _events(self, stream: Stream) -> None:
        """Write each event of ``stream`` as it comes, and a comment line after :data:`HEARTBEAT_S` of none. A client
        that closed its end is noticed within :data:`_GONE_CHECK_S`, so its place is free again."""
        lines = b": benchhand serve events\n\n"
        quiet_since = time.monotonic()
        while True:
            if lines:
                try:
                    self.wfile.write(lines)
                    self.wfile.flush()
                except OSError:
                    return
            found = stream.next(_GONE_CHECK_S)
            if found is None or self._gone():
                return
            now = time.monotonic()
            lines = b"".join(_message(self.events.event_id(number), event) for number, event in found)
            if not lines and now - quiet_since >= HEARTBEAT_S:
                lines = b": heartbeat\n\n"
            if lines:
                quiet_since = now

    def _gone(self) -> bool:
        """Whether the client closed its end of the connection: it is readable and holds nothing more to read."""
        try:
            readable, _, _ = select.select([self.connection], [], [], 0)
            return bool(readable) and self.connection.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError):
            return True

    def _send(self, reply: Reply, *, head: bool) -> None:
        self.send_response(reply.status)
        self.send_header("Content-Type", reply.kind)
        self.send_header("Content-Length", str(reply.content_length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if reply.allow is not None:
            self.send_header("Allow", reply.allow)
        if reply.policy is not None:
            self.send_header("Content-Security-Policy", reply.policy)
        self.end_headers()
        if not head:
            self._write(reply)

    def _write(self, reply: Reply) -> None:
        if reply.stream is None:
            self.wfile.write(reply.body)
            return
        try:
            for chunk in reply.stream:
                self.wfile.write(chunk)
        finally:
            close = getattr(reply.stream, "close", None)
            if close is not None:
                close()


def _is_events(target: str) -> bool:
    try:
        return target.startswith("/") and urlsplit(target).path == EVENTS_PATH
    except ValueError:
        return False


def _message(event_id: str, event: dict[str, object]) -> bytes:
    """One Server-Sent Events message: its id, its type as its event and its JSON as its data."""
    data = json.dumps(event, separators=(",", ":"), ensure_ascii=True)
    return f"id: {event_id}\nevent: {event['type']}\ndata: {data}\n\n".encode()


def _is_api(target: str) -> bool:
    try:
        return target.startswith("/") and urlsplit(target).path.startswith(API_PREFIX)
    except ValueError:
        return False


def _foreign_site(hosts: Sequence[str] | None, origins: Sequence[str] | None, port: int) -> str | None:
    """Why a request with these ``Host`` and ``Origin`` headers comes from another site, else None. Each header may
    be absent; when present it must be given once and name this host, ``127.0.0.1`` or ``localhost`` on ``port``
    (``http://`` for an origin), so a page of another site, or one reached through a name that resolves here, reads
    nothing (the prototype gallery's rule, ``reference/skills/cad-viewer/tests/test_gallery.py``)."""
    names = {f"{name}:{port}" for name in _LOCAL_NAMES}
    for header, given, allowed in (
        ("Host", hosts, names),
        ("Origin", origins, {f"http://{each}" for each in names}),
    ):
        if not given:
            continue
        if len(given) > 1:
            return f"the request gives its {header} header {len(given)} times, so it can't be from this host"
        if given[0].strip().lower() not in allowed:
            return (
                f"the request's {header} header names another site, and serve answers only {LOOPBACK}:{port}"
            )
    return None


def _answered(kept: KeptBuilds, target: str, kernel: Kernel | None) -> Reply:
    """The answer to the request target ``target``: 400 for one that isn't a path, and 404 for a file that can't be
    read, so a request never closes the connection with no answer (PR #1407 review r1, P2). ``/api/`` is the read
    API's, which answers in JSON."""
    try:
        parts = urlsplit(target) if target.startswith("/") else None
    except ValueError:
        parts = None
    if parts is None:
        return Reply(HTTPStatus.BAD_REQUEST, b"the request target isn't a path that starts with /\n", _TEXT)
    if parts.path.startswith(API_PREFIX):
        return answer(kept, parts.path, parts.query, kernel)
    if parts.path != companion.BUILDS_PATH and not parts.path.startswith(_VERSIONS):
        return _page(parts.path)
    try:
        status, body, kind = _answer(kept, parts.path)
    except OSError as failure:
        status, body, kind = _not_found(f"the file can't be read: {failure.strerror or failure}")
    return Reply(status, body, kind)


def _answer(kept: KeptBuilds, path: str) -> tuple[int, bytes, str]:
    if path == companion.BUILDS_PATH:
        versions = kept.versions()
        if isinstance(versions, Finding):
            return _not_found(versions.message)
        return HTTPStatus.OK, render_index(kept.opened, versions).encode(), _HTML
    if not path.startswith(_VERSIONS):
        return _not_found("no such page")
    version, slash, role = path.removeprefix(_VERSIONS).partition("/")
    try:
        version, role = unquote(version, errors="strict"), unquote(role, errors="strict")
    except UnicodeDecodeError:
        slash = ""
    saved = kept.version(version) if slash and role else None
    if saved is None:
        return _not_found("no such page: name a saved version and a file of its kept build")
    if saved.build is None:
        return _not_found(f"{version} has no kept build" + (f": {saved.why.message}" if saved.why else ""))
    if role not in saved.build.roles:
        return _not_found(f"{role} isn't a file of the kept build of {version}")
    data = kept.read(saved.build, role)
    if isinstance(data, Finding):
        return _not_found(data.message)
    return HTTPStatus.OK, data, _kind(role)


def _page(path: str) -> Reply:
    """The companion page's file at ``path``, with its content security policy, else 404."""
    try:
        decoded = unquote(path, errors="strict")
    except UnicodeDecodeError:
        decoded = ""
    asset = companion.page(decoded)
    if asset is None:
        status, body, kind = _not_found(
            f"no such page: the companion is at /, the builds are at {companion.BUILDS_PATH}"
        )
        return Reply(status, body, kind)
    return Reply(HTTPStatus.OK, asset.body, asset.kind, policy=companion.POLICY)


def _not_found(why: str) -> tuple[int, bytes, str]:
    return HTTPStatus.NOT_FOUND, f"{why}\n".encode(), _TEXT


def _kind(role: str) -> str:
    pinned = _PINNED_TYPES.get(Path(role).suffix.lower())
    if pinned is not None:
        return pinned
    guessed = mimetypes.guess_type(role, strict=True)[0]
    if guessed == "text/html":
        return _HTML
    return guessed or _OCTETS


def render_index(opened: Opened, versions: Sequence[SavedVersion]) -> str:
    """The index page: one row for each saved version."""
    title = html.escape(f"benchhand: {opened.folder.name}")
    rows = "".join(_row(each) for each in versions) or '<tr><td colspan="4">No saved version yet.</td></tr>'
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        f"<title>{title}</title>\n</head>\n<body>\n<h1>{title}</h1>\n"
        f"<p>Project {html.escape(opened.project_id)}: its saved versions and their kept builds.</p>\n"
        "<table>\n<tr><th>Version</th><th>Kept build</th><th>Viewer</th><th>Report</th></tr>\n"
        f"{rows}</table>\n</body>\n</html>\n"
    )


def _row(saved: SavedVersion) -> str:
    version = html.escape(saved.version)
    if saved.build is None:
        why = "no build with a receipt yet" if saved.why is None else f"none: {saved.why.message}"
        return f'<tr><td>{version}</td><td colspan="3">{html.escape(why)}</td></tr>\n'
    links = "".join(
        f"<td>{_link(saved.version, saved.build, role)}</td>" for role in (VIEWER_PAGE, REPORT_PAGE)
    )
    return f"<tr><td>{version}</td><td>{html.escape(_described(saved.build))}</td>{links}</tr>\n"


def _described(build: KeptBuild) -> str:
    if build.kind == ATTACHED:
        return f"attached, build commit {build.name[:12]}"
    return f"job directory {build.name}, not attached"


def _link(version: str, build: KeptBuild, role: str) -> str:
    if role not in build.roles:
        return f"no {html.escape(role)}"
    return f'<a href="{html.escape(version_url(version, role))}">{html.escape(role)}</a>'
