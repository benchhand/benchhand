# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The registry of benchhand's finding codes (ADR-0017; bead bhn-67c).

`CODES` maps each registered code to its fixed one-line summary. The docs site renders its Reference page "Finding
codes" from it (`site/scripts/codes-reference.mjs`), and that build fails when `unregistered()` is not empty.

The registry holds the `flow.*` codes through the flow engine's own catalogue (`flow/findings.py`), and the codes of
the `COVERED` families below. A code of another family is held to the registry only where a call passes it as
`code=` or a class sets `code =`. The other families (`assembly.*`, `settings.*`, `storage.*` and the rest) are not
yet in the registry, and their names still mix finding codes with tool names, limit names and evidence ids that this
scan can't tell apart. Move one family at a time: add its codes below, add it to `COVERED` and list each non-code
name of it in `NOT_CODES`.

A summary is what the code means, not the finding's message: a message names the file, the id or the value, and
can't be fixed text.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterator, Mapping
from pathlib import Path

import benchhand_contracts

from benchhand_core.flow import findings as flow_findings

__all__ = ["CODES", "COVERED", "main", "unregistered"]

_OWN: Mapping[str, str] = {
    # decisions: the decision files under design/decisions/ and the approvals they record
    "decision.approval_channel": "a gate decision records channel auto where the policy needs a person's approval",
    "decision.approval_missing": "a gate decision has no approval where the policy needs a person's approval",
    "decision.duplicate": "two decision files have the same id",
    "decision.evidence_digest_missing": "a gate decision that approves records no digest of the evidence it approved",
    "decision.file_name": "a decision file isn't named DR-###-<slug>.md, with the slug lowercase words joined by -",
    "decision.id_mismatch": "the id in a decision's front matter doesn't match its file name",
    "decision.ids_exhausted": "no free decision id is left to number a new decision",
    "decision.intervals_version": "a decision accepts intervals of a decision on another version",
    "decision.key_gate_auto": "a gate that needs a person, design freeze or release, is recorded through channel auto",
    "decision.migrated_gate": "a save adds, changes or removes a migrated_gate trace, which only the migration writes",
    "decision.not_approving": "a decision cites a decision that doesn't approve",
    "decision.policy_scope": "a change of design/policy.yaml has no decision that names it",
    "decision.reference": "a decision reference names no decision, itself, or a value that isn't a decision id",
    "decision.request_blank": "a decision request leaves a required field blank",
    "decision.request_channel": "a decision request names a channel that can't record a person's approval",
    "decision.target_ambiguous": "a transition request matches more than one edge, so it names no one target",
    "decision.transition_missing": "a gate decision names no transition, so it authorises no edge",
    "decision.transition_undeclared": "a decision names an edge through a gate that the loaded flow doesn't declare",
    "decision.void_auto": "a void carries an approval through channel auto",
    "decision.void_unmatched": "a void names no decision to void",
    # migrate: the migration of a prototype record (hw/) to the current record
    "migrate.cleanup_failed": "the migration is done, but a file it replaced couldn't be removed",
    "migrate.csv_number_spacing": "the migration removed white space around numbers of a CSV file",
    "migrate.csv_number_unreadable": "a CSV cell that was a number to the prototype isn't one the record reads",
    "migrate.current": "the record is already at the current record version, so there is nothing to migrate",
    "migrate.decision_title": "a decision body has no '# ' heading to take as its title",
    "migrate.deprecated": "record migrate is deprecated: only its dry run is available",
    "migrate.deprecated_status": "a decision has the deprecated status, which the current record doesn't have",
    "migrate.frozen_anchor": "the record is frozen, and a migrated record can't keep its freeze anchor",
    "migrate.gate_decision": "a prototype gate decision stays a design decision, with a trace that grants no consent",
    "migrate.gate_unreadable": "a decision's gate key isn't a from and to pair of flow stages",
    "migrate.gates_now_ask": "the prototype's human_approval setting is gone, and every gate now asks the user",
    "migrate.key_conflict": "a file holds both a prototype key and the key that replaces it",
    "migrate.migrated_gate_reserved": "a prototype decision holds a migrated_gate key, which only the migration writes",
    "migrate.scan_failed": "a directory under hw/ can't be listed",
    "migrate.scan_incomplete": "the files the migration read differ from its validation copy",
    "migrate.symlink_hw": "hw/ is a symbolic link, and the migration reads the record of this project only",
    "migrate.symlink_outside": "a symbolic link under hw/ resolves outside the project",
    "migrate.unsupported_layout": "a file or link has a layout the migration doesn't move",
    # part: the part records under design/parts/
    "part.dimension_source_missing": "a part's fidelity needs a source for its dimensions, and has none",
    "part.directory_mismatch": "a part's directory name doesn't match its part number",
    "part.duplicate": "two parts have the same part number",
    "part.envelope_missing": "a part's fidelity needs an envelope, and has none",
    "part.fidelity_envelope": "a part's declared envelope doesn't fit its fidelity",
    "part.step_changed": "a part's STEP file changed since its fidelity was recorded",
    "part.step_missing": "a part's fidelity needs a STEP file, and the part has none",
    # record: reading, validating and writing the record
    "record.busy": "another process holds the record's lock",
    "record.check_skipped": "a check didn't run, because a document it needs can't be used",
    "record.commit_unconfirmed": "an update is in place, but its commit isn't known to be on disk",
    "record.csv_columns": "a CSV header lacks a required column, or names an unknown or repeated one",
    "record.csv_row_width": "a CSV row has more or fewer fields than its header",
    "record.error": "a record document can't be read or written, with no more specific code",
    "record.evidence_anchor": "a record's evidence anchor doesn't match the evidence it names",
    "record.evidence_anchor_unassessed": "a record's evidence anchor has no assessment to compare with",
    "record.missing": "a required record file is missing",
    "record.no_parts": "the record has no part where its stage needs one",
    "record.path_refused": "a record file can't be written where it is: it is a link, or another file has its name",
    "record.read_inconsistent": "the record changed while it was read, so the read is not consistent",
    "record.recovery_conflict": "an interrupted update can't be completed, because a file changed since",
    "record.schema": "a record document breaks its contract at the pointer shown",
    "record.too_large": "a record document or folder is past a size limit",
    "record.transaction_open": "an update of the record is still open in another process",
    "record.transaction_recovered": "an interrupted update of the record was completed on this read",
    "record.transaction_too_large": "an update's journal would pass the record's fixed cap, so nothing was written",
    "record.transaction_unrecoverable": "an interrupted update of the record can't be completed or undone",
    "record.unit_incomparable": "two quantities have units that can't be compared",
    "record.unit_overflow": "a quantity is too large to compare",
    "record.unreadable": "a record file can't be read as its format",
    "record.unused_part": "a part is in no bill of materials line",
    "record.version_unsupported": "the record's record_version isn't the one this release reads",
    # codes of other families, registered where a call passes one as `code=` or a class sets `code =`
    "evidence.version_unbuilt": "a version is not built, or its manifest can't be read",
    "jobs.executable_not_approved": "a job kind's work runs an executable that its registration doesn't list",
    "jobs.journal_unavailable": "the job journal can't be used, so a start with an idempotency key is refused",
    "jobs.key_conflict": "an idempotency key already belongs to a job with other inputs",
    "jobs.kind_requires_own_tool": "a job kind starts only through its own tool, not jobs.start",
    "jobs.launch_failed": "a job's process couldn't be launched, so the job is recorded failed",
    "jobs.not_finalised": "a job has no kept result yet, because it is queued, running or interrupted",
    "jobs.owned_elsewhere": "a job is owned by another live server process, so it isn't cancelled here",
    "jobs.provider_not_approved": "a job kind's work names a provider that its registration doesn't list",
    "jobs.result_missing": "a job's kept result is gone or unreadable, so it can't be served",
    "jobs.result_too_large": "a job's result is over the result cap, so it is refused or wasn't kept",
    "jobs.start_undetermined": "a job start's commit couldn't be confirmed, and nothing was spawned",
    "jobs.too_many_running": "the service already runs the most jobs it runs at once",
    "jobs.unknown_kind": "no job kind of that name is registered",
    "jobs.unverifiable": "a job's state can't be verified, so its row stays as written",
    "obligation.id_collision": "two evidence policy obligations have the same id",
    "trial.identity_unverified": "a trial binds to a seal that can't be read, so the trial doesn't count",
    "trial.seal_integrity": "a trial binds to a seal that fails verification, so the trial doesn't count",
}

