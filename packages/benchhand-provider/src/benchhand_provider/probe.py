# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The answer of a provider's ``probe`` subcommand: a ``ProviderProbeReport`` (``provider/probe``) as a ``cli/run``
result (beads bhn-sdf1k, bhn-3ed7c).

A provider lists what it needs with :func:`found`, :func:`missing` and :func:`unverified`, names each reason that it
can't run with :func:`named`, and hands both to :func:`probe_result`, which decides the verdict; a provider never
sets it. The verdict follows the needs, so a report can't pass with a need that is missing or that nothing checked:

- ``missing`` when any need is missing;
- else ``unknown`` when any need is unverified or any finding is there;
- else ``ready``.

The result's coverage is the verdict's: ``pass`` for ``ready``, ``fail`` for ``missing``, ``unknown`` otherwise, with
the first finding's message as the reason. :func:`python_module` reads one importable module and its distribution's
version, which is what most providers need first. A version is what the distribution records: no probe here compares
it with the provider's lock, so a found module says it imports and which version it is, not that it is the pinned one.
"""

from __future__ import annotations

import importlib
import importlib.metadata
from collections.abc import Iterable, Sequence
from pathlib import Path

from benchhand_contracts.models.provider.probe_schema import (
    ProbeFinding,
    ProbeNeed,
    ProbeNeedState,
    ProbeVerdict,
    ProviderProbeReport,
)
from benchhand_contracts.models.provider.protocol_schema import CliRunParams, Coverage, HookResultBase, Status

from benchhand_provider.errors import InputUnsupported

MODULE_NEED = "python-module:"
"""The prefix of a need that is an importable Python module."""
_VERDICT_STATUS = {
    ProbeVerdict.ready: Status.pass_,
    ProbeVerdict.missing: Status.fail,
    ProbeVerdict.unknown: Status.unknown,
}
_NO_FINDING = "a report that isn't ready names a finding: {verdict} has none"
_MAX_TEXT = 1024


def found(name: str, *, version: str | None = None, location: str | None = None) -> ProbeNeed:
    """A need the probe ran or read, with the version it reported and where it is."""
    return ProbeNeed(name=name, state=ProbeNeedState.found, version=_text(version), location=_text(location))


def missing(name: str) -> ProbeNeed:
    """A need that isn't there."""
    return ProbeNeed(name=name, state=ProbeNeedState.missing)


def unverified(name: str, *, version: str | None = None, location: str | None = None) -> ProbeNeed:
    """A need that is there and that nothing checked works, so it never makes a report ``ready``."""
    return ProbeNeed(
        name=name, state=ProbeNeedState.unverified, version=_text(version), location=_text(location)
    )


def named(code: str, message: str, fix: str | None = None) -> ProbeFinding:
    """A finding: ``code`` is the provider's own name for the reason, such as ``solver.ccx_missing``."""
    return ProbeFinding(code=code, message=message[:_MAX_TEXT], fix=None if fix is None else fix[:_MAX_TEXT])


def verdict_of(needs: Sequence[ProbeNeed], findings: Sequence[ProbeFinding]) -> ProbeVerdict:
    """The verdict the needs and the findings allow: ``missing``, else ``unknown``, else ``ready``."""
    states = {need.state for need in needs}
    if ProbeNeedState.missing in states:
        return ProbeVerdict.missing
    if ProbeNeedState.unverified in states or findings or not needs:
        return ProbeVerdict.unknown
    return ProbeVerdict.ready


