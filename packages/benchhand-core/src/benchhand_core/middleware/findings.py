# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The chain's stable finding codes (spec 011, research R7), and where the findings steps add go (FR-028, FR-029,
FR-061). Each code matches the finding code pattern of ``contracts/common/finding.tsp``."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from enum import StrEnum
from typing import TypeGuard

from benchhand_contracts.models.common import finding_schema

from benchhand_core.envelope.order import order_findings
from benchhand_core.record.finding import Finding, Severity

DISPATCH_UNKNOWN_TOOL = "chain.dispatch.unknown_tool"
DISPATCH_ADMIN_REFUSED = "chain.dispatch.admin_refused"
DISPATCH_SUBJECT = "chain.dispatch"
"""The subject of a finding about a call with no known tool, which never names the tool the caller sent."""
VALIDATION_ARGUMENT_INVALID = "chain.validation.argument_invalid"
VALIDATION_ARGUMENT_NOT_JSON = "chain.validation.argument_not_json"
VALIDATION_ARGUMENTS_TOO_LARGE = "chain.validation.arguments_too_large"
VALIDATION_RESULT_INVALID = "chain.validation.result_invalid"
RESULT_OVER_BOUND = "chain.result.over_bound"
RESULT_CUT_FAILED = "chain.result.cut_failed"
"""The cut itself raised; the call ends with an error that holds no part of the result (FR-063)."""
PROVENANCE_STAMP_SAVED = "chain.provenance.stamp_saved"
PROVENANCE_INPUT_OUTSIDE_ROOTS = "chain.provenance.input_outside_roots"
POLICY_STAGE_UNKNOWN = "chain.policy.stage_unknown"
AUDIT_NOT_WRITTEN = "chain.audit.not_written"
PROVENANCE_NOT_STAMPED = "chain.provenance.not_stamped"
PROVENANCE_FIELD_INVALID = "chain.provenance.field_invalid"
"""A stamp field that fails its contract pattern or length, left out of the stamp (FR-066)."""
PROVENANCE_SUBJECT = "chain.provenance"

VALIDATION_FAILED = "chain.validation.failed"
POLICY_FAILED = "chain.policy.failed"
AUDIT_FAILED = "chain.audit.failed"
PROVENANCE_FAILED = "chain.provenance.failed"
CACHE_FAILED = "chain.cache.failed"
TELEMETRY_FAILED = "chain.telemetry.failed"
TOOL_FAILED = "chain.tool.failed"
"""A tool body raised (bhn-43ib, lead decision): the call ends with status ``error``."""
RESULT_ALREADY_CUT = "chain.result.already_cut"
"""A tool body returned a result that already carries the cut's marks, ``truncated`` or a ``synthetic`` finding, which
only the chain's own cut and fallback set. The call ends with status ``error``, and none of the result is kept."""
ARGUMENTS_CHANGED = "chain.arguments_changed"
"""An inbound step changed the validated arguments or input in place, which FR-067 forbids (bhn-gs4g4, lead
ruling): the call ends with status ``error`` and the body doesn't run."""
JOB_MISMATCH = "chain.job.mismatch"
"""A finished job whose tool or arguments digest isn't the one its finaliser's starting call held (FR-062)."""
JOB_OUTPUT_INVALID = "chain.job.output_invalid"
"""A finished job with no output, or output that isn't the tool's result (FR-062)."""
JOB_NOT_SUCCEEDED = "chain.job.not_succeeded"
"""A job that failed or was cancelled with output, which is used only as a failure report (FR-062; lead decision
on bhn-zjg6; bhn-rv7g0)."""
JOB_SUBJECT = "chain.job"

CHAIN_RESERVE_BYTES = 2_048
"""What spec 008's bound leaves to the steps after the cut: one finding from each of the outbound audit, policy and
validation steps, and the commit's audit and cache warnings, each at its longest with ``after_cut: true``. A test
computes the sum and checks that this is at least that (research R17, R21)."""

FALLBACK_REASON_BYTES = 1_024
"""The most bytes of a ``refused`` result's reason, as compact JSON, that the fallback keeps (research R17)."""

