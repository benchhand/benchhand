# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The evidence assessment of one built version: the status of every obligation, the facets and the digest.

A port of the prototype's evidence.py `assess` (skills/cad-record/scripts/evidence.py at release.toml
reference_commit 412b5d9, lines 713-848), with `_disposition` and `_dispose` (1009-1044), `_facets`
(1047-1066) and the evidence.csv_unsupported rule of `_verification` (1069-1102). Every obligation gets
exactly one status, from three sources only: the record itself, the version's sealed packets and the
accepted ledger. Pure over (record, built version, today): no I/O and no clock.

A packet the reader or the assessment refuses, carried or not, refuses the acceptance: no digest forms over it
(FR-039). Limit: the reader skips a sources folder that does not read; bead bhn-cv54 fixes it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from benchhand_contracts import EvidenceAssessment
from benchhand_contracts.models.record.common_schema import Obligation

from benchhand_core.record import documents
from benchhand_core.record.evidence import acceptance, scope
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.built import BuiltVersion, ChangedSinceBuild, NotComputed, Packet
from benchhand_core.record.evidence.digest import acceptance_digest, acceptance_inventory, expected_digest
from benchhand_core.record.evidence.guidelines import with_guideline_digests
from benchhand_core.record.evidence.joints import JointFinding, joint_results
from benchhand_core.record.evidence.ledger import (
    EntryContext,
    EntryJudgement,
    credit,
    entry_targets,
    judge_entry,
    untargeted_judgement,
)
from benchhand_core.record.evidence.obligations import required_checks, subject_of, uncovered_route
from benchhand_core.record.evidence.packets import Candidate, OutcomeReading, packet_problems, read_outcomes
from benchhand_core.record.evidence.paths import (
    PATH_CODES,
    SEALED_ROOT,
    dependents,
    disposition_problems,
)
from benchhand_core.record.evidence.record_decided import held_parts, record_decided
from benchhand_core.record.evidence.results import LEVELS, NOT_REQUIRED, best, facets, worst
from benchhand_core.record.evidence.use_case import assess_use_case
from benchhand_core.record.evidence.view import JsonMap, RecordView, items, mapping, view
from benchhand_core.record.evidence.waivers import WaiverScope, waiver_problem
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.model import Decision, Record, as_json
from benchhand_core.record.rules.assembly import Inventory, Occurrence, inventory, refuse_too_large
from benchhand_core.record.rules.assembly_steps import Placement, build_facts, placements
from benchhand_core.record.rules.decisions import unapproved_basis, unknown_decision

FINDINGS = f"{documents.MANUFACTURING_DIR}/findings.yaml"
EVIDENCE = f"{documents.MANUFACTURING_DIR}/evidence.yaml"
PRODUCT = documents.PRODUCT.path
NOT_COMPUTED = "not_computed"
__all__ = ["EvidenceAssessment", "assess", "replacement_evidence"]


def _finding(code: str, severity: str, path: str, message: str, **optional: str | None) -> Finding:
    data: dict[str, Any] = {"code": code, "severity": severity, "path": path, "message": message}
    data.update({key: value for key, value in optional.items() if value})
    return Finding.model_validate(data)


def _part_of(placed: Inventory | None):
    """The PN a part reference (a PN or @occurrence) names, None when it names none."""

    def part_of(ref: str) -> str | None:
        found = placed.resolve(ref) if placed is not None else None
        return found.pn if isinstance(found, Occurrence) else None

    return part_of


def _places(record: Record, placed: Inventory) -> Mapping[str, Placement]:
    """Each place step's retention; none from a refused inventory, which gives no build state."""
    if placed.refused:
        return {}
    assembly = as_json(record.assembly)
    return placements(assembly, placed, build_facts(record.assembly, record.parts, placed))


def _obligation_requirements(obligation: Obligation | None) -> tuple[str, ...]:
    if obligation is None:
        return ()
    ids = {obligation.requirement, *items(subject_of(obligation).get("requirements"))}
    return tuple(sorted(i for i in ids if i))