CODES: Mapping[str, str] = {**flow_findings.SUMMARIES, **_OWN}

# The families the scan holds to the registry: every literal of one that fits the grammar is a code, or is listed
# in NOT_CODES.
COVERED = frozenset({"decision", "flow", "migrate", "part", "record"})

# A string of a covered family that fits the grammar and is no finding code, each with what it is.
NOT_CODES: Mapping[str, str] = {
    "flow.yaml": "the name of the flow file",
    "flow.guide": "the name of a tool",
    "flow.impact": "the name of a tool",
    "flow.transition": "the name of a tool",
    "flow.migrate": "the name of a tool",
    "flow.max_issues": "a limit's name in benchhand.toml's flow table",
    "flow.excerpt_max_chars": "a limit's name in benchhand.toml's flow table",
    "flow.escalate_after_attempts": "a limit's name in benchhand.toml's flow table",
    "flow.max_view_packets": "a limit's name in benchhand.toml's flow table",
    "record.link_bytes": "a work limit's name",
    "record.link_files": "a work limit's name",
    "record.text_bytes": "a work limit's name",
    "record.yaml_depth": "a work limit's name",
    "record.yaml_aliases": "a work limit's name",
    "record.csv_rows": "a work limit's name",
    "record.quote_max_chars": "a limit's name in benchhand.toml's record table",
    "record.txn_generation_bytes": "a work limit's name",
    "record.main_line": "the name of a setup step",
    "record.storage": "the name of a setup step",
    "record.selection": "the name of a fact of an impact comparison",
    "record.storage.call": "a key of a setup run's state",
    "record.storage.planned": "a key of a setup run's state",
    "record.validate": "the name of a tool",
}

