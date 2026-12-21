# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The checks a version's freeze or issue expects, and the sealed bundles that show each (spec 001, FR-072).

The checks come from the pinned ``checks_by_iteration`` list. Freeze and issue both expect the ``full``
iteration's checks. Freeze adds the ``design_freeze`` iteration's. Issue adds those and the ``release``
iteration's, so it keeps every expectation of the freeze. Neither expects ``release.seal``, the act of issuing
that packaging runs after the recheck (FR-057), and a check that no obligation applies to on the version isn't
expected (FR-072). A check's bundles are matched by the identity pinned
here with the catalogue, never by a profile's ``check_evidence``. The loader refuses a profile entry that differs
from it, so no profile can move or narrow which bundles count for a check. The analysis checks ``fea.all_cases``
and ``fea.stale_cases`` also match each applicable analysis case by its identity, and name each case that has no
bundle.

Whether a version failed is derived apart from what is expected now (FR-017, amended H-4). It reads every result of
the version bound to its manifest, and counts a failed applicable result of a bundle whose check was expected when
it ran, so no rerun, change of stale evidence or profile change clears a failure. A diagnostic's failure, of a
check that wasn't expected when it ran, blocks nothing (FR-072). Each failure counts for the one check that
produced its bundle.

Whether a run was expected is a fact of the run, which each bundle's manifest records in ``expected_when_run``
(``record/bundle-manifest`` 1.1.0) and the engine reads through spec 003's anchored storage read (spec 003, FR-063).
A bundle without it counts as expected, so its failed applicable results fail the version closed. The manifest
records the check the run ran as in ``check`` (1.2.0), which attributes a bundle that matches several checks' pinned
identities, such as an analysis case's, to one of them. Without it, such a bundle is attributed to none. A bundle's
folder never credits it alone: a pin that names only where a bundle lies (its top and folder) credits only a bundle
whose manifest records the check, while a pin that names a producer or a recipe operation also credits one that
records none. A failure is still counted for the one check the folder names, so that none is dropped.

Each derivation fails closed: a list that wasn't evaluated, or that evaluated to UNKNOWN, gives ``None`` and never
``[]``. An empty set that the list did give is accepted.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from benchhand_contracts.models.flow.activation_schema import (
    ExpectedCheckFacts,
    Iteration,
    ResultFacts,
    ResultOutcome,
)
from benchhand_contracts.models.flow.flow_schema import CheckEvidence, CheckEvidenceTop
from benchhand_contracts.models.record.bundle_manifest_schema import (
    BundleKind,
    BundleManifest,
)
from benchhand_contracts.models.record.decision_schema import CommitmentKind
from pydantic import ValidationError

# The check ids of the shipped checks_by_iteration list (flow/data/checks-by-iteration.celpolicy). The list's CEL
# outputs give no ids without evaluating them, so the set is pinned here. A project rule list that adds a check id
# of its own has its check_evidence entry for it refused with flow.load.check_unknown: fail-closed. The loader's
# tests pin this set to the list literals of the shipped list's outputs.
PINNED_CHECK_IDS: frozenset[str] = frozenset(
    {
        "bom.reconcile",
        "bom.result",
        "build",
        "build_guide",
        "drawings.all",
        "drawings.completeness_unit",
        "drawings.parts",
        "evidence.check",
        "evidence.check_scratch",
        "evidence.check_stage",
        "evidence.check_stage_after_advance",
        "fea.all_cases",
        "fea.smoke_coarse",
        "fea.stale_cases",
        "fits.stackup",
        "fits.stackup_result",
        "form_check.changed",
        "form_check.due",
        "form_check.result",
        "form_check.unit",
        "motion.default_render",
        "motion.default_render_result",
        "recheck.stamp",
        "release.seal",
        "render.views",
        "render.visibility",
        "render.visibility_result",
        "scratch.build",
        "sourcing.selection",
        "static.all_pairs",
        "static.changed_only",
        "static.result",
        "sweep.full",
        "sweep.smoke_changed",
        "sweep.smoke_result",
        "validate",
        "validate.result",
    }
)

