# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp``'s session state beyond its binding (spec 014, research R8; data-model.md, ``ServerSession``,
``ClientProfile``; FR-008, FR-025, FR-026, FR-029): the session id, the root discovery that binds the session's
project after start, and the profile of the client that makes each call.

**Resolution** (FR-026). ``--project`` binds at start (``benchhand.cli.edge``). Otherwise the session binds, at
most once, the first of:

1. the one client root that holds a record, or, when several do, the one equal to the working directory;
2. the working directory, when it holds a record.

The working directory never binds while the client's roots may still come: :class:`RootsDiscovery` binds it only
once ``roots_state`` leaves ``pending``, at the latest at one discovery deadline, ``server.roots_discovery_timeout_s``
after the client's ``initialized`` (on 2026-07-28, after its first request). A tool call waits for that state, never
past the deadline, so it never binds the working directory ahead of a root. Two roots that hold a record, neither
the working directory, bind nothing: ``project.open`` names the project then. Only ``file:`` roots of this host
count, with no authority or ``localhost`` (:func:`file_root`). A candidate holds a record when its
``benchhand.toml``, with links resolved, is a regular file inside the resolved folder and the folder holds neither
``design/`` nor ``.benchhand/sealed/``, the prototype's layout (FR-055, ``resolve_server_project``; M5.7 slice
(f2)), so a mixed-layout folder never binds; that file isn't read. A root selects the project folder and nothing else: no client
value sets a named root (FR-018).

A binding the discovery makes while a ``project.open`` of another folder holds the session waits for that open
(``ServerSession.offer``): the open has started writing its folder, so it binds, and the root binds only if it
doesn't. Each completed answer supersedes the binding the one before it offered, so a root the client withdrew,
by an answer that selects another project or none, never binds once the open's hold ends.

The roots are asked outside any tool call: one ``roots/list`` after ``initialized`` when the client advertised
``roots``, and again on ``notifications/roots/list_changed`` while nothing is bound (FR-009). The 2026-07-28
revision has no server request; this SDK carries no roots in a request's metadata, so a client on it has its roots
``unavailable`` and the working directory binds at its first request.

**Client profiles** (FR-008, FR-029). :meth:`ClientProfile.of` reads the SDK session of one request: on 2026-07-28
the request's own metadata, for that request only; on an earlier revision what ``initialize`` recorded for that
logical session (the stdio connection). ``benchhand.server.caller.CallingClient`` reports the profile of the client
whose call runs on the current thread, so one client's sandbox state never reaches another's call."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import unquote, urlsplit

import anyio
from benchhand_core.middleware import BoundProject, ServerSession
from mcp_types import ClientCapabilities, ListRootsRequest
from mcp_types.version import MODERN_PROTOCOL_VERSIONS
from pydantic import BaseModel

from benchhand.cli.edge import resolve_server_project

__all__ = [
    "SANDBOX_STATE",
    "ClientProfile",
    "RootsDiscovery",
    "RootsState",
    "chosen_root",
    "file_root",
]

SANDBOX_STATE = "codex/sandbox-state"
"""The experimental client capability in which Codex reports its sandbox (FR-029)."""
READ_ONLY_POLICY = "read-only"
"""The ``sandboxPolicy`` ``type`` of Codex's read-only sandbox."""


class _SdkSession(Protocol):
    """What this module reads of the SDK's per-request session."""

    @property
    def protocol_version(self) -> str: ...

    @property
    def client_capabilities(self) -> ClientCapabilities | None: ...

    async def send_request(self, _request: Any, _result_type: type[Any], /) -> Any: ...


