# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The invariant of freeze and issue, judged by the engine over the typed facts of the exact sealed version
(spec 001, FR-072; docs/contract/flow-hybrid-delta.md, "The invariant is the engine's, outside CEL").

``invariant_refusals`` gives one error finding per fault, and none when the invariant holds:

- the version is sealed;
- no expected check has a failed applicable result, which no rerun undoes;
- every expected check is present, and each analysis check has a bundle for every applicable case;
- every bundle of an expected check is bound to the version's manifest, its seal verifies, and it is complete;
- every applicable result is a pass, or an unknown that an ``accepted_not_verified`` disposition accepts;
- every applicable output is sealed in the version.

A fact that wasn't derived refuses. Each finding has a fixed code and message, names the check, case,
obligation or output as its subject, and quotes no value. The commitments (FR-069) and trials (FR-073) that
freeze and issue also need are judged by their own steps.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from benchhand_contracts.models.flow.activation_schema import ResultFacts, ResultOutcome, VersionFacts

from benchhand_core.flow.expected import CASE_CHECKS, MissingCase
from benchhand_core.flow.findings import (
    CASE_MISSING,
    CHECK_FAILED,
    CHECK_INCOMPLETE,
    CHECK_MISSING,
    CHECK_SEAL_UNVERIFIED,
    CHECK_UNBOUND,
    FACTS_ABSENT,
    OUTPUT_UNSEALED,
    RESULT_NOT_PASSED,
    VERSION_UNSEALED,
)
from benchhand_core.record.finding import Finding, error

SEALED_VERSIONS = ".benchhand/sealed/versions"

_MESSAGES = {
    FACTS_ABSENT: "the expected checks of this version weren't derived, so freeze and issue are refused",
    VERSION_UNSEALED: "the version isn't sealed, so no check can be bound to it",
    CHECK_FAILED: "an expected check has a failed applicable result on this version, which no rerun undoes",
    CHECK_MISSING: "an expected check has no result on this version",
    CASE_MISSING: "an applicable analysis case has no bundle of its expected check on this version",
    CHECK_UNBOUND: "a bundle of an expected check isn't bound to this version's manifest",
    CHECK_SEAL_UNVERIFIED: "a bundle of an expected check has a seal that doesn't verify over the files it lists",
    CHECK_INCOMPLETE: "a bundle of an expected check has no outcome for every expected obligation",
    RESULT_NOT_PASSED: "an applicable result of an expected check isn't a pass or an accepted unknown",
    OUTPUT_UNSEALED: "an applicable output isn't sealed in this version",
}


def _refusal(code: str, path: str, subject: str | None = None) -> Finding:
    return error(code, path, _MESSAGES[code], subject=subject)


def _manifest_path(version: VersionFacts) -> str:
    return f"{SEALED_VERSIONS}/{version.label}/manifest.json"


def _check_refusals(version: VersionFacts, missing_cases: Sequence[MissingCase]) -> Iterator[Finding]:
    """One finding per check and fault, however many iterations expect the check. For a check whose only absence is
    its missing cases, each case gets the finding instead, once however many checks expect it. An analysis check's
    bound, sealed and complete judge the bundles it has, so they are judged with a case missing too."""
    path = _manifest_path(version)
    by_case = {case.check for case in missing_cases}
    seen: set[tuple[str, str]] = set()
    for facts in version.expected_checks:
        found = facts.present or facts.check in CASE_CHECKS
        faults = (
            (not facts.present and facts.check not in by_case, _refusal(CHECK_MISSING, path, facts.check)),
            (found and not facts.bound, _refusal(CHECK_UNBOUND, path, facts.check)),
            (found and not facts.sealed, _refusal(CHECK_SEAL_UNVERIFIED, path, facts.check)),
            (found and not facts.complete, _refusal(CHECK_INCOMPLETE, path, facts.check)),
        )
        for fault, finding in faults:
            if fault and (finding.code, facts.check) not in seen:
                seen.add((finding.code, facts.check))
                yield finding
    for case in dict.fromkeys(case.case for case in missing_cases):
        yield _refusal(CASE_MISSING, path, case)


def _not_passed(result: ResultFacts, failed: set[str]) -> bool:
    """Whether an applicable result blocks: anything but a pass or an accepted unknown. A fail of a check already
    named failed is that check's one fault."""
    if not (result.due and result.in_scope) or result.outcome is ResultOutcome.pass_:
        return False
    if result.outcome is ResultOutcome.unknown:
        return not result.accepted_not_verified
    return not (result.outcome is ResultOutcome.fail and result.check in failed)


def invariant_refusals(
    version: VersionFacts | None, missing_cases: Sequence[MissingCase] | None
) -> tuple[Finding, ...]:
    """Why freeze or issue is refused on ``version``, by FR-072, or nothing when the invariant holds.

    ``missing_cases`` are the applicable analysis cases that ``expected.match_expected`` found no bundle for. None
    for either argument is a derivation that failed or wasn't made, and refuses."""
    if version is None or missing_cases is None:
        return (_refusal(FACTS_ABSENT, SEALED_VERSIONS),)
    path = _manifest_path(version)
    if version.manifest_sha256 is None:
        return (_refusal(VERSION_UNSEALED, path),)
    failed = set(version.failed)
    not_passed = dict.fromkeys(
        (result.bundle, result.obligation) for result in version.results if _not_passed(result, failed)
    )
    return (
        *(_refusal(CHECK_FAILED, path, check) for check in dict.fromkeys(version.failed)),
        *_check_refusals(version, missing_cases),
        *(_refusal(RESULT_NOT_PASSED, bundle, obligation) for bundle, obligation in not_passed),
        *(_refusal(OUTPUT_UNSEALED, path, output.path) for output in version.outputs if not output.sealed),
    )
