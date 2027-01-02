# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release checks of one version and its kept build, and the pairs a waiver must name (design-v8.7 §2 Release
reading, §5 Release; O11, C-01, C-09; bead bhn-hdcaj.5, M4.5).

The registry's six release checks always run, whatever ``flow.toml``'s ``[release]`` list holds [C-01]:

- ``save_checks`` covers every result of the version's save ``checks.json``;
- ``build_checks`` covers every build result of the kept build's ``checks.json``, and each pair its receipt expected
  that has no build-milestone result, as ``missing``: a result of another milestone meets no expectation;
- ``outputs_present`` is the build's own result, and ``fail`` with ``output.reuse_unbound`` when a receipt part row's
  key doesn't recompute from the version's source [O19], or with ``release.reused_results`` when the receipt lists a
  result the build reused from the result cache (result cache design §5.3). That reads the receipt's list alone: it
  doesn't cross-check the reused marks of the build's checks or stage times against it;
- ``requirements_met`` is one result per ``must`` requirement (:mod:`~benchhand_core.release.requirements`), judged
  on the build-milestone results alone;
- ``drift_accepted`` is the build's own result (M4.4), such as ``not_applicable`` with ``drift.first_build``; a build
  that holds none, made before kernel drift was built, gives ``unknown`` with ``check.not_built``, and the release
  waives it or waits;
- ``machine_resolved`` is one result per process of a made part that has a machine kind: ``pass`` when the version
  holds that process's machine snapshot at the sha256 its manifest records, else ``unknown`` with
  ``machine.missing``. A version with no such process gets one ``not_applicable`` result with
  ``machine.not_needed``, which this registry declares.

A check the list leaves out is ``unknown`` with ``check.excluded``, and a waiver must name it besides the pairs it
covers; one that would fail stays ``fail``, so leaving a check out never turns a failure into something a waiver can
clear [C-09]. An excluded requirement keeps its measured value and the pairs it covers as evidence, and loses its
``measured`` credit: a waived unknown is never credited as measured.

A result passes when every result it covers is ``pass`` or ``not_applicable``. A covered pair that is ``warn``,
``unknown`` or ``missing`` is *waivable*: a waiver must name its (check, subject). A pair with a ``fail`` is *failed*,
which no waiver covers. The results of ``requirements_met``, ``drift_accepted`` and ``machine_resolved`` are judged
on their own: one that is ``warn`` or ``unknown`` is waivable, and one that fails is failed."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_contracts.models.release.view_schema import (
    ReleaseCheckId,
    ReleasePair,
    ReleaseResult,
    RequirementCredit,
)

from benchhand_core.checks.expected import made_parts, names
from benchhand_core.release.requirements import by_pair, capped, release_result, requirements_met, worst

__all__ = [
    "AGGREGATES",
    "CHECK_EXCLUDED",
    "CHECK_NOT_BUILT",
    "CHECK_NOT_RUN",
    "MACHINE_MISSING",
    "MACHINE_NOT_NEEDED",
    "PASSING",
    "PROJECT",
    "REUSED_RESULTS",
    "REUSE_UNBOUND",
    "WAIVABLE",
    "ReleaseFacts",
    "Sorted",
    "as_listed",
    "release_checks",
    "sort_pairs",
]

PROJECT = "project"
CHECK_EXCLUDED = "check.excluded"
CHECK_NOT_BUILT = "check.not_built"
CHECK_NOT_RUN = "check.not_run"
MACHINE_MISSING = "machine.missing"
MACHINE_NOT_NEEDED = "machine.not_needed"
REUSE_UNBOUND = "output.reuse_unbound"
REUSED_RESULTS = "release.reused_results"
_UNCOVERED = frozenset({REUSE_UNBOUND, REUSED_RESULTS})
"""The reasons an ``outputs_present`` failure is about the build as a whole, never the pairs it covers."""
MACHINE_PROCESSES = ("fdm", "sheet")
"""The processes that have a machine kind (design-v8.7 §7)."""
AGGREGATES = frozenset({ReleaseCheckId.save_checks, ReleaseCheckId.build_checks})
"""The release checks whose result stands for the pairs it covers: a waiver names those pairs, not the check."""

