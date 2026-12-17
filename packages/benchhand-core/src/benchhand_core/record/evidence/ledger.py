# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The status one accepted ledger entry (design/manufacturing/evidence.yaml) shows for the assessed version.

A port of the prototype's evidence.py `_entry` (skills/cad-record/scripts/evidence.py at release.toml
reference_commit 412b5d9, lines 941-1006), `_entry_targets` (932), `_REQUIRED_DOMAINS` (130-155),
`_subject_kind` (316) and `_owning_version` (330). The path rules (evidence_paths.py) are in
benchhand_core.record.evidence.paths; `credit` checks each target's level, subject, physical test fields and
route coverage.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from benchhand_contracts.models.record.common_schema import Obligation

from benchhand_core.record import documents
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.built import BuiltVersion
from benchhand_core.record.evidence.digest import MANIFEST, citation_mismatch
from benchhand_core.record.evidence.obligations import (
    location,
    obligation_anchor,
    subject_of,
    uncovered_route,
)
from benchhand_core.record.evidence.packets import GUIDELINE_CATALOG_MISSING
from benchhand_core.record.evidence.paths import SEALED_ROOT, entry_queries, verdict_of
from benchhand_core.record.evidence.paths import entry_problems as path_problems
from benchhand_core.record.evidence.results import LEVELS, PHYSICAL
from benchhand_core.record.evidence.view import JsonMap, RecordView, items, mapping
from benchhand_core.record.evidence.waivers import WaiverScope, waiver_problem
from benchhand_core.record.finding import Finding
from benchhand_core.record.rules.assembly import Inventory

EVIDENCE = f"{documents.MANUFACTURING_DIR}/evidence.yaml"
# Fingerprint domains pass or fail evidence must record, by subject kind and level (evidence.py:130).
REQUIRED_DOMAINS: Mapping[str, Mapping[str, frozenset[str]]] = {
    "made": {
        "cad_valid": frozenset({"geometry"}),
        "geometrically_manufacturable": frozenset({"geometry", "route"}),
        "process_planned": frozenset({"route", "capability", "material"}),
        "simulation_supported": frozenset({"geometry", "material", "load", "criterion"}),
        PHYSICAL: frozenset({"geometry", "material", "route", "criterion"}),
    },
    "bought": {
        "cad_valid": frozenset({"geometry"}),
        "geometrically_manufacturable": frozenset({"geometry", "route"}),
        "process_planned": frozenset({"route"}),
        "simulation_supported": frozenset({"route", "load", "criterion"}),
        PHYSICAL: frozenset({"route", "criterion"}),
    },
    "interface": {
        "cad_valid": frozenset({"geometry", "interface"}),
        "geometrically_manufacturable": frozenset({"geometry", "interface"}),
        "process_planned": frozenset({"geometry", "interface", "criterion"}),
        "simulation_supported": frozenset({"geometry", "interface", "material", "criterion"}),
        PHYSICAL: frozenset({"geometry", "interface", "material", "criterion"}),
    },
    "operation": {level: frozenset({"geometry", "interface"}) for level in LEVELS},
    "product": {
        "cad_valid": frozenset({"geometry", "criterion"}),
        "geometrically_manufacturable": frozenset({"geometry", "criterion"}),
        "process_planned": frozenset({"criterion", "use_case"}),
        "simulation_supported": frozenset({"geometry", "criterion", "use_case"}),
        PHYSICAL: frozenset({"geometry", "criterion", "use_case"}),
    },
}
# STUB(bhn-9rr9): the version-bound roots below hw/ (layout.json bundle.* entries, and versions/).
BUNDLE_ROOTS = ("versions", "checks", "drawings", "renders", "captures", "motion", "analysis")
_OWNER = re.compile(rf"^{SEALED_ROOT}/(?:{'|'.join(BUNDLE_ROOTS)})/(v[1-9][0-9]*)(?:/|$)")
# A check bundle (SEALED_ROOT/checks/<V>/<S>), matched at the start of a path the entry cites, in any case: a
# case-insensitive filesystem reads HW/Checks/ as hw/checks/.
_CHECK_BUNDLE = re.compile(rf"^{SEALED_ROOT}/checks/v[1-9][0-9]*/[^/]+", re.IGNORECASE)
# The required fields of manufacturing-evidence `physical` (contracts/record/manufacturing-evidence.tsp).
PHYSICAL_FIELDS = (
    "specimen",
    "configuration",
    "material",
    "process",
    "protocol",
    "instrument",
    "results",
    "date",
    "approver",
    "scope",
)


