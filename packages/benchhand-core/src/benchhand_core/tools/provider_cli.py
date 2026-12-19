# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``provider.cli`` and ``provider.cli_admin``: one provider subcommand through ``cli/run`` (spec 010,
FR-039, FR-052 to FR-054, FR-066; critique C3, C4; security review S4; lead decision 010-Q1).

The caller gives ``{provider, command, args}`` and nothing of the host. The body:

1. opens every file the host read through spec 011's step interface (``ProviderHost.open_inputs``), the lock of a
   ``uv`` provider included, which reports each as a tool input; a settings or manifest file changed since discovery
   ends the call with ``infra.provider.manifest_changed`` before any provider is negotiated or built;
2. finds the runnable provider and the ``cli`` entry, and refuses an entry whose declared access differs from the
   descriptor the call runs under (``provider.cli_access_mismatch``), and an ``admin`` entry of a provider whose
   environment is shared or prebuilt (``provider.cli_admin_shared_env``, which starts no process);
3. takes a lease, which starts the provider, and calls ``cli/run`` with the host's ``projectRoot`` and a fresh
   ``outDir`` under ``<cache>/cli``, with ``input: {command, args}``. The folder is removed afterwards and no
   artifact of the result is accepted anywhere (FR-053);
4. gives the host the ``ProviderUse`` of the call and reports the provider to the provenance step.

A start or transport failure is status ``error`` with its ``infra.provider.*`` finding first (exit 2); a refusal of
the body is an ``error`` with a ``provider.*`` finding (exit 1). A result is ``ok`` with the verdict of its coverage,
and so is a failure that isn't one of those, with verdict ``unknown`` (FR-054). The call is never retried."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_contracts.models.provider.manifest_schema import CliItem

from benchhand_core.envelope import ResultParts, build
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.middleware.step import CallState, Envelope
from benchhand_core.providers import ProviderHost, ProviderLease, ProviderUse
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.diagnostics import (
    CLI_ACCESS_MISMATCH,
    CLI_ADMIN_SHARED_ENV,
    HOOK_MISSING,
    ProviderFailure,
    provider_failure,
)
from benchhand_core.providers.discovery import DiscoveredProvider
from benchhand_core.providers.environments.store import CacheDirRefused, cache_root
from benchhand_core.providers.findings import failure_finding
from benchhand_core.providers.sharing import admin_refusal
from benchhand_core.record.finding import Finding, Severity

__all__ = ["CLI_HOOK", "provider_cli_body"]

CLI_HOOK = "cli/run"
"""The hook every provider subcommand runs through."""
_OUT_FOLDER = "cli"
_VERDICTS = {"pass": Verdict.pass_, "fail": Verdict.fail, "unknown": Verdict.unknown}
_ERROR_REFUSALS = frozenset({CLI_ACCESS_MISMATCH, CLI_ADMIN_SHARED_ENV})
"""The diagnostics of the body's own refusals that end the call as ``error``, with an exit status of 1."""


def provider_cli_body(host: ProviderHost, *, cache: Path | None = None) -> ToolBody:
    """The body of ``provider.cli`` and ``provider.cli_admin`` over ``host``. ``cache`` is the user cache folder
    whose ``cli`` folder holds each call's ``outDir``; without one it is the platform's (``BENCHHAND_CACHE_DIR``)."""

    def body(call: CallState) -> Envelope:
        return _run(host, cache, call)

    return body


def _run(host: ProviderHost, cache: Path | None, call: CallState) -> Envelope:
    arguments = call.arguments or {}
    name, command = str(arguments["provider"]), str(arguments["command"])
    words = [str(word) for word in arguments.get("args") or []]
    assert call.descriptor is not None  # a body runs only for a tool the chain dispatched
    access = call.descriptor.access.value
    try:
        opened = host.open_inputs(call.report, [name])
        provider = _runnable(host, name)
        _check_entry(host, provider, command, access)
    except ProviderFailure as failure:
        return _ended(failure, name)
    lease = host.lease(name, report=call.report, inputs=opened)
    if lease.failure is not None:
        return _ended(lease.failure, name)
    with lease:
        return _called(host, lease, call, _Request(name, command, words, cache))


@dataclass(frozen=True)
class _Request:
    """What one call asks: the provider, the entry, its words and the cache folder."""

    provider: str
    command: str
    args: list[str]
    cache: Path | None