PASSING = frozenset({CheckResultStatus.pass_, CheckResultStatus.not_applicable})
WAIVABLE = frozenset({CheckResultStatus.warn, CheckResultStatus.unknown, "missing"})
"""The statuses of a pair a waiver must name; ``PASSING`` needs none, and any other, ``fail``, no waiver covers."""


@dataclass(frozen=True)
class ReleaseFacts:
    """What the release checks read: the version's save results, its kept build's results and the pairs its receipt
    expected, its requirements, parts and flow, the machine snapshot sha256 its manifest records and the sha256 of the
    snapshot it holds for each process, why a receipt part row's key doesn't bind, if it doesn't, and why the build
    can't be released for the results its receipt lists as reused from the result cache, if it lists any."""

    save_results: Sequence[CheckResult]
    build_results: Sequence[CheckResult]
    expected: Sequence[tuple[str, str]]
    requirements: RequirementsFile | None
    parts: Mapping[str, PartFile]
    flow: FlowFile | None
    machines: Mapping[str, str]
    snapshots: Mapping[str, str | None]
    reuse_unbound: str | None = None
    reused_results: str | None = None


def _pairs(results: Iterable[CheckResult], milestone: CheckResultMilestone) -> list[ReleasePair]:
    """One pair per (check, subject) of ``results``: the worst status of its results, a fail first."""
    found: list[ReleasePair] = []
    for (check, subject), group in by_pair(results).items():
        counted = worst(group)
        reasons = list(dict.fromkeys(each.reason for each in group if each.reason))
        found.append(
            ReleasePair(
                milestone=milestone,
                check=check,
                subject=subject,
                status=counted.status,
                reasons=reasons,
                message=capped(counted.message),
                measured=counted.measured,
            )
        )
    return found


def _missing(check: str, subject: str) -> ReleasePair:
    message = (
        f"the build's receipt expected {check} on {subject}, and its checks.json has no build result of it"
    )
    return ReleasePair(
        milestone=CheckResultMilestone.build,
        check=check,
        subject=subject,
        status="missing",
        reasons=[CHECK_NOT_RUN],
        message=message,
    )


def _aggregate(check: ReleaseCheckId, pairs: Sequence[ReleasePair], what: str) -> ReleaseResult:
    """The result of a check over ``pairs``: ``fail`` with any failed pair, ``unknown`` with any waivable one, else
    ``pass``. Only pairs that aren't ``pass`` or ``not_applicable`` are kept. With no pair at all it is ``unknown``
    with ``check.not_run``, never an empty pass."""
    if not pairs:
        message = f"there are no {what} to judge, so nothing credits {check.value}"
        return release_result(check, PROJECT, CheckResultStatus.unknown, message, code=CHECK_NOT_RUN)
    covers = [pair for pair in pairs if pair.status not in PASSING]
    failing = sum(pair.status is CheckResultStatus.fail for pair in covers)
    if failing:
        status, message = CheckResultStatus.fail, f"{failing} of the {len(pairs)} {what} fail"
    elif covers:
        status = CheckResultStatus.unknown
        message = (
            f"{len(covers)} of the {len(pairs)} {what} are warn, unknown or missing, and need a waiver each"
        )
    else:
        status, message = CheckResultStatus.pass_, f"every one of the {len(pairs)} {what} passes"
    return ReleaseResult(check=check, subject=PROJECT, status=status, message=message, covers=covers)


def _save_checks(facts: ReleaseFacts) -> list[ReleaseResult]:
    pairs = _pairs(facts.save_results, CheckResultMilestone.save)
    return [_aggregate(ReleaseCheckId.save_checks, pairs, "save check pairs")]


def _built(facts: ReleaseFacts) -> list[CheckResult]:
    """The kept build's results of the build milestone, the only ones that meet its receipt's expectations or
    credit a requirement."""
    return [each for each in facts.build_results if each.milestone is CheckResultMilestone.build]