FALLBACK_REASON = (
    "The tool refused the call, and its reason is too long to send here. "
    "The saved result holds it: call result.retrieve with the handle in the next actions."
)
"""The reason a ``refused`` fallback carries in place of one over ``FALLBACK_REASON_BYTES``."""

INPUT_PATH_SUBJECT = "input path"
"""The ``subject`` of a refusal about an input path that doesn't fit the finding's ``path`` rule; the message
names the path as given."""


class Placement(StrEnum):
    """Where the findings a step added go among the findings the envelope already holds (FR-028, FR-061)."""

    before_cut = "before_cut"
    """Added before the cut: spec 008's builder orders all findings, errors first (``order_findings``)."""
    after_cut = "after_cut"
    """Added after the cut: appended after the findings present."""
    validation_first = "validation_first"
    """Added by outbound validation: its errors go first, the rest at the end."""


def chain_finding(code: str, severity: Severity, subject: str, message: str) -> Finding:
    """A finding the chain adds about one of its steps or the tool, named by ``subject`` and no project file."""
    return Finding(code=code, severity=severity, subject=subject, message=message)


def holds_findings(value: object) -> TypeGuard[list[finding_schema.Finding]]:
    """Whether ``value`` is a list of findings, as every envelope's ``findings`` is but a malformed body result's."""
    return isinstance(value, list) and all(isinstance(item, finding_schema.Finding) for item in value)


def place_findings(
    present: Sequence[finding_schema.Finding], added: Sequence[Finding], placement: Placement
) -> list[finding_schema.Finding]:
    """The findings ``present`` with ``added`` placed by ``placement``. Before the cut, spec 008's builder orders
    them (``order_findings``): errors, then warnings, then information findings, each severity in the order the
    findings came, so a warning a step adds on a refused call follows the refusal's findings (FR-061). The chain
    drops none (FR-029). The findings returned are copies on the before-cut path."""
    if placement is Placement.after_cut:
        return [*present, *added]
    if placement is Placement.validation_first:
        errors = [finding for finding in added if finding.severity is Severity.error]
        others = [finding for finding in added if finding.severity is not Severity.error]
        return [*errors, *present, *others]
    return order_findings([*present, *added])


def place_owned(
    present: Sequence[finding_schema.Finding],
    present_owners: Sequence[str | None],
    added: Sequence[Finding],
    added_owners: Sequence[str | None],
    placement: Placement,
) -> tuple[list[finding_schema.Finding], list[str | None]]:
    """``place_findings`` with each finding's owner carried along. After the cut and for outbound validation the
    finding object carries it, so two equal findings keep their own owners. Before the cut the builder returns
    copies, so ``owners_after`` matches them by value. Each owner list is aligned with its findings."""
    placed = place_findings(present, added, placement)
    if placement is Placement.before_cut:  # the builder's copies, so match each to its owner by value
        return placed, owners_after([*present, *added], [*present_owners, *added_owners], placed)
    owners_of: dict[int, list[str | None]] = {}
    for finding, owner in zip([*present, *added], [*present_owners, *added_owners], strict=True):
        owners_of.setdefault(id(finding), []).append(owner)
    return placed, [owners_of[id(finding)].pop(0) for finding in placed]


def owners_after(
    before: Sequence[finding_schema.Finding],
    owners: Sequence[str | None],
    after: Sequence[finding_schema.Finding],
) -> list[str | None]:
    """The owner of each of ``after``, whose findings were copied from ``before`` and may have moved or dropped.
    Equal findings have equal severity, so a stable order keeps them in step; a finding made since has no owner."""
    waiting: defaultdict[str, list[str | None]] = defaultdict(list)
    for finding, owner in zip(before, owners, strict=True):
        waiting[finding_identity(finding)].append(owner)
    owned: list[str | None] = []
    for finding in after:
        queue = waiting[finding_identity(finding)]
        owned.append(queue.pop(0) if queue else None)
    return owned


def finding_identity(finding: finding_schema.Finding) -> str:
    """A key that equal findings share. The text of the fields, not JSON, so a finding holding a lone surrogate,
    which a malformed body result can, still has one."""
    return repr(finding.model_dump())
