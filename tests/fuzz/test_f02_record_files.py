# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F2 record files (spec 017 FR-027 to FR-030, US5 scenario 2, research R1).

Each record file kind is a cell: its place and contract come from ``benchhand_core.record.documents``, and its
base documents are the seeded project's own file, when the lamp-arm record has one, and the published contract's
examples. Each generated example changes one place in a base document (``release_eval.mutate``), writes it into
the cell's copy of the seeded project, and reads the record through record validation and the read tool
``record.validate`` on the debug entry; no shape is written here (FR-029). Decision records and ``policy.yaml`` are
F3's."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record import documents
from benchhand_core.record.documents import DocumentSpec
from benchhand_core.record.model import MANUFACTURING_DOCUMENTS
from benchhand_core.record.store import VERIFICATION_COLUMNS
from release_eval.boundary import READ_TOOL, ProjectCopies, RecordCell
from release_eval.budget import CAP_SECONDS, BudgetCounter, Deadline, target_budget
from release_eval.fuzz import DebugWorker, FuzzCell, FuzzRun
from release_eval.mutate import (
    contract_examples,
    document_text,
    mutated_documents,
    read_document,
    without_first_needed_member,
)
from release_eval.oracles import CaseKind, applicable_oracles, declared_limit
from release_eval.round_plugin import assert_finished

pytestmark = pytest.mark.fuzz

RECORD_KINDS: dict[str, DocumentSpec] = {
    "product": documents.PRODUCT,
    "requirements": documents.REQUIREMENTS,
    "interfaces": documents.INTERFACES,
    "assembly": documents.ASSEMBLY,
    "bom": documents.BOM,
    "verification": documents.VERIFICATION,
    "trials": documents.TRIALS,
    "part": documents.part("LMP-0001"),
    **{f"manufacturing-{name}": documents.manufacturing(name) for name in MANUFACTURING_DOCUMENTS},
    "guideline": documents.guideline("fuzz"),
}
"""Each record file kind, at its place in the seeded project; a part and a guideline set at one place each."""
KINDS = sorted(RECORD_KINDS)
CONTRACT_REFUSAL = {
    "product": "record.version_unsupported",
    "bom": "record.unreadable",
    "verification": "record.csv_columns",
}
"""The finding the invalid seed of a kind gets, ``record.schema`` unless named here: a product without its
``record_version`` is read as an unsupported version, a CSV file without its first column as unreadable or with
the wrong columns."""


def is_csv(spec: DocumentSpec) -> bool:
    return spec.format == "csv"


def base_documents(spec: DocumentSpec, seed_project: Path) -> list[Any]:
    """The seeded project's own document of ``spec``, when it has one, then the contract's examples: for a CSV
    file all its example rows as one file."""
    found = []
    seeded = seed_project / spec.path
    if seeded.is_file():
        found.append(read_document(seeded.read_text(encoding="utf-8"), is_csv(spec)))
    examples = contract_examples(spec.contract)
    found.extend([examples] if is_csv(spec) else examples)
    return found


@pytest.fixture
def copies(tmp_path: Path, seed_project: Path) -> ProjectCopies:
    return ProjectCopies.plant(tmp_path, seed_project)


def errors_at(findings: list[dict[str, Any]], path: str) -> list[str]:
    return [
        finding["code"] for finding in findings if finding["severity"] == "error" and finding["path"] == path
    ]


def read_seed(worker: DebugWorker, copies: ProjectCopies, spec: DocumentSpec, document: Any) -> list[str]:
    """Write ``document`` at its place in the working copy and give validation's error codes at that place."""
    target = copies.work / spec.path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(document_text(document, is_csv(spec)), encoding="utf-8")
    _, findings = worker.validate_findings(copies.work, 60.0)
    assert isinstance(findings, list), "record validation gave no findings list"
    return errors_at(findings, spec.path)


# Seeds: each kind's valid seed and invalid variant (FR-029)