def _build_checks(facts: ReleaseFacts) -> list[ReleaseResult]:
    pairs = _pairs(_built(facts), CheckResultMilestone.build)
    have = {(pair.check, pair.subject) for pair in pairs}
    unmatched = {pair for pair in facts.expected if pair not in have and pair[0] not in _RELEASE_IDS}
    pairs.extend(_missing(*pair) for pair in sorted(unmatched))
    return [_aggregate(ReleaseCheckId.build_checks, pairs, "build check pairs")]


_RELEASE_IDS = frozenset(each.value for each in ReleaseCheckId)
"""A pair the receipt expected of a release check, which the release judges itself."""


def _build_own(facts: ReleaseFacts, check: ReleaseCheckId, absent: str, *, covered: bool) -> ReleaseResult:
    """The kept build's one result of the release check ``check`` on PROJECT, which the build computes itself. None
    is ``unknown`` with the reason ``absent``, and more than one fails. ``covered`` lists a result that doesn't pass
    as the pair a waiver names; else the release check is judged on its own."""
    found = [each for each in facts.build_results if each.check == check.value and each.subject == PROJECT]
    if len(found) != 1:
        message = f"the build's checks.json holds {len(found)} {check.value} results, not one"
        status = CheckResultStatus.fail if found else CheckResultStatus.unknown
        return ReleaseResult(
            check=check, subject=PROJECT, status=status, reason=absent, message=message, covers=[]
        )
    (result,) = found
    return ReleaseResult(
        check=check,
        subject=PROJECT,
        status=result.status,
        reason=result.reason,
        message=result.message,
        covers=[] if result.status in PASSING or not covered else _pairs(found, CheckResultMilestone.release),
    )


def _outputs_present(facts: ReleaseFacts) -> list[ReleaseResult]:
    check = ReleaseCheckId.outputs_present
    if facts.reuse_unbound is not None:
        message = facts.reuse_unbound
        return [release_result(check, PROJECT, CheckResultStatus.fail, message, code=REUSE_UNBOUND)]
    if facts.reused_results is not None:
        message = facts.reused_results
        return [release_result(check, PROJECT, CheckResultStatus.fail, message, code=REUSED_RESULTS)]
    return [_build_own(facts, check, CHECK_NOT_RUN, covered=True)]


def _requirements_met(facts: ReleaseFacts) -> list[ReleaseResult]:
    return requirements_met(facts.requirements, by_pair(_built(facts)), facts.parts)


def _drift_accepted(facts: ReleaseFacts) -> list[ReleaseResult]:
    """The build's own kernel drift result (M4.4): a build made before drift was built holds none, which is
    ``unknown`` with ``check.not_built`` until waived."""
    return [_build_own(facts, ReleaseCheckId.drift_accepted, CHECK_NOT_BUILT, covered=False)]


def _machine(facts: ReleaseFacts, process: str) -> ReleaseResult:
    recorded = facts.machines.get(process)
    held = facts.snapshots.get(process)
    if recorded is not None and held == recorded:
        status, reason = CheckResultStatus.pass_, None
        message = f"the version holds its {process} machine snapshot, sha256 {recorded[:12]}"
    else:
        status, reason = CheckResultStatus.unknown, MACHINE_MISSING
        why = (
            "names no machine snapshot"
            if recorded is None
            else "holds no snapshot at the sha256 its manifest records"
        )
        message = f"the version {why} for {process}, so no {process} machine is resolved"
    return ReleaseResult(
        check=ReleaseCheckId.machine_resolved,
        subject=process,
        status=status,
        reason=reason,
        message=message,
        covers=[],
    )


def _machine_resolved(facts: ReleaseFacts) -> list[ReleaseResult]:
    used = {part.process for _, part in made_parts(facts.parts)}
    processes = [process for process in MACHINE_PROCESSES if process in used]
    if processes:
        return [_machine(facts, process) for process in processes]
    message = "no made part has a process with a machine kind, so no machine needs resolving"
    machine = ReleaseCheckId.machine_resolved
    return [
        release_result(machine, PROJECT, CheckResultStatus.not_applicable, message, code=MACHINE_NOT_NEEDED)
    ]


