# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD provider on benchhand-provider (spec 015, FR-026, FR-043, FR-056).

It declares only what the shipped manifest declares: the kind ``cli`` and its ``probe`` entry. No ``cad-app`` hook
is defined here (FR-032), and the provider isn't resident (FR-043). Until the probe's body lands (spec 015, T018),
``probe`` answers coverage ``unknown`` with that reason, never a pass.
"""

from __future__ import annotations

from importlib.metadata import version

from benchhand_contracts.models.provider.protocol_schema import Status
from benchhand_provider import (
    CliRunParams,
    Context,
    Coverage,
    HookResultBase,
    Needs,
    Provider,
    ProviderOptions,
)

NAME = "freecad"
PROBE = "probe"


def probe(_params: CliRunParams, _ctx: Context) -> HookResultBase:
    reason = "the FreeCAD probe isn't built yet, so nothing was checked"
    return HookResultBase(coverage=Coverage(status=Status.unknown, reason=reason), artifacts=[])


def make_provider() -> Provider:
    """The provider with its ``probe`` entry registered, as the manifest lists it."""
    provider = Provider(
        NAME,
        version("benchhand-freecad"),
        ProviderOptions(needs=Needs(freecad=True, chromium=False, network=False), max_in_flight=1),
    )
    provider.cli(PROBE)(probe)
    return provider
