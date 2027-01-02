# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``provider.list``, which ``benchhand providers`` runs through the chain (beads bhn-sdf1k, bhn-3ed7c;
spec 010, FR-036, FR-045).

It lists the providers the project selects, or with ``all`` every provider discovery found, each with its state, its
``cli`` entries and whether ``benchhand <name> <command>`` reaches them. The listing is passive: it reads spec 010's
inspection and looks for files, and it runs no program (no provider, no ``freecadcmd --version``, no Python, no uv),
opens no socket and creates no folder. So the state is what those reads show:

- ``missing`` when something the provider needs isn't there: a name collision refused its manifest, no FreeCAD
  executable is there for one that runs under FreeCAD, or its environment's last build in this process failed;
- ``unknown`` otherwise, with the reason that says what the listing couldn't see. A built environment isn't enough
  to say a provider runs: its key takes the interpreter's version and, for a release, the wheels' hashes, which only a
  run of Python and uv reads, and a provider can run programs outside it, as ``solver-calculix`` runs gmsh and ccx.
  ``benchhand <provider> probe`` starts the provider and checks it.

The contract keeps no ``ready``: a listing that starts nothing has no evidence for one (PR #1816 review r1). The
reasons and fixes are fixed text: never a path, and never what a failed build said."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Any

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.provider.listing_schema import ProviderListing, ProviderListInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.middleware.build import RunInputs
from benchhand_core.middleware.chain import PlaceholderBody
from benchhand_core.providers import ProviderHost
from benchhand_core.providers.inspection import ProviderInspection

__all__ = ["mount_of", "provider_list_body", "provider_list_factory", "state_of"]

State = tuple[str, str, str | None]
"""A provider's state, with its reason and the fix, when there is one."""

_COLLISION = "another provider of the same name won, so this one's manifest is refused"
_COLLISION_FIX = "Rename one of the providers, or deselect it in providers.select."
_BUILD_FAILED = "its environment's last build failed"
_BUILD_FIX = "Run benchhand doctor --warm to build it again."
_NOT_SELECTED = "the project doesn't select it, so nothing of it was looked at"
_NO_FREECAD = (
    "no FreeCAD executable is there: not FREECADCMD, a managed install, PATH or the usual app folders"
)
_NO_FREECAD_FIX = "Run benchhand setup to download a supported FreeCAD, or set FREECADCMD to one."
_FREECAD_BUILT_AT_START = (
    "it runs under the FreeCAD found when it starts, whose version only a launch reads, and its environment is built "
    "then, so nothing says yet that it works"
)
_SYSTEM = "it runs a program found on PATH, which a listing doesn't run"
_BUILT = (
    "its environment is built and checked, but a listing starts nothing, so whether the provider runs, and finds "
    "what it runs outside that environment, is unknown"
)
_NOT_KEYED = (
    "a listing runs neither Python nor uv, which its environment's key takes, so whether that environment is built "
    "is unknown, and so is whether the provider runs"
)
_NOT_KEYED_FIX = (
    "Run benchhand {name} probe to start it and check it, or benchhand doctor --warm to build it."
)
_PROBE_FIX = "Run benchhand {name} probe to start it and check it."
_RESERVED = "its name is a core command's, so benchhand {name} runs that command and none of the provider's"
_UNSELECTED_MOUNT = "the project doesn't select it, so its commands aren't mounted"
_REFUSED_MOUNT = "its manifest is refused, so its commands aren't mounted"
_NO_COMMANDS = "it declares no commands"


def state_of(entry: ProviderInspection, freecad_present: bool | None) -> State:
    """The state of ``entry``. ``freecad_present`` is whether a FreeCAD executable is there (``ProviderHost.
    freecad_present``), None when that can't be told without running one."""
    if entry.authorization == "refused":
        return "missing", _COLLISION, _COLLISION_FIX
    needs_freecad = entry.needs.freecad or entry.environment_kind == "freecad"
    if needs_freecad and freecad_present is False:
        return "missing", _NO_FREECAD, _NO_FREECAD_FIX
    if entry.environment.failure is not None:
        return "missing", _BUILD_FAILED, _BUILD_FIX
    if entry.authorization == "unselected":
        return "unknown", _NOT_SELECTED, None
    probe = _PROBE_FIX.format(name=entry.name)
    if entry.environment_kind == "freecad":
        return "unknown", _FREECAD_BUILT_AT_START, probe
    if entry.environment_kind == "system":
        return "unknown", _SYSTEM, probe
    if entry.environment.availability in {"ready", "prebuilt"}:
        return "unknown", _BUILT, probe
    return "unknown", _NOT_KEYED, _NOT_KEYED_FIX.format(name=entry.name)


def mount_of(entry: ProviderInspection, reserved: Collection[str]) -> str | None:
    """Why ``benchhand <name> <command>`` doesn't reach ``entry``'s commands, or None when it does: the mount's own
    rules (``benchhand.provider_commands``), a runnable provider whose name no core command takes."""
    if not entry.cli:
        return _NO_COMMANDS
    if entry.authorization == "refused":
        return _REFUSED_MOUNT
    if entry.authorization != "runnable":
        return _UNSELECTED_MOUNT
    if entry.name in reserved:
        return _RESERVED.format(name=entry.name)
    return None


def _entry(
    inspected: ProviderInspection, freecad_present: bool | None, reserved: Collection[str]
) -> dict[str, Any]:
    state, reason, fix = state_of(inspected, freecad_present)
    unmounted = mount_of(inspected, reserved)
    entry: dict[str, Any] = {
        "name": inspected.name,
        "version": inspected.version,
        "source": inspected.source.value,
        "selected": inspected.authorization == "runnable",
        "state": state,
        "reason": reason,
        "kinds": list(inspected.kinds),
        "mounted": unmounted is None,
        "commands": [
            {
                "name": item.name,
                "access": item.access.value,
                **({"summary": item.summary} if item.summary else {}),
            }
            for item in inspected.cli
        ],
    }
    if fix is not None:
        entry["fix"] = fix
    if unmounted is not None:
        entry["unmounted"] = unmounted
    return entry


def listing(host: ProviderHost, *, everything: bool, reserved: Collection[str] = ()) -> ProviderListing:
    """The listing of ``host``'s providers: the selected ones, or with ``everything`` all of them. ``reserved`` are
    the CLI's core command names, which no provider is mounted under."""
    inspected: Sequence[ProviderInspection] = host.inspect().providers
    chosen = [each for each in inspected if everything or each.authorization == "runnable"]
    present = host.freecad_present() if any(_wants_freecad(each) for each in chosen) else None
    entries = [_entry(each, present, reserved) for each in chosen]
    return ProviderListing.model_validate({"all": everything, "providers": entries})


def _wants_freecad(entry: ProviderInspection) -> bool:
    return entry.needs.freecad or entry.environment_kind == "freecad"


def provider_list_body(host: ProviderHost, reserved: Collection[str] = ()) -> ToolBody:
    """The body of ``provider.list`` over ``host``; ``reserved`` are the CLI's core command names."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, ProviderListInput):
            raise TypeError("provider.list runs only on its validated arguments")
        found = listing(host, everything=bool(arguments.all), reserved=reserved)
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
    return provider_list_body(host, getattr(inputs, "reserved_names", frozenset()))