@dataclass(frozen=True)
class EntryContext:
    record: RecordView
    inventory: Inventory | None
    expected: Mapping[str, Obligation]
    built: BuiltVersion
    today: date
    # what each accepted packet credits, by its bundle and obligation: the results its outcomes added to the
    # assessment (`packets.read_outcomes`), after the level, record-family and staleness rules
    checks: Mapping[str, Mapping[str, str]]


@dataclass(frozen=True)
class EntryJudgement:
    result: str
    reasons: tuple[str, ...]
    findings: tuple[Finding, ...] = ()


def entry_finding(code: str, index: int, message: str, subject: str | None = None) -> Finding:
    data = {"code": code, "severity": "error", "path": EVIDENCE, "pointer": f"/entries/{index}"}
    data["message"] = message
    return Finding.model_validate({**data, **({"subject": subject} if subject else {})})


def owning_version(path: str) -> str | None:
    """The version a project path is sealed under (evidence.py:330)."""
    match = _OWNER.match(path)
    return match.group(1) if match else None


def subject_kind(record: RecordView, subject: Mapping[str, object]) -> str:
    """evidence.py:316."""
    pn = subject.get("PN")
    if isinstance(pn, str) and pn:
        return "bought" if pn in record.parts and not record.made(pn) else "made"
    if subject.get("interface"):
        return "interface"
    if subject.get("assembly_operation"):
        return "operation"
    return "product"


def entry_targets(entry: JsonMap, expected: Sequence[Obligation]) -> list[str]:
    """The obligation an entry names, else the requirement and evidence-policy obligations of its
    requirement at its level (evidence.py:932)."""
    named = entry.get("obligation")
    if named:
        return [named] if any(o.id == named for o in expected) else []
    requirement, level = entry.get("requirement"), entry.get("level")
    families = (f"requirement.{level}", f"policy.{level}")
    return [o.id for o in expected if o.requirement == requirement and o.family in families]


def waiver_scope(entry: JsonMap, obligation: Obligation | None) -> WaiverScope:
    """What a waived entry asks to cover for one target: the entry's subject, the target obligation and the
    requirements that govern the target, read from the obligation's own requirement and subject
    (evidence.py:340-348 `_requirements_of`), with the entry's requirement."""
    governing = ()
    if obligation is not None:
        found = {obligation.requirement, *items(subject_of(obligation).get("requirements"))}
        governing = tuple(sorted(str(ident) for ident in found if ident))
    return WaiverScope(
        subject=mapping(entry.get("subject")),
        obligation=obligation.id if obligation else None,
        family=obligation.family if obligation else None,
        obligation_requirements=governing,
        requirements=(entry["requirement"],) if entry.get("requirement") else (),
    )


def _waived(entry: JsonMap, index: int, obligation: Obligation | None, ctx: EntryContext) -> EntryJudgement:
    ident, waiver = entry.get("id"), mapping(entry.get("waiver"))
    scope = waiver_scope(entry, obligation)
    problem = waiver_problem(waiver, scope, ctx.record, ctx.today)
    if problem is not None:
        finding = entry_finding(problem.code, index, f"{ident}: {problem.message}", scope.obligation)
        return EntryJudgement("unknown", (problem.message,), (finding,))
    return EntryJudgement("waived", (f"{ident} waived by {waiver.get('decision')}",))


def _configuration(entry: JsonMap, ctx: EntryContext) -> EntryJudgement | None:
    """Evidence of another build, or of another part revision, is stale (evidence.py:971-978)."""
    ident, configuration = entry.get("id"), mapping(entry.get("configuration"))
    built = ctx.built
    version = configuration.get("version")
    if version != built.label or configuration.get("manifest_sha256") != built.manifest_sha256:
        return EntryJudgement("stale", (f"{ident} is evidence of {version}, not the built {built.label}",))
    part = ctx.record.parts.get(mapping(entry.get("subject")).get("PN") or "")
    if part is not None and configuration.get("rev") not in (None, part.get("rev")):
        reason = f"{ident} is evidence of revision {configuration.get('rev')}, not {part.get('rev')}"
        return EntryJudgement("stale", (reason,))
    return None