@dataclass
class _State:
    record: RecordView
    placed: Inventory | None
    built: BuiltVersion
    today: date
    expected: tuple[Obligation, ...]
    by_id: dict[str, Obligation]
    candidates: dict[str, list[Candidate]]
    collisions: frozenset[str] = frozenset()
    # each place step's retention (FR-020); empty for a refused inventory
    places: Mapping[str, Placement] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    waivers: dict[str, JsonMap] = field(default_factory=dict)
    # obligation id -> the bundles whose fail an accepted waiver disposition covers; a waiver binds its own bundle
    waived_bundles: dict[str, set[str]] = field(default_factory=dict)
    # the obligations a standing ledger waiver entry covers
    ledger_waived: set[str] = field(default_factory=set)
    # the obligations a refused packet names: whatever else shows, none of them can pass (FR-019)
    refused_behind: set[str] = field(default_factory=set)
    entry_results: dict[str, str] = field(default_factory=dict)
    # evidence ids with a row the record decides (FR-059): never replacement evidence, whatever other rows share it
    decided_ids: set[str] = field(default_factory=set)
    # the coded findings behind a record-decided joint's reasons, by obligation id
    causes: dict[str, tuple[JointFinding, ...]] = field(default_factory=dict)
    untargeted: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    critical: list[dict[str, Any]] = field(default_factory=list)
    accepted: list[Packet] = field(default_factory=list)
    complete: bool = True
    # obligation id -> the bundles whose unknown row an accepted_not_verified disposition covers (FR-071)
    not_verified: dict[str, set[str]] = field(default_factory=dict)
    # the rows that let an unknown obligation through, for the assessment's accepted_not_verified
    let_through: list[dict[str, str]] = field(default_factory=list)


def _record_sources(state: _State) -> None:
    """intent.* and assembly.joint are decided by the record itself (evidence.py:739-750)."""
    held = held_parts(state.places, state.placed) if state.placed is not None else {}
    joints = joint_results(state.record, _part_of(state.placed), held)
    use_case = assess_use_case(state.record)
    decided = record_decided(state.record, state.places)
    for obligation in state.expected:
        found = state.candidates[obligation.id]
        if obligation.id in decided:
            found.append((decided[obligation.id].result, "record", decided[obligation.id].reason))
        elif obligation.family == "intent.use_case":
            ready = ("pass", "record", "the use case is confirmed and supports a final choice")
            blocked = ("unknown", "record", "; ".join(use_case.blocking))
            found.append(ready if use_case.final_ready else blocked)
        elif obligation.family == "assembly.joint":
            joint = joints.get(obligation.id)
            if joint is None:
                _undecided_joint(state, obligation, found)
                continue
            found.append((joint.result, "record", joint.reason))
            state.causes[obligation.id] = joint.findings
        elif obligation.family.startswith(fp.RECORD_FAMILIES):
            found.append(("unknown", "record", obligation.basis))


UNRETAINED_TEXT = "what retains the placed part is not decided"
UNRETAINED_CODE = "joint.unretained"


def _undecided_joint(state: _State, obligation: Obligation, found: list[Candidate]) -> None:
    """A joint the record neither judges nor decides (an undecided `place`): unknown, with fixed text and the
    operation id as the cause subject, never in the reason (ADR-0026: no record value in the text)."""
    found.append(("unknown", "record", UNRETAINED_TEXT))
    operation = subject_of(obligation).get("assembly_operation")
    if isinstance(operation, str):
        cause = JointFinding("unretained", UNRETAINED_CODE, UNRETAINED_TEXT, operation)
        state.causes[obligation.id] = (cause,)


def _stale_since_build(state: _State) -> dict[str, tuple[str, ...]]:
    staleness = state.built.staleness
    if isinstance(staleness, NotComputed):
        message = (
            f"build staleness was not computed: {staleness.reason}; no producer outcome it decides counts"
        )
        state.findings.append(
            _finding("evidence.staleness_not_computed", "error", f"{SEALED_ROOT}/versions", message)
        )
        return {}
    subjects = [fp.SubjectOf(o, subject_of(o)) for o in state.expected]
    return fp.stale_obligations(subjects, staleness.changed, staleness.access)


