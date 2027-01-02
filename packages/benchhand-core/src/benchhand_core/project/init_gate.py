# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What confirms an ``init`` that a server's ``project.open`` would make (bead bhn-4qttp).

``project.open`` with ``init`` creates a project, and the refusal that offers it says the call needs the user. An agent
that made the call in the same script, without asking, was the owner's rc.11 walkthrough finding. In a server's
session the call carries ``init_confirmation``, which only a refusal of a ``project.open`` gives, so an agent that
reads the refusal's ``needs_user`` asks before it calls again."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from collections.abc import Mapping
from pathlib import Path

__all__ = ["InitGate"]

_TOKEN_BYTES = 16
"""The bytes of a token's digest: its 32 hex digits are the contract's ``init_confirmation`` pattern."""


class InitGate:
    """Confirms an ``init`` of a server's session: the token of a folder is a keyed digest of its resolved path,
    under a key this run made, so only a refusal of this run's ``project.open`` gives the token an ``init`` needs.
    It keeps nothing per call, and a restarted server refuses once more and gives the token again. It is a catch for
    an ``init`` the agent made without asking, not a defence against one who reads the refusal and ignores its
    ``needs_user`` (ADR-0026, decision 1)."""

    def __init__(self) -> None:
        self._key = secrets.token_bytes(32)

    def token(self, folder: Path) -> str:
        """The token that confirms an ``init`` in ``folder``, a resolved path."""
        digest = hmac.new(self._key, os.fsencode(folder), hashlib.sha256).digest()
        return digest[:_TOKEN_BYTES].hex()

    def accepts(self, folder: Path, token: str | None) -> bool:
        """Whether ``token`` is the one ``token(folder)`` gives."""
        return token is not None and hmac.compare_digest(token, self.token(folder))

    def confirmed(self, arguments: Mapping[str, object], folder: Path) -> dict[str, object]:
        """``arguments``, a next action's call on ``folder``, with the folder's token when it asks for an ``init``.
        The token is of the folder the call that the token confirms will be checked against, so the two agree."""
        if not arguments.get("init"):
            return dict(arguments)
        return {**arguments, "init_confirmation": self.token(folder)}