def _fingerprinted(entry: JsonMap, index: int, ctx: EntryContext) -> EntryJudgement | None:
    """Unqualified evidence (no fingerprint of a required domain) counts as unknown; a changed dependency
    fingerprint makes it stale (evidence.py:979-990)."""
    ident, subject, level = entry.get("id"), mapping(entry.get("subject")), entry.get("level")
    recorded = mapping(entry.get("fingerprints"))
    obligation = entry.get("obligation")
    family = obligation.split("@", 1)[0] if isinstance(obligation, str) else None
    current = fp.fingerprints(ctx.record, ctx.inventory, subject, ctx.built.current_geometry, family)
    required = REQUIRED_DOMAINS[subject_kind(ctx.record, subject)].get(str(level), frozenset())
    missing = sorted((required | set(fp.unrecorded_domains(entry, current))) - set(recorded))
    if missing:
        message = (
            f"{ident} ({level} {entry.get('result')}) records no fingerprint of {', '.join(missing)}: the "
            "evidence is not tied to what it relied on; recheck it"
        )
        finding = entry_finding("evidence.unqualified", index, message)
        return EntryJudgement("unknown", (f"{ident} is unqualified",), (finding,))
    changed = fp.evidence_staleness(entry, current)
    if "source" in recorded and fp.subject_key(subject) in ctx.built.catalog_missing_subjects:
        changed = tuple(d for d in fp.DOMAINS if d in {*changed, "source"})
    if changed:
        reason = f"{ident} relied on {', '.join(changed)} that changed"
        if ctx.built.guideline_catalog_missing and "source" in changed:
            reason = f"{GUIDELINE_CATALOG_MISSING}; {reason}"
        return EntryJudgement("stale", (reason,))
    return None


def _cited(entry: JsonMap) -> list[tuple[str, object]]:
    """Every (path, sha256) the entry claims; two claims on one path are both kept, so a matching one never
    hides a mismatched one."""
    claimed = [(mapping(a).get("path"), mapping(a).get("sha256")) for a in items(entry.get("artifacts"))]
    bundle = entry.get("bundle")
    if isinstance(bundle, Mapping):
        claimed.append((f"{bundle.get('path')}/{MANIFEST}", bundle.get("manifest_sha256")))
    # the entry's source and its criterion's source cite a file below design/ (paths.py `_structured`)
    for source in (entry.get("source"), mapping(entry.get("criterion")).get("source")):
        artifact = mapping(source).get("artifact")
        if isinstance(artifact, str):
            claimed.append((f"{documents.DESIGN}/{artifact}", mapping(source).get("sha256")))
    return [(str(path), sha) for path, sha in claimed]


def resolved_citations(entry: JsonMap, ctx: EntryContext) -> list[str]:
    """Each path field of the entry (its artifacts, its bundle, and its sources below design/) as written and as
    the reader resolved it (path_judge), so that a link inside the project names the file it leads to. Compare them
    with `_holds`, since a case-insensitive filesystem reads HW/ as hw/."""
    authored = sorted(query.cited for query in entry_queries(entry) if query.structured)
    resolved = (verdict_of(ctx.built.path_verdicts, path, True).rel for path in authored)
    return list(dict.fromkeys([*authored, *(path for path in resolved if path)]))


def _holds(bundle: str, path: str) -> bool:
    """Whether `path` is the bundle `bundle` or a file below it, in any case."""
    bundle, path = bundle.casefold(), path.casefold()
    return path == bundle or path.startswith(f"{bundle}/")


def _stale_bundle_cited(entry: JsonMap, ctx: EntryContext) -> str | None:
    """The first bundle the reader found stale (`BuiltVersion.stale_bundles`) that the entry cites, by its bundle or
    a file below it, as written or resolved (`resolved_citations`), or None. Only the built version's own bundles
    are read, so only they can be found stale."""
    cited = resolved_citations(entry, ctx)
    found = (
        stale.path for stale in ctx.built.stale_bundles if any(_holds(stale.path, path) for path in cited)
    )
    return next(found, None)


def _stale_citation(entry: JsonMap, index: int, ctx: EntryContext) -> EntryJudgement | None:
    """The refusal of an entry that cites a stale bundle (`_stale_bundle_cited`), or None when it cites none."""
    stale = _stale_bundle_cited(entry, ctx)
    if stale is None:
        return None
    ident = entry.get("id")
    message = f"{ident} cites {stale}, whose sealed content can't be confirmed"
    finding = entry_finding("evidence.hash_mismatch", index, message)
    return EntryJudgement("unknown", (f"{ident} cites a stale bundle",), (finding,))