def _packet_sources(state: _State) -> None:
    """The version's sealed packets (evidence.py:752-790)."""
    state.findings.extend(state.built.packet_findings)
    if state.built.packet_findings:
        state.complete = False
    stale = _stale_since_build(state)
    decided = frozenset(record_decided(state.record, state.places))
    reading = OutcomeReading(state.candidates, state.findings, decided)
    for packet in state.built.packets:
        problems = packet_problems(packet.data, state.by_id)
        if problems:
            message = f"{packet.bundle}/result.json: " + "; ".join(problems)
            path = f"{packet.bundle}/result.json"
            state.findings.append(_finding("packet.invalid", "error", path, message))
            state.complete = False
            state.refused_behind.update(_named(packet.data, state.by_id))
            continue
        state.accepted.append(packet)
        if packet.data.get("complete") is not True:
            state.complete = False
        read_outcomes(packet, state.by_id, state.built, stale, reading)


def _named(data: JsonMap, expected: Mapping[str, Obligation]) -> set[str]:
    """The expected obligations a packet names in its outcomes, expected checks or findings."""
    rows = [*items(data.get("outcomes")), *items(data.get("findings"))]
    named = {mapping(row).get("obligation") for row in rows}
    named |= {mapping(item).get("id") for item in items(data.get("expected"))}
    return {ident for ident in named if isinstance(ident, str) and ident in expected}


def _reliant(state: _State, judged: dict[int, EntryJudgement]) -> None:
    """An entry resting on an entry the path rules refuse is unknown too, directly or through others
    (evidence.py:801-806, evidence_paths.py:238). `judged` holds each ledger row's judgement by its index."""
    entries = state.record.evidence
    refused = {
        str(entries[index].get("id"))
        for index, found in judged.items()
        if any(f.code in PATH_CODES for f in found.findings)
    }
    reliant = dependents(entries, refused) if refused else {}
    for index, entry in enumerate(entries):
        ident = str(entry.get("id"))
        if ident not in reliant:
            continue
        names = ", ".join(reliant[ident])
        message = (
            f"{ident} relies on {names}, which the record refuses. Its evidence earns no credit until the "
            "dependency is promoted into the record"
        )
        finding = _finding(
            "evidence.refused_dependency", "error", EVIDENCE, message, pointer=f"/entries/{index}"
        )
        reason = f"{ident} rests on refused evidence {names}"
        judged[index] = EntryJudgement("unknown", (reason,), (*judged[index].findings, finding))


def _path_refusals(state: _State) -> None:
    """Path findings of the finding dispositions (evidence.py:819-823); with the entries' own, they refuse
    the acceptance inventory (evidence.py:1292-1294)."""
    for index, disposition in enumerate(state.record.dispositions):
        for problem in disposition_problems(state.built.path_verdicts, disposition):
            message = f"{acceptance.label(disposition)}: {problem.message}"
            pointer = f"/dispositions/{index}"
            state.findings.append(_finding(problem.code, "error", FINDINGS, message, pointer=pointer))


def _guideline_refusals(state: _State) -> None:
    """A guideline file discovery refused is reported; it resolves nothing (manufacturing_intent.py:1245)."""
    for refusal in state.built.guidelines.refused:
        message = f"{refusal.path} is refused: {'; '.join(refusal.problems)}"
        state.findings.append(_finding("intent.guideline", "error", refusal.path, message))


_REFUSED_MESSAGES = {
    "evidence.record_decided": (
        "this ledger entry names an obligation the record decides; it credits nothing and its result is unknown"
    ),
    "evidence.unexpected_obligation": (
        "this ledger entry names an obligation the record does not expect; it credits nothing and its result "
        "is unknown"
    ),
}


def _refuse_unusable(
    state: _State,
    entry: JsonMap,
    decided: Mapping[str, object],
    expected: Mapping[str, object],
    at: tuple[int, str],
) -> bool:
    """Refuse an entry whose named obligation it may not credit, and say whether it did: a row the record decides
    (006 FR-059) or one the record does not expect (FR-060). One entry gets at most one refusal."""
    named = entry.get("obligation")
    if not named:
        return False
    if named in decided:
        _refuse_entry(state, "evidence.record_decided", *at)
    elif named not in expected:
        _refuse_entry(state, "evidence.unexpected_obligation", *at)
    else:
        return False
    return True