def report(
    provider: str,
    needs: Iterable[ProbeNeed],
    findings: Iterable[ProbeFinding] = (),
    *,
    environment_key: str | None = None,
    notice: str | None = None,
) -> ProviderProbeReport:
    """The report of ``provider`` for ``needs`` and ``findings``, its verdict decided by :func:`verdict_of`. Raises
    ``ValueError`` for a report that isn't ready and names no finding, which is the provider's mistake: a reader
    couldn't tell why."""
    held_needs, held_findings = list(needs), list(findings)
    verdict = verdict_of(held_needs, held_findings)
    if verdict is not ProbeVerdict.ready and not held_findings:
        raise ValueError(_NO_FINDING.format(verdict=verdict.value))
    return ProviderProbeReport(
        provider=provider,
        verdict=verdict,
        needs=held_needs,
        findings=held_findings,
        environment_key=environment_key,
        notice=notice,
    )


def probe_result(
    provider: str,
    needs: Iterable[ProbeNeed],
    findings: Iterable[ProbeFinding] = (),
    *,
    environment_key: str | None = None,
    notice: str | None = None,
) -> HookResultBase:
    """The ``cli/run`` result of a probe: the report as ``output`` and the verdict's coverage."""
    probed = report(provider, needs, findings, environment_key=environment_key, notice=notice)
    reason = None if probed.verdict is ProbeVerdict.ready else probed.findings[0].message
    coverage = Coverage(status=_VERDICT_STATUS[probed.verdict], reason=reason)
    return HookResultBase(
        coverage=coverage,
        artifacts=[],
        output=probed.model_dump(mode="json", by_alias=True, exclude_none=True),
    )


def no_arguments(params: CliRunParams) -> None:
    """Refuse the words after ``probe``: it takes none, so ``benchhand <provider> probe --verbose`` is an input the
    probe doesn't serve, never one it answers as if the words weren't there. Raises ``InputUnsupported``."""
    if params.input.args:
        raise InputUnsupported(f"probe takes no words, and was given {len(params.input.args)}")


def python_module(import_name: str, distribution: str | None = None) -> ProbeNeed:
    """The need ``python-module:<import_name>``: found with the version of ``distribution`` (default ``import_name``)
    when the module imports and the distribution records its version, missing when it doesn't import, and
    ``unverified`` when it imports with no distribution metadata, since nothing then says which version runs. The
    import runs the module's own start-up code, so a module that fails there for any reason counts as missing: the
    provider couldn't use it either. The version is recorded, never compared with the provider's lock: a found need
    says the module imports and which version it is, not that it is the pinned one (PR #1816 review r1)."""
    name = f"{MODULE_NEED}{import_name}"
    try:
        importlib.import_module(import_name)
    except Exception:  # noqa: BLE001 - whatever the module raises while it loads, it can't be used
        return missing(name)
    try:
        version = importlib.metadata.version(distribution or import_name)
    except importlib.metadata.PackageNotFoundError:
        return unverified(name)
    return found(name, version=version)


def module_finding(prefix: str, need: ProbeNeed, fix: str | None = None) -> ProbeFinding:
    """The finding of a ``python-module:`` need that isn't ``found``: ``<prefix>.<module>_missing`` for one that
    doesn't import, ``<prefix>.<module>_unversioned`` for one that imports with no distribution metadata."""
    module = need.name.removeprefix(MODULE_NEED)
    short = module.replace("-", "_").lower()
    if need.state is ProbeNeedState.unverified:
        return named(
            f"{prefix}.{short}_unversioned",
            f"{module} imports in this provider's environment, but no installed distribution records its version.",
            fix,
        )
    return named(
        f"{prefix}.{short}_missing", f"{module} isn't importable in this provider's environment.", fix
    )


def shown(path: Path | str) -> str:
    """``path`` for a report: a location under the home folder shows it as ``~``."""
    text = str(path)
    home = str(Path.home())
    if home and (text == home or text.startswith(home + "/")):
        return "~" + text[len(home) :]
    return text


def _text(value: str | None) -> str | None:
    return value[:_MAX_TEXT] if value else None


__all__ = [
    "MODULE_NEED",
    "found",
    "missing",
    "module_finding",
    "named",
    "no_arguments",
    "probe_result",
    "python_module",
    "report",
    "shown",
    "unverified",
    "verdict_of",
]
