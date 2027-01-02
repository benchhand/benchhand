# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Matching a build's check results against its expected set (design-v8.7 §2 Matching, C-01, C-09; constitution V).

Each expected pair gets exactly one result:

- a pair its milestone's list left out: ``unknown`` with ``check.excluded``, whatever pass, warn, unknown or
  ``not_applicable`` arrives, so a result for a check the build wasn't asked to run can't credit it. A ``fail`` still
  stands, because a known failure can't turn into a waivable unknown (C-09), and a pair the registry declares
  inapplicable is still ``not_applicable``;
- the pair of a part whose process has no plugin: ``unknown`` with ``process.unsupported``, whether its list names
  it or not. No plugin runs for it, so no result is eligible to credit it;
- the pair of a subject the record names twice, such as a load-case id a part repeats: ``fail`` with
  ``check.subject_ambiguous``, whether its list names it or not. No result can be told to be of one of them, so none
  is eligible to credit it;
- none: ``unknown`` with ``check.not_run``, or with ``check.not_built`` for a deferred check. A pair the registry
  declares inapplicable is
  recorded ``not_applicable`` with its declared reason, with no run;
- two or more: ``fail`` with ``check.duplicate``;
- one ``not_applicable`` the registry didn't declare, or declared with another reason: ``unknown`` with
  ``check.not_applicable_undeclared``, so a plugin can't exempt itself;
- any other single result stands.

A result that names no expected pair, another milestone than the pair's, the pair of a process with no plugin, or an
ambiguous pair, is returned apart as ``unexpected``. It is never counted for a pair."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultStatus,
)

from benchhand_core.checks.expected import SHEET_MISSING, ExpectedPair, ExpectedSet

_SHEET_MISSING = (
    "{pn} is made, a fit interface states an ISO 286 class or limits for it, and its part.toml has no [drawing] "
    "table, so no build draws the sheet that carries them to a maker; add the table (the parts guide says how), or "
    "waive drawing.sheet on {pn} at release"
)

__all__ = [
    "CHECK_DUPLICATE",
    "CHECK_EXCLUDED",
    "CHECK_NOT_APPLICABLE_UNDECLARED",
    "CHECK_NOT_BUILT",
    "CHECK_NOT_RUN",
    "CHECK_SUBJECT_AMBIGUOUS",
    "PROCESS_UNSUPPORTED",
    "Aggregate",
    "Matched",
    "aggregate",
    "match",
    "passed",
    "result",
]

CHECK_NOT_RUN = "check.not_run"
CHECK_DUPLICATE = "check.duplicate"
CHECK_EXCLUDED = "check.excluded"
CHECK_NOT_APPLICABLE_UNDECLARED = "check.not_applicable_undeclared"
CHECK_NOT_BUILT = "check.not_built"
CHECK_SUBJECT_AMBIGUOUS = "check.subject_ambiguous"
PROCESS_UNSUPPORTED = "process.unsupported"

Aggregate = Literal["fail", "not_assessed", "warn", "pass"]


@dataclass(frozen=True)
class Matched:
    """One result per expected pair, in the set's order, and the results that matched no pair."""

    results: tuple[CheckResult, ...]
    unexpected: tuple[CheckResult, ...] = ()


def _record(
    pair: ExpectedPair,
    status: CheckResultStatus,
    reason: str | None,
    message: str,
    report: dict[str, Any] | None = None,
) -> CheckResult:
    return CheckResult(
        milestone=pair.milestone,
        check=pair.check,
        subject=pair.subject,
        status=status,
        reason=reason,
        message=message,
        report=report,
    )


def result(
    pair: ExpectedPair,
    status: CheckResultStatus,
    code: str,
    message: str,
    report: dict[str, Any] | None = None,
) -> CheckResult:
    """A result the core itself records for ``pair``, with the reason ``code``."""
    return _record(pair, status, code, message, report)


def passed(pair: ExpectedPair, message: str, report: dict[str, Any] | None = None) -> CheckResult:
    """A passing result the core itself records for ``pair``."""
    return _record(pair, CheckResultStatus.pass_, None, message, report)


