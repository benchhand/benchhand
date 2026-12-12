# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The case bindings, their drift report and the proposed citations (spec 017 FR-007 to FR-014, FR-034, R14)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from release_eval.bindings import BINDINGS_DIR, CAPABILITIES_FILE, BindingError, check_bindings, load_bindings
from release_eval.citations import find_citations, propose_citations
from release_eval.cli import REPO_ROOT, SCHEMA_FILE, run_inventory
from release_eval.sources import Origin, make_item, spec_items

SPEC = """\
# Feature Specification: A fixture

## User Scenarios & Testing

### User Story 1 - The user calls a tool (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a start, **When** the agent calls the tool, **Then** it ends.

### Edge Cases

- The first edge case.

## Requirements

- **FR-001**: The system MUST do the first thing.
- **FR-002**: The system MUST do the second thing.
"""

CAPABILITIES = """\
capabilities:
  - id: flow-engine
    phase: 2
  - id: preview-host
    phase: 5
"""

TEST_FILE = '''\
"""The fixture's tests (spec 001 FR-001)."""

import pytest


def test_one() -> None:
    """Spec 002, FR-003 and 004 FR-005."""
    assert True


# --- a group (spec 003 FR-010 to FR-012)


@pytest.mark.parametrize("x", [1])
def test_two(x: int) -> None:
    assert x  # FR-013, then IR-007 and SC-002


class TestGroup:
    def test_three(self) -> None:
        """Ports reference/skills/cad-flow/tests/test_setup.py; FR-002."""
'''
"""Every citation form R14 names, and the ones the proposer adds: a range, a bare FR after a spec, an issue id,
a prototype module path, a module-level comment and a class method."""

FIXTURE_CITATIONS = [
    ("S001-FR-001", "tests/test_fixture.py", 1),
    ("S002-FR-003", "tests/test_fixture.py::test_one", 7),
    ("S004-FR-005", "tests/test_fixture.py::test_one", 7),
    ("S003-FR-010", "tests/test_fixture.py::test_two", 11),
    ("S003-FR-011", "tests/test_fixture.py::test_two", 11),
    ("S003-FR-012", "tests/test_fixture.py::test_two", 11),
    ("S001-FR-013", "tests/test_fixture.py::test_two", 16),
    ("R-IR-007", "tests/test_fixture.py::test_two", 16),
    ("S001-SC-002", "tests/test_fixture.py::test_two", 16),
    ("P-cad-flow-test_setup", "tests/test_fixture.py::TestGroup::test_three", 21),
    ("S001-FR-002", "tests/test_fixture.py::TestGroup::test_three", 21),
]


@pytest.fixture
def schema() -> dict:
    return json.loads((REPO_ROOT / SCHEMA_FILE).read_text(encoding="utf-8"))


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "specs" / "001-fixture"
    folder.mkdir(parents=True)
    (folder / "spec.md").write_text(SPEC, encoding="utf-8")
    capabilities = tmp_path / CAPABILITIES_FILE
    capabilities.parent.mkdir(parents=True)
    capabilities.write_text(CAPABILITIES, encoding="utf-8")
    return tmp_path


def items_of(root: Path) -> list[dict]:
    return list(spec_items(root, 1))


def digest(root: Path, item_id: str) -> str:
    return next(item["source"]["text_sha256"] for item in items_of(root) if item["id"] == item_id)


def bound(root: Path, **overrides: dict | None) -> list[dict]:
    """A clean binding of every fixture item, with `overrides` replacing the binding of an id (None drops it)."""
    bindings = {
        "S001-US1": {"kind": "journey", "surface": "mcp", "expected": {"outcome": "The user calls a tool"}},
        "S001-US1-AS1": {"kind": "simple", "surface": "mcp", "expected": {"then": "it ends."}},
        "S001-EDGE-1": {"kind": "cited", "test": "tests/test_x.py::test_edge"},
        "S001-FR-001": {"kind": "cited", "test": "tests/test_x.py::test_first"},
        "S001-FR-002": {"duplicate_of": "S001-FR-001"},
    }
    result = []
    for item in items_of(root):
        key = "S001-EDGE-1" if item["id"].startswith("S001-EDGE-1-") else item["id"]
        binding = overrides.get(key.replace("-", "_"), bindings[key])
        if binding is not None:
            result.append({"id": item["id"], **binding, "bound_sha256": item["source"]["text_sha256"]})
    return result


