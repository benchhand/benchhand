# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``cli/run`` hook, typed as the contract defines it (protocol 1.2, ``CliRunParams``).

A provider declares each ``cli`` entry in its manifest and registers a handler for it with
:meth:`Provider.cli`. The runtime routes each ``cli/run`` request to the handler of ``input.command``; the
handler gets the whole ``CliRunParams``, so ``params.input.command`` and ``params.input.args`` are typed.
"""

from __future__ import annotations

from collections.abc import Callable

from benchhand_contracts.models.provider.protocol_schema import CliRunParams, HookResultBase

from . import contract
from .context import Context
from .errors import ProtocolError

CliHandler = Callable[[CliRunParams, Context], HookResultBase]


class CliCommands:
    """The handlers of one provider's ``cli`` entries, by command name."""

    def __init__(self) -> None:
        self._handlers: dict[str, CliHandler] = {}

    def add(self, command: str, handler: CliHandler) -> None:
        """Register ``handler`` for ``command``, a name the manifest's ``cli`` table declares."""
        found = contract.check("CliRunInput", {"command": command, "args": []})
        if found:
            raise ValueError(f"{command!r} is not a cli command name: {found[0].message}")
        if command in self._handlers:
            raise ValueError(f"cli command registered twice: {command}")
        self._handlers[command] = handler

    def __bool__(self) -> bool:
        return bool(self._handlers)

    def run(self, params: CliRunParams, ctx: Context) -> HookResultBase:
        """The ``cli/run`` hook: call the handler of ``params.input.command``."""
        handler = self._handlers.get(params.input.command)
        if handler is None:
            raise ProtocolError(
                "invalid-params",
                f"no cli command {params.input.command}",
                detail={"command": params.input.command},
            )
        return handler(params, ctx)