@dataclass(frozen=True)
class ClientProfile:
    """The capabilities a client advertised under the revision it speaks (data-model.md, ``ClientProfile``)."""

    protocol_version: str
    capabilities: ClientCapabilities | None

    @classmethod
    def of(cls, session: _SdkSession) -> ClientProfile:
        """The profile of the client of one request, from the SDK's session of that request."""
        return cls(session.protocol_version, session.client_capabilities)

    @property
    def modern(self) -> bool:
        """Whether the client speaks 2026-07-28 or later, whose requests each carry their own profile."""
        return self.protocol_version in MODERN_PROTOCOL_VERSIONS

    @property
    def advertises_roots(self) -> bool:
        """Whether the server can ask this client for its roots: it advertised ``roots`` on a revision that has
        the ``roots/list`` request."""
        return not self.modern and self.capabilities is not None and self.capabilities.roots is not None

    @property
    def read_only(self) -> bool:
        """Whether the client's host reports a read-only sandbox: Codex's ``codex/sandbox-state`` capability with
        the ``sandboxPolicy`` ``read-only``. Any other state, or none, isn't read-only (FR-029)."""
        experimental = None if self.capabilities is None else self.capabilities.experimental
        state = (experimental or {}).get(SANDBOX_STATE)
        policy = state.get("sandboxPolicy") if isinstance(state, dict) else None
        return isinstance(policy, dict) and policy.get("type") == READ_ONLY_POLICY


class RootsState(StrEnum):
    """Where the root discovery stands (data-model.md, ``roots_state``)."""

    pending = "pending"
    complete = "complete"
    unavailable = "unavailable"


class _Ambiguous:
    """Several roots hold a record and none is the working directory: no root binds."""


AMBIGUOUS = _Ambiguous()


LOCAL_AUTHORITIES = frozenset({"", "localhost"})
"""The authorities of a ``file:`` URI that name this host (RFC 8089): none, or ``localhost``."""
_RAW_CONTROLS = frozenset(map(chr, (*range(0x20), 0x7F)))
"""The characters a URI never holds raw (RFC 3986): the C0 controls and DEL. ``urlsplit`` drops a raw TAB, CR or
LF and any leading control or space, so a URI with one would name another folder than the one it spells."""


def file_root(uri: str) -> Path | None:
    """The local folder a ``file:`` root URI names, parsed here rather than by ``Path.from_uri``, which Python 3.12
    lacks and which 3.13 reads ``file://host/a`` as ``//host/a``, a path POSIX resolves to ``/host/a``. None for
    a URI holding a raw control character or a leading space, which ``urlsplit`` would drop; another scheme; an
    authority other than none or ``localhost``, which names another host; a query or fragment; or a path that isn't
    absolute, starts with ``//``, doesn't decode as UTF-8 or holds a NUL. A percent-encoded character, a control
    included, is kept in the path."""
    if uri.startswith(" ") or not _RAW_CONTROLS.isdisjoint(uri):
        return None
    try:
        parts = urlsplit(uri)
        if parts.scheme.lower() != "file" or parts.netloc.lower() not in LOCAL_AUTHORITIES:
            return None
        path = unquote(parts.path, errors="strict")
    except (ValueError, UnicodeDecodeError):
        return None
    if parts.query or parts.fragment or not path.startswith("/") or path.startswith("//") or "\0" in path:
        return None
    return Path(path)


def _project_of(uri: str) -> Path | None:
    """The project folder the root ``uri`` names, or None when it names no local folder that holds a record."""
    folder = file_root(uri)
    return None if folder is None else resolve_server_project(folder, folder)


def chosen_root(uris: Iterable[str], working_directory: Path | None) -> Path | _Ambiguous | None:
    """The client root that binds (FR-026, step 2): the one ``file:`` root that holds a record, or, when several
    do, the one equal to the working directory; ``AMBIGUOUS`` when several do and none is; None when none does. A
    root that names no local folder (:func:`file_root`) counts as one that holds no record."""
    found: dict[Path, None] = {}
    for uri in uris:
        project = _project_of(uri)
        if project is not None:
            found[project] = None
    if len(found) <= 1:
        return next(iter(found), None)
    here = None if working_directory is None else resolve_server_project(None, working_directory)
    return here if here in found else AMBIGUOUS