def write_bindings(root: Path, bindings: list[dict], name: str = "001.yaml") -> None:
    folder = root / BINDINGS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(yaml.safe_dump(bindings, sort_keys=False), encoding="utf-8")


def test_bindings_a_clean_fixture_has_no_drift(root: Path, schema: dict) -> None:
    write_bindings(root, bound(root))
    report = check_bindings(root, items_of(root), schema)
    assert not report.drifted
    assert report.lines()[0] == "bindings: 0 unbound items, 0 orphan bindings, 0 changed digests"


def test_bindings_an_item_with_no_binding_is_reported_unbound_by_id(root: Path, schema: dict) -> None:
    write_bindings(root, bound(root, S001_FR_001=None, S001_FR_002={"kind": "cited", "test": "tests/t.py"}))
    report = check_bindings(root, items_of(root), schema)
    assert report.unbound == ["S001-FR-001"]
    assert "  unbound: S001-FR-001" in report.lines()


def test_bindings_a_binding_whose_item_is_gone_is_reported_orphan_by_id(root: Path, schema: dict) -> None:
    orphan = {"id": "S001-FR-099", "kind": "cited", "test": "tests/t.py", "bound_sha256": "0" * 64}
    write_bindings(root, [*bound(root), orphan])
    report = check_bindings(root, items_of(root), schema)
    assert report.orphans == ["S001-FR-099"]
    assert "  orphan: S001-FR-099" in report.lines()


def test_bindings_a_changed_item_text_is_reported_by_id(root: Path, schema: dict) -> None:
    write_bindings(root, bound(root))
    spec = root / "specs/001-fixture/spec.md"
    spec.write_text(SPEC.replace("the first thing", "the first thing twice"), encoding="utf-8")
    report = check_bindings(root, items_of(root), schema)
    assert report.changed == ["S001-FR-001"]
    assert "  changed: S001-FR-001" in report.lines()


