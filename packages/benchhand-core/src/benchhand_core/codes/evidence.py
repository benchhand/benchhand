# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of evidence, intent, joint, packet, waiver: the evidence assessment of a version (spec 006).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "evidence.acceptance_refused": "an accepted not-verified row is refused: no sealed bundle of that name, no outcome row, or the row isn't unknown",
    "evidence.carry_forward": "an entry cites evidence sealed for another version without an approving impact decision",
    "evidence.csv_unsupported": "a requirement states a result that only a CSV file shows, which isn't evidence",
    "evidence.digest_unavailable": "the acceptance digest of a version can't form, so none is given; the findings before it say why",
    "evidence.hash_mismatch": "an entry cites a file whose hash differs from the one recorded",
    "evidence.input_unreported": "an evidence assessment job opened a file its starting call didn't report before the start, so nothing is credited",
    "evidence.input_unstampable": "an evidence assessment read a file whose name a provenance stamp can't hold, so nothing is credited",
    "evidence.inputs_unresolved": "a packet the version or the ledger cites doesn't resolve before an evidence assessment job starts, so no job starts",
    "evidence.job_unavailable": "an evidence assessment over the job threshold runs only as a job, and the surface starts none",
    "evidence.level": "an entry's evidence level isn't the level its obligation asks",
    "evidence.no_version": "the project has no sealed version for an evidence tool to read",
    "evidence.physical_claim": "a packet claims physical evidence that its check can't give",
    "evidence.physical_fields": "an entry is physical evidence without the fields of the test it reports",
    "evidence.prototype_sealed": "a version was sealed at the prototype's record version, which is no longer read or upgraded, so it forms no evidence digest and lists no parts",
    "evidence.record_decided": "an entry names an obligation that the record decides, so it credits nothing",
    "evidence.refused_dependency": "an entry relies on evidence that the record refuses, so it earns no credit",
    "evidence.result_mismatch": "an entry claims a pass that the packet of the check it cites doesn't show",
    "evidence.scope_table_refused": "the shipped service-class table is malformed or unreadable, so every obligation stays in scope",
    "evidence.scratch_path": "an evidence path is in scratch space, not the record",
    "evidence.snapshot_unreadable": "a version lists a record snapshot whose product.yaml is missing, past the text cap or not YAML, so whether the prototype sealed it can't be told; it forms no evidence digest and lists no parts",
    "evidence.staleness_not_computed": "the staleness of the evidence can't be computed for a version",
    "evidence.subject": "an entry is about another subject than its obligation",
    "evidence.uncited_artifact": "an artifact of a bundle isn't cited by its result",
    "evidence.uncovered_route": "an obligation covers a route kind with no check contract, so it stays unknown",
    "evidence.unexpected_obligation": "an entry names an obligation that the record doesn't expect, so it credits nothing",
    "evidence.unqualified": "an entry records no fingerprint of what it relied on",
    "evidence.unsealed_check_file": "an entry cites a file in a check bundle that no verified check manifest holds, so it earns no credit",
    "evidence.unsealed_version_file": "an entry cites a file in a sealed version folder that its manifest doesn't list, so it earns no credit",
    "evidence.unverified_bundle": "an entry cites a sealed bundle that no check verifies, so it earns no credit",
    "evidence.version_unknown": "a tool call names a version that no sealed label holds",
    "intent.dual_authority": "the operations of an assembly are declared in both assembly.yaml and drawing.operations",
    "intent.guideline": "a guideline file is refused, so it resolves nothing",
    "intent.number": "a fact's quantity is an interval whose lower bound is above its upper",
    "intent.reference": "a fact names an assumption or an open question that requirements.yaml doesn't declare",
    "intent.schema": "manufacturing intent breaks its contract, such as an interval that is reversed",
    "intent.source_artifact": "a fact's source names an artifact that is missing or whose bytes differ from its sha256",
    "joint.coverage": "a joint's retaining place steps hold the part",
    "joint.edge_criterion_invalid": "a joint's edge distance criterion isn't a length bound",
    "joint.edge_distance_missing": "a joint records no edge distance",
    "joint.edge_distance_outside": "a joint's edge distance is outside its criterion",
    "joint.edge_distance_unknown": "a joint's edge distance isn't a known length",
    "joint.engagement_unsourced": "a thread's engagement isn't a sourced fact",
    "joint.host_limit_invalid": "a joint's host temperature limit isn't a valid temperature",
    "joint.host_limit_unknown": "a joint's host temperature limit is unknown",
    "joint.host_limit_unqualified": "a joint's host temperature limit isn't qualified",
    "joint.host_no_material": "a joint's host part has no resolved material profile",
    "joint.host_no_part": "a joint's host resolves to no part",
    "joint.host_temperature_exceeded": "the use-case temperature is above a joint's host temperature limit",
    "joint.ledger_entry": "an evidence ledger entry is about a joint",
    "joint.retention_unsourced": "a joint's retention isn't a sourced fact",
    "joint.torque_unsourced": "a thread's torque isn't a sourced fact",
    "joint.unretained": "a joint has no retaining step",
    "joint.use_case_temperature_unknown": "the use-case temperature is unknown",
    "packet.invalid": "a result packet can't be used, so it is refused",
    "packet.unupgradable": "a result packet of the prototype's form is no longer upgraded, so it is refused",
    "packet.unexpected": "a packet gives an outcome the record doesn't expect, for a route with no check contract or at another level",
    "waiver.expired": "a waiver's valid_until is unreadable or has passed",
    "waiver.forbidden": "an obligation forbids waivers",
    "waiver.scope": "a waiver names another subject than the one it waives",
    "waiver.unapproved": "a waiver's decision is missing or isn't the user's approval",
}