class _Root(BaseModel):
    uri: str


class _ListedRoots(BaseModel):
    """A ``roots/list`` result read loosely, so a root of another scheme is ignored rather than failing the rest."""

    roots: list[_Root]


class RootsDiscovery:
    """The session's root discovery (research R8): its state, its one deadline, and the binding it makes. Make it
    inside the server's event loop."""

    def __init__(
        self,
        session: ServerSession,
        working_directory: Path | None,
        timeout_s: float,
        recorded: Callable[[Path], BoundProject | None],
    ) -> None:
        self._session = session
        self._working_directory = working_directory
        self._timeout_s = timeout_s
        self._recorded = recorded
        self.state = RootsState.pending
        self.deadline: float | None = None
        """The monotonic instant after which the state is ``unavailable`` if still ``pending``, once fixed."""
        self._left_pending = anyio.Event()

    def start(self, profile: ClientProfile) -> None:
        """Fix the discovery deadline, once: at the client's ``initialized``, or its first request. A client that
        can't be asked for roots has them ``unavailable`` at once, so the working directory binds."""
        if self.deadline is not None:
            return
        self.deadline = anyio.current_time() + self._timeout_s
        if not profile.advertises_roots:
            self._unavailable()

    async def ask(self, session: _SdkSession) -> None:
        """Ask the client for its roots, outside any tool call, and bind what they give. While the state is
        ``pending`` the answer has until the deadline; a later ask, on ``list_changed`` while unbound, has the
        discovery timeout. A failed or late answer makes a pending state ``unavailable``."""
        if self._session.binding() is not None:
            return
        wait = self._timeout_s
        if self.state is RootsState.pending and self.deadline is not None:
            wait = max(0.0, self.deadline - anyio.current_time())
        listed: _ListedRoots | None = None
        with anyio.move_on_after(wait):
            try:
                listed = await session.send_request(ListRootsRequest(), _ListedRoots)
            except Exception:  # noqa: BLE001 - any failed answer leaves the roots unavailable
                listed = None
        if listed is None:
            self._unavailable()
        else:
            self._found([root.uri for root in listed.roots])

    async def settled(self) -> None:
        """Wait until the state leaves ``pending``, never past the deadline, which then makes it ``unavailable``."""
        if self.state is not RootsState.pending or self._session.binding() is not None:
            return
        deadline = self.deadline if self.deadline is not None else anyio.current_time() + self._timeout_s
        with anyio.move_on_after(max(0.0, deadline - anyio.current_time())):
            await self._left_pending.wait()
        self._unavailable()

    def _unavailable(self) -> None:
        if self.state is RootsState.pending:
            self.state = RootsState.unavailable
            self._bind_working_directory()
            self._left_pending.set()

    def _found(self, uris: list[str]) -> None:
        """Bind what one completed answer selects. An answer that selects no project withdraws the binding an
        earlier answer offered, which may still wait for an open's hold (``ServerSession.withdraw``)."""
        root, source = chosen_root(uris, self._working_directory), "root"
        if root is None:
            root, source = self._recorded_working_directory(), "working_directory"
        if isinstance(root, Path):
            self._bind(root, source)
        else:
            self._session.withdraw()
        if self.state is RootsState.pending:
            self.state = RootsState.complete
            self._left_pending.set()

    def _recorded_working_directory(self) -> Path | None:
        if self._working_directory is None:
            return None
        return resolve_server_project(None, self._working_directory)

    def _bind_working_directory(self) -> None:
        folder = self._recorded_working_directory()
        if folder is not None:
            self._bind(folder, "working_directory")

    def _bind(self, folder: Path, source: str) -> None:
        """Bind ``folder`` when nothing is bound; a session already bound keeps its project (FR-028). While a
        ``project.open`` of another folder holds the session, the binding waits for it (``ServerSession.offer``)."""
        self._session.offer(folder, self._recorded, source)
