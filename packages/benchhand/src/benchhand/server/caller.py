# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the edge builder takes from the server before the SDK loads (spec 014, FR-025, FR-029): the session id and
the ``ClientState`` port over the calling client's profile. Nothing here imports the MCP SDK, so a command of the
CLI doesn't load it (``benchhand.server.session`` holds the profile itself)."""

from __future__ import annotations

import contextvars
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Protocol

__all__ = ["CallingClient", "new_session_id"]

SESSION_ID_BYTES = 32


def new_session_id() -> str:
    """A fresh server session id: 32 random bytes, URL-safe, holding no path, time or count (FR-025)."""
    return secrets.token_urlsafe(SESSION_ID_BYTES)


class _Profile(Protocol):
    @property
    def read_only(self) -> bool: ...


_CALLER: contextvars.ContextVar[_Profile | None] = contextvars.ContextVar("benchhand_caller", default=None)


class CallingClient:
    """The server's ``ClientState``: the profile of the client whose call runs in the current context, which the
    server sets around each call (:meth:`calling`), so one client's sandbox state never reaches another client's
    call (FR-029). Outside a call no client is calling, and nothing is read-only."""

    def read_only(self) -> bool:
        profile = _CALLER.get()
        return profile is not None and profile.read_only

    @contextmanager
    def calling(self, profile: _Profile) -> Iterator[None]:
        """Run the block as a call of the client of ``profile``."""
        token = _CALLER.set(profile)
        try:
            yield
        finally:
            _CALLER.reset(token)
