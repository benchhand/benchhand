# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a provider host's live reload decides from a fresh load of its settings and a fresh discovery (bead
bhn-krsec; spec 010, FR-004, FR-019, FR-066; ADR-0026).

The host keeps the exact bytes of every settings and manifest file discovery validated. When one of them differs,
or its path leads to another file, the host loads the settings again and runs discovery again
(``ProviderHost.check_inputs``). This module judges the result:

- ``invalid_settings`` and ``invalid_discovery``: the refusal of a load or a discovery that no longer validates,
  naming the file and the error. The host keeps what it had, and the next call tries again, so the server is usable
  again once the file is fixed.
- ``restart_names``: the running providers whose launch digest changed (``snapshot.launch_digest``), which the
  host stops once their running calls end and starts again at their next lease. Every other setting applies live.

Which setting is which (``restart_names``):

- Restart the provider: anything in its manifest, as parsed (its command or entry point, its environment and lock
  with the lock's sha256, its protocol range, hooks, kind, version and residency, all fixed when its process starts
  and negotiates), its manifest moving to another file or source, and ``[providers] env_passthrough``, the
  environment it is started with, which restarts every provider. A provider that is no longer runnable, unlisted or
  unselected, is stopped. A manifest edit that parses the same, such as a comment, is live.
- Live, with no restart: ``[providers] timeouts`` and every ``providers.*`` limit the host enforces, taken in the
  same step as the new snapshot, so a call admitted after it reads the new bounds. Hook deadlines apply from the
  next call; the initialize and shutdown timers, the request queue length and the stderr sizes from the provider's
  next start; the builder's and the warm pool's bounds and ``freecad.addon_fetch_timeout_s`` from the next build
  or admission, and a smaller pool's extra workers end once their job does. ``[providers] manifests`` and
  ``select`` are live for the providers they leave as they were.
- Not the host's: every other table, such as ``[project]``, ``[git]``, ``[flow]`` and ``[checks]``, is read by its
  tool from the file at the call. The ``chain.*`` and ``server.*`` limits are the binding snapshot's (spec 014,
  FR-040, FR-056): the chain and the transport take them at the start or the bind, and an edit of them applies
  from the next start or bind, never live.

A restart waits for the running leases of each provider it stops, all within one ``RELOAD_WAIT_SECONDS``. When the
wait runs out for one of them, the reload is refused and the host keeps its snapshot, but a provider of the same
reload whose wait had already ended stays stopped: its next lease starts it again, under the snapshot the host kept.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.config.limits import resolve_limits
from benchhand_core.providers.diagnostics import ProviderFailure, host_failure
from benchhand_core.providers.inputs import MANIFEST_CHANGED, RELOAD_ACTION

if TYPE_CHECKING:
    from benchhand_contracts import Finding
    from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig

    from benchhand_core.config.load import LoadedConfig
    from benchhand_core.providers.discovery import Discovery

RELOAD_WAIT_SECONDS = 60.0
"""How long a reload waits for the running calls of a provider it restarts to end, and how long a lease of that
provider waits for the restart: past it the call is refused and the provider runs on as it was started."""


def invalid_settings(
    loaded: LoadedConfig[BenchhandConfig], cli: Mapping[str, int] | None
) -> ProviderFailure | None:
    """The refusal of a fresh load of the settings that resolves with an error: a file that gave no layer, a
    refused value or a limit out of range, whose fallback value would hide it. None when it resolves cleanly."""
    limits = resolve_limits(loaded.layers, cli)
    found = [*loaded.unusable, *(each for each in (*loaded.findings, *limits.findings) if _error(each))]
    return None if not found else _invalid(found[0], "a benchhand.toml")


def invalid_discovery(held: Discovery, found: Discovery) -> ProviderFailure | None:
    """The refusal of a fresh discovery that reports an error the session's didn't, such as a manifest that no
    longer parses or a selection of a provider that isn't there. None when it reports no new error."""
    new = next((each for each in found.findings if _error(each) and each not in held.findings), None)
    return None if new is None else _invalid(new, "a provider manifest")


def restart_names(held: Mapping[str, str], found: Mapping[str, str]) -> frozenset[str]:
    """The runnable providers of ``held``, launch digests by name (``HostSnapshot.launches``), that must be stopped
    so that their next lease starts them under ``found``: each whose launch digest changed, and each that is no
    longer runnable (see the module)."""
    return frozenset(name for name, digest in held.items() if found.get(name) != digest)


def launch_changed(name: str) -> ProviderFailure:
    """The refusal of a lease whose call opened the inputs of another launch of ``name`` than the host holds now: a
    reload took a change to how ``name`` starts while the call opened its files, so the call's bytes aren't the ones
    the host validated."""
    return host_failure(
        MANIFEST_CHANGED,
        f"the settings changed how {name} starts while the call opened its files, so the call is refused",
        detail={"fix": RELOAD_ACTION},
    )


def restart_unfinished(name: str, seconds: float) -> ProviderFailure:
    """The refusal of a reload or a lease that waited ``seconds`` for the restart of ``name`` and gave up."""
    return host_failure(
        MANIFEST_CHANGED,
        f"the settings changed how {name} starts, and its running calls didn't end within {seconds:g} s, so the "
        f"call is refused and {name} runs on as it was started",
        detail={"fix": f"Call again once the running calls of {name} end: the next call restarts it."},
    )


def relaunched(name: str) -> ProviderFailure:
    """The refusal of a reuse or a publication when the host took a change to how ``name`` starts since its build
    began: the key the build gave at its start no longer names the provider that would run now."""
    return host_failure(
        MANIFEST_CHANGED,
        f"the host took a change to how {name} starts since the build began, so no key the build gave at its start "
        f"names {name} as it runs now",
        detail={"fix": "Build again: the next build keys its parts to the provider as it runs now."},
    )


def snapshot_moved() -> ProviderFailure:
    """The refusal of a check that began on one of the host's snapshots and would judge another: the host took a
    changed settings or manifest file while the caller ran, so its result names no one snapshot."""
    return host_failure(
        MANIFEST_CHANGED,
        "the host took a changed settings or manifest file while the check ran, so it judges none of them",
        detail={"fix": "Run the check again: it judges the settings and manifests the host holds then."},
    )


def reload_unfinished(seconds: float) -> ProviderFailure:
    """The refusal of a call that waited ``seconds`` for another call's reload of the settings and gave up."""
    return host_failure(
        MANIFEST_CHANGED,
        f"another call is loading the changed settings and didn't finish within {seconds:g} s, so the call is "
        "refused",
        detail={"fix": "Call again once the running calls end."},
    )


def _error(finding: Finding) -> bool:
    return finding.severity is Severity.error


def _invalid(finding: Finding, fallback: str) -> ProviderFailure:
    """The refusal of a changed file that fails validation with ``finding``, naming the file and the error."""
    file = finding.path or finding.host_path or finding.subject or fallback
    fix = f"Fix {file}, then call again: the next call loads it again."
    return host_failure(
        MANIFEST_CHANGED,
        f"{file} changed and no longer validates ({finding.code}: {finding.message}), so the call is refused and "
        "the providers keep the settings they had",
        detail={"fix": fix if finding.action is None else f"{finding.action} {fix}"},
    )
