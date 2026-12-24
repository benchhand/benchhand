# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The two unit-install findings that the bench conversion (`sub_builds.py`) can't settle from one file, as typed
hand-edit refusals (bead bhn-9avse, the px53.3 gate's G2).

After `assembly-bench-unit` keys a unit, the step that installs it takes the unit's id as its `part`, and the
validator judges it against the unit's base:

- `assembly.place_interface_end`: a `place` of the unit cites an interface that has the unit's base at neither end.
  The interface's ends are in `interfaces.yaml`, a different file from the one a rule rewrites, and the base is what
  the old step's `part` named, so no rule can tell a citation that keeps its meaning from one that doesn't.
- `assembly.sub_build_joint_end`: a joining step of the unit names no joint whose child is the unit's base. The
  record has no such joint to name, and a joint is a design fact (parent, axis, origin, limits) that no rule invents.

The dry run already validates the migrated copy, so it asks the validator and turns each of these findings on
`assembly.yaml` into a `migrate.*` refusal at the same step, with the hand edit as its action. Nothing is guessed:
a record whose unit installs the validator accepts gets no refusal, and the refusal clears once the hand edit
makes the validator accept the step.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error
from benchhand_core.record.rules.steps.build_rules import UNIT_JOINT_PARENT_INSIDE

_ASSEMBLY = documents.legacy(documents.ASSEMBLY.path)


def _place_interface_end(finding: Finding) -> Finding:
    step = finding.subject or finding.pointer or "(unnamed)"
    return error(
        "migrate.place_interface_end",
        _ASSEMBLY,
        f"the interface that the place step {step} cites has neither end at the placed part; for a unit, the "
        "placed part is its base, the occurrence that the unit's bench step names",
        pointer=finding.pointer,
        subject=finding.subject,
        action="Cite an interface with the placed occurrence at one end (for a unit, its base), or correct the "
        "ends of the interface that the step cites in interfaces.yaml, or delete the step's interface key; for a "
        "unit, cite the interface on the step of the unit that works at it. Then migrate again.",
    )


def _sub_build_joint_end(finding: Finding) -> Finding:
    step = finding.subject or finding.pointer or "(unnamed)"
    if finding.message == UNIT_JOINT_PARENT_INSIDE:
        remedy = finding.action or ""
        # the joint has the base as its child already: the validator's own text names the parent as the fault
        return error(
            "migrate.sub_build_joint_end",
            _ASSEMBLY,
            f"the step {step} joins a unit: {finding.message}",
            pointer=finding.pointer,
            subject=finding.subject,
            action=f"{remedy[:1].upper()}{remedy[1:].rstrip('.')}. Edit the joint in the joints of assembly.yaml. "
            "Then migrate again.",
        )
    return error(
        "migrate.sub_build_joint_end",
        _ASSEMBLY,
        f"the step {step} joins a unit, and its verify_joint names no joint of the record whose child is the "
        "unit's base, the occurrence that the unit's bench step names",
        pointer=finding.pointer,
        subject=finding.subject,
        action="Add a joint to the joints of assembly.yaml whose child is the unit's base, and whose parent, axis, "
        "origin and limits are the design's, then set this step's verify_joint to its id. If the record has such "
        "a joint already, set verify_joint to it. Then migrate again.",
    )


# the validator's code -> the refusal made from its finding
_REFUSALS: dict[str, Callable[[Finding], Finding]] = {
    "assembly.place_interface_end": _place_interface_end,
    "assembly.sub_build_joint_end": _sub_build_joint_end,
}


def unit_install_refusals(remaining: Iterable[Finding]) -> tuple[Finding, ...]:
    """One refusal per validation finding of the migrated copy's assembly document that is one of the two codes
    above, at that finding's pointer and subject, naming the hand edit."""
    return tuple(
        _REFUSALS[finding.code](finding)
        for finding in remaining
        if finding.code in _REFUSALS and finding.path == documents.ASSEMBLY.path
    )