def _refuse_entry(state: _State, code: str, index: int, ident: str) -> None:
    """An entry naming a row it may not credit credits nothing and is unknown, so it settles nothing. The
    message quotes no record value; the subject names the entry."""
    pointer = f"/evidence/{index}/obligation"
    state.findings.append(
        _finding(code, "warning", EVIDENCE, _REFUSED_MESSAGES[code], pointer=pointer, subject=ident)
    )
    state.entry_results[ident] = "unknown"
    # Either refusal bars the id as replacement evidence, whatever other rows share it (FR-059, FR-060).
    state.decided_ids.add(ident)


def _unread_inputs(state: _State) -> None:
    """An input beside the inventory that exists and does not read is reported; it refuses the acceptance."""
    state.findings.extend(state.built.unread_inputs)


LEDGER_JOINT_TEXT = "a ledger entry targets this joint"
LEDGER_JOINT_CODE = "joint.ledger_entry"


def _candidate(state: _State, target: str, ident: str, given: EntryJudgement) -> None:
    """One ledger entry's candidate for `target`. A joint is judged by the record, so its status carries fixed
    text and a cause (the entry id is the subject), never the ledger's own reason, which quotes the entry id."""
    if state.by_id[target].family != "assembly.joint":
        state.candidates[target].append((given.result, ident, "; ".join(given.reasons)))
        return
    state.candidates[target].append((given.result, ident, LEDGER_JOINT_TEXT))
    cause = JointFinding("ledger", LEDGER_JOINT_CODE, LEDGER_JOINT_TEXT, ident)
    state.causes[target] = tuple(dict.fromkeys((*state.causes.get(target, ()), cause)))


def _assessed_checks(state: _State) -> dict[str, dict[str, str]]:
    """What each accepted packet credits, by its bundle and obligation: the results its outcomes added to the
    candidates (`read_outcomes`). Run after `_packet_sources` and before the ledger adds its own."""
    checks: dict[str, dict[str, str]] = {packet.bundle: {} for packet in state.accepted}
    for ident, found in state.candidates.items():
        for result, source, _ in found:
            if source in checks:
                checks[source][ident] = result
    return checks


def _untargeted(
    state: _State, entry: JsonMap, index: int, judged: EntryJudgement, context: EntryContext
) -> None:
    """An entry that matched no target still stands as replacement evidence and, with a requirement, in that
    requirement's facet at its level; a check-backed pass is refused before either (`untargeted_judgement`)."""
    given = untargeted_judgement(entry, index, judged, context)
    state.findings.extend(f for f in given.findings if f not in judged.findings)
    state.entry_results[str(entry.get("id"))] = given.result
    if entry.get("requirement"):
        key = (str(entry["requirement"]), str(entry.get("level")))
        state.untargeted.setdefault(key, []).append(given.result)


def _ledger_sources(state: _State) -> None:
    """The accepted ledger (evidence.py:792-816)."""
    context = EntryContext(
        state.record, state.placed, state.by_id, state.built, state.today, _assessed_checks(state)
    )
    # by row index: the contract allows a repeated id, and one row's judgement must not stand for another's
    judgements = {
        index: judge_entry(entry, index, context) for index, entry in enumerate(state.record.evidence)
    }
    _reliant(state, judgements)
    # the record decides these rows; a ledger entry naming one, or one the record does not expect, credits nothing
    decided = record_decided(state.record, state.places)
    open_rows = [o for o in state.expected if o.id not in decided]
    for index, entry in enumerate(state.record.evidence):
        ident = str(entry.get("id"))
        judged = judgements[index]
        state.findings.extend(judged.findings)
        if _refuse_unusable(state, entry, decided, state.by_id, (index, ident)):
            continue
        targets = entry_targets(entry, open_rows)
        if not targets:
            _untargeted(state, entry, index, judged, context)
            continue
        credited = [credit(entry, index, judged, state.by_id[target], context) for target in targets]
        # an entry is as good as its weakest credit: a replacement that credits nothing settles nothing
        shown = {c.result for c in credited}
        result = judged.result if shown <= {judged.result} else "unknown"
        # a repeated id keeps only what its rows agree on: a pass beside another result is no pass
        state.entry_results[ident] = result if state.entry_results.get(ident, result) == result else "unknown"
        for target, given in zip(targets, credited, strict=True):
            state.findings.extend(f for f in given.findings if f not in judged.findings)
            if given.result == "waived":
                state.waivers.setdefault(target, mapping(entry.get("waiver")))
                state.ledger_waived.add(target)
            _candidate(state, target, ident, given)