FULL_SWEEP = "sweep.full"
# The act of issuing, which the release list selects after the release approval: packaging creates its bundle, so
# it is never a prerequisite of the issue it creates (FR-057; tools/replay/phase_replay/evidence.py, ISSUE_ACT).
ISSUE_ACT = "release.seal"
# The analysis checks whose bundles are one per applicable analysis case, each matched by the case it ran.
CASE_CHECKS: frozenset[str] = frozenset({"fea.all_cases", "fea.stale_cases"})

# The pinned bundle identity of each check that isn't the check bundle named by its id (spec 001, "Engine
# regressions carried from the replay review"). The full sweep's identity requires smoke false and changed_only
# null and excludes a smoke case, so no smoke or changed-only sweep matches it.
_PINNED_EVIDENCE: Mapping[str, CheckEvidence] = MappingProxyType(
    {
        "form_check.due": CheckEvidence(top=CheckEvidenceTop.checks, kind="process"),
        "fea.all_cases": CheckEvidence(top=CheckEvidenceTop.checks, producer="cad-analysis"),
        "fea.stale_cases": CheckEvidence(top=CheckEvidenceTop.checks, producer="cad-analysis"),
        FULL_SWEEP: CheckEvidence(
            top=CheckEvidenceTop.motion,
            operation="sweep",
            options={"smoke": False, "changed_only": None},
            case_excludes="smoke",
        ),
        "motion.default_render": CheckEvidence(top=CheckEvidenceTop.motion, operation="motion_render"),
        "drawings.all": CheckEvidence(top=CheckEvidenceTop.drawings),
    }
)

# The iterations whose checks each step expects, in order.
_STEP_ITERATIONS: Mapping[CommitmentKind, tuple[Iteration, ...]] = MappingProxyType(
    {
        CommitmentKind.freeze: (Iteration.full, Iteration.design_freeze),
        CommitmentKind.issue: (Iteration.full, Iteration.design_freeze, Iteration.release),
    }
)


def pinned_evidence(check: str) -> CheckEvidence:
    """The pinned bundle identity of ``check``: its pinned entry, or else the check bundle named by its id. A copy,
    so no caller changes the pin."""
    pinned = _PINNED_EVIDENCE.get(check)
    if pinned is None:
        return CheckEvidence(top=CheckEvidenceTop.checks, kind=check)
    return pinned.model_copy(deep=True)


def storage_subject(check: str) -> str:
    """The folder under ``checks/<version>/`` that a bundle of ``check`` lies in: the kind its pinned identity
    names, or its id when the pin names none. ``form_check.due``'s bundles lie under ``process/``, so the check a
    run records and the folder it is stored in stay distinct where the pin makes them so."""
    return pinned_evidence(check).kind or check


def _identifies(check: str, bundle: SealedBundle) -> bool:
    """Whether ``bundle``'s run is identified as ``check``'s apart from where it lies (FR-072): its manifest records
    ``check``, or it records none and ``check``'s pinned identity names a producer or a recipe operation, which
    the bundle's own packet and recipe must have. A pin of only a top and a folder, such as a check bundle named by
    the check's id or ``form_check.due``'s ``process``, names where a bundle lies, not which check ran, so its
    bundle needs the recorded check."""
    if bundle.check is not None:
        return bundle.check == check
    pinned = pinned_evidence(check)
    return pinned.producer is not None or pinned.operation is not None


