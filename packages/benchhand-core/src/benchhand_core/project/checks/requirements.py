# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A requirement's bindings, under the ``references`` save check (design-v8.7 §2, Requirements [RC-3, VC-RC3, V7-5]).

Every check declares the quantities it establishes, each a scalar or a predicate. The table below is the set that
§2 names. A check of a plugin's own that isn't in it establishes a quantity nobody has declared here, so a pair
that names it is ``unknown``, never a pass and never a mismatch.

Each check of :data:`MEASURES` also declares the form of the subject it takes, its scope (what it measures and what
it doesn't), and the words a requirement's text names its quantity with. A requirement with no ``verified_by`` that
a check could measure gets the note ``requirement.unbound`` (beads bhn-mkq8o, bhn-z7fc5): its ``quantity`` is one a
check establishes, or, with no ``quantity``, its text names one, by a word of the table or by a value in a unit whose
dimension only one measured quantity has, such as ``50 g``, in a text that names no load (the 0.8 kg head an arm
supports is a load, not a mass to bound). A length or an angle alone says nothing: a shelf's thickness in mm is
measured by no check.

A match of words is no proof that a check covers the requirement: ``mass_target`` judges one part, never the
assembled product, and ``fdm.fits_build_volume`` the raw build volume, never the usable plate area. So the note names
candidates, each with its scope, and never an edit: bind one only when it covers the requirement's subject and
criterion. The note is advisory, an ``info`` finding of the save's reply (:func:`unbound_notes`) and in no check's
status, so it never changes the ``references`` result, a flow condition on it or a release waiver. The guides list the
same table (:func:`measured_lines`)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from benchhand_contracts.models.project.assembly_schema import AssemblyFile, ProjectJointType
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.project.requirements_schema import ProjectRequirement, RequirementsFile
from benchhand_contracts.quantity import unit_entry

from benchhand_core.checks.expected import SWEEP_SIDES, hold_subject, load_case_subject, sweep_subject
from benchhand_core.checks.mass import mass_is_upper_bound
from benchhand_core.process.fdm.infill import INFILL_CHECK
from benchhand_core.process.fdm.plates import MARGIN_MM
from benchhand_core.project.checks.status import FAIL, UNKNOWN, WARN, Issue, issue
from benchhand_core.project.load import REQUIREMENTS_FILE
from benchhand_core.record.finding import Finding, FindingFields, info, pointer


@dataclass(frozen=True)
class Measure:
    """What a check measures: the ``quantity`` it establishes, the form of the ``subject`` it takes, the ``terms``,
    lower-case words or phrases a requirement's text names that quantity with, and its ``scope``: what one result
    covers and what it doesn't, so a requirement is bound to it only when it covers the requirement's subject and
    criterion."""

    quantity: str
    subject: str
    terms: tuple[str, ...]
    scope: str


_PART = "<PN>"
_CASE = load_case_subject(_PART, "<case>")
# The checks that measure a quantity, with the subject each takes, the words that name the quantity and the scope.
MEASURES = {
    "mass_target": Measure(
        "mass",
        _PART,
        ("mass", "weighs", "weigh"),
        "the nominal solid mass of one part, against that part's own `mass_target_g`, which it needs; never the "
        "sum of several parts or the assembled product's mass, and only an upper bound for an FDM part with infill "
        "below 100 %",
    ),
    "no_interference": Measure(
        "interference",
        "<instance-a>+<instance-b>",
        ("interference", "interfere", "interferes", "collide", "collides", "collision", "clash", "clashes"),
        "whether two placed instances, by their instance paths, overlap at the authored pose, a pass or a fail with "
        "no limit; never a fit or a clearance, which it lists as declared, not assessed, and never another pose",
    ),
    "fdm.fits_build_volume": Measure(
        "print_volume",
        _PART,
        ("build volume", "print volume", "build plate"),
        "whether one part's box, in its hinted orientation, fits the machine's raw build volume, a pass or a fail "
        f"with no limit; never the usable plate area, the bed less a {MARGIN_MM:g} mm margin each side, so a part "
        "that passes can be on no plate",
    ),
    "joint_sweep": Measure(
        "travel",
        sweep_subject("<joint>", f"<{'|'.join(SWEEP_SIDES)}>"),
        ("range of motion", "travel"),
        "the travel of one side of one joint from its nominal pose, in the joint's unit, deg or mm, credited only "
        "when every step to the end is clear; never another joint, a load or a speed",
    ),
    "fea.strength": Measure(
        "safety_factor",
        _CASE,
        ("safety factor",),
        "the safety factor of one part under one load case, in the region it judges: it can fail the part but "
        "never passes it, since it reads no stress inside the excluded zones; never the printed part's strength "
        "or its life",
    ),
    "fea.stiffness": Measure(
        "displacement",
        _CASE,
        ("deflection", "deflect", "deflects", "displacement", "sag", "sags"),
        "the largest displacement of one part under one load case, solved alone with no contact, in mm; never an "
        "assembly's deflection",
    ),
    "motion.hold": Measure(
        "drift",
        hold_subject("<case>", "<joint>"),
        ("drift", "drifts", "droop", "droops", "holding"),
        "how far one held joint drifts from its start in one motion case, in the joint's unit, deg or mm; never a "
        "clearance or another case",
    ),
}
# The quantity each check establishes.
ESTABLISHES = {check: measure.quantity for check, measure in MEASURES.items()}
# The checks that establish no quantity.
ESTABLISHES_NOTHING = frozenset(
    {"readback", "features_present", "drawing.sheet", "cad.document", "sheet.unfold"}
)
# A topology field's name, alone or as the prefix of a dotted one: a field is never a check, so no requirement is
# verified by one.
TOPOPT = "topopt"
# The scalar quantities, with the dimensions their limit's unit may have. The others are predicates: the check's own
# pass is the criterion, and a limit has nothing to bound.
SCALAR_DIMENSIONS = {
    "mass": {"mass"},
    "travel": {"plane_angle", "length"},
    "safety_factor": {"ratio"},
    "displacement": {"length"},
    "drift": {"plane_angle", "length"},
}
# The dimension of a swept joint's travel, or of a held joint's drift: degrees of a revolute joint, mm of a prismatic
# one (design-v8.7 §6; design-v8.8 M6.9a).
TRAVEL_DIMENSIONS = {ProjectJointType.revolute: "plane_angle", ProjectJointType.prismatic: "length"}
# A check whose scalar is an upper bound for a part that models infill below 100 %: the nominal solid mass.
UPPER_BOUND_CHECKS = frozenset({"mass_target"})
# A value and its unit in a requirement's text, such as ``50 g`` or ``0.8kg``.
_VALUE_UNIT = re.compile(r"\d(?:[\d.,]*\d)?\s*(?P<unit>[A-Za-z_]+)\b")
# Words that make a value in a requirement's text a load rather than the quantity it bounds, as the mass of a head
# that an arm supports is.
_LOAD = re.compile(r"\b(?:supports?|carry|carries|bears?|loads?|loaded|holds?)\b")


def requirement_issues(
    requirements: RequirementsFile, parts: Mapping[str, PartFile], assembly: AssemblyFile | None = None
) -> list[Issue]:
    """What the bindings of each requirement get wrong. ``assembly`` gives the joints that a ``travel`` limit's unit
    is judged against; without it, such a unit is judged against both kinds of travel."""
    found: list[Issue] = []
    for req_id, requirement in requirements.root.items():
        found.extend(_pair_issues(req_id, requirement))
        found.extend(_limit_issues(req_id, requirement, parts, assembly))
    return found


def unbound_notes(requirements: RequirementsFile) -> list[Finding]:
    """The advisory ``requirement.unbound`` note of each requirement with no ``verified_by`` that a check could
    measure: an ``info`` finding for the save's reply, in no check's status."""
    return [
        note for req_id, requirement in requirements.root.items() for note in _unbound(req_id, requirement)
    ]


def measured_lines() -> str:
    """The checks that measure a quantity, one Markdown list line each: the check, the quantity, the subject and
    the scope."""
    return "\n".join(
        f"- `{check}` measures `{measure.quantity}`, on `{measure.subject}`: {measure.scope}."
        for check, measure in MEASURES.items()
    )


def measuring_checks(requirement: ProjectRequirement) -> list[str]:
    """The checks that could measure ``requirement``, in table order: those that establish its ``quantity``, or, with
    no ``quantity``, those whose quantity its text names. A ``quantity`` no check establishes names none."""
    if requirement.quantity is not None:
        return [check for check, measure in MEASURES.items() if measure.quantity == requirement.quantity]
    named = _named_quantities(requirement.text)
    return [check for check, measure in MEASURES.items() if measure.quantity in named]


def _named_quantities(text: str) -> set[str]:
    """The measured quantities ``text`` names: by a word of :data:`MEASURES`, or, in a text that names no load, by a
    value in a unit whose dimension only one measured scalar quantity has."""
    lowered = text.lower()
    named = {
        measure.quantity
        for measure in MEASURES.values()
        if any(re.search(rf"\b{re.escape(term)}\b", lowered) for term in measure.terms)
    }
    if _LOAD.search(lowered):
        return named
    for match in _VALUE_UNIT.finditer(text):
        entry = unit_entry(match["unit"])
        having = [
            q
            for q, dimensions in SCALAR_DIMENSIONS.items()
            if entry is not None and entry.dimension in dimensions
        ]
        if len(having) == 1:
            named.add(having[0])
    return named


def _unbound(req_id: str, requirement: ProjectRequirement) -> list[Finding]:
    """``requirement.unbound`` for a requirement with no ``verified_by`` that a check could measure. It names each
    candidate check with its subject and scope, and asks for a binding only where a check covers the requirement."""
    if requirement.verified_by:
        return []
    checks = measuring_checks(requirement)
    if not checks:
        return []
    how = "quantity" if requirement.quantity is not None else "text"
    quantities = sorted({MEASURES[check].quantity for check in checks})
    candidates = "; ".join(
        f"{check} on {MEASURES[check].subject} measures {MEASURES[check].scope}" for check in checks
    )
    message = (
        f"{req_id}: its {how} names {', '.join(quantities)}, and it has no verified_by, so no check credits it. "
        f"Candidates: {candidates}"
    )
    action = (
        "bind a candidate only when it covers what the requirement is about and its criterion; otherwise tell the "
        "user why no check does, or propose a measure, which benchhand can't add yet"
    )
    fields = _at(req_id)
    fields["action"] = action
    return [info("requirement.unbound", REQUIREMENTS_FILE, message, **fields)]


def _at(req_id: str, *steps: str | int) -> FindingFields:
    return FindingFields(pointer=pointer(req_id, *steps), subject=req_id)


def _pair_issues(req_id: str, requirement: ProjectRequirement) -> list[Issue]:
    """A pair that names a topology field is a ``fail``: a field is a suggestion, never a check (design-v8.7 §6
    Topology optimisation). So is one that names the infill suggestion (``fdm.infill_suggestion``, M6.5c). A pair whose check has no declared quantity is ``unknown``, with or without the
    requirement's quantity. A pair whose check doesn't establish the requirement's quantity is a mismatch; with no
    quantity there is nothing to mismatch, and nothing measured either."""
    found: list[Issue] = []
    for index, pair in enumerate(requirement.verified_by or []):
        at = _at(req_id, "verified_by", index)
        if pair.check == TOPOPT or pair.check.startswith(f"{TOPOPT}."):
            message = (
                f"{req_id}: {pair.check} names a topology field, which is a suggestion to model from and never "
                "verifies a requirement; verify the part modelled from it with its own checks, such as fea.strength"
            )
            found.append(issue(FAIL, "requirement.field_not_check", REQUIREMENTS_FILE, message, **at))
        elif pair.check == INFILL_CHECK:
            message = (
                f"{req_id}: {pair.check} names an infill suggestion, which is a hint for the person who slices "
                "and never verifies a requirement; verify the part with its own checks, such as fea.strength"
            )
            found.append(issue(FAIL, "requirement.suggestion_not_check", REQUIREMENTS_FILE, message, **at))
        elif pair.check not in ESTABLISHES_NOTHING and pair.check not in ESTABLISHES:
            wanted = requirement.quantity or "the requirement"
            message = f"{req_id}: no declared quantity for {pair.check}, so its link to {wanted} is unproven"
            found.append(issue(UNKNOWN, "requirement.check_unknown", REQUIREMENTS_FILE, message, **at))
        elif requirement.quantity is not None and ESTABLISHES.get(pair.check) != requirement.quantity:
            message = f"{req_id}: {pair.check} doesn't establish {requirement.quantity}"
            found.append(issue(FAIL, "requirement.check_mismatch", REQUIREMENTS_FILE, message, **at))
    return found


def _held_joints(assembly: AssemblyFile | None) -> dict[str, str]:
    """The joint of each ``motion.hold`` subject the record's motion cases give, ``<case>/<joint>``."""
    cases = (assembly.motion_case or []) if assembly is not None else []
    return {hold_subject(case.id, joint): joint for case in cases for joint in case.held}


def _bound_joint(check: str, subject: str, held: Mapping[str, str]) -> str | None:
    """The joint whose type sets the dimension of a ``joint_sweep`` or ``motion.hold`` subject, else None."""
    if check == "motion.hold":
        return held.get(subject)
    joint_id, _, side = subject.partition("/")
    return joint_id if check == "joint_sweep" and side in SWEEP_SIDES else None


def _swept_dimensions(requirement: ProjectRequirement, assembly: AssemblyFile | None) -> set[str] | None:
    """The dimensions a ``travel`` or ``drift`` limit may have for the joints that ``requirement`` binds
    ``joint_sweep`` or ``motion.hold`` on, from their types. Only a subject of the exact form ``<joint>/<low|high>``
    of a joint the record holds, or ``<case>/<joint>`` of a held joint of a motion case, judges anything: a joint's
    bare id, a misspelt side or a longer path is no side of it, and the references check names it. With none judged,
    None."""
    joints = (assembly.joint or {}) if assembly is not None else {}
    held = _held_joints(assembly)
    allowed: set[str] | None = None
    for pair in requirement.verified_by or []:
        joint_id = _bound_joint(pair.check, pair.subject, held)
        joint = joints.get(joint_id) if joint_id is not None else None
        if joint is not None and joint.type in TRAVEL_DIMENSIONS:
            dimension = {TRAVEL_DIMENSIONS[joint.type]}
            allowed = dimension if allowed is None else allowed & dimension
    return allowed


def _limit_issues(
    req_id: str, requirement: ProjectRequirement, parts: Mapping[str, PartFile], assembly: AssemblyFile | None
) -> list[Issue]:
    """A scalar quantity needs a limit whose unit has its dimension, and a lower limit on a bound that is only an
    upper one is one-sided. A ``travel`` or ``drift`` limit has the dimension of the joints it is verified on."""
    allowed = SCALAR_DIMENSIONS.get(requirement.quantity or "")
    if allowed is None:
        return []
    if requirement.quantity in ("travel", "drift"):
        swept = _swept_dimensions(requirement, assembly)
        allowed = allowed if swept is None else swept
    limit = requirement.limit
    if limit is None:
        message = (
            f"{req_id}: {requirement.quantity} is a scalar, and the requirement has no limit to judge it by"
        )
        return [issue(WARN, "requirement.no_limit", REQUIREMENTS_FILE, message, **_at(req_id))]
    entry = unit_entry(limit.unit.value)
    if entry is None or entry.dimension not in allowed:
        dimension = "an unknown dimension" if entry is None else entry.dimension
        message = f"{req_id}: a limit in {limit.unit.value} ({dimension}) can't bound {requirement.quantity}"
        return [
            issue(
                FAIL, "requirement.unit_mismatch", REQUIREMENTS_FILE, message, **_at(req_id, "limit", "unit")
            )
        ]
    if limit.min is not None and _upper_bound_only(requirement, parts):
        message = f"{req_id}: a minimum on {requirement.quantity} is one-sided, because the check reports only an upper bound"
        return [
            issue(
                WARN, "requirement.bound_one_sided", REQUIREMENTS_FILE, message, **_at(req_id, "limit", "min")
            )
        ]
    return []


def _upper_bound_only(requirement: ProjectRequirement, parts: Mapping[str, PartFile]) -> bool:
    """Whether a pair reports ``mass`` of an FDM part with infill below 100 %: the nominal solid mass, an upper bound."""
    for pair in requirement.verified_by or []:
        part = parts.get(pair.subject)
        if pair.check in UPPER_BOUND_CHECKS and part is not None and mass_is_upper_bound(part):
            return True
    return False