@pytest.mark.parametrize("kind", KINDS)
def test_each_record_kind_s_valid_seed_reads_without_a_contract_refusal(
    kind: str, debug_worker: DebugWorker, copies: ProjectCopies, seed_project: Path
) -> None:
    spec = RECORD_KINDS[kind]

    errors = read_seed(debug_worker, copies, spec, base_documents(spec, seed_project)[0])
    _, envelope = debug_worker.call_envelope(copies.work, READ_TOOL, "{}", 60.0)

    assert [code for code in errors if code.startswith("record.")] == []
    assert envelope is not None
    assert envelope["status"] == "ok", envelope


@pytest.mark.parametrize("kind", KINDS)
def test_each_record_kind_s_invalid_variant_gets_the_contract_refusal(
    kind: str, debug_worker: DebugWorker, copies: ProjectCopies, seed_project: Path
) -> None:
    spec = RECORD_KINDS[kind]
    invalid = without_first_needed_member(spec.contract, base_documents(spec, seed_project)[0])

    errors = read_seed(debug_worker, copies, spec, invalid)

    assert CONTRACT_REFUSAL.get(kind, "record.schema") in errors


def test_the_trials_example_reads_but_its_unverified_identities_are_errors(
    debug_worker: DebugWorker, copies: ProjectCopies, seed_project: Path
) -> None:
    spec = RECORD_KINDS["trials"]

    errors = read_seed(debug_worker, copies, spec, base_documents(spec, seed_project)[0])

    assert errors == ["trial.identity_unverified", "trial.identity_unverified"]


# The fuzz cells


def keyed_columns(spec: DocumentSpec) -> tuple[str, ...] | None:
    """The columns a CSV kind is read by, by header name: verification.csv's, as the record reads it."""
    return VERIFICATION_COLUMNS if spec == documents.VERIFICATION else None


@dataclass(frozen=True)
class RecordContext:
    """What every F2 cell of a run shares: the fields O6 drops from the read tool's result, the budget counter and
    the run's seed."""

    volatile: frozenset[str]
    counter: BudgetCounter
    seed: int


def build_f02_run(
    debug_worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    context: RecordContext,
) -> FuzzRun:
    """Every F2 cell, each made on first use on its own project copies, under the target's one 60-minute cap."""
    deadline = Deadline.after(CAP_SECONDS["F2"])
    budget = target_budget(os.environ.get("HYPOTHESIS_PROFILE", "ci"), "F2", "document")

    def make(case: str) -> FuzzCell:
        spec = RECORD_KINDS[case.removeprefix("F2/")]
        copies = ProjectCopies.plant(tmp_path_factory.mktemp("f02-cell"), seed_project)
        check = RecordCell(
            case,
            spec.path,
            spec.contract,
            is_csv(spec),
            debug_worker,
            copies,
            declared_limit(READ_TOOL, None),
            context.volatile,
            keyed_columns(spec),
            deadline,
        )
        return FuzzCell(
            target="F2",
            cell=case,
            budget=context.counter.cell(case, budget),
            check=check.check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, "F2", index),
            seed=context.seed,
            deadline=deadline,
        )

    return FuzzRun("F2", frozenset(f"F2/{kind}" for kind in KINDS), make)


@pytest.fixture(scope="session")
def f02_run(
    request: pytest.FixtureRequest,
    debug_worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> FuzzRun:
    """Every F2 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f02_run(
        debug_worker,
        seed_project,
        tmp_path_factory,
        RecordContext(
            request.getfixturevalue("o6_volatile_fields").get(READ_TOOL, frozenset()),
            request.getfixturevalue("fuzz_budget"),
            request.getfixturevalue("fuzz_seed"),
        ),
    )


@pytest.mark.fuzz_generation
@pytest.mark.parametrize("kind", KINDS)
def test_f02_record_cell(kind: str, f02_run: FuzzRun, seed_project: Path, round_dir: Path) -> None:
    cell = f02_run.cell(f"F2/{kind}")

    cell.generate(mutated_documents(base_documents(RECORD_KINDS[kind], seed_project)))
    written = cell.finish(round_dir)

    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{len(cell.failures)} failures, written to {[str(path) for path in written]}"
    assert_finished(cell.budget)