def aggregate(statuses: Iterable[CheckResultStatus]) -> Aggregate:
    """The one status of several results: ``fail`` when any fails, else ``not_assessed`` when any is unknown, else
    ``warn`` when any warns, else ``pass``. A pass beside an unknown is never ``pass`` (constitution V, RULE-34),
    and results that assess nothing, ``not_applicable`` ones or none, read ``not_assessed``."""
    found = set(statuses)
    if CheckResultStatus.fail in found:
        return "fail"
    if CheckResultStatus.unknown in found:
        return "not_assessed"
    if CheckResultStatus.warn in found:
        return "warn"
    return "pass" if CheckResultStatus.pass_ in found else "not_assessed"


def _absent(pair: ExpectedPair) -> CheckResult:
    if pair.gap == "ambiguous":
        message = (
            f"the project names {pair.subject} more than once, so {pair.check}'s result can't be matched to one of "
            "them. Give each its own id"
        )
        return result(pair, CheckResultStatus.fail, CHECK_SUBJECT_AMBIGUOUS, message)
    if pair.gap == "unsupported":
        message = f"benchhand has no plugin for {pair.subject}'s process, so {pair.check} didn't run on it"
        return result(pair, CheckResultStatus.unknown, PROCESS_UNSUPPORTED, message)
    if pair.inapplicable is not None:
        message = f"{pair.check} doesn't apply to {pair.subject}: {pair.inapplicable}"
        return _record(pair, CheckResultStatus.not_applicable, pair.inapplicable, message)
    if pair.excluded:  # before ``no_sheet``: a flow that leaves drawing.sheet out chose it (checks.expected)
        message = (
            f"[{pair.milestone.value}] leaves {pair.check} out, so it isn't assessed on {pair.subject}; add "
            f'"{pair.check}" to the checks of [{pair.milestone.value}] in flow.toml to assess it'
        )
        return result(pair, CheckResultStatus.unknown, CHECK_EXCLUDED, message)
    if pair.gap == "no_sheet":
        return result(pair, CheckResultStatus.unknown, SHEET_MISSING, _SHEET_MISSING.format(pn=pair.subject))
    if pair.gap == "not_built":
        message = (
            f"{pair.check} isn't available in this version of benchhand, so it didn't run on {pair.subject}"
        )
        return result(pair, CheckResultStatus.unknown, CHECK_NOT_BUILT, message)
    message = f"{pair.check} gave no result for {pair.subject}, so it counts as unknown. Build again"
    return result(pair, CheckResultStatus.unknown, CHECK_NOT_RUN, message)


def _single(pair: ExpectedPair, found: CheckResult) -> CheckResult:
    declared = pair.inapplicable is not None and found.reason == pair.inapplicable
    if found.status is CheckResultStatus.not_applicable and not declared:
        message = (
            f"{pair.check} reported not_applicable for {pair.subject}, which that check isn't allowed to do, so it "
            "counts as unknown"
        )
        return result(pair, CheckResultStatus.unknown, CHECK_NOT_APPLICABLE_UNDECLARED, message)
    return found


def _settle(pair: ExpectedPair, found: list[CheckResult]) -> CheckResult:
    if pair.excluded:
        # Only a failure counts for a pair its list left out: nothing may credit it, and a failure stays one.
        found = [each for each in found if each.status is CheckResultStatus.fail]
    if not found:
        return _absent(pair)
    if len(found) > 1:
        message = f"{pair.check} gave {len(found)} results for {pair.subject}, where one is expected, so none is credited"
        return result(pair, CheckResultStatus.fail, CHECK_DUPLICATE, message)
    return _single(pair, found[0])


def match(expected: ExpectedSet, results: Iterable[CheckResult]) -> Matched:
    """``results`` matched against ``expected``: exactly one result for each pair."""
    # The pair of a process with no plugin takes no result: nothing ran for it. Nor does an ambiguous pair, whose
    # result can't be told to be of one of its subjects.
    milestones = {
        pair.key: pair.milestone for pair in expected.pairs if pair.gap not in ("unsupported", "ambiguous")
    }
    by_pair: defaultdict[tuple[str, str], list[CheckResult]] = defaultdict(list)
    unexpected: list[CheckResult] = []
    for each in results:
        key = (each.check, each.subject)
        if milestones.get(key) is each.milestone:
            by_pair[key].append(each)
        else:
            unexpected.append(each)
    settled = tuple(_settle(pair, by_pair.get(pair.key, [])) for pair in expected.pairs)
    return Matched(settled, tuple(unexpected))