def _disposition(state: _State, item: JsonMap, packet: Packet) -> JsonMap | None:
    """The latest disposition of a producer finding (findings.yaml is append-only) (evidence.py:1009)."""
    found = None
    for index, disposition in enumerate(state.record.dispositions):
        producer = mapping(disposition.get("producer"))
        if (
            disposition.get("finding") == item.get("id")
            and producer.get("bundle") == packet.bundle
            and producer.get("manifest_sha256") == packet.manifest_sha256
        ):
            found = {**disposition, "_index": index}
    return found


def _replaces(state: _State, ident: str) -> bool:
    """Whether the ledger entry `ident` stands as replacement evidence: every row of it passes and none is one the
    record decides or does not expect (FR-059, FR-060)."""
    return ident not in state.decided_ids and state.entry_results.get(ident) == "pass"


def _dispose(
    state: _State, item: JsonMap, disposition: JsonMap | None, obligation: Obligation | None, bundle: str
) -> bool:
    """Whether the finding is settled; an accepted waiver that stands is recorded for its own `bundle` only
    (evidence.py:1020)."""
    if disposition is None:
        return False
    status = disposition.get("status")
    if status == "resolved":
        replacements = items(disposition.get("replacement_evidence"))
        if replacements:
            return all(_replaces(state, e) for e in replacements)
        return state.record.approves(disposition.get("decision"))
    if status != "accepted_waiver":
        return False
    scope = WaiverScope(
        subject=mapping(item.get("subject")),
        obligation=obligation.id if obligation else None,
        family=obligation.family if obligation else None,
        obligation_requirements=_obligation_requirements(obligation),
        requirements=tuple(items(item.get("requirements"))),
        critical=item.get("severity") == "critical",
    )
    problem = waiver_problem(mapping(disposition.get("waiver")), scope, state.record, state.today)
    if problem is not None:
        message = f"finding {item.get('id')}: {problem.message}"
        pointer = f"/dispositions/{disposition['_index']}"
        finding = _finding(
            problem.code, "error", FINDINGS, message, pointer=pointer, subject=scope.obligation
        )
        state.findings.append(finding)
        return False
    if obligation is not None:
        state.waivers.setdefault(obligation.id, mapping(disposition.get("waiver")))
        state.waived_bundles.setdefault(obligation.id, set()).add(bundle)
    return True


def _dispositions(state: _State) -> None:
    """Producer findings: dispositions, and the unresolved critical ones (evidence.py:824-833)."""
    for packet in state.accepted:
        for item in items(packet.data.get("findings")):
            _disposed_finding(state, mapping(item), packet)


def _disposed_finding(state: _State, item: JsonMap, packet: Packet) -> None:
    """Settle one producer finding of ``packet``, and note it as critical when it is, is open and isn't settled."""
    obligation = state.by_id.get(str(item.get("obligation")))
    disposition = _disposition(state, item, packet)
    settled = _dispose(state, item, disposition, obligation, packet.bundle)
    open_outcome = item.get("outcome") in ("fail", "unknown")
    if item.get("severity") == "critical" and open_outcome and not settled:
        entry = {"finding": item.get("id"), "bundle": packet.bundle}
        entry.update({key: item[key] for key in ("code", "obligation", "consequence") if item.get(key)})
        state.critical.append(entry)


