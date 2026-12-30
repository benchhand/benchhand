# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F3 decision and policy files (spec 017 FR-027 to FR-030, US5 scenario 2, research R1).

F2's structure-aware mutations, applied to the two other kinds of file the record reads: a decision record, a front
matter between ``---`` lines and a Markdown body, and ``design/policy.yaml``. Each file kind is a cell. Its base
documents are the seeded project's own decisions (the policy has none) and the published contract's examples, so no
shape is written here (FR-029). Each generated example changes one place in a base document
(``release_eval.mutate``), writes it into the cell's copy of the seeded project, and reads the record through
record validation and the read tool ``record.validate`` on the debug entry, as F2 does. A decision's front matter is
fuzzed under one fixed id, which its file name carries."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record import documents
from release_eval.boundary import READ_TOOL, ProjectCopies, RecordCell
from release_eval.budget import CAP_SECONDS, TargetCap, target_budget
from release_eval.fuzz import DebugWorker, FuzzCell, FuzzRun, Halt
from release_eval.mutate import (
    contract_examples,
    front_matter_text,
    mutated_documents,
    read_front_matter,
    without_first_needed_member,
)
from release_eval.oracles import CaseKind, applicable_oracles, declared_limit
from release_eval.round_plugin import assert_finished
from test_f02_record_files import RecordContext, base_documents, errors_at, read_seed

pytestmark = pytest.mark.fuzz

DECISION_ID = "DR-099"
DECISION_PATH = documents.decision_path(f"{DECISION_ID}-fuzz.md")
"""Where F3's decision cell writes its record: an id the seeded project doesn't use."""


@pytest.fixture
def copies(tmp_path: Path, seed_project: Path) -> ProjectCopies:
    return ProjectCopies.plant(tmp_path, seed_project)


@dataclass(frozen=True)
class FileKind:
    """One F3 cell's file kind: its place, its contract, and how its documents are written."""

    path: str
    contract: str
    decision: bool


KINDS_BY_NAME = {
    "decision": FileKind(DECISION_PATH, documents.DECISION_CONTRACT, True),
    "policy": FileKind(documents.POLICY.path, documents.POLICY.contract, False),
}
KINDS = sorted(KINDS_BY_NAME)
CONTRACT_REFUSAL = "record.schema"
"""The finding the invalid seed of either kind gets."""


def decision_bases(seed_project: Path) -> list[Any]:
    """The front matter of each decision of the seeded project, then the contract's examples, each under the
    fuzzed decision's id."""
    folder = seed_project / documents.DECISIONS_DIR
    seeded = [read_front_matter(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("DR-*.md"))]
    return [
        {**front, "id": DECISION_ID} for front in [*seeded, *contract_examples(documents.DECISION_CONTRACT)]
    ]


def bases_of(kind: str, seed_project: Path) -> list[Any]:
    if KINDS_BY_NAME[kind].decision:
        return decision_bases(seed_project)
    return base_documents(documents.POLICY, seed_project)


def render_of(kind: str) -> Any:
    return front_matter_text if KINDS_BY_NAME[kind].decision else None


def write_seed(worker: DebugWorker, copies: ProjectCopies, kind: str, document: Any) -> list[str]:
    """Write ``document`` as the file of ``kind`` in the working copy and give validation's error codes at it."""
    target = copies.work / KINDS_BY_NAME[kind].path
    render = render_of(kind)
    if render is None:
        return read_seed(worker, copies, documents.POLICY, document)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render(document), encoding="utf-8")
    _, findings = worker.validate_findings(copies.work, 60.0)
    assert isinstance(findings, list), "record validation gave no findings list"
    return errors_at(findings, KINDS_BY_NAME[kind].path)


# Seeds: each kind's valid seed and invalid variant (FR-029)


@pytest.mark.parametrize("kind", KINDS)
def test_each_file_kind_s_valid_seed_reads_without_a_contract_refusal(
    kind: str, debug_worker: DebugWorker, copies: ProjectCopies, seed_project: Path
) -> None:
    errors = write_seed(debug_worker, copies, kind, bases_of(kind, seed_project)[0])
    _, envelope = debug_worker.call_envelope(copies.work, READ_TOOL, "{}", 60.0)

    assert [code for code in errors if code.startswith("record.")] == []
    assert envelope is not None
    assert envelope["status"] == "ok", envelope


@pytest.mark.parametrize("kind", KINDS)
def test_each_file_kind_s_invalid_variant_gets_the_contract_refusal(
    kind: str, debug_worker: DebugWorker, copies: ProjectCopies, seed_project: Path
) -> None:
    contract = KINDS_BY_NAME[kind].contract
    invalid = without_first_needed_member(contract, bases_of(kind, seed_project)[0])

    errors = write_seed(debug_worker, copies, kind, invalid)

    assert CONTRACT_REFUSAL in errors


# The fuzz cells


def build_f03_run(
    debug_worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    context: RecordContext,
    halt: Halt,
) -> FuzzRun:
    """Every F3 cell, each made on first use on its own project copies, under the target's one 30-minute cap, which
    the replay starts afresh. The cells share the target's stop switch: a sentinel change stops the target."""
    deadline = TargetCap(CAP_SECONDS["F3"])
    budget = target_budget(os.environ.get("HYPOTHESIS_PROFILE", "ci"), "F3", "document")

    def make(case: str) -> FuzzCell:
        name = case.removeprefix("F3/")
        kind = KINDS_BY_NAME[name]
        project = ProjectCopies.plant(tmp_path_factory.mktemp("f03-cell"), seed_project)
        check = RecordCell(
            case,
            kind.path,
            kind.contract,
            False,
            debug_worker,
            project,
            declared_limit(READ_TOOL, None),
            context.volatile,
            deadline=deadline,
            render=render_of(name),
            target="F3",
        )
        return FuzzCell(
            target="F3",
            cell=case,
            budget=context.counter.cell(case, budget),
            check=check.check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, "F3", index),
            seed=context.seed,
            deadline=deadline,
            halt=halt,
        )

    return FuzzRun("F3", frozenset(f"F3/{kind}" for kind in KINDS), make, halt=halt, cap=deadline)


@pytest.fixture(scope="session")
def f03_run(
    request: pytest.FixtureRequest,
    debug_worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> FuzzRun:
    """Every F3 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f03_run(
        debug_worker,
        seed_project,
        tmp_path_factory,
        RecordContext(
            request.getfixturevalue("o6_volatile_fields").get(READ_TOOL, frozenset()),
            request.getfixturevalue("fuzz_budget"),
            request.getfixturevalue("fuzz_seed"),
        ),
        request.getfixturevalue("target_halts")["F3"],
    )


@pytest.mark.parametrize("kind", KINDS)
def test_f03_file_cell(kind: str, f03_run: FuzzRun, seed_project: Path, round_dir: Path) -> None:
    cell = f03_run.cell(f"F3/{kind}")

    cell.generate(mutated_documents(bases_of(kind, seed_project)))
    written = cell.finish(round_dir)

    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{len(cell.failures)} failures, written to {[str(path) for path in written]}"
    assert_finished(cell.budget)