def _citation(entry: JsonMap, index: int, ctx: EntryContext) -> EntryJudgement | None:
    """A cited bundle whose sealed content can't be confirmed, or whose manifest reads with another sha256 than
    the entry cites, or does not read, is not the bundle the entry names: whatever its result, the entry credits
    nothing (FR-034, FR-039). A citation that matches the manifest of a stale bundle is refused too, so the ledger
    never credits a bundle the reader refused (ADR-0026, amendment of 2026-12-16)."""
    ident = entry.get("id")
    found = citation_mismatch(entry, ctx.built.files)
    if found is None:
        return _stale_citation(entry, index, ctx)
    finding = entry_finding("evidence.hash_mismatch", index, f"{ident} cites {found.message()}")
    shown = "does not match" if found.read is not None else "that does not read"
    return EntryJudgement("unknown", (f"{ident} cites a bundle manifest {shown}",), (finding,))


def _bytes(entry: JsonMap, index: int, ctx: EntryContext) -> EntryJudgement | None:
    """Cited bytes that changed make the evidence stale; evidence sealed for another version needs an
    approving impact decision (evidence.py:991-1005)."""
    ident, label = entry.get("id"), ctx.built.label
    claimed = _cited(entry)
    files = ctx.built.files
    drifted = sorted({path for path, sha in claimed if getattr(files.get(path), "sha256", None) != sha})
    if drifted:
        return EntryJudgement("stale", (f"stale: {ident} cites {', '.join(drifted)}, which changed",))
    cited = [path for path, _ in claimed]
    if isinstance(entry.get("bundle"), Mapping):
        cited.append(str(entry["bundle"].get("path")))
    foreign = sorted({owner for path in cited if (owner := owning_version(path)) not in (None, label)})
    decisions = items(entry.get("decisions"))
    if foreign and not (decisions and all(ctx.record.approves(d) for d in decisions)):
        message = (
            f"{ident} cites evidence sealed for {', '.join(foreign)} as evidence of {label} without an "
            "approving impact decision; run impact and record the decision"
        )
        reason = f"{ident} is carried from {', '.join(foreign)} without an approved impact assessment"
        return EntryJudgement("stale", (reason,), (entry_finding("evidence.carry_forward", index, message),))
    return None


def judge_entry(entry: JsonMap, index: int, ctx: EntryContext) -> EntryJudgement:
    """The status one ledger entry shows, before it is credited to any target (evidence.py:941). An entry
    citing a file the record cannot hold is unknown (evidence.py:947-949). Whether it speaks to a target's
    level and subject is `credit`'s question."""
    ident, result = entry.get("id"), entry.get("result")
    named = entry.get("obligation")
    obligation = ctx.expected.get(named) if isinstance(named, str) else None
    refused = path_problems(ctx.built.path_verdicts, entry)
    if refused:
        about = obligation.id if obligation else None
        found = tuple(entry_finding(p.code, index, f"{ident}: {p.message}", about) for p in refused)
        return EntryJudgement("unknown", (f"{ident} cites files the record cannot hold",), found)
    cited = _citation(entry, index, ctx)
    if cited is not None:
        return cited
    if result in ("planned", "unknown"):
        return EntryJudgement(str(result), (f"{ident} is {result}",))
    if result == "waived":
        return _waived(entry, index, obligation, ctx)
    for rule in (_configuration(entry, ctx), _fingerprinted(entry, index, ctx), _bytes(entry, index, ctx)):
        if rule is not None:
            return rule
    return EntryJudgement(str(result), (f"{ident} {entry.get('level')} {result}",))


def _physical_gap(entry: JsonMap) -> list[str]:
    physical = mapping(entry.get("physical"))
    return [name for name in PHYSICAL_FIELDS if not physical.get(name)]


def _cited_checks(entry: JsonMap, ctx: EntryContext) -> list[str]:
    """The check bundles the entry cites, by its bundle or a file below one, as written or resolved
    (`resolved_citations`); one spelling per bundle, whatever its case."""
    found = (_CHECK_BUNDLE.match(path) for path in resolved_citations(entry, ctx))
    spelled = {match.group(0).casefold(): match.group(0) for match in reversed([m for m in found if m])}
    return sorted(spelled.values())


