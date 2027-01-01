# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a provider host holds of its settings and providers at one time: one immutable snapshot per validated
adoption (bead bhn-krsec; spec 010, FR-019, FR-066; ADR-0026).

The host's first discovery, each reload it takes (``ProviderHost.check_inputs``) and the server's own settings write
it takes (``ProviderHost.adopt_settings``) each make a new ``HostSnapshot`` with the next ``generation``. Nothing in a
snapshot changes after it is made.

``launches`` holds, for each runnable provider, the digest of what its process is started from
(``launch_digest``): its parsed manifest, where it was read and how it was found, and ``[providers]
env_passthrough``, the environment it is started with: the names, and a digest of the values this process gives
them, never the values. A change to any of them is a launch change, which the host adopts only at its admission
barrier, once no work admitted under the old launch runs (``ProviderHost.admit``). Every other setting is live.
What a build, a warm-up or the doctor credits to a provider carries that digest, so a stored result is reused only
under the launch that made it. A manifest edit that parses the same, such as a comment, keeps the digest, so it
restarts nothing and keeps the reuse."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
    from benchhand_contracts.models.provider.settings_schema import ProviderSettings

    from benchhand_core.config.limits import ResolvedLimits
    from benchhand_core.config.load import LoadedConfig
    from benchhand_core.providers.deadlines import DeadlinePolicy
    from benchhand_core.providers.discovery import DiscoveredProvider, Discovery


def launch_digest(
    provider: DiscoveredProvider, settings: ProviderSettings, environ: Mapping[str, str] | None = None
) -> str:
    """The sha256 of what ``provider``'s process is started from: its parsed manifest, its real path and source, the
    ``env_passthrough`` names of ``settings`` and the sha256 of the values ``environ`` (this process's environment by
    default) gives the ones that are set, which the process inherits."""
    names = sorted(settings.env_passthrough or ())
    source = os.environ if environ is None else environ
    values = [[name, source[name]] for name in names if name in source]
    document = {
        "manifest": provider.manifest.model_dump(mode="json", by_alias=True),
        "path": str(provider.path),
        "source": provider.source.value,
        "env_passthrough": names,
        "env_values": hashlib.sha256(json.dumps(values).encode()).hexdigest(),
    }
    return hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest()


def launch_digests(discovery: Discovery) -> dict[str, str]:
    """The launch digest of each runnable provider of ``discovery``, by name."""
    return {each.name: launch_digest(each, discovery.settings) for each in discovery.providers}


@dataclass(frozen=True)
class HostSnapshot:
    """One validated adoption of the settings and the providers: the loaded settings, the discovery made from them,
    the limits and the deadline policy they resolve to, and each runnable provider's launch digest."""

    generation: int
    loaded: LoadedConfig[BenchhandConfig]
    discovery: Discovery
    limits: ResolvedLimits
    policy: DeadlinePolicy
    addon_fetch_timeout_s: float
    launches: Mapping[str, str]

    def launch(self, name: str) -> str | None:
        """The launch digest of the runnable provider ``name``, or None when it isn't runnable here."""
        return self.launches.get(name)

    def provider(self, name: str) -> DiscoveredProvider | None:
        """The runnable provider ``name`` of this snapshot, or None."""
        return next((each for each in self.discovery.providers if each.name == name), None)