def _acceptances(state: _State) -> None:
    """The accepted_not_verified dispositions (FR-071): each that counts covers one unknown row of one bundle, and
    each that doesn't is refused with a finding that names its bundle and obligation. The row reads unknown
    either way."""
    for index, disposition in enumerate(state.record.dispositions):
        if disposition.get("status") != acceptance.ACCEPTED_NOT_VERIFIED:
            continue
        obligation = str(disposition.get("obligation"))
        governing = _obligation_requirements(state.by_id.get(obligation))
        reason = acceptance.refusal(
            disposition, state.accepted, state.record.acceptances, state.built.label, governing
        )
        if reason is None:
            bundle = str(mapping(disposition.get("producer")).get("bundle"))
            state.not_verified.setdefault(obligation, set()).add(bundle)
            continue
        message = f"{acceptance.label(disposition)}: {reason}"
        pointer = f"/dispositions/{index}"
        finding = _finding(
            acceptance.REFUSED, "error", FINDINGS, message, pointer=pointer, subject=obligation
        )
        state.findings.append(finding)


def _let_through(
    state: _State, obligation: Obligation, found: list[Candidate], forced: str | None
) -> list[str]:
    """The bundles whose accepted unknown row lets the obligation through: it reads unknown, nothing forces it
    unknown, and every row that makes it unknown is the accepted row of a bundle (FR-071)."""
    covered = state.not_verified.get(obligation.id, set())
    unknown = {source for result, source, _ in found if result == "unknown"}
    if forced is not None or not unknown or not unknown <= covered:
        return []
    return sorted(unknown)


def _waived(state: _State, obligation: Obligation, found: list[Candidate]) -> bool:
    """Whether a waiver covers the obligation: a standing ledger waiver entry, or accepted waiver dispositions that
    cover every failing source behind it, each bound to its own bundle. A waiver for one bundle never covers another
    bundle's fail, nor a fail of the record or the ledger."""
    if obligation.id in state.ledger_waived:
        return True
    covered = state.waived_bundles.get(obligation.id, set())
    failing = {source for result, source, _ in found if result == "fail"}
    return bool(covered) and failing <= covered


def _refused_packet(state: _State, obligation: Obligation, result: str) -> str | None:
    """Why a refused packet keeps `obligation` unknown, None when none does: a packet the assessment refused names
    it, so a pass, waiver or not_assessed beside it reads unknown and no acceptance lets it through. A fail stays a
    fail."""
    if obligation.id not in state.refused_behind or result == "fail":
        return None
    return f"{obligation.id}: a refused packet gives a result for it; it reads unknown until that packet is replaced"


def _forced_unknown(state: _State, obligation: Obligation) -> str | None:
    """Why `obligation` stays unknown whatever its evidence shows (a pass, a waiver, a planned entry), None
    when its evidence decides it."""
    if obligation.id in state.collisions:
        return f"{obligation.id} names more than one check; none of them is credited"
    if uncovered_route(obligation):
        # common.tsp route_kind: a kind with no check contract reports unknown coverage; the prototype lets
        # its evidence stand
        return f"{obligation.id}: its route kind has no check contract; coverage stays unknown"
    return None


def _scope_table(state: _State) -> None:
    """A refused service-class table is named, never read as a table (FR-026, FR-032): with no classes, every
    service class reads as unknown."""
    state.findings.extend(finding.model_copy(deep=True) for finding in scope.shipped().findings)


def _collisions(state: _State) -> None:
    """An obligation id enumerated for more than one check. Only the approved evidence policy names free
    subjects, so only its rows can collide."""
    for ident in sorted(state.collisions):
        subjects = "; ".join(
            f"{json.dumps(subject_of(o), sort_keys=True)} at {o.level.value}"
            for o in state.expected
            if o.id == ident
        )
        message = (
            f"{ident} names more than one check ({subjects}): each stays unknown and earns no credit; give "
            "each evidence policy row a subject of its own"
        )
        pointer = "/use_case/evidence_policy/obligations"
        code = "obligation.id_collision"
        state.findings.append(_finding(code, "error", PRODUCT, message, pointer=pointer, subject=ident))


