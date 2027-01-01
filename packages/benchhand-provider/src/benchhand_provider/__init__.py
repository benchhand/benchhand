# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand-provider: the runtime for benchhand providers (provider protocol 1).

A provider registers its hooks on a :class:`Provider` and calls :meth:`Provider.run`::

    provider = Provider("store-fs", "1.0.0")

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        ...

    @provider.cli("probe")
    def probe(params: CliRunParams, ctx: Context) -> HookResultBase:
        ...  # params.input.command == "probe", params.input.args: the words after it

    if __name__ == "__main__":
        provider.run()

A provider whose own imports may write to standard output calls :func:`claim_stdout` before them. One whose hooks
start child processes or scratch files that must not outlive it registers a quick function to end them with
:meth:`Provider.at_exit`: the process exits at once at ``exit`` or end of input, hooks still running, once
those functions have run or ``AT_EXIT_SECONDS`` have passed.

:mod:`benchhand_provider.framing` and :mod:`benchhand_provider.contract` import nothing else of the runtime,
so the host's side of the connection uses the same framing and validator (research R4).
:mod:`benchhand_provider.sheet_text` imports only its generated table, :mod:`benchhand_provider.sheet_glyphs`, so the
drawing provider and the core's record checks set a sheet's text with one measure. The names below load on first use,
so importing any of those loads no more of the runtime.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from benchhand_contracts.models.provider.protocol_schema import (
        Artifact,
        CliRunParams,
        Coverage,
        HookParamsBase,
        HookResultBase,
        Needs,
    )

    from .context import Context
    from .errors import ExternalMissing, InputUnsupported, ProtocolError, RequestCancelled, RuleViolation
    from .provider import AT_EXIT_SECONDS, Provider, ProviderOptions, claim_stdout

_SCHEMA = "benchhand_contracts.models.provider.protocol_schema"
_FROM = {
    **dict.fromkeys(
        ("Artifact", "CliRunParams", "Coverage", "HookParamsBase", "HookResultBase", "Needs"), _SCHEMA
    ),
    "Context": ".context",
    **dict.fromkeys(
        ("ExternalMissing", "InputUnsupported", "ProtocolError", "RequestCancelled", "RuleViolation"),
        ".errors",
    ),
    **dict.fromkeys(("AT_EXIT_SECONDS", "Provider", "ProviderOptions", "claim_stdout"), ".provider"),
}
"""Where each exported name lives."""


def __getattr__(name: str) -> Any:
    module = _FROM.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module, __name__), name)
    globals()[name] = value
    return value


__all__ = [
    "AT_EXIT_SECONDS",
    "Artifact",
    "CliRunParams",
    "Context",
    "Coverage",
    "ExternalMissing",
    "HookParamsBase",
    "HookResultBase",
    "InputUnsupported",
    "Needs",
    "ProtocolError",
    "Provider",
    "ProviderOptions",
    "RequestCancelled",
    "RuleViolation",
    "claim_stdout",
]
