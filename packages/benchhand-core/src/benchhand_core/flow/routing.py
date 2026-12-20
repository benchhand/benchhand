# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Finding routing and bounded escalation (spec 001, FR-070).

Each finding on a version goes to the activity that the profile's route table names for its code. It goes to chat
for the owner once it has K attempts in a row, K being `flow.escalate_after_attempts` (`FlowLimits`). An attempt is
a version whose run gave the finding when the inputs the finding depends on had changed since the last attempt. A
rerun on unchanged inputs isn't an attempt. A digest of the inputs that is unknown makes the finding's count
absent, never an attempt, until a run that reads ends its attempts (the amendment of FR-070 of 2026-12-20). An open
finding whose count is absent goes to chat for the owner too, as one at K does: a count that can't be established
never keeps a finding from the owner.
A streak is
one check's: its key names the run's bundle and the check id its sealed manifest records, so two checks never share
a streak or end each other's. A partial run, one that didn't cover every obligation it expected, ends no streak of
an obligation it gave no result for: such a streak's count is absent until a run that establishes the result ends
it (review fix8 of PR #782, rules 4 and 5). `finding_inputs` gives this module each version's findings with a
cross-version key and the sha256 of their inputs. The view groups findings by the
`activity` filled here and does no routing of its own. Nothing here is written, and no value of a finding is
quoted.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from benchhand_contracts.models.flow.activation_schema import FindingFacts, VersionFindings
from benchhand_contracts.models.record.common_schema import Outcome
from benchhand_contracts.models.record.manufacturing_findings_schema import FindingStatus

from benchhand_core.flow.definition import Flow
from benchhand_core.flow.limits import DEFAULT_LIMITS, FlowLimits

__all__ = [
    "AttemptCounter",
    "FindingKey",
    "FindingObservation",
    "FindingRef",
    "RoutedFindings",
    "RunId",
    "VersionObservation",
    "count_attempts",
    "finding_activity",
    "finding_ref",
    "route_findings",
]

_UNRESOLVED = frozenset({Outcome.fail, Outcome.unknown})
"""The outcomes of a finding that still needs work. A version whose run gives the finding with any other outcome,
or doesn't give it, ends its attempts in a row."""


RunId = tuple[str, str | None]
"""One streak's run across versions: the run's bundle on every version, such as its folder name, and the check id
the run ran as, None for a caller that keys a run by its bundle alone."""


@dataclass(frozen=True)
class FindingKey:
    """One finding's identity across versions. `FindingFacts` has no subject, so the caller supplies this key:
    `run` is the run's bundle on every version, such as its folder name, `code` the finding code, `subject` a
    stable text of the finding's subject, and `check` the check id the run ran as, as its sealed manifest records
    it, so two checks that match one bundle never share a streak (review fix8 of PR #782, rule 4)."""

    run: str
    code: str
    subject: str
    check: str | None = None

    @property
    def stream(self) -> RunId:
        """The run this finding's streak is of: its bundle and its check."""
        return self.run, self.check


@dataclass(frozen=True)
class FindingObservation:
    """A finding one run gave on one version. `inputs_sha256` is the sha256 of what the finding depends on: the
    geometry and parameters of its subject, and its run's own inputs. It is None when the caller can't derive it
    from verified sealed content, and an unknown digest makes the finding's count absent (`count_attempts`)."""

    key: FindingKey
    outcome: Outcome
    inputs_sha256: str | None
    obligation: str | None = None
    """The obligation the finding is about, which a partial run must give a result for to end its streak."""


@dataclass(frozen=True)
class VersionObservation:
    """One version's runs and the findings they gave. `runs` names each run that ran on the version, by its bundle
    and check (`RunId`). A run that gave any finding ran, a passing one included, even when `runs` leaves it out.

    `findings` holds only the findings of the version's current bundles, those no rerun has replaced, in the
    replay's order: bundle by bundle, and each bundle's findings in its order. A replaced bundle's findings stay in
    the version's append-only `VersionFindings`, but they are no attempt, so they are left out here.

    `unread` names each run whose outcome on the version can't be read, such as a stale check bundle's, and is None
    when no run of the version reads. Such a run may have given a finding or ended its attempts, so a count that
    rests on it is withheld until the run ends the finding's attempts on a version that reads. It names a run by its
    bundle alone, so it withholds the count of every check of that bundle.

    `partial` holds, for each run that ran without covering every obligation it expected (`complete: false`), the
    obligations it gave a result for: an outcome or a finding. Such a run ends the streak only of a finding whose
    obligation is among them; any other streak of it it leaves unread, with its count absent, as it neither ended
    nor gave the finding (review fix8 of PR #782, rule 5)."""

    runs: frozenset[RunId]
    findings: tuple[FindingObservation, ...]
    unread: frozenset[str] | None = frozenset()
    partial: Mapping[RunId, frozenset[str]] = field(default_factory=dict)


FindingRef = tuple[str, str, str]
"""A finding on one version: its producer bundle, that bundle's manifest sha256 and its id, the key a disposition
names (`FindingFacts.producer`, `FindingFacts.id`)."""


@dataclass(frozen=True)
class RoutedFindings:
    """A version's findings with `activity` and `attempts` filled, and the ones that go to chat for the owner."""

    findings: VersionFindings
    escalated: tuple[FindingFacts, ...]
    """The open findings, failing or unknown, with at least K attempts or a count that can't be established, in the
    order of `findings`. Each keeps its activity, so the view still groups it under its route."""


def finding_ref(finding: FindingFacts) -> FindingRef:
    """The key of `finding` on its version."""
    return finding.producer.bundle, finding.producer.manifest_sha256, finding.id


def finding_activity(flow: Flow, code: str) -> str | None:
    """The activity that owns a finding with `code`, or None when no route matches or the flow has no route table,
    as under the legacy profile. FR-070 doesn't say which route wins when several prefixes start the code, so the
    first match in the profile's order wins, as the activation contract (`FindingFacts.activity`) and the phase
    replay read the table."""
    for route in flow.finding_routes or ():
        if code.startswith(route.prefix):
            return route.activity
    return None


def _unresolved(version: VersionObservation) -> dict[FindingKey, str | None]:
    """The inputs digest of each finding the version's runs gave unresolved. Of several findings with one key, the
    last one's digest counts, as the phase replay keeps the last finding per key."""
    return {
        observation.key: observation.inputs_sha256
        for observation in version.findings
        if observation.outcome in _UNRESOLVED
    }


def count_attempts(history: Sequence[VersionObservation]) -> dict[FindingKey, int]:
    """The attempts in a row of each finding that the version judged, the end of `history`, gives unresolved
    (failing or unknown).

    `history` is the versions in order, oldest first. A finding's first version is its first attempt. A later
    version adds one when the finding's inputs digest differs from its last attempt's, and adds nothing on a rerun
    with the same digest. An unknown digest, on the first version or a later one, makes the finding's count absent,
    never an attempt: two unknown digests never count as two. A version whose run ran without giving the finding
    unresolved ends its attempts in a row, an absent count among them, and a version whose run didn't run leaves
    them; a partial run that gave no result for the finding's obligation leaves its count absent instead
    (`VersionObservation.partial`). A finding whose run was unread on a version since its attempts last ended has no
    count (`VersionObservation.unread`). A run is its bundle and its check (`FindingKey.stream`)."""
    counter = AttemptCounter()
    found: dict[FindingKey, int] = {}
    for version in history:
        found = counter.observe(version)
    return found


class AttemptCounter:
    """`count_attempts`, one version at a time: `observe` gives the counts of the version it is given, so a caller
    that needs every version's counts reads the history once."""

    def __init__(self) -> None:
        # each finding's attempts and its last attempt's digest; None while they rest on a run that didn't read, on
        # a digest that is unknown or on a partial run that gave no result for them
        self._attempts: dict[FindingKey, tuple[int, str] | None] = {}
        self._obligations: dict[FindingKey, str | None] = {}
        # the step of the history each run last read on, and each bundle, or every one, was last unread on; a
        # version's reads come before its unread runs, so a run unread on it stays unread
        self._step = 0
        self._read_at: dict[RunId, int] = {}
        self._unread_at: dict[str, int] = {}
        self._all_unread_at = -1

    def _blind(self, stream: RunId) -> bool:
        """Whether `stream` was unread on a version since it last ran on one that reads."""
        unread = max(self._unread_at.get(stream[0], -1), self._all_unread_at)
        return unread > self._read_at.get(stream, -1)

    def _count(self, key: FindingKey, digest: str | None) -> None:
        """Count the finding's next entry: one more when its digest is known and differs from the last one's, or it
        is the first; absent from an unknown digest on until the finding's run ends its attempts."""
        if digest is None or (key not in self._attempts and self._blind(key.stream)):
            self._attempts[key] = None
            return
        state = self._attempts.get(key, (0, digest))
        if state is None:
            return
        count, last = state
        self._attempts[key] = (count + 1 if count == 0 or digest != last else count, digest)

    def _mark_unread(self, unread: frozenset[str] | None) -> None:
        if unread is None:
            self._all_unread_at = self._step + 1
        for run in unread or ():
            self._unread_at[run] = self._step + 1
        for key in self._attempts:
            if unread is None or key.run in unread:
                self._attempts[key] = None

    def _end(
        self, version: VersionObservation, ran: frozenset[RunId], found: Mapping[FindingKey, str | None]
    ) -> None:
        """End the streak of each finding whose run ran on `version` without giving it unresolved; a partial run
        that gave no result for the finding's obligation leaves its streak unread instead."""
        for key in [key for key in self._attempts if key.stream in ran and key not in found]:
            covered = version.partial.get(key.stream)
            if covered is not None and self._obligations.get(key) not in covered:
                self._attempts[key] = None
            else:
                del self._attempts[key]

    def observe(self, version: VersionObservation) -> dict[FindingKey, int]:
        """Take in the next version, and give the attempts of each finding it gives unresolved that has a count."""
        found = _unresolved(version)
        ran = version.runs | {observation.key.stream for observation in version.findings}
        self._step += 2
        self._end(version, ran, found)
        for key, digest in found.items():
            self._count(key, digest)
        self._read_at |= dict.fromkeys(ran, self._step)
        self._obligations |= {
            observation.key: observation.obligation
            for observation in version.findings
            if observation.outcome in _UNRESOLVED
        }
        if version.unread is None or version.unread:
            self._mark_unread(version.unread)
        return {key: state[0] for key in found if (state := self._attempts.get(key)) is not None}


def _escalates(finding: FindingFacts, limit: int) -> bool:
    """Whether `finding` goes to chat for the owner: it is open, failing or unknown, and its attempts reach `limit`
    or can't be established (absent), so a count that can't be read never keeps it from the owner."""
    return (
        finding.status is FindingStatus.open
        and finding.outcome in _UNRESOLVED
        and (finding.attempts is None or finding.attempts >= limit)
    )


def route_findings(
    flow: Flow,
    findings: VersionFindings,
    attempts: Mapping[FindingRef, int],
    limits: FlowLimits = DEFAULT_LIMITS,
) -> RoutedFindings:
    """Copies of `findings`, each with the activity the route table gives it and its attempts from `attempts`, by
    `finding_ref`. A finding with no entry in `attempts` keeps `attempts` absent. An open finding, failing or
    unknown, goes to chat for the owner once its attempts reach `limits.escalate_after_attempts`, or at once when
    its count is absent, as it can't be established (FR-070, lead ruling 1 on review fix7 of PR #782). Each copy is
    checked against its contract and holds only the fields that are set, so an absent `activity` or `attempts`
    stays absent on the wire. `findings` is left as it is."""
    routed = [_routed(flow, finding, attempts.get(finding_ref(finding))) for finding in findings.items]
    limit = limits.escalate_after_attempts
    escalated = tuple(finding.model_copy(deep=True) for finding in routed if _escalates(finding, limit))
    return RoutedFindings(VersionFindings(items=routed), escalated)


def _routed(flow: Flow, finding: FindingFacts, attempts: int | None) -> FindingFacts:
    """A copy of `finding` with its set fields, and `activity` and `attempts` only where they have a value."""
    data = finding.model_dump(exclude_unset=True, exclude={"activity", "attempts"})
    activity = finding_activity(flow, finding.code)
    if activity is not None:
        data["activity"] = activity
    if attempts is not None:
        data["attempts"] = attempts
    return FindingFacts.model_validate(data)
