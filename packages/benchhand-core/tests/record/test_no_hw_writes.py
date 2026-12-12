# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""No record service write touches hw/ (spec 003, FR-001, FR-002; US1 scenario 2).

The project holds a prototype record under hw/ beside its converted record under design/. Every record service
writer, and the policy service's change through the flow write boundary, lands under design/ (the flow lock it
takes is under .benchhand/), and leaves every byte under hw/ as it was. Migrate's apply, --resume and --undo refuse with migrate.deprecated and change no byte at all.
"""

from __future__ import annotations

import datetime
import re
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from benchhand_contracts.models.record.policy_schema import Rigor
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decisions import RecordStoreDecisionWriter
from benchhand_core.flow.loader import load_flow
from benchhand_core.flow.policy import PolicyService, RigorChange
from benchhand_core.record import documents, store
from benchhand_core.record.migrate import Migration, migrate, undo
from flow.conftest import PROTOTYPE_FLOW, SyntaxOnlyCel, flow_source, verified_bundles
from record_support import convert

from .conftest import LAMP_ARM_HW

Tree = dict[str, bytes | None]  # every entry below the project: a file by its bytes, a folder as None


def tree(root: Path) -> Tree:
    return {
        path.relative_to(root).as_posix(): (path.read_bytes() if path.is_file() else None)
        for path in sorted(root.rglob("*"))
    }


def changed(before: Tree, after: Tree) -> set[str]:
    """Every entry created, changed or removed between the two snapshots."""
    return {
        path
        for path in before.keys() | after.keys()
        if before.get(path, b"\0gone") != after.get(path, b"\0gone")
    }


@pytest.fixture(scope="module")
def converted(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return convert(LAMP_ARM_HW, tmp_path_factory.mktemp("converted"))


@pytest.fixture
def project(tmp_path: Path, converted: Path) -> Path:
    """A project with the prototype lamp-arm record under hw/ and its converted record under design/."""
    root = tmp_path / "project"
    shutil.copytree(LAMP_ARM_HW, root / documents.LEGACY)
    shutil.copytree(converted, root / documents.DESIGN)
    return root


def _save_record(root: Path) -> None:
    record = store.load_record(root)
    (root / documents.BOM.path).unlink()
    store.save_record(root, record)


def _save_document(root: Path) -> None:
    product = store.read_document(root, documents.PRODUCT)
    (root / documents.PRODUCT.path).unlink()
    store.save_document(root, documents.PRODUCT, product)


def _save_document_text(root: Path) -> None:
    text = (root / documents.REQUIREMENTS.path).read_text(encoding="utf-8")
    store.save_document_text(root, documents.REQUIREMENTS, f"# edited\n{text}")


def _save_decision(root: Path) -> None:
    [(key, decision)] = list(store.load_record(root).decisions.items())[:1]
    [file] = (root / documents.DECISIONS_DIR).glob(f"{key}-*.md")
    file.unlink()
    store.save_decision(root, decision)


def _set_policy(root: Path) -> None:
    """The policy service's change, through the flow write boundary: design/policy.yaml and its decision."""
    load = load_flow(
        flow_source(PROTOTYPE_FLOW), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(PROTOTYPE_FLOW)
    )
    assert load.flow is not None, load.issues
    service = PolicyService(WriteBoundary(root, RecordStoreDecisionWriter()), load.flow.flow)
    outcome = service.set(
        RigorChange(Rigor.regulated, "We ship to a regulated market."), today=datetime.date(2026, 12, 4)
    )
    assert outcome.findings == ()


# Each writer and the files it must change, written with the literal zone names so a layout constant that moved
# would fail here rather than move the expectation with it.
WRITERS: dict[str, tuple[Callable[[Path], None], tuple[str, ...]]] = {
    "save_record": (_save_record, (r"design/bom\.csv",)),
    "save_document": (_save_document, (r"design/product\.yaml",)),
    "save_document_text": (_save_document_text, (r"design/requirements\.yaml",)),
    "save_decision": (_save_decision, (r"design/decisions/DR-001-[^/]+\.md",)),
    "policy_set": (_set_policy, (r"design/policy\.yaml", r"design/decisions/DR-\d{3}-[^/]+\.md")),
}


@pytest.mark.parametrize(("write", "expected"), WRITERS.values(), ids=WRITERS.keys())
def test_every_record_service_writer_lands_under_design_and_none_under_hw(
    project: Path, write: Callable[[Path], None], expected: tuple[str, ...]
) -> None:
    before = tree(project)
    write(project)
    after = tree(project)
    touched = changed(before, after)
    for pattern in expected:
        assert any(re.fullmatch(pattern, path) for path in touched), f"the writer left {pattern} as it was"
    outside = {
        path for path in touched if path != ".benchhand" and not path.startswith(("design/", ".benchhand/"))
    }
    assert outside == set()
    assert {path: data for path, data in after.items() if path.split("/")[0] == "hw"} == {
        path: data for path, data in before.items() if path.split("/")[0] == "hw"
    }


REFUSED: dict[str, Callable[[Path], Migration]] = {
    "apply": lambda root: migrate(root, apply=True),
    "apply --resume": lambda root: migrate(root, apply=True, resume=True),
    "--resume": lambda root: migrate(root, resume=True),
    "--undo": lambda root: undo(root / ".benchhand" / "migrate-backups" / "20260101T000000Z"),
}


@pytest.mark.parametrize("call", REFUSED.values(), ids=REFUSED.keys())
def test_migrate_apply_resume_and_undo_refuse_as_deprecated_and_change_no_byte(
    project: Path, call: Callable[[Path], Migration]
) -> None:
    before = tree(project)
    result = call(project)
    assert [finding.code for finding in result.refusals] == ["migrate.deprecated"]
    assert result.changes == ()
    assert tree(project) == before
