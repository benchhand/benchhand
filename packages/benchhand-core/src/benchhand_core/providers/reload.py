# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a provider host's live reload decides from a fresh load of its settings (bead bhn-krsec; spec 010, FR-066;
ADR-0026).

The host keeps the exact bytes of every settings and manifest file discovery validated. When one of them differs,
or its path leads to another file, a host given a reload loads the settings again (``ProviderHost.check_inputs``).
This module judges the result:

- ``invalid_settings``: the refusal of a load that no longer validates, naming the file and the error. The host
  keeps what it had, and the next call tries again, so the server works again once the file is fixed.
- ``launch_change``: the refusal of a change to how some provider is launched, naming the changed file and the
  providers, which applies when the benchhand server restarts (live adoption of it is bead bhn-6esof).
- ``launch_settings_change``: the same refusal for ``benchhand.toml``, naming the file and the setting that changed.
- ``limit_change``: the refusal of a changed limit, naming it: the server binding and the build read every limit
  when the server starts, so it applies when the server restarts (PR #1784 review r1).

What counts as a launch change: a byte of a provider manifest discovery read, or the file its path leads to, and in
``benchhand.toml`` the provider locations and selection (``[providers] manifests`` and ``select``) and
``[providers] env_passthrough``. A lock is checked against its manifest's sha256 by its build, as before. Every
registered limit, the host's timers and bounds included, applies when the server restarts too. What stays live is
what each call reads afresh: ``[git]``, ``[project]`` and the checks, which the tools read from the project's file
at each call, and the ``[providers] timeouts`` overrides, which the host reads at each call's deadline. The host
takes them at the next call with no server restart and no provider restart.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.providers.diagnostics import ProviderFailure, host_failure
from benchhand_core.providers.inputs import MANIFEST_CHANGED

if TYPE_CHECKING:
    from benchhand_contracts import Finding
    from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig

    from benchhand_core.config.load import LoadedConfig

RELOAD_WAIT_SECONDS = 60.0
"""How long a call waits for another call's reload of the changed settings before it is refused."""

LAUNCH_ACTION = "Restart the benchhand server: the change applies when it restarts."
"""The finding's ``action`` for a launch change, which the running server keeps as it was started."""

LAUNCH_KEYS = ("manifests", "select", "env_passthrough")
"""The keys of ``[providers]`` that set how a provider is launched."""


def invalid_settings(
    loaded: LoadedConfig[BenchhandConfig], cli: Mapping[str, int] | None
) -> ProviderFailure | None:
    """The refusal of a fresh load of the settings that resolves with an error: a file that gave no layer, a
    refused value or a limit out of range, whose fallback value would hide it. None when it resolves cleanly."""
    limits = resolve_limits(loaded.layers, cli)
    found = [*loaded.unusable, *(each for each in (*loaded.findings, *limits.findings) if _error(each))]
    if not found:
        return None
    finding = found[0]
    file = finding.path or finding.host_path or finding.subject or "a benchhand.toml"
    fix = f"Fix {file}, then call again: the next call loads it again."
    return host_failure(
        MANIFEST_CHANGED,
        f"{file} changed and no longer validates ({finding.code}: {finding.message}), so the call is refused and "
        "the server keeps the settings it had",
        detail={"fix": fix if finding.action is None else f"{finding.action} {fix}"},
    )


def launch_settings_change(
    held: LoadedConfig[BenchhandConfig], loaded: LoadedConfig[BenchhandConfig]
) -> ProviderFailure | None:
    """The refusal of ``loaded`` when it launches providers otherwise than ``held``: other provider locations or
    selection, or another ``[providers] env_passthrough``. It names the file whose own ``[providers]`` key changed
    and that key, never the providers the host runs now, which a new location or selection doesn't name."""
    if held.providers == loaded.providers and _passthrough(held) == _passthrough(loaded):
        return None
    before = {str(each.file): _launch_keys(each.values) for each in held.layers}
    for layer in loaded.layers:
        now = _launch_keys(layer.values)
        was = before.get(str(layer.file), {})
        changed = [key for key in LAUNCH_KEYS if now.get(key) != was.get(key)]
        if changed:
            return _settings_launch_change(str(layer.file), changed[0])
    return _settings_launch_change(changed_settings_file(held, loaded), "the provider locations")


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
        detail={"fix": LAUNCH_ACTION},
    )


def changed_settings_file(held: LoadedConfig[BenchhandConfig], loaded: LoadedConfig[BenchhandConfig]) -> str:
    """The first ``benchhand.toml`` whose bytes or file differ between ``held`` and ``loaded``, as its path."""
    before = {str(each.file): (each.resolved, each.sha256) for each in held.reads}
    for each in loaded.reads:
        if before.get(str(each.file)) != (each.resolved, each.sha256):
            return str(each.file)
    return next((str(each.file) for each in held.reads), "a benchhand.toml")


def launch_change(file: str, providers: Sequence[str]) -> ProviderFailure:
    """The refusal of a change in ``file`` to how ``providers`` are launched: the running server keeps them as they
    were started, and the change applies when it restarts."""
    names = ", ".join(sorted(providers)) or "the providers"
    return host_failure(
        MANIFEST_CHANGED,
        f"{file} changed how {names} {'is' if len(providers) == 1 else 'are'} launched, so the call is refused; the "
        "change applies when the benchhand server restarts",
        detail={"fix": LAUNCH_ACTION},
    )


def reload_unfinished(seconds: float) -> ProviderFailure:
    """The refusal of a call that waited ``seconds`` for another call's reload of the settings and gave up."""
    return host_failure(
        MANIFEST_CHANGED,
        f"another call is loading the changed settings and didn't finish within {seconds:g} s, so the call is "
        "refused",
        detail={"fix": "Call again once the running calls end."},
    )


def _settings_launch_change(file: str, key: str) -> ProviderFailure:
    setting = key if key.startswith("the ") else f"[providers] {key}"
    return host_failure(
        MANIFEST_CHANGED,
        f"{file} changed {setting}, which sets how providers are launched, so the call is refused; the change "
        "applies when the benchhand server restarts",
        detail={"fix": LAUNCH_ACTION},
    )


def _launch_keys(values: Mapping[str, object]) -> dict[str, object]:
    table = values.get("providers")
    return {key: table.get(key) for key in LAUNCH_KEYS} if isinstance(table, Mapping) else {}


def _value(limits: ResolvedLimits, name: str) -> int | None:
    held = limits.values.get(name)
    return None if held is None else held.value


def _passthrough(loaded: LoadedConfig[BenchhandConfig]) -> list[str] | None:
    settings = loaded.config.providers
    return None if settings is None else settings.env_passthrough


def _error(finding: Finding) -> bool:
    return finding.severity is Severity.error
