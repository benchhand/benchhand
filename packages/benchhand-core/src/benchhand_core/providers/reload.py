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
- ``vanished_settings``: the refusal of a load that finds the project's ``benchhand.toml`` gone where the session read
  one. A write of the file displaces it before it installs the new one, so a load in that window finds none; taken
  as the settings, it would hide the file for good, since nothing looks for a file that wasn't read. The host keeps
  what it had, and the next call loads the file that is back (bead bhn-lpg45).
- ``restart_names``: the running providers whose launch digest changed (``snapshot.launch_digest``), which the
  host stops when it adopts the change and starts again at their next lease. Every other setting but a limit
  applies live.
- ``limit_change``: the refusal of a changed limit, naming it: the server binding and the build read every limit
  when the server starts, so it applies when the server restarts (PR #1784 review r1).

Which setting is which (``restart_names``):

- Restart the provider: anything in its manifest, as parsed (its command or entry point, its environment and lock
  with the lock's sha256, its protocol range, hooks, kind, version and residency, all fixed when its process starts
  and negotiates), its manifest moving to another file or source, and ``[providers] env_passthrough``, the
  environment it is started with, which restarts every provider. A provider that is no longer runnable, unlisted or
  unselected, is stopped. A manifest edit that parses the same, such as a comment, is live.
- Live, with no restart: ``[providers] timeouts``, taken in the same step as the new snapshot, so a call admitted
  after it reads the new deadlines; hook deadlines apply from the next call. ``[providers] manifests`` and
  ``select`` are live for the providers they leave as they were.
- Restart the server: every registered limit, the ``providers.*``, ``kernel.*``, ``freecad.*``, ``chain.*`` and
  ``server.*`` ones alike. The server binding, the build, the builder and the warm pool read them when the server
  starts, so an edit of one is refused with ``limit_change`` and the host keeps what it had (PR #1784 review r1).
- Not the host's: every other table, such as ``[project]``, ``[git]``, ``[flow]`` and ``[checks]``, is read by its
  tool from the file at the call.

A launch change goes through the host's admission barrier (``ProviderHost.admit``). The host queues the validated
snapshot, admits no new build, lease or warm-up under the old launch, and adopts the change once the work it
admitted before has ended, nested leases, cache writes and solver credit included. A caller held back longer than
``RELOAD_WAIT_SECONDS`` is refused with ``held_back``, and the queued change is still adopted when the running
work ends. No build, lease or warm-up spans two launches.

A doctor or setup run judges one snapshot taken inside one admission (``ProviderHost.evidence``). A change taken or
queued while it runs supersedes what it judged: ``change_pending`` says so, and ``is_pending`` tells it from a
refusal, so the run reports that a change is pending rather than pass on the launch the change replaces.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import TYPE_CHECKING

from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.providers.diagnostics import ProviderFailure, host_failure
from benchhand_core.providers.inputs import MANIFEST_CHANGED, RELOAD_ACTION

if TYPE_CHECKING:
    from benchhand_contracts import Finding
    from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig

    from benchhand_core.config.load import LoadedConfig
    from benchhand_core.providers.discovery import Discovery

RELOAD_WAIT_SECONDS = 60.0
"""How long the admission barrier holds a caller back while a queued launch change waits for the work admitted
under the old launch to end: past it the call is refused, and the change stays queued."""

RESTART_ACTION = "Restart the benchhand server: the change applies when it restarts."
"""The finding's ``action`` for a limit change, which the running server keeps as it was started."""

VANISHED_ACTION = (
    "Restore the project's benchhand.toml, and the next call loads it, checks it and takes it when it is valid; or, "
    "to run without it, restart the benchhand server."
)
"""The finding's ``action`` for a project ``benchhand.toml`` that is gone: the host keeps refusing until the file is
back, so a deliberate deletion applies only when the server restarts."""


def invalid_settings(
    loaded: LoadedConfig[BenchhandConfig], cli: Mapping[str, int] | None
) -> ProviderFailure | None:
    """The refusal of a fresh load of the settings that resolves with an error: a file that gave no layer, a
    refused value or a limit out of range, whose fallback value would hide it. None when it resolves cleanly."""
    limits = resolve_limits(loaded.layers, cli)
    found = [*loaded.unusable, *(each for each in (*loaded.findings, *limits.findings) if _error(each))]
    return None if not found else _invalid(found[0], "a benchhand.toml")


def vanished_settings(
    held: LoadedConfig[BenchhandConfig], loaded: LoadedConfig[BenchhandConfig]
) -> ProviderFailure | None:
    """The refusal of a fresh load, ``loaded``, that read no file at a path of the project's ``benchhand.toml`` that
    ``held`` read. None when every such file was read again, whatever its bytes: a changed one is judged by the rest of
    the reload. The user's file is left out, as it is optional. The host keeps its settings while the file is gone, so
    the refusal says to restore it, or to restart the server to run without it."""
    now = {each.file for each in loaded.reads}
    if all(each.file in now for each in held.reads if each.in_project):
        return None
    return host_failure(
        MANIFEST_CHANGED,
        "the project's benchhand.toml is gone since the host validated it, so the call is refused",
        detail={"fix": VANISHED_ACTION},
    )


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
    """The refusal of a lease or a warm-up whose call opened the inputs of another launch of ``name`` than the host
    holds now: the host adopted a change to how ``name`` starts between the call's opening of its files and its
    admission, so the call's bytes aren't the ones the host holds."""
    return host_failure(
        MANIFEST_CHANGED,
        f"the host adopted a change to how {name} starts while the call opened its files, so the call is refused",
        detail={"fix": RELOAD_ACTION},
    )


def held_back(names: Collection[str], seconds: float) -> ProviderFailure:
    """The refusal of a call the admission barrier held back for ``seconds``: a change to how ``names`` start is
    queued, and work admitted under their old launch still runs. The queued change is adopted once that work ends."""
    listed = ", ".join(sorted(names)) or "a provider"
    verb = "starts" if len(names) <= 1 else "start"
    return host_failure(
        MANIFEST_CHANGED,
        f"the settings changed how {listed} {verb}, and work admitted under the old launch still runs after "
        f"{seconds:g} s, so the call is refused: the change applies when the running build ends",
        detail={"fix": "Call again when the running build ends: the change applies then."},
    )


PENDING = "pending"
"""The ``detail`` key ``change_pending`` sets, which ``is_pending`` reads."""


def change_pending(names: Collection[str]) -> ProviderFailure:
    """The refusal of a doctor or setup result that a change taken or queued while it ran superseded: a change to how
    ``names`` start, or, with none, to a setting no provider starts with. The result judged the snapshot the change
    replaces, so it is no pass; run again once the running work ends, when the change applies."""
    listed = ", ".join(sorted(names))
    what = f"how {listed} {'starts' if len(names) == 1 else 'start'}" if names else "the providers' settings"
    return host_failure(
        MANIFEST_CHANGED,
        f"a change to {what} is pending: it was taken or queued while the call ran, so the call's results judged "
        "the launch it replaces",
        detail={
            "fix": "Run the call again once the running build ends: the change applies then.",
            PENDING: True,
        },
    )


def is_pending(failure: ProviderFailure) -> bool:
    """Whether ``failure`` is ``change_pending``'s, a superseded result rather than a file that was refused."""
    return bool((failure.detail or {}).get(PENDING))


def reload_unfinished(seconds: float) -> ProviderFailure:
    """The refusal of a call that waited ``seconds`` for another call's load of the changed settings and gave up:
    nothing of it is queued yet."""
    return host_failure(
        MANIFEST_CHANGED,
        f"another call is loading the changed settings and didn't finish within {seconds:g} s, so the call is "
        "refused",
        detail={"fix": "Retry after the build finishes."},
    )


def _error(finding: Finding) -> bool:
    return finding.severity is Severity.error


def limit_change(held: ResolvedLimits, loaded: ResolvedLimits, fallback: str) -> ProviderFailure | None:
    """The refusal of the first registered limit whose value in ``loaded`` differs from ``held``'s, naming it and the
    file that sets it now, or set it, else ``fallback``: the server binding and the build read every limit when the
    server starts, so a limit edit applies when the server restarts. None when every limit holds its value."""
    changed = sorted(name for name, value in loaded.values.items() if _value(held, name) != value.value)
    if not changed:
        return None
    name = changed[0]
    was = held.values.get(name)
    file = loaded.values[name].file or (None if was is None else was.file) or fallback
    return host_failure(
        MANIFEST_CHANGED,
        f"{file} changed {name}, which the benchhand server reads when it starts, so the call is refused; "
        "the change applies when the benchhand server restarts",
        detail={"fix": RESTART_ACTION},
    )


def changed_settings_file(held: LoadedConfig[BenchhandConfig], loaded: LoadedConfig[BenchhandConfig]) -> str:
    """The first ``benchhand.toml`` whose bytes or file differ between ``held`` and ``loaded``, as its path."""
    before = {str(each.file): (each.resolved, each.sha256) for each in held.reads}
    for each in loaded.reads:
        if before.get(str(each.file)) != (each.resolved, each.sha256):
            return str(each.file)
    return next((str(each.file) for each in held.reads), "a benchhand.toml")


def _value(limits: ResolvedLimits, name: str) -> int | None:
    held = limits.values.get(name)
    return None if held is None else held.value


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