def test_bindings_check_mode_fails_on_drift_and_names_the_item(tmp_path: Path) -> None:
    """`just eval-inventory --check` on the committed tree with one binding removed."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("specs", "docs", "reference"):
        (repo / name).symlink_to(REPO_ROOT / name)
    (repo / BINDINGS_DIR).mkdir(parents=True)
    (repo / "tools/eval/case-inventory.schema.json").symlink_to(REPO_ROOT / SCHEMA_FILE)
    (repo / "tools/eval/inventory/sources.json").symlink_to(REPO_ROOT / "tools/eval/inventory/sources.json")
    for path in (REPO_ROOT / BINDINGS_DIR).glob("*.yaml"):
        text = path.read_text(encoding="utf-8")
        if path.name == "013.yaml":
            text = re.sub(r"\n- id: S013-FR-001\n(?:  .*\n)+", "\n", text)
        (repo / BINDINGS_DIR / path.name).write_text(text, encoding="utf-8")
    with pytest.raises(BindingError, match=r"1 unbound items(?s:.*)unbound: S013-FR-001"):
        run_inventory(repo, check=True)


def test_bindings_a_key_outside_the_format_is_refused(root: Path, schema: dict) -> None:
    write_bindings(root, bound(root, S001_FR_001={"kind": "cited", "test": "tests/t.py", "note": "x"}))
    with pytest.raises(BindingError, match=r"001.yaml breaks the binding format.*'note' was unexpected"):
        check_bindings(root, items_of(root), schema)


def test_bindings_a_binding_that_lists_oracles_is_refused(root: Path, schema: dict) -> None:
    write_bindings(
        root,
        bound(
            root,
            S001_US1_AS1={"kind": "simple", "surface": "mcp", "expected": {"then": "x"}, "oracles": ["O1"]},
        ),
    )
    with pytest.raises(BindingError, match=r"S001-US1-AS1 lists oracles; FR-034's table"):
        check_bindings(root, items_of(root), schema)


def test_bindings_a_running_case_with_no_expectation_is_refused(root: Path, schema: dict) -> None:
    write_bindings(root, bound(root, S001_US1_AS1={"kind": "simple", "surface": "mcp"}))
    with pytest.raises(BindingError, match=r"'expected' is a required property"):
        check_bindings(root, items_of(root), schema)


def test_bindings_a_binding_with_both_a_kind_and_a_duplicate_is_refused(root: Path, schema: dict) -> None:
    write_bindings(
        root, bound(root, S001_FR_002={"kind": "cited", "test": "t.py", "duplicate_of": "S001-FR-001"})
    )
    with pytest.raises(BindingError, match=r"breaks the binding format at 4"):
        check_bindings(root, items_of(root), schema)


def test_bindings_a_cited_user_story_with_a_tool_surface_is_refused(root: Path, schema: dict) -> None:
    write_bindings(root, bound(root, S001_US1={"kind": "cited", "surface": "mcp", "test": "tests/t.py"}))
    with pytest.raises(
        BindingError, match=r"S001-US1: a mcp surface binds to simple, journey or agent.*FR-011"
    ):
        check_bindings(root, items_of(root), schema)


def test_bindings_a_cited_scenario_must_name_its_surface(root: Path, schema: dict) -> None:
    write_bindings(root, bound(root, S001_US1_AS1={"kind": "cited", "test": "tests/t.py"}))
    with pytest.raises(
        BindingError, match=r"S001-US1-AS1: a user story or scenario binding names its surface"
    ):
        check_bindings(root, items_of(root), schema)


def test_bindings_an_internal_scenario_may_be_cited(root: Path, schema: dict) -> None:
    write_bindings(
        root, bound(root, S001_US1_AS1={"kind": "cited", "surface": "internal", "test": "tests/t.py"})
    )
    assert not check_bindings(root, items_of(root), schema).drifted


def test_bindings_a_not_built_binding_passes_with_no_scope_section(root: Path, schema: dict) -> None:
    """Before the freeze the check reads no docs/phases/ file and accepts not-built (T013 ruling)."""
    write_bindings(root, bound(root, S001_US1={"not_built": "preview-host"}))
    assert not (root / "docs/phases").exists()
    report = check_bindings(root, items_of(root), schema)
    assert not report.drifted


def test_bindings_a_not_built_binding_names_a_catalogue_capability(root: Path, schema: dict) -> None:
    write_bindings(root, bound(root, S001_US1={"not_built": "no-such-capability"}))
    with pytest.raises(BindingError, match=r"not_built no-such-capability is not a capability.*FR-014"):
        check_bindings(root, items_of(root), schema)


def test_bindings_a_duplicate_of_an_unknown_item_is_refused(root: Path, schema: dict) -> None:
    write_bindings(root, bound(root, S001_FR_002={"duplicate_of": "S001-FR-404"}))
    with pytest.raises(
        BindingError, match=r"S001-FR-002: duplicate_of S001-FR-404 is not another source item"
    ):
        check_bindings(root, items_of(root), schema)


def test_bindings_one_item_bound_twice_is_refused(root: Path, schema: dict) -> None:
    write_bindings(root, bound(root))
    write_bindings(root, [bound(root)[0]], name="002.yaml")
    with pytest.raises(BindingError, match=r"002.yaml: S001-US1 is bound twice"):
        load_bindings(root, schema)


def gap_item() -> dict:
    return make_item(
        "P-cad-review-dfm", Origin("skill", None, None, "cad-review-dfm"), "cad-review-dfm", report_only=True
    )


def test_bindings_a_report_only_gap_item_is_left_out_of_the_drift(root: Path, schema: dict) -> None:
    write_bindings(root, bound(root))
    report = check_bindings(root, [*items_of(root), gap_item()], schema)
    assert not report.drifted


def test_bindings_a_binding_for_a_report_only_gap_item_is_refused(root: Path, schema: dict) -> None:
    gap = gap_item()
    write_bindings(
        root, [*bound(root), {"id": gap["id"], "kind": "cited", "test": "t.py", "bound_sha256": "0" * 64}]
    )
    with pytest.raises(
        BindingError, match=r"P-cad-review-dfm: a report-only gap item takes no binding \(FR-007\)"
    ):
        check_bindings(root, [*items_of(root), gap], schema)


def test_bindings_report_only_on_any_other_item_is_refused(root: Path, schema: dict) -> None:
    write_bindings(root, bound(root))
    items = items_of(root)
    items[0] = items[0] | {"report_only": True}
    with pytest.raises(
        BindingError, match=r"S001-US1: report_only is only for cad-review-dfm, cad-review-mech"
    ):
        check_bindings(root, items, schema)


def test_bindings_running_cases_with_expected_and_no_reviewer_or_test_are_counted(
    root: Path, schema: dict
) -> None:
    write_bindings(root, bound(root))
    lines = check_bindings(root, items_of(root), schema).lines()
    assert "bindings: 2 bindings with expected await review (FR-046)" in lines
    assert "bindings: 2 running cases have no test yet: 001 2" in lines


def test_bindings_the_proposer_finds_every_citation_of_a_fixture_test_file(tmp_path: Path) -> None:
    path = tmp_path / "tests/test_fixture.py"
    path.parent.mkdir()
    path.write_text(TEST_FILE, encoding="utf-8")
    found = [(c.item_id, c.test, c.line) for c in find_citations(tmp_path, path)]
    assert found == FIXTURE_CITATIONS


DATA_ONLY_TEST_FILE = """\
import pytest