def _uncredited(bundle: str, obligation: str, ctx: EntryContext) -> str | None:
    """Why the assessment credits no pass of `obligation` to the check bundle `bundle` (`EntryContext.checks`), or
    None when it does. A stale outcome, one the packet rules drop, a refused packet and an unread one credit
    nothing."""
    key = bundle.casefold()
    assessed = next((found for path, found in ctx.checks.items() if path.casefold() == key), None)
    if assessed is None:
        read = any(packet.bundle.casefold() == key for packet in ctx.built.packets)
        return f"the packet of {bundle} was refused" if read else f"no packet of {bundle} was read"
    shown = assessed.get(obligation)
    return None if shown == "pass" else f"{bundle} shows {shown or 'no outcome'}"


def _unshown_pass(
    entry: JsonMap, index: int, obligation: Obligation, ctx: EntryContext
) -> EntryJudgement | None:
    """The refusal of a pass citing a check the assessment credits no pass of the target obligation to, or None.
    The row's result is never credited over the packet's (audit bhn-wg954 G6)."""
    ident = entry.get("id")
    for bundle in _cited_checks(entry, ctx):
        shown = _uncredited(bundle, obligation.id, ctx)
        if shown is None:
            continue
        message = f"{ident} claims pass for {obligation.id}, but {shown}"
        finding = entry_finding("evidence.result_mismatch", index, message, obligation.id)
        return EntryJudgement("unknown", (f"{ident} claims a pass its check does not show",), (finding,))
    return None


def untargeted_judgement(
    entry: JsonMap, index: int, judged: EntryJudgement, ctx: EntryContext
) -> EntryJudgement:
    """What an entry that matched no target shows: a pass citing a check is refused, since no obligation ties it
    to an outcome the check's packet credits (audit bhn-wg954 G6); anything else is its judgement."""
    bundles = _cited_checks(entry, ctx) if judged.result == "pass" else []
    if not bundles:
        return judged
    ident = entry.get("id")
    message = f"{ident} claims pass citing {bundles[0]}, but targets no obligation its packet could show"
    finding = entry_finding("evidence.result_mismatch", index, message)
    return EntryJudgement("unknown", (f"{ident} claims a pass its check does not show",), (finding,))


def credit(
    entry: JsonMap, index: int, judged: EntryJudgement, obligation: Obligation, ctx: EntryContext
) -> EntryJudgement:
    """What the judged entry credits one target: its judgement when the entry is evidence at the target's own
    level, about the target's exact location, and (for a physically_validated pass or fail) carries every
    physical test field the manufacturing-evidence contract requires; otherwise unknown, with a finding.

    The prototype has a gap here: evidence.py:932-939 (`_entry_targets`) credits an inferred requirement or
    policy target by requirement and level alone, and evidence.py:947-951 checks a named target's anchor but
    never compares the entry's level with the obligation's. A cad_valid entry could pass a
    physically_validated obligation, and one part's evidence a policy obligation of another."""
    ident, level = entry.get("id"), obligation.level.value
    where = obligation.id.split("@", 1)[1]
    subject = mapping(entry.get("subject"))
    if entry.get("level") != level:
        message = f"{ident} is {entry.get('level')} evidence; {obligation.id} asks {level}"
        finding = entry_finding("evidence.level", index, message, obligation.id)
        return EntryJudgement("unknown", (f"{ident} is evidence at another level",), (finding,))
    if location(subject) != location(subject_of(obligation)):
        message = (
            f"{ident} is about {obligation_anchor(subject)}, but {obligation.id} is about {where}: evidence "
            "covers its own subject only"
        )
        finding = entry_finding("evidence.subject", index, message, obligation.id)
        return EntryJudgement("unknown", (f"{ident} is about another subject",), (finding,))
    missing = _physical_gap(entry) if level == PHYSICAL and judged.result in ("pass", "fail") else []
    if missing:
        message = f"{ident} is physical evidence without {', '.join(missing)}: record the test it reports"
        finding = entry_finding("evidence.physical_fields", index, message, obligation.id)
        return EntryJudgement("unknown", (f"{ident} does not record its physical test",), (finding,))
    if uncovered_route(obligation) and judged.result in ("pass", "fail", "not_applicable"):
        message = f"{ident}: {obligation.id} covers a route kind with no check contract; it stays unknown"
        finding = entry_finding("evidence.uncovered_route", index, message, obligation.id)
        reason = f"{ident} cannot cover a route kind with no check contract"
        return EntryJudgement("unknown", (reason,), (finding,))
    if judged.result == "waived":
        # the waiver must stand for this target and the requirements that govern it, not the entry's alone
        return _waived(entry, index, obligation, ctx)
    if judged.result == "pass":
        return _unshown_pass(entry, index, obligation, ctx) or judged
    return judged
