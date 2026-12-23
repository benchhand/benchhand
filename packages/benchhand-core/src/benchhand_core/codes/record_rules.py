# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of annotations, calibration, drawing, existing, interface, interfaces, product, requirements, trial, verification: the record's rules.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "annotations.duplicate_id": "an annotation edit repeats the id of an earlier edit in its set",
    "annotations.callout_kind": "a callout names a feature kind the record doesn't give that feature",
    "annotations.dangling_reference": "an annotation edit names a part, occurrence, feature, interface, joint or step the record doesn't hold",
    "annotations.group_member": "an annotation group holds a part or occurrence whose sourcing or role belongs in another group",
    "annotations.material_mismatch": "an annotation states a material that differs from the part record's",
    "annotations.orphan_edit": "an annotation replace or remove names a key that no derived entry holds (warning)",
    "annotations.torque_mismatch": "an annotation restates a torque that differs from its assembly step's",
    "calibration.ambiguous": "calibrations of one tier and one date tie, so none is selected",
    "calibration.not_measured": "a calibration is estimated or calculated, so it is not a measured figure and isn't selected",
    "drawing.datum": "a drawing refers to a datum that drawing/datum_features doesn't declare",
    "drawing.general_tolerance": "general_tolerance is unknown, or doesn't state the tolerance policy the drawing names",
    "drawing.policy": "a drawing names a tolerance policy that product.yaml doesn't declare, or that doesn't apply to the part's process",
    "existing.base": "a bench step names existing equipment as its sub-build's base",
    "existing.equipment_operated": "a step names existing equipment as its part, which the build can't act on",
    "existing.installed": "a step joins, encloses or benches existing equipment, which only a place or a disassemble may move",
    "existing.interface_missing": "existing equipment has no interface joining it to a product part",
    "existing.sub_build_member": "a step of a sub-build names existing equipment",
    "interface.pair": "an interface's ends are one occurrence, or its pair already has a clearance",
    "interface.reference": "an interface end names an occurrence that doesn't resolve",
    "interfaces.axial_retainer_missing": "an interface limit has no axial_retainer to keep its fit from walking along its axis",
    "interfaces.axial_retainer_part": "an axial retainer names parts that don't resolve to one modelled occurrence each, or none",
    "interfaces.axial_retainer_self": "a clearance or transition fit is named as its own press-fit retainer",
    "interfaces.margin_malformed": "an interface's margin or id is malformed",
    "product.commitment_basis_duplicate": "a commitment's basis repeats an item",
    "product.commitment_frozen_mismatch": "the latest freeze commitment and flow/frozen name a different version or decision",
    "requirements.duplicate": "a requirement id is also the id of an earlier requirement",
    "requirements.visibility_binding": "a requirement's visibility parts don't resolve to one modelled occurrence each, or are both window and target",
    "trial.duplicate_id": "a trial repeats the id of an earlier trial",
    "trial.revision_unknown": "a trial binds its revision to a seal that is unknown, so the trial doesn't count",
    "trial.specimen_unknown": "a trial binds its specimen to a seal that is unknown, so the trial doesn't count",
    "trial.text_too_long": "a trial's text is longer than the trials.max_text_length limit",
    "trial.too_many": "the file holds more trials than the trials.max_trials limit, so none counts",
    "verification.criteria_drift": "a verification row's criteria don't start with its requirement's current criteria",
    "verification.duplicate": "a requirement has more than one verification row",
    "verification.evidence_empty": "a verification row states pass with no evidence",
    "verification.evidence_form": "a verification evidence cell is a placeholder, ends in a colon or a slash, or isn't a file name",
    "verification.evidence_location": "a verification evidence cell names a file outside the record or in scratch space",
    "verification.evidence_missing": "a verification evidence cell names a file that doesn't exist",
    "verification.evidence_not_regular": "a verification evidence cell names something that isn't a regular file",
    "verification.evidence_unreadable": "a verification evidence cell names a file that can't be opened",
    "verification.missing": "a requirement has no verification row, or none that meets its contract",
    "verification.unknown_decision": "a verification row names a decision that has no readable record",
    "verification.unknown_requirement": "a verification row names a requirement that isn't in requirements.yaml",
}