def _statuses(state: _State) -> list[dict[str, Any]]:
    """One status per obligation from all its evidence (evidence.py:835-841)."""
    statuses = []
    for obligation in state.expected:
        found = state.candidates[obligation.id]
        result = best([r for r, _, _ in found], _waived(state, obligation, found))
        reasons = list(dict.fromkeys(reason for _, _, reason in found if reason))
        forced = _forced_unknown(state, obligation) or _refused_packet(state, obligation, result)
        if forced is not None and result != "unknown":
            reasons.append(forced)
            result = "unknown"
        if result == "unknown":
            rows = _let_through(state, obligation, found, forced)
            state.let_through.extend({"bundle": bundle, "obligation": obligation.id} for bundle in rows)
        status: dict[str, Any] = {
            "obligation": as_json(obligation),
            "result": result,
            "sources": list(dict.fromkeys(s for _, s, _ in found)),
            "reasons": reasons,
        }
        if state.causes.get(obligation.id):
            status["causes"] = [{"code": f.code, "subject": f.subject} for f in state.causes[obligation.id]]
        if result == "waived" and state.waivers.get(obligation.id):
            status["waiver"] = dict(state.waivers[obligation.id])
        statuses.append(status)
    return statuses


def _facets(state: _State, statuses: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """Each level's worst status per requirement, part, interface, operation and product
    (evidence.py:1047)."""
    collected: dict[str, dict[str, list[str]]] = {}

    def add(key: str, level: str, result: str) -> None:
        collected.setdefault(key, {}).setdefault(level, []).append(result)

    for obligation, status in zip(state.expected, statuses, strict=True):
        subject, level = subject_of(obligation), obligation.level.value
        add(fp.subject_key(subject), level, status["result"])
        for req in {obligation.requirement, *items(subject.get("requirements"))} - {None}:
            add(str(req), level, status["result"])
    for (req, level), results in state.untargeted.items():
        if level in LEVELS:
            add(req, level, best(results, False))
    record = state.record
    return facets(collected, {"product", *record.parts, *record.interfaces, *record.requirements})


def _unsupported(stated: str, shown: str) -> bool:
    """A stated pass, waiver or not_assessed that the evidence does not show; a not_applicable row is accepted
    as stated, since the row contract makes it carry its reason or decision, and one on its decision alone needs one
    that approves (`unapproved_basis`)."""
    return (
        (stated == "pass" and shown != "pass")
        or (stated == "waived" and shown not in ("pass", "waived"))
        or (stated == "not_assessed" and shown != "not_assessed")
    )


def _verification(
    state: _State, table: Mapping[str, Mapping[str, str]], decisions: Mapping[str, Decision]
) -> None:
    """A stated pass, waiver or not_assessed in verification.csv that the evidence does not show is a
    finding: a CSV result alone is not evidence (evidence.py:1069-1102). A not_applicable or waived row whose
    decision id names none of the record's `decisions` is a finding, and so is a not_applicable row without a reason
    whose decision doesn't approve, by the rules validate shares (FR-008; spec 013, FR-043)."""
    for index, row in enumerate(state.record.verification):
        req = str(row.get("requirement") or "")
        levels = [result for result in (table.get(req) or {}).values() if result != NOT_REQUIRED]
        shown = worst(levels) or "unknown"
        stated = str(row.get("result") or "").strip()
        if _unsupported(stated, shown):
            message = (
                f"{req} states {stated} but its accepted evidence shows {shown}: record current evidence in "
                "design/manufacturing/evidence.yaml (a CSV result alone is not evidence)"
            )
            pointer = f"/{index}/result"
            state.findings.append(
                _finding(
                    "evidence.csv_unsupported", "error", documents.VERIFICATION.path, message, pointer=pointer
                )
            )
        decision = row.get("decision")
        unknown = unknown_decision(stated, decision, decisions, index) or unapproved_basis(
            stated, row.get("reason"), decision, decisions, index
        )
        if unknown is not None:
            state.findings.append(unknown)


def _packet_refusals(state: _State) -> list[Finding]:
    """The blocking packet findings, carried or not: each one the reader gave (a bundle collection did not bind,
    could not read or refused for its contract) and each `packet.invalid` the assessment gave (a packet that
    contradicts itself or names another subject)."""
    collected = state.built.packet_findings
    return [
        f
        for f in state.findings
        if f.severity is Severity.error and (f.code.startswith("packet.") or f in collected)
    ]


def _acceptance(state: _State) -> dict[str, Any]:
    """The acceptance inventory and its digest, or why none is formed: a path refusal, any blocking packet finding,
    carried or not, which validate's anchor refuses too (FR-046), or what `acceptance_inventory` refuses, a bundle
    manifest that doesn't match its citation included (FR-039). Unlike the prototype (evidence.py:1326-1334), a
    packet refused for its contract stops it: no digest stands over a packet the assessment refused."""
    refusals = [f for f in state.findings if f.code in PATH_CODES or f.code == "evidence.refused_dependency"]
    refusals += _packet_refusals(state)
    refusals += state.built.unread_inputs
    if refusals:
        return {"status": "refused", "reason": "; ".join(f"{f.path}: {f.message}" for f in refusals)}
    # every collected sealed and bound packet, including one the assessment refuses (evidence.py:1326-1334)
    found, reason = acceptance_inventory(
        state.record,
        state.built.bound_bundles,
        state.built.files,
        label=state.built.label,
        from_legacy=state.built.from_legacy,
    )
    if found is None:
        return {"status": "refused", "reason": reason}
    return {"status": "formed", "evidence_sha256": acceptance_digest(found), "inventory": found}


def _ledger_state(record: Record, built: BuiltVersion, today: date) -> _State:
    """The assessment's state of `record` on `built` up to its ledger step, which judges every ledger entry.
    AssemblyTooLargeError, before any assembly data is read, for a record past the size budget (FR-055)."""
    refuse_too_large(as_json(record.assembly))
    record_view = fp.with_cited_files(with_guideline_digests(view(record), built.guidelines), built.files)
    placed, _ = inventory(record.assembly, record.parts)
    checks = required_checks(record_view)
    expected = checks.obligations
    state = _State(
        record_view,
        placed,
        built,
        today,
        expected,
        {o.id: o for o in expected},
        {o.id: [] for o in expected},
        checks.collisions,
        _places(record, placed),
    )
    _scope_table(state)
    _collisions(state)
    _record_sources(state)
    _packet_sources(state)
    _guideline_refusals(state)
    _unread_inputs(state)
    _ledger_sources(state)
    return state


def replacement_evidence(record: Record, built: BuiltVersion, today: date) -> frozenset[str]:
    """The ledger entry ids that stand as a `resolved` disposition's replacement evidence on `built`, as `assess`
    judges them: the same judgment, so a reader of the dispositions credits no other (spec 013, FR-043).
    AssemblyTooLargeError as `assess` raises it."""
    state = _ledger_state(record, built, today)
    return frozenset(ident for ident in state.entry_results if _replaces(state, ident))


def assess(record: Record, built: BuiltVersion, today: date) -> EvidenceAssessment:
    """The evidence assessment of `record` for the built version `built`; `today` judges valid_until.
    AssemblyTooLargeError, before any assembly data is read, for a record past the size budget (FR-055): no
    status, facet or digest is formed over it."""
    state = _ledger_state(record, built, today)
    _path_refusals(state)
    _dispositions(state)
    _acceptances(state)
    statuses = _statuses(state)
    table = _facets(state, statuses)
    _verification(state, table, record.decisions)
    return EvidenceAssessment.model_validate(
        {
            "version": built.label,
            "manifest_sha256": built.manifest_sha256,
            "build_staleness": "computed" if isinstance(built.staleness, ChangedSinceBuild) else NOT_COMPUTED,
            "expected_sha256": expected_digest(as_json(o) for o in state.expected),
            "statuses": statuses,
            "facets": table,
            "findings": [as_json(f) for f in state.findings],
            "critical": state.critical,
            "complete": state.complete,
            "acceptance": _acceptance(state),
            **({"accepted_not_verified": state.let_through} if state.let_through else {}),
        }
    )
