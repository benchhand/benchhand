# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 010's host timers and bounds, declared for the limit registry (010 FR-004, FR-019, FR-022, FR-075;
research R9; ADR-0024), fields of the ``providers`` table in ``benchhand.toml``. Spec 010's runtime isn't built
yet, so this spec's loader, which reads that table, declares them for it.

Each entry's default and minimum come from its generated field in ``provider/settings``, and each ceiling is
derived (ADR-0024, decision 7): 16 times the default. The one stated ceiling is the stderr tail's: the ring's
minimum, so a tail always fits the ring (research R9). That is why the ring's minimum equals its default: a project
can only raise it. Each layer overrides the ones below it within that range
(ADR-0026). The config package doesn't import this module; the registry loads it."""

from __future__ import annotations

from types import MappingProxyType

from benchhand_contracts.models.config.limits_schema import LimitUnit
from benchhand_contracts.models.provider.settings_schema import (
    ProviderSettings,
)

from benchhand_core.config.limits import LimitEntry, ResolvedLimits

OWNER = "010"

STDERR_RING = LimitEntry("providers.stderr_ring_bytes", OWNER, ProviderSettings, LimitUnit.bytes)
"""The provider's standard error the host keeps (FR-004): default 64 KiB, minimum 64 KiB, ceiling 1 MiB."""

LIMITS: tuple[LimitEntry, ...] = (
    LimitEntry("providers.hook_timeout_s", OWNER, ProviderSettings, LimitUnit.seconds),
    LimitEntry("providers.long_hook_timeout_s", OWNER, ProviderSettings, LimitUnit.seconds),
    LimitEntry("providers.initialize_timeout_s", OWNER, ProviderSettings, LimitUnit.seconds),
    LimitEntry("providers.shutdown_timeout_s", OWNER, ProviderSettings, LimitUnit.seconds),
    STDERR_RING,
    LimitEntry(
        "providers.stderr_tail_bytes",
        OWNER,
        ProviderSettings,
        LimitUnit.bytes,
        # The tail is cut from the ring, so it can't pass the ring's smallest size (research R9).
        stated_ceiling=STDERR_RING.minimum,
    ),
    LimitEntry("providers.build_timeout_s", OWNER, ProviderSettings, LimitUnit.seconds),
    LimitEntry("providers.build_lock_wait_s", OWNER, ProviderSettings, LimitUnit.seconds),
    LimitEntry("providers.download_timeout_s", OWNER, ProviderSettings, LimitUnit.seconds),
    LimitEntry("providers.download_max_bytes", OWNER, ProviderSettings, LimitUnit.bytes),
    LimitEntry("providers.warm_pool_size", OWNER, ProviderSettings, LimitUnit.entries),
    LimitEntry("providers.build_queue_keys", OWNER, ProviderSettings, LimitUnit.entries),
    LimitEntry("providers.request_queue_length", OWNER, ProviderSettings, LimitUnit.entries),
)
"""Spec 010's thirteen entries, research R9's table. The registry loads them; this module registers nothing.
The host reads each one's resolved value: the provider host takes the timers, the queue lengths and the warm-up's
sizes from the limits it resolves with the run's ``--limit`` values, and the environment builder takes its own from the
limits of the project it builds for."""

# The runtime's deadlines (`providers/deadlines.py`) read a hook's deadline from the `providers.timeouts` overrides,
# `<provider>:<method>` then `<method>`, before the class deadlines above. An override the loader refused, one over its
# class ceiling or for no hook kind refuses the call with the loader's settings finding, naming the file and the
# parent key only, before any deadline is picked; it never falls back to the class deadline (spec 009, FR-073).

ENTRIES = MappingProxyType({entry.name: entry for entry in LIMITS})
"""Each entry by its name."""


def stderr_sizes(limits: ResolvedLimits) -> tuple[int, int]:
    """The resolved ring and tail sizes of a provider's standard error, in bytes (FR-004, FR-072, FR-074), for
    ``ProviderProcess(stderr_ring_bytes=..., stderr_tail_bytes=...)``."""
    return (
        limits.values["providers.stderr_ring_bytes"].value,
        limits.values["providers.stderr_tail_bytes"].value,
    )
