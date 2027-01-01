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
- ``restart_names``: the running providers whose start-time settings changed, which the host stops once their
  running calls end and starts again at their next lease. Every other setting applies live.

Which setting is which (``restart_names``):

- Restart the provider: anything in its manifest, as parsed (its command or entry point, its environment and lock
  with the lock's sha256, its protocol range, hooks, kind, version and residency, all fixed when its process starts
  and negotiates), its manifest moving to another file or source, and ``[providers] env_passthrough``, the
  environment it is started with, which restarts every provider. A provider that is no longer runnable, unlisted or
  unselected, is stopped. A manifest edit that parses the same, such as a comment, is live.
- Live, with no restart: ``[providers] timeouts`` and every ``providers.*`` limit the host enforces. Hook deadlines
  apply from the next call; the initialize and shutdown timers, the request queue length and the stderr sizes from
  the provider's next start; the builder's and the warm pool's bounds and ``freecad.addon_fetch_timeout_s`` from
  the next build. ``[providers] manifests`` and ``select`` are live for the providers they leave as they were.
  Every other table, such as ``[project]``, ``[git]``, ``[flow]`` and ``[checks]``, and every limit outside
  ``providers.*``, isn't a provider input: the host adopts the new bytes and its providers run on.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.config.limits import resolve_limits
from benchhand_core.providers.diagnostics import ProviderFailure, host_failure
from benchhand_core.providers.inputs import MANIFEST_CHANGED

if TYPE_CHECKING:
    from benchhand_contracts import Finding
    from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig

    from benchhand_core.config.load import LoadedConfig
    from benchhand_core.providers.discovery import DiscoveredProvider, Discovery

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


def restart_names(held: Discovery, found: Discovery) -> frozenset[str]:
    """The runnable providers of ``held`` that must be stopped, so that their next lease starts them under
    ``found``: each whose start-time settings changed, and each that is no longer runnable (see the module)."""
    if held.settings.env_passthrough != found.settings.env_passthrough:
        return frozenset(each.name for each in held.providers)
    now = {each.name: _start_inputs(each) for each in found.providers}
    return frozenset(each.name for each in held.providers if now.get(each.name) != _start_inputs(each))


def restart_unfinished(name: str, seconds: float) -> ProviderFailure:
    """The refusal of a reload or a lease that waited ``seconds`` for the restart of ``name`` and gave up."""
    return host_failure(
        MANIFEST_CHANGED,
        f"the settings changed how {name} starts, and its running calls didn't end within {seconds:g} s, so the "
        f"call is refused and {name} runs on as it was started",
        detail={"fix": f"Call again once the running calls of {name} end: the next call restarts it."},
    )


def restarted_since_start(name: str) -> ProviderFailure:
    """The refusal of a stage's reuse when ``name`` was restarted under changed settings since its build began: the
    key preflight gave at the start no longer names the provider the stage would run on."""
    return host_failure(
        MANIFEST_CHANGED,
        f"the settings changed how {name} starts while the build ran, so its stored parts aren't reused under the "
        "key the build began with",
        detail={"fix": "Build again: the next build keys its parts to the provider as it runs now."},
    )


def reload_unfinished(seconds: float) -> ProviderFailure:
    """The refusal of a call that waited ``seconds`` for another call's reload of the settings and gave up."""
    return host_failure(
        MANIFEST_CHANGED,
        f"another call is loading the changed settings and didn't finish within {seconds:g} s, so the call is "
        "refused",
        detail={"fix": "Call again once the running calls end."},
    )


def _start_inputs(provider: DiscoveredProvider) -> tuple[object, ...]:
    """What a provider's process is started from: its parsed manifest, where it was read and how it was found."""
    return provider.manifest, provider.path, provider.source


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
