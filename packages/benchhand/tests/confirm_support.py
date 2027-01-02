# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The user's yes to an ``init`` that a server's ``project.open`` refuses until they give it (bead bhn-4qttp).

A server refuses ``project.open`` with ``init`` in a folder that holds no project, ``project.init_unconfirmed``, and
names the call that carries the confirming ``init_confirmation`` as its next action, which needs the user. A test client
stands for an agent whose user said yes: :func:`confirming` sends the call, and on that refusal sends the next
action's call. The tests of the refusal itself send through the client's own ``ask``."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

INIT_UNCONFIRMED = "project.init_unconfirmed"


def confirming(
    ask: Callable[..., dict[str, Any]], tool: str, arguments: dict[str, Any], *rest: Any
) -> dict[str, Any]:
    """The envelope of ``ask(tool, arguments, *rest)``; an ``init`` refused as unconfirmed is sent again with the
    arguments its refusal gave."""
    envelope = ask(tool, arguments, *rest)
    if tool != "project.open" or not arguments.get("init"):
        return envelope
    if [finding["code"] for finding in envelope.get("findings", [])] != [INIT_UNCONFIRMED]:
        return envelope
    [action] = envelope["next_actions"]
    assert action["tool"] == tool and action["needs_user"] is True, action
    return ask(tool, {**arguments, **action["arguments"]}, *rest)