_SCHEMA = Path(benchhand_contracts.__file__).parent / "schemas" / "common" / "finding.schema.json"
# The contract's FindingCode grammar, read from the published schema.
_GRAMMAR = re.compile(json.loads(_SCHEMA.read_text(encoding="utf-8"))["$defs"]["FindingCode"]["pattern"])


def _strings(tree: ast.Module) -> Iterator[tuple[str, bool]]:
    """Each string constant of the module, with whether it stands where a code goes: a `code=` argument, or the
    value of a name `code`."""
    stands: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "code":
            stands.add(id(node.value))
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "code" for t in node.targets
        ):
            stands.add(id(node.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value, id(node) in stands


def _is_used_code(text: str, stands: bool) -> bool:
    if text in NOT_CODES:
        return False
    if stands:
        return True
    return text.split(".")[0] in COVERED and _GRAMMAR.fullmatch(text) is not None


def used_codes(source: Path) -> set[str]:
    """Every code a `.py` file under `source` uses, except this module."""
    used: set[str] = set()
    for path in sorted(source.rglob("*.py")):
        if path == Path(__file__):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        used.update(text for text, stands in _strings(tree) if _is_used_code(text, stands))
    return used


def unregistered(source: Path = Path(__file__).parent) -> list[str]:
    """The codes that `.py` files under `source` use and `CODES` doesn't hold, sorted: by default, this package. A
    `code=` value that fits no code grammar is one of them."""
    return sorted(used_codes(source) - CODES.keys())


def main() -> None:
    """Print the registry and the unregistered codes as JSON, for the docs site's generator."""
    print(json.dumps({"codes": CODES, "unregistered": unregistered()}, indent=1))


if __name__ == "__main__":
    main()