def _runnable(host: ProviderHost, name: str) -> DiscoveredProvider:
    found = host.provider(name)
    if isinstance(found, ProviderFailure):
        raise found
    return found


def _check_entry(host: ProviderHost, provider: DiscoveredProvider, command: str, access: str) -> None:
    """Raise ``ProviderFailure`` when ``provider`` has no entry ``command`` (``provider.hook_missing``), the entry's
    access isn't ``access`` (``provider.cli_access_mismatch``), or an ``admin`` entry's environment is shared or
    prebuilt (``provider.cli_admin_shared_env``). Starts nothing."""
    entry = next((item for item in provider.cli if item.name == command), None)
    if entry is None:
        raise provider_failure(HOOK_MISSING, f"{provider.name} declares no cli entry {command}")
    if entry.access.value != access:
        raise _mismatch(provider.name, entry, access)
    if access == "admin" and (refusal := admin_refusal(host, provider)) is not None:
        raise refusal


def _mismatch(name: str, entry: CliItem, access: str) -> ProviderFailure:
    return provider_failure(
        CLI_ACCESS_MISMATCH,
        f"the cli entry {entry.name} of {name} declares access {entry.access.value}, "
        f"so it doesn't run as a {access} subcommand",
    )


def _called(host: ProviderHost, lease: ProviderLease, call: CallState, request: _Request) -> Envelope:
    try:
        with _out_dir(request.cache) as out_dir:
            params = {
                "projectRoot": str(host.project_root),
                "outDir": str(out_dir),
                "input": {"command": request.command, "args": request.args},
            }
            pending = lease.call(CLI_HOOK, params)
            outcome = pending.result()
    except CacheDirRefused as refused:
        return _envelope(EnvelopeStatus.error, [refused.finding])
    host.record_uses(call.context.call_id, pending.uses)
    for use in pending.uses:
        call.report.provider(use.name)
    return _of_outcome(outcome, request.provider, pending.uses)


@contextmanager
def _out_dir(cache: Path | None) -> Iterator[Path]:
    """A fresh folder ``<cache>/cli/<random>``, removed when the call is over. Raises ``CacheDirRefused`` for a
    cache folder the environment can't name."""
    parent = (cache or cache_root()) / _OUT_FOLDER
    parent.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=parent)).resolve()
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


# ---------------------------------------------------------------------------------------------------- envelopes


def _of_outcome(outcome: HookOutcome, name: str, uses: Sequence[ProviderUse]) -> Envelope:
    """The envelope of a hook outcome: a failure as ``_ended`` makes it, a result as ``ok`` with the verdict of
    its coverage and the host's own findings as warnings."""
    if outcome.failure is not None:
        return _ended(outcome.failure, name, uses)
    payload = {**(outcome.result or {}), "artifacts": []}  # no artifact is accepted (FR-053)
    findings = [_warning(failure_finding(each, name, "cli", "run")) for each in outcome.findings]
    return _envelope(
        EnvelopeStatus.ok, findings, payload=payload, verdict=_VERDICTS[outcome.coverage], uses=uses
    )


def _ended(failure: ProviderFailure, name: str, uses: Sequence[ProviderUse] = ()) -> Envelope:
    """The envelope of a failure. A start or transport failure, and a refusal of the body, is ``error`` with the
    finding first; any other, such as a provider's own error or a reason the host gives, is ``ok`` with verdict
    ``unknown`` (FR-054)."""
    finding = failure_finding(failure, name, "cli", "run")
    if failure.infrastructure or failure.diagnostic in _ERROR_REFUSALS:
        return _envelope(EnvelopeStatus.error, [finding], uses=uses)
    return _envelope(EnvelopeStatus.ok, [finding], verdict=Verdict.unknown, uses=uses)


def _warning(finding: Finding) -> Finding:
    return finding.model_copy(update={"severity": Severity.warning})


def _envelope(
    status: EnvelopeStatus,
    findings: Sequence[Finding],
    *,
    payload: dict[str, Any] | None = None,
    verdict: Verdict | None = None,
    uses: Sequence[ProviderUse] = (),
) -> Envelope:
    check = None if verdict is None else [verdict]
    return build(
        ResultParts(status=status, findings=findings, payload=payload, check=check, provider_uses=uses)
    )