def same_value(left: object, right: object) -> bool:
    """Whether two plain values are equal with the same types throughout, so that ``0`` is not ``false`` and ``[]``
    is not ``null``."""
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(same_value(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(map(same_value, left, right))
    return type(left) is type(right) and left == right


@dataclass(frozen=True)
class ExpectedCheck:
    """One check a step expects, at the iteration whose list selected it."""

    iteration: Iteration
    check: str


def expected_checks(
    step: CommitmentKind,
    outputs: Mapping[Iteration, Sequence[str] | None],
    applicable: Mapping[str, bool],
) -> tuple[ExpectedCheck, ...] | None:
    """The checks ``step``, a freeze or an issue, expects on a version, from the ``checks_by_iteration`` list's
    output at each iteration for that version's facts.

    An iteration missing from ``outputs``, or given as None, is a list not evaluated or evaluated to UNKNOWN, and
    gives None. Each iteration's checks are listed once, in the list's order. An issue's ``release`` entries hold
    the ``design_freeze`` iteration's checks as well as the release list's own, so issue keeps the freeze's. The
    issue act is never expected.

    ``applicable`` says, by check id, whether any of the check's obligations is due at or before the version's stage
    and in scope for its service class (FR-072). A check it gives as False isn't expected. A check it doesn't name
    has an applicability not known, and stays expected."""
    iterations = _STEP_ITERATIONS.get(step)
    if iterations is None:
        raise ValueError("only a freeze or an issue expects checks")
    selected: dict[Iteration, tuple[str, ...]] = {}
    for iteration in iterations:
        output = outputs.get(iteration)
        if output is None:
            return None
        selected[iteration] = tuple(output)
    if step is CommitmentKind.issue:
        selected[Iteration.release] = selected[Iteration.design_freeze] + selected[Iteration.release]
    return tuple(
        ExpectedCheck(iteration, check)
        for iteration, checks in selected.items()
        for check in dict.fromkeys(checks)
        if check != ISSUE_ACT and applicable.get(check, True)
    )


@dataclass(frozen=True)
class BundleRow:
    """One obligation's outcome in a bundle, as the bundle reader reads it before any check is matched to the
    bundle. ``due`` and ``in_scope`` are the two scope predicates of FR-072, and ``accepted_not_verified`` is FR-071's
    effective acceptance of this one row. ``not_assessed`` says the bundle gives the row as not_assessed, which its
    ``outcome`` reads as unknown (FR-072); only such rows let a bundle claim ``not_assessed``. The matcher puts each
    into a ``ResultFacts`` of the check that it matched."""

    obligation: str
    outcome: ResultOutcome
    due: bool
    in_scope: bool
    accepted_not_verified: bool
    not_assessed: bool = False


# `sealed_bundles.version_bundles` reads each check bundle of a version into one of these, and takes its manifest's
# run facts through with_manifest.
@dataclass(frozen=True)
class SealedBundle:
    """One sealed bundle of a version, with the properties a check's identity matches. ``top`` is its directory
    under ``.benchhand/sealed/``, ``kind`` its directory under ``checks/<version>/``, ``producer`` its producer,
    and ``operation``, ``options`` and ``case`` its recipe's. ``check`` is the check id its run names, which
    decides between checks whose pinned identities it matches, such as ``fea.all_cases`` and ``fea.stale_cases``.
    ``expected_when_run`` is its manifest's record of whether that check was expected for the version when it ran,
    and None when the manifest doesn't record it. ``result`` is the status its result.json claims for the bundle
    (``pass``, ``fail``, ``unknown`` or ``not_assessed``), and None when the reader didn't give it. A bundle whose
    status contradicts its rows is refused as inconsistent (``inconsistent``).
    ``seal_verified`` is whether its seal verifies over every file it lists, and ``complete`` whether it has an
    outcome for every expected obligation. The options and rows are copied in."""

    path: str
    top: BundleKind
    version_manifest_sha256: str | None
    seal_verified: bool
    complete: bool
    rows: tuple[BundleRow, ...] = ()
    kind: str | None = None
    producer: str | None = None
    operation: str | None = None
    options: Mapping[str, object] = field(default_factory=dict)
    case: str | None = None
    check: str | None = None
    expected_when_run: bool | None = None
    result: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "rows", tuple(self.rows))
        object.__setattr__(self, "options", MappingProxyType(copy.deepcopy(dict(self.options))))

    def with_manifest(self, manifest: BundleManifest) -> SealedBundle:
        """This bundle with the run facts its validated ``manifest`` records: the version manifest it is bound to,
        the check its run ran as and whether that check was expected when it ran (``record/bundle-manifest``
        1.2.0). A fact the manifest doesn't record is None, so a bundle without a check that matches several
        checks is attributed to none of them."""
        return replace(
            self,
            version_manifest_sha256=manifest.version_manifest_sha256,
            check=manifest.check,
            expected_when_run=manifest.expected_when_run,
        )


def matches(evidence: CheckEvidence, bundle: SealedBundle) -> bool:
    """Whether ``bundle`` has the bundle identity ``evidence`` gives: its top, and each property the identity
    names. Producer is a prefix of the bundle's producer, each option must equal the recipe's with its type, and a
    case must not contain ``case_excludes``."""
    wanted = evidence.options or {}
    checks = (
        bundle.top.value == evidence.top.value,
        evidence.kind is None or bundle.kind == evidence.kind,
        evidence.producer is None or (bundle.producer or "").startswith(evidence.producer),
        evidence.operation is None or bundle.operation == evidence.operation,
        all(
            key in bundle.options and same_value(bundle.options[key], value) for key, value in wanted.items()
        ),
        evidence.case_excludes is None or evidence.case_excludes not in (bundle.case or ""),
    )
    return all(checks)


@dataclass(frozen=True)
class MissingCase:
    """An applicable analysis case that no bundle of its expected check ran."""

    check: str
    case: str


@dataclass(frozen=True)
class ExpectedEvidence:
    """The facts of a version's expected checks: one ``ExpectedCheckFacts`` per expected check and iteration, one
    ``ResultFacts`` per check, bundle and obligation, and the applicable analysis cases that no bundle ran. The
    models are built fresh for each derivation."""

    expected_checks: tuple[ExpectedCheckFacts, ...]
    results: tuple[ResultFacts, ...]
    missing_cases: tuple[MissingCase, ...]


@dataclass(frozen=True)
class _Matched:
    bundles: tuple[SealedBundle, ...]
    missing_cases: tuple[MissingCase, ...]


def _raw(row: BundleRow) -> str:
    """The outcome the bundle gives ``row``, before a not_assessed row is read as unknown."""
    return "not_assessed" if row.not_assessed else row.outcome.value


def _shown(bundle: SealedBundle) -> str:
    """The status the rows of ``bundle`` show as the bundle gives them: fail, else unknown for an unknown or missing
    row or an incomplete bundle, else not_assessed for a not_assessed row, else pass (the packet's own rule)."""
    outcomes = {_raw(row) for row in bundle.rows}
    if "fail" in outcomes:
        return "fail"
    if outcomes & {"unknown", "missing"} or not bundle.complete:
        return "unknown"
    return "not_assessed" if "not_assessed" in outcomes else "pass"


def inconsistent(bundle: SealedBundle) -> bool:
    """Whether the status ``bundle`` claims contradicts its rows as it gives them, before any row is read: it says
    fail while the rows pass, or pass while a row fails, or not_assessed while a row is unknown, or any other status
    than the rows show. A bundle that claims no status isn't judged."""
    if bundle.result is None:
        return False
    return bundle.result != _shown(bundle)


def applicable_status(bundle: SealedBundle) -> str | None:
    """The status a gate reads for ``bundle``, the fast path's and the full path's alike. A pass comes only from
    the rows: every applicable row (due and in scope, FR-072; a row whose scope can't be told is in scope) passes,
    and the bundle is ``complete``, with an outcome for every obligation it expects. Its claim must then agree with
    its rows as it gives them: a claimed pass, or a claimed fail, unknown or not_assessed that its rows show only
    outside either scope, is a pass, since a known out-of-scope result blocks nothing. The claim only lowers the
    status: a failed applicable row, or a claimed fail its rows don't show (``inconsistent``), is fail, any other
    claim that contradicts the rows is unknown, and an applicable row that is unknown or not_assessed keeps the
    claim. A bundle that claims no status gives None."""
    if bundle.result is None:
        return None
    shown = _shown(replace(bundle, rows=tuple(row for row in bundle.rows if row.due and row.in_scope)))
    contradicted = inconsistent(bundle)
    if shown == "fail" or (contradicted and bundle.result == "fail"):
        return "fail"
    if contradicted:
        return "unknown"
    return shown if shown == "pass" or bundle.result in ("pass", "fail") else bundle.result


def _counts_for(check: str, bundle: SealedBundle) -> bool:
    """Whether ``bundle`` is evidence of ``check``: it has the check's pinned identity, and its run is identified
    as ``check``'s (``_identifies``). A bundle never counts for a check other than the one it ran as, one that
    records a check whose identity it lacks counts for none, and its folder alone credits it with none. Without a
    recorded check, every check whose producer or recipe it has may count it. An inconsistent bundle counts for
    none: it is refused, and its fail still counts in ``failed_checks``."""
    return matches(pinned_evidence(check), bundle) and _identifies(check, bundle) and not inconsistent(bundle)


def _matched(
    check: str, bundles: Sequence[SealedBundle], cases: Mapping[str, Sequence[str] | None]
) -> _Matched | None:
    """The bundles of ``check`` by its pinned identity and recorded check (``_counts_for``) and, for an analysis
    check, by each applicable case, which is None when its cases weren't enumerated."""
    found = tuple(bundle for bundle in bundles if _counts_for(check, bundle))
    if check not in CASE_CHECKS:
        return _Matched(found, ())
    applicable = cases.get(check)
    if applicable is None:
        return None
    wanted = tuple(dict.fromkeys(applicable))
    by_case = tuple(bundle for bundle in found if bundle.case in wanted)
    ran = {bundle.case for bundle in by_case}
    return _Matched(by_case, tuple(MissingCase(check, case) for case in wanted if case not in ran))


def _check_facts(
    expected: ExpectedCheck, matched: _Matched, manifest_sha256: str | None
) -> ExpectedCheckFacts:
    """An analysis check is present when every applicable case has a bundle, and its other facts judge the bundles
    found, so a missing case hides no fault of another case's bundle. Any other check's facts need a bundle."""
    bundles = matched.bundles
    if expected.check in CASE_CHECKS:
        present, found = not matched.missing_cases, True
    else:
        present = found = bool(bundles)
    return ExpectedCheckFacts(
        check=expected.check,
        iteration=expected.iteration,
        present=present,
        bound=found
        and manifest_sha256 is not None
        and all(bundle.version_manifest_sha256 == manifest_sha256 for bundle in bundles),
        sealed=found and all(bundle.seal_verified for bundle in bundles),
        complete=found and all(bundle.complete for bundle in bundles),
    )


def _results(check: str, matched: _Matched) -> list[ResultFacts]:
    return [
        ResultFacts(
            check=check,
            bundle=bundle.path,
            obligation=row.obligation,
            outcome=row.outcome,
            due=row.due,
            in_scope=row.in_scope,
            accepted_not_verified=row.accepted_not_verified,
        )
        for bundle in matched.bundles
        for row in bundle.rows
    ]


class _Unattributed(Exception):
    """A failed bundle whose check can't be told: it matches several checks' identities and records none of them,
    or it records a check that isn't pinned or whose identity it lacks."""


def producing_check(bundle: SealedBundle) -> str | None:
    """The check that produced ``bundle``, the one a failure of it counts for. A bundle whose manifest records a
    check is that check's when it has that pinned check's identity, and otherwise raises ``_Unattributed``, even
    when it matches no identity at all, so a recorded run's failure is never dropped or counted for a check it
    didn't run as. A bundle that records none is the one pinned check whose identity it matches, its folder
    included, None when it matches none, so it is no check's evidence, and raises ``_Unattributed`` when it matches
    several. A failure is counted on that weaker evidence so that none is dropped; a pass is credited only through
    ``credited_check``, which also needs the run identified."""
    matched = [check for check in sorted(PINNED_CHECK_IDS) if matches(pinned_evidence(check), bundle)]
    if bundle.check is not None:
        if bundle.check in matched:
            return bundle.check
        raise _Unattributed
    if len(matched) > 1:
        raise _Unattributed
    return matched[0] if matched else None


def credited_check(bundle: SealedBundle) -> str | None:
    """The check ``bundle`` is the evidence of, as a version's fast check: the check that produced it
    (``producing_check``) when its run is identified as that check's (``_identifies``), never by the folder it
    lies in alone. None when it is no pinned check's, when its check can't be told, as it matches several pinned
    identities and its manifest records none, or records a check whose identity it lacks, when only its folder
    names the check, and when it is inconsistent, so the caller fails closed on it."""
    if inconsistent(bundle):
        return None
    try:
        check = producing_check(bundle)
    except _Unattributed:
        return None
    return check if check is not None and _identifies(check, bundle) else None


def _applicable_fail(bundle: SealedBundle) -> bool:
    """Whether ``bundle`` has a failed applicable result. A bundle that claims fail against rows that don't show one
    is inconsistent, and its fail counts: which of its rows are applicable can't be told, so it fails closed."""
    if inconsistent(bundle) and bundle.result == "fail":
        return True
    return any(row.outcome is ResultOutcome.fail and row.due and row.in_scope for row in bundle.rows)


# activation.py puts this into VersionFacts.failed, from every bundle `sealed_bundles.version_bundles` reads for the
# version. STUB(bhn-bmzl): the engine's check run writes each bundle's expected_when_run when the check runs, from
# whether the pinned list selected it for the version under the profile in force; no engine code writes bundles yet.
def failed_checks(
    bundles: Sequence[SealedBundle],
    manifest_sha256: str | None,
) -> tuple[str, ...] | None:
    """The checks with a failed applicable result on the version whose manifest has ``manifest_sha256``, each
    once, in id order, whatever the lists select now (FR-017, amended H-4; FR-072).

    Every bundle bound to that manifest counts, a rerun's beside the one it reran, and a bundle bound to another
    manifest is another version's. A result is applicable when its obligation is due at or before the version's
    stage and in scope for its service class. Each bundle's ``expected_when_run`` says whether its check was
    expected when it ran: True makes its failure permanent, and None counts as expected. False makes it a diagnostic
    whose failure isn't listed here, so it doesn't make the version ineligible for good. A check expected now that
    the bundle matches still reads its result through ``match_expected``. A failure counts for the check that
    produced its bundle (``producing_check``). None when a failed bundle matches several checks and names none, so
    its check can't be told. An unsealed version has no bound result, so nothing failed."""
    if manifest_sha256 is None:
        return ()
    failed: set[str] = set()
    for bundle in bundles:
        if bundle.version_manifest_sha256 != manifest_sha256 or not _applicable_fail(bundle):
            continue
        if bundle.expected_when_run is False:
            continue
        try:
            check = producing_check(bundle)
        except _Unattributed:
            return None
        if check is not None:
            failed.add(check)
    return tuple(sorted(failed))


# STUB(bhn-bmzl): activation.py puts these facts into VersionFacts, from the merged checks_by_iteration outputs of
# the verified lists and the bundles the sealed-version reader reads.
def match_expected(
    expected: Sequence[ExpectedCheck] | None,
    bundles: Sequence[SealedBundle],
    cases: Mapping[str, Sequence[str] | None],
    manifest_sha256: str | None,
) -> ExpectedEvidence | None:
    """The facts of ``expected`` on a version whose manifest has ``manifest_sha256``, from that version's sealed
    ``bundles``. ``cases`` gives the applicable analysis case ids of each analysis check.

    Every bundle of a check counts, the bundle of a rerun beside the bundle it reran. A bundle counts for a check
    only by the check's pinned identity. None when ``expected`` is None, when an expected analysis check's cases
    weren't enumerated, or when a check id isn't one the activation contract allows. Whether the version failed is
    for ``failed_checks`` to say, apart from what is expected now."""
    if expected is None:
        return None
    matched: dict[str, _Matched] = {}
    for check in dict.fromkeys(item.check for item in expected):
        found = _matched(check, bundles, cases)
        if found is None:
            return None
        matched[check] = found
    try:
        facts = tuple(_check_facts(item, matched[item.check], manifest_sha256) for item in expected)
        results = tuple(result for check, found in matched.items() for result in _results(check, found))
    except ValidationError:
        return None
    missing = tuple(case for found in matched.values() for case in found.missing_cases)
    return ExpectedEvidence(facts, results, missing)
