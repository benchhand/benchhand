# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``provider.list``, which ``benchhand providers`` runs through the chain (beads bhn-sdf1k, bhn-3ed7c;
spec 010, FR-036, FR-045).

It lists the providers the project selects, or with ``all`` every provider discovery found, each with its state and its
``cli`` entries, from spec 010's inspection, which starts no provider. The state is what can be known without starting
one, and is never ``ready`` on a guess:

- ``missing`` when something the provider needs isn't there: a name collision refused its manifest, the FreeCAD it
  runs under isn't found, or its environment's last build failed;
- ``ready`` when its environment is built in the cache now (read from its manifest and lock, ``environment_ready``)
  and nothing it needs is missing;
- ``unknown`` otherwise: the environment isn't built yet, so the first call builds it, or nothing could be read. The
  reason says which, and ``benchhand <provider> probe`` starts the provider and checks it.

A ``freecad`` provider's environment is built when it starts, under the FreeCAD found then, so it is never ``ready``
here, and ``missing`` with no FreeCAD or a FreeCAD the list doesn't hold (``unknown``). The reasons and fixes are fixed
text: never a path, and never what a failed build said."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.provider.listing_schema import ProviderListing, ProviderListInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.middleware.build import RunInputs
from benchhand_core.middleware.chain import PlaceholderBody
from benchhand_core.providers import ProviderHost
from benchhand_core.providers.environments.freecad import FreeCADInterpreter, FreeCADNotFound, is_listed
from benchhand_core.providers.inspection import ProviderInspection

__all__ = ["provider_list_body", "provider_list_factory", "state_of"]

State = tuple[str, str | None, str | None]
"""A provider's state, with the reason and the fix of one that isn't ready."""

_COLLISION = "another provider of the same name won, so this one's manifest is refused"
_COLLISION_FIX = "Rename one of the providers, or deselect it in providers.select."
_BUILD_FAILED = "its environment's last build failed"
_BUILD_FIX = "Run benchhand doctor --warm to build it again."
_NOT_SELECTED = "the project doesn't select it, so nothing of it was looked at"
_NOT_BUILT = "its environment isn't built yet: the first call builds it"
_NOT_BUILT_FIX = (
    "Run benchhand doctor --warm to build it now, or benchhand {name} probe to start it and check it."
)
_UNLISTED = "the FreeCAD found isn't on the supported list, so what runs under it is unknown"
_UNLISTED_FIX = "Run benchhand setup to download a supported FreeCAD."
_NO_FREECAD_FIX = "Run benchhand setup to download a supported FreeCAD, or set FREECADCMD to one."
_FREECAD_BUILT_AT_START = (
    "its environment is built when it starts, under the FreeCAD found then, so nothing says yet that it works"
)
_SYSTEM = "it runs a program found on PATH, which a listing doesn't look for"
_PROBE_FIX = "Run benchhand {name} probe to start it and check it."


def state_of(
    entry: ProviderInspection, selection: FreeCADInterpreter | FreeCADNotFound | None, built: bool | None
) -> State:
    """The state of ``entry``: ``selection`` is the FreeCAD the locator finds (None when none was asked for), and
    ``built`` whether its environment is in the cache now (None when that couldn't be told)."""
    if entry.authorization == "refused":
        return "missing", _COLLISION, _COLLISION_FIX
    needs_freecad = entry.needs.freecad or entry.environment_kind == "freecad"
    if needs_freecad and isinstance(selection, FreeCADNotFound):
        return "missing", selection.reason, _NO_FREECAD_FIX
    if needs_freecad and isinstance(selection, FreeCADInterpreter) and not is_listed(selection.status):
        return "unknown", _UNLISTED, _UNLISTED_FIX
    if entry.environment.failure is not None:
        return "missing", _BUILD_FAILED, _BUILD_FIX
    if entry.authorization == "unselected":
        return "unknown", _NOT_SELECTED, None
    probe = _PROBE_FIX.format(name=entry.name)
    if entry.environment_kind == "freecad":
        return "unknown", _FREECAD_BUILT_AT_START, probe
    if entry.environment_kind == "system":
        return "unknown", _SYSTEM, probe
    if built:
        return "ready", None, None
    return "unknown", _NOT_BUILT, _NOT_BUILT_FIX.format(name=entry.name)


def _entry(
    inspected: ProviderInspection, selection: FreeCADInterpreter | FreeCADNotFound | None, built: bool | None
) -> dict[str, Any]:
    state, reason, fix = state_of(inspected, selection, built)
    entry: dict[str, Any] = {
        "name": inspected.name,
        "version": inspected.version,
        "source": inspected.source.value,
        "selected": inspected.authorization == "runnable",
        "state": state,
        "kinds": list(inspected.kinds),
        "commands": [
            {
                "name": item.name,
                "access": item.access.value,
                **({"summary": item.summary} if item.summary else {}),
            }
            for item in inspected.cli
        ],
    }
    if reason is not None:
        entry["reason"] = reason
    if fix is not None:
        entry["fix"] = fix
    return entry


def listing(host: ProviderHost, *, everything: bool) -> ProviderListing:
    """The listing of ``host``'s providers: the selected ones, or with ``everything`` all of them."""
    inspected: Sequence[ProviderInspection] = host.inspect().providers
    chosen = [each for each in inspected if everything or each.authorization == "runnable"]
    selection = host.freecad_selection() if any(_wants_freecad(each) for each in chosen) else None
    entries = [
        _entry(
            each, selection, host.environment_ready(each.name) if each.authorization == "runnable" else None
        )
        for each in chosen
    ]
    return ProviderListing.model_validate({"all": everything, "providers": entries})


def _wants_freecad(entry: ProviderInspection) -> bool:
    return entry.needs.freecad or entry.environment_kind == "freecad"


def provider_list_body(host: ProviderHost) -> ToolBody:
    """The body of ``provider.list`` over ``host``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, ProviderListInput):
            raise TypeError("provider.list runs only on its validated arguments")
        found = listing(host, everything=bool(arguments.all))
        return build(
            ResultParts(
                status=EnvelopeStatus.ok,
                payload=found.model_dump(mode="json", by_alias=True, exclude_none=True),
            )
        )

    return body


def provider_list_factory(inputs: RunInputs) -> ToolBody:
    """The body over the run's provider host. An edge with no host, such as a run outside a project, binds none."""
    host = getattr(inputs, "providers", None)
    if not isinstance(host, ProviderHost):
        return PlaceholderBody("provider.list")
    return provider_list_body(host)
