# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One pinned upstream file, downloaded and kept only when its bytes match (spec 010, FR-071, FR-075; research R11;
security review S6).

``download_pinned`` fetches the file's URL with the standard library's HTTPS client and streams the bytes through
sha256 into a temporary name beside the file. Only a match is renamed to ``<folder>/<name>``: a mismatch, a failed or
interrupted transfer, a file past the byte cap, a passed time limit and a cancel each remove the temporary file and
leave nothing under the name. The certificate is checked against the process's default trust roots, which
``SSL_CERT_FILE`` and ``SSL_CERT_DIR`` extend (FR-002).

The time limit covers the whole transfer, and the cap counts the bytes received, not the ones the server announces,
so a server without a ``Content-Length`` is bounded as well. A transfer that follows redirects gives each hop the
time left when it started. A watchdog shuts the sockets down when the limit passes or the build is cancelled, so a
read that waits on a stalled server returns at once.
"""

from __future__ import annotations

import hashlib
import http.client
import os
import socket
import ssl
import threading
import time
import urllib.request
from contextlib import suppress
from pathlib import Path
from typing import Any

from benchhand_contracts.models.provider.manifest_schema import PinnedFile

from benchhand_core.providers.environments.runner import ToolStopped

READ_BYTES = 65536
WATCH_SECONDS = 0.1
"""How often the watchdog looks at the download's limit and the cancel flag."""


class DownloadFailed(Exception):
    """A pinned file that wasn't kept, and why. The text names the file, never its URL."""


class _TrackedConnection(http.client.HTTPSConnection):
    """An HTTPS connection that hands its socket to ``sockets`` once it is connected, so a watchdog can end it."""

    def __init__(self, *args: Any, sockets: list[socket.socket], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._sockets = sockets

    def connect(self) -> None:
        super().connect()
        if self.sock is not None:
            self._sockets.append(self.sock)


class _TrackedHandler(urllib.request.HTTPSHandler):
    def __init__(self, context: ssl.SSLContext, sockets: list[socket.socket]) -> None:
        super().__init__(context=context)
        self.context = context
        self.sockets = sockets

    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        def connect(host: str, **options: Any) -> http.client.HTTPConnection:
            return _TrackedConnection(host, sockets=self.sockets, **options)

        return self.do_open(connect, req, context=self.context)


class _Stop:
    """The bounds of one download: its deadline and the build's cancel flag."""

    def __init__(self, name: str, timeout_s: float, cancel: threading.Event) -> None:
        self.name = name
        self.due = time.monotonic() + timeout_s
        self.cancel = cancel

    def remaining(self) -> float:
        return self.due - time.monotonic()

    def check(self) -> None:
        """Raise ``ToolStopped`` when the download was cancelled or passed its time limit."""
        if self.cancel.is_set():
            raise ToolStopped(f"the download of {self.name} was cancelled", b"")
        if self.remaining() <= 0:
            raise ToolStopped(f"the download of {self.name} passed its time limit", b"")

    def over(self) -> bool:
        return self.cancel.is_set() or self.remaining() <= 0


def download_pinned(
    pinned: PinnedFile, folder: Path, *, timeout_s: float, max_bytes: int, cancel: threading.Event
) -> None:
    """Download ``pinned`` to ``folder / pinned.name`` and keep it only when its sha256 matches.

    Raises ``DownloadFailed`` for a mismatch, a file past ``max_bytes`` or a transfer that failed, and
    ``ToolStopped`` for a cancel or a passed time limit. ``folder`` exists and holds no file of that name."""
    stop = _Stop(pinned.name, timeout_s, cancel)
    stop.check()
    partial = folder / f"{pinned.name}.download-{os.urandom(4).hex()}"
    try:
        digest = _fetch(pinned, partial, stop, max_bytes)
        if digest != pinned.sha256:
            raise DownloadFailed(f"the file {pinned.name} doesn't hash to its pinned sha256")
        partial.replace(folder / pinned.name)
    except BaseException:
        with suppress(FileNotFoundError):
            partial.unlink()
        raise


def _fetch(pinned: PinnedFile, partial: Path, stop: _Stop, max_bytes: int) -> str:
    """Stream the URL's body into ``partial`` and give the sha256 of the bytes written."""
    sockets: list[socket.socket] = []
    opener = urllib.request.build_opener(_TrackedHandler(ssl.create_default_context(), sockets))
    finished = threading.Event()
    watchdog = threading.Thread(target=_watch, args=(stop, sockets, finished), name="download-watchdog")
    watchdog.start()
    try:
        with opener.open(pinned.url, timeout=stop.remaining()) as response:
            _check_announced(pinned.name, response.headers.get("Content-Length"), max_bytes)
            digest = _copy(response, partial, stop, max_bytes)
        stop.check()  # a stream the watchdog cut short reads as a complete one
        return digest
    except (OSError, http.client.HTTPException) as error:
        stop.check()
        if isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError):
            raise ToolStopped(f"the download of {pinned.name} passed its time limit", b"") from None
        raise DownloadFailed(f"the download of {pinned.name} failed: {error}") from None
    finally:
        finished.set()
        watchdog.join()


def _watch(stop: _Stop, sockets: list[socket.socket], finished: threading.Event) -> None:
    """Shut the download's sockets down as soon as it is cancelled or past its limit, so a read that waits on the
    server returns at once."""
    while not finished.wait(WATCH_SECONDS):
        if stop.over():
            for sock in sockets:
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)
            return


def _check_announced(name: str, announced: str | None, max_bytes: int) -> None:
    if announced is not None and announced.isdigit() and int(announced) > max_bytes:
        raise DownloadFailed(f"the file {name} is larger than the {max_bytes}-byte cap")


def _copy(response: http.client.HTTPResponse, partial: Path, stop: _Stop, max_bytes: int) -> str:
    digest = hashlib.sha256()
    received = 0
    with partial.open("xb") as out:
        while chunk := _read(response, stop):
            received += len(chunk)
            if received > max_bytes:
                raise DownloadFailed(f"the file {stop.name} is larger than the {max_bytes}-byte cap")
            digest.update(chunk)
            out.write(chunk)
    return digest.hexdigest()


def _read(response: http.client.HTTPResponse, stop: _Stop) -> bytes:
    """The next chunk of the body, empty at its end."""
    stop.check()
    return response.read1(READ_BYTES)
