# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's guard of a `kernel/build` request's integer parameters against an older kernel provider (bead
bhn-ni4ib.43).

Provider protocol schema 2.9.0 keeps a part.toml integer, such as lamp-fdm's `grip_flutes = 20`, an integer on the
wire. A kernel provider built against 2.8.0 or earlier accepts that `20`, since its schema reads it as a number,
and its generated model turns it into `20.0`: the model then gets a float it didn't ask for, and it may fail, or
build other geometry that still passes. The wire protocol stays 1, so the version doesn't tell the two apart. The
feature `integer-parameters` does: a kernel provider lists it, required or optional, when it hands an integer to
its model as an integer (protocol section 3).

So the host never sends an integer parameter to a kernel provider whose negotiated features lack it. The build job
refuses each such part before its stage is sent (`kernel.build_stage`), and builds the others, which carry no
integer; `send_hook` refuses any other `kernel/build` request that holds one (`calls.py`). Either refusal is
`kernel.provider_outdated`, whose fix is to upgrade the kernel provider. Nothing is coerced: a float the part
didn't declare is never sent in its place.

An integer is a JSON integer, which Python reads as `int`. A boolean is not one, though Python's `bool` is an
`int`: both schemas carry it as a boolean. A vector's items are numbers in both schemas, so they don't count."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

from benchhand_core.providers import sinks
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.negotiation import INTEGER_PARAMETERS

if TYPE_CHECKING:
    from benchhand_core.providers.connection import HookRequest

__all__ = [
    "OUTDATED_FIX",
    "PROVIDER_OUTDATED",
    "integer_parameters",
    "outdated_build_refusal",
    "outdated_parts",
    "outdated_part_failure",
]

BUILD_HOOK = ("kernel", "build")
PROVIDER_OUTDATED = "kernel.provider_outdated"
OUTDATED = "provider-outdated"
OUTDATED_FIX = (
    f"upgrade the kernel provider to one built for provider protocol schema 2.9.0 or later, which lists "
    f"{INTEGER_PARAMETERS}"
)


def integer_parameters(parameters: Mapping[str, Any] | None) -> list[str]:
    """The names of the parameters in ``parameters`` whose value is an integer, sorted; a boolean isn't one."""
    return sorted(name for name, value in (parameters or {}).items() if type(value) is int)


def outdated_parts(parts: Iterable[Mapping[str, Any]], features: frozenset[str]) -> dict[str, list[str]]:
    """Each part of a ``parts`` stage, by its part number, that holds an integer parameter, with those parameters'
    names, when the negotiated ``features`` lack ``integer-parameters``; empty when they hold it."""
    if INTEGER_PARAMETERS in features:
        return {}
    return {
        str(part.get("pn")): names for part in parts if (names := integer_parameters(part.get("parameters")))
    }


def outdated_part_failure(pn: str, names: Iterable[str]) -> ProviderFailure:
    """`kernel.provider_outdated` for the part ``pn``, whose parameters ``names`` are integers: the provider would
    retype them as floats, so the part isn't sent."""
    listed = sinks.cap(", ".join(names), sinks.EXCERPT_BYTES)
    return ProviderFailure(
        OUTDATED,
        code=PROVIDER_OUTDATED,
        message=f"the kernel provider doesn't list {INTEGER_PARAMETERS}, so it would read {pn}'s integer "
        f"parameters {listed} as floats; the part isn't sent",
        detail={"parameters": list(names), "fix": OUTDATED_FIX},
    )


def outdated_build_refusal(request: HookRequest, features: frozenset[str]) -> ProviderFailure | None:
    """`kernel.provider_outdated` for a `kernel/build` ``parts`` request with an integer parameter to a provider
    whose negotiated ``features`` lack ``integer-parameters``, naming each such part in ``detail.parts``; None for
    any other request. The request isn't sent, so the call is UNKNOWN."""
    if (request.kind, request.hook_id) != BUILD_HOOK:
        return None
    given = request.params.get("input")
    parts = given.get("parts") if isinstance(given, dict) and given.get("stage") == "parts" else None
    if not isinstance(parts, list):
        return None
    needs = outdated_parts((part for part in parts if isinstance(part, dict)), features)
    if not needs:
        return None
    named = sinks.cap(", ".join(needs), sinks.EXCERPT_BYTES)
    return ProviderFailure(
        OUTDATED,
        code=PROVIDER_OUTDATED,
        message=f"the kernel provider doesn't list {INTEGER_PARAMETERS}, so it would read the integer parameters "
        f"of {named} as floats; the request isn't sent",
        detail={"parts": needs, "fix": OUTDATED_FIX},
    )
