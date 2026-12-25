# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``env.warm`` tool body (spec 009, FR-024, FR-058; spec 010, FR-036; plan B11).

It starts spec 010's warm-up of the provider environments through the run's provider host, or reuses the warm-up
that already runs, and returns once the warm-up runs: the report holds each environment's warm-up state and
progress, and says whether the call reused a warm-up, never a build's outcome. ``benchhand doctor --warm`` runs it
after the plain doctor.

The body reports its inputs to the call's ``ToolReport`` (FR-058): the host opens every settings file and provider
manifest the discovery read, and the lock of each ``uv`` provider whose environment it builds, through the report,
each under its project path or named root with the digest of the bytes it opened. It reports the providers whose
environments the warm-up builds, by name and version; none of them is started, so none makes the result cold. A
``freecad`` provider's environment is built when the provider starts, so the warm-up builds none for it: it isn't
reported as used, and its entry stays ``missing`` (``ProviderInspection.warm_gap`` says why, for the caller to name).
Without a project the run has no provider host, so the tool is neither listed nor dispatched."""

from __future__ import annotations

from benchhand_contracts.models.env.warm_schema import WarmEnvironment, WarmReport
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.provider.warm_state_schema import WarmState, WarmUpValue

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.providers import ProviderHost
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.environments.warmer import WarmStart
from benchhand_core.providers.findings import HOST_SUBJECT, failure_finding
from benchhand_core.providers.inspection import ProviderInspection
from benchhand_core.providers.residency import ProviderUse

__all__ = ["env_warm_body"]


def env_warm_body(host: ProviderHost) -> ToolBody:
    """The body of ``env.warm`` over the run's provider host."""

    def body(call: CallState) -> Envelope:
        runnable = _environments(host)
        try:
            opened = host.open_inputs(call.report, [each.name for each in runnable])
            start = host.warm(opened)
        except ProviderFailure as failure:
            finding = failure_finding(failure, HOST_SUBJECT)
            return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))
        covered = [each for each in runnable if each.warm_gap is None and each.name in start.providers]
        uses = [ProviderUse(each.name, each.version, None, False) for each in covered]
        for use in uses:
            call.report.provider(use.name)
        host.record_uses(call.context.call_id, uses)
        payload = _report(_environments(host), start).model_dump(
            mode="json", by_alias=True, exclude_none=True
        )
        return build(ResultParts(status=EnvelopeStatus.ok, payload=payload, provider_uses=uses))

    return body


def _environments(host: ProviderHost) -> list[ProviderInspection]:
    """The runnable providers whose environments the host builds, read without starting anything."""
    return [
        each
        for each in host.inspect().providers
        if each.authorization == "runnable" and each.builds_environment
    ]


def _report(environments: list[ProviderInspection], start: WarmStart) -> WarmReport:
    return WarmReport(environments=[_entry(each, start) for each in environments])


def _entry(entry: ProviderInspection, start: WarmStart) -> WarmEnvironment:
    """One environment: its warm-up state, and whether the warm-up that covers it was already running. The progress
    line is the running warm-up's alone. A reused warm-up was recorded, so a covered environment that reads
    ``missing`` (a kind the warm-up builds nothing for) is not called reused."""
    state = entry.environment
    progress = state.progress if state.warm_up == "running" else None
    reused = start.reused and entry.name in start.providers and state.warm_up != "missing"
    return WarmEnvironment(
        environment=entry.name,
        warm=WarmState(state=WarmUpValue(state.warm_up), progress=progress or None),
        reused=reused,
    )