_CHECKS = (
    (ReleaseCheckId.save_checks, _save_checks),
    (ReleaseCheckId.build_checks, _build_checks),
    (ReleaseCheckId.outputs_present, _outputs_present),
    (ReleaseCheckId.requirements_met, _requirements_met),
    (ReleaseCheckId.drift_accepted, _drift_accepted),
    (ReleaseCheckId.machine_resolved, _machine_resolved),
)


def _listed(flow: FlowFile | None, check: ReleaseCheckId) -> bool:
    table = flow.release if flow is not None else None
    return table is not None and any(names(entry, check.value) for entry in table.checks)


def _excluded(result: ReleaseResult) -> ReleaseResult:
    """``result`` of a check its list leaves out: ``unknown`` with ``check.excluded``, unless it fails, and with no
    ``measured`` credit."""
    if result.status is CheckResultStatus.fail:
        return result
    message = (
        f"flow.toml's [release] list leaves out {result.check.value}, so its {result.status.value} on "
        f"{result.subject} isn't credited: {result.message}"
    )
    update: dict[str, object] = {
        "status": CheckResultStatus.unknown,
        "reason": CHECK_EXCLUDED,
        "message": capped(message),
    }
    if result.credit is RequirementCredit.measured:
        update["credit"] = RequirementCredit.none
    return result.model_copy(update=update)


def as_listed(
    flow: FlowFile | None, check: ReleaseCheckId, results: Iterable[ReleaseResult]
) -> list[ReleaseResult]:
    """``results`` of ``check`` as the release gate counts them under ``flow``'s ``[release]`` list: as they are when
    the list names ``check``, else each ``unknown`` with ``check.excluded`` and no ``measured`` credit, unless it
    fails (the module's rules). It reads nothing and writes nothing, so a reader of a saved version, such as
    ``serve``, counts a result as the release does."""
    if _listed(flow, check):
        return list(results)
    return [_excluded(each) for each in results]


def release_checks(facts: ReleaseFacts) -> list[ReleaseResult]:
    """Every release check's results, in check order (the module's rules)."""
    found: list[ReleaseResult] = []
    for check, run in _CHECKS:
        found.extend(as_listed(facts.flow, check, run(facts)))
    return found


@dataclass(frozen=True)
class Sorted:
    """The pairs of a set of release results that a waiver must name, and those that fail, each once, by (check,
    subject)."""

    waivable: list[ReleasePair]
    failed: list[ReleasePair]


def _own(result: ReleaseResult) -> ReleasePair:
    return ReleasePair(
        milestone=CheckResultMilestone.release,
        check=result.check.value,
        subject=result.subject,
        status=result.status,
        reasons=[result.reason] if result.reason else [],
        message=result.message,
        measured=result.measured,
    )


def _judged_pairs(result: ReleaseResult) -> list[ReleasePair]:
    """The pairs of ``result`` a waiver or a failure is about: the pairs an aggregate covers, plus its own pair when
    its list leaves it out or it judged no pair; any other result's own pair."""
    if result.check in AGGREGATES:
        own = [_own(result)] if result.reason is not None else []
        return [*result.covers, *own]
    if result.check is ReleaseCheckId.outputs_present and result.covers and result.reason not in _UNCOVERED:
        return list(result.covers)
    return [_own(result)]


def sort_pairs(results: Iterable[ReleaseResult]) -> Sorted:
    """Each pair of ``results`` that is waivable, and each that fails, by (check, subject)."""
    waivable: dict[tuple[str, str], ReleasePair] = {}
    failed: dict[tuple[str, str], ReleasePair] = {}
    for result in results:
        for pair in _judged_pairs(result):
            key = (pair.check, pair.subject)
            if pair.status is CheckResultStatus.fail:
                failed.setdefault(key, pair)
            elif pair.status in WAIVABLE:
                waivable.setdefault(key, pair)
    for key in failed:
        waivable.pop(key, None)
    return Sorted([waivable[key] for key in sorted(waivable)], [failed[key] for key in sorted(failed)])