ISSUE = "IR-004"


def helper() -> dict:
    return {"id": "IR-005", "see": "spec 001 FR-001"}


@pytest.mark.parametrize("ref", ["FR-002", "reference/skills/cad-flow/tests/test_setup.py"])
def test_data(ref: str) -> None:
    assert f"{ISSUE} spec 001, FR-001" and ref and helper()["id"] == "IR-005"
"""
"""Ids only as test data: in constants, dict values, parametrize arguments and f-strings, never in a comment or
a docstring."""


def test_bindings_an_id_only_inside_a_string_literal_gives_no_proposal(root: Path) -> None:
    path = root / "tests/test_data_only.py"
    path.parent.mkdir()
    path.write_text(DATA_ONLY_TEST_FILE, encoding="utf-8")
    gap = [make_item(id_, Origin("register", "r.yaml", 1, id_[2:]), id_) for id_ in ("R-IR-004", "R-IR-005")]
    assert find_citations(root, path) == []
    assert propose_citations(root, [*items_of(root), *gap]) == {}


def test_bindings_a_proposal_is_one_per_item_and_known_items_only(root: Path) -> None:
    path = root / "tests/test_fixture.py"
    path.parent.mkdir()
    path.write_text(TEST_FILE, encoding="utf-8")
    proposed = propose_citations(root, items_of(root))
    assert proposed == {
        "S001-FR-001": ["tests/test_fixture.py"],
        "S001-FR-002": ["tests/test_fixture.py::TestGroup::test_three"],
    }


def test_bindings_the_committed_tree_has_no_drift() -> None:
    lines = run_inventory(REPO_ROOT, check=True).splitlines()
    assert "bindings: 0 unbound items, 0 orphan bindings, 0 changed digests" in lines


def committed_bindings() -> list[dict]:
    schema = json.loads((REPO_ROOT / SCHEMA_FILE).read_text(encoding="utf-8"))
    return list(load_bindings(REPO_ROOT, schema).values())


def test_bindings_every_committed_cited_test_is_collected() -> None:
    """FR-010: a cited case names an existing repository test, as `uv run pytest --collect-only` lists it."""
    collected = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-p", "no:cacheprovider", "-p", "no:randomly"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    nodes = {re.sub(r"\[.*\]$", "", line.strip()) for line in collected if "::" in line}
    modules = {node.split("::")[0] for node in nodes}
    cited = {binding["test"] for binding in committed_bindings() if binding.get("kind") == "cited"}
    assert cited
    assert sorted(test for test in cited if test not in nodes | modules) == []
