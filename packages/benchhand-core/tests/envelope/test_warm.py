# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The warm report of a result (spec 008, FR-002, FR-003; research R7; quickstart.md scenario 3; SC-003)."""

from __future__ import annotations

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.envelope.warm import NO_PROVIDER_RAN, WARM_REASON_MAX_CHARS, warm_report
from benchhand_core.providers import ProviderUse as HostProviderUse
from benchhand_core.record.finding import Finding, Severity


def ProviderUse(name: str, *, cold: bool) -> HostProviderUse:  # noqa: N802 - reads as the host's report entry
    """What spec 010's host reports for a provider that ``started`` for the call, or did not."""
    return HostProviderUse(name=name, version="1.0.0", code_digest=None, started=cold)


COLD = (ProviderUse("freecad", cold=True),)


def built(*uses: HostProviderUse) -> tuple[bool, str | None]:
    """The warm part of an ``ok`` envelope the builder made for ``uses``, which the contract accepted."""
    envelope = build(ResultParts(status=EnvelopeStatus.ok, provider_uses=uses))
    return envelope.warm, envelope.warm_reason


def test_warm_no_provider_ran_is_warm_with_its_reason() -> None:
    assert built() == (True, NO_PROVIDER_RAN)


def test_warm_one_cold_provider_among_warm_ones_is_cold_and_named() -> None:
    warm, reason = built(
        ProviderUse("ocp", cold=False), ProviderUse("freecad", cold=True), ProviderUse("kicad", cold=False)
    )
    assert warm is False
    assert reason is not None
    assert "freecad" in reason
    assert "ocp" not in reason
    assert "kicad" not in reason


def test_warm_only_warm_providers_are_warm_with_no_reason() -> None:
    assert built(ProviderUse("ocp", cold=False), ProviderUse("kicad", cold=False)) == (True, None)


def test_warm_reason_bounded() -> None:
    """FR-003 and analyze check C1: with several cold providers the reason names the first and counts the
    others, and stays within the bound however long the names are."""
    names = [letter * (WARM_REASON_MAX_CHARS + 50) for letter in "abc"]
    warm, reason = built(*(ProviderUse(name, cold=True) for name in names))
    assert warm is False
    assert reason is not None
    assert len(reason) <= WARM_REASON_MAX_CHARS
    assert "a" * 20 in reason
    assert "b" * 20 not in reason
    assert "c" * 20 not in reason
    assert "2 others" in reason


def test_warm_reason_counts_each_cold_provider_once() -> None:
    uses = [
        ProviderUse("freecad", cold=True),
        ProviderUse("kicad", cold=True),
        ProviderUse("freecad", cold=True),
    ]
    report = warm_report(uses)
    assert report.warm is False
    assert report.reason is not None
    assert report.reason.count("freecad") == 1
    assert "1 other" in report.reason
    assert "others" not in report.reason


@pytest.mark.parametrize(
    "parts",
    [
        ResultParts(
            status=EnvelopeStatus.refused,
            reason="refused for the test",
            next_actions=[
                EnvelopeNextAction(tool="flow.guide", reason="see where the project is", needs_user=False)
            ],
            provider_uses=COLD,
        ),
        ResultParts(
            status=EnvelopeStatus.error,
            findings=[Finding(code="test.e", severity=Severity.error, subject="TST-1", message="failed")],
            provider_uses=COLD,
        ),
    ],
    ids=["refused", "error"],
)
def test_warm_is_reported_on_every_status(parts: ResultParts) -> None:
    """SC-003: every envelope carries warm, and a cold one its reason, whatever its status."""
    envelope = build(parts)
    assert envelope.warm is False
    assert envelope.warm_reason is not None
    assert "freecad" in envelope.warm_reason
