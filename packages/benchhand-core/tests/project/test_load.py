# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The loaders of the v8 project files (design-v8.4 §2, representable or not; bead bhn-yxm1r.4, M1.4).

A valid file loads to its generated model. A file that breaks its contract is representable but wrong: its document
is kept, its model is not, and each failure is a ``record.schema`` finding at its JSON pointer and line. A file that
doesn't parse, or that can't be read, is unrepresentable: no document, and one finding that names the file and
where it is. Ports the parse-error-keeps-its-file-and-line cases of test_read_error_location.py to the TOML loaders,
and test_decision_records.py's reader to front matter between ``+++`` lines."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_core.project import load
from benchhand_core.project.load import FileKind, Loaded, judge, load_decision, load_part
from pydantic import BaseModel
from repo_support import CHECKOUT

FIXTURES = CHECKOUT / "tests" / "fixtures" / "project"


def shape(loaded: Loaded[Any]) -> list[tuple[str, str, str | None, int | None, int | None]]:
    return [(each.code, each.path or "", each.pointer, each.line, each.column) for each in loaded.findings]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "parts" / "LMP-0004").mkdir(parents=True)
    (root / "decisions").mkdir()
    return root


def place(project: Path, fixture: str, relative: str) -> None:
    shutil.copy(FIXTURES / fixture, project / relative)


# One row per kind: its loader, the fixture it reads and where the project keeps it.
VALID = [
    ("part", "part-fdm.toml", "parts/LMP-0004/part.toml"),
    ("part", "part-string-parameter.toml", "parts/LMP-0004/part.toml"),
    ("requirements", "requirements-req-007.toml", "requirements.toml"),
    ("materials", "materials.toml", "materials.toml"),
    ("interfaces", "interfaces.toml", "interfaces.toml"),
    ("machines", "machines-h2d.toml", "machines.toml"),
    ("flow", "flow-checks.toml", "flow.toml"),
    ("flow", "flow-graph.toml", "flow.toml"),
]


def call(project: Path, kind: str) -> Loaded[Any]:
    loaders = {
        "part": lambda: load.load_part(project, "LMP-0004"),
        "requirements": lambda: load.load_requirements(project),
        "materials": lambda: load.load_materials(project),
        "interfaces": lambda: load.load_interfaces(project),
        "machines": lambda: load.load_machines(project),
        "flow": lambda: load.load_flow(project),
    }
    return loaders[kind]()


@pytest.mark.parametrize(("kind", "fixture", "relative"), VALID, ids=[row[1] for row in VALID])
def test_each_valid_file_loads_to_a_model_with_no_finding(
    project: Path, kind: str, fixture: str, relative: str
) -> None:
    place(project, fixture, relative)

    loaded = call(project, kind)

    assert loaded.findings == ()
    assert loaded.model is not None
    assert loaded.document is not None
    assert loaded.path == relative


def test_a_made_part_loads_with_its_typed_values(project: Path) -> None:
    place(project, "part-fdm.toml", "parts/LMP-0004/part.toml")

    part = load_part(project, "LMP-0004").model

    assert part is not None
    assert (part.title, part.supply.value, part.process, part.mass_target_g) == (
        "Lamp head housing",
        "make",
        "fdm",
        60,
    )


def test_v4_s_process_table_is_unrepresentable_and_names_its_line_and_column(project: Path) -> None:
    place(project, "part-process-table.toml", "parts/LMP-0004/part.toml")

    loaded = load_part(project, "LMP-0004")

    assert (loaded.document, loaded.model) == (None, None)
    assert shape(loaded) == [("save.invalid", "parts/LMP-0004/part.toml", None, 7, 13)]


def test_a_file_that_breaks_its_contract_keeps_its_document_and_names_each_failure(project: Path) -> None:
    (project / "parts/LMP-0004/part.toml").write_text(
        'title = "Head"\nsupply = "made"\n\n[parameters]\n"2wall" = 2.4\n', encoding="utf-8"
    )

    loaded = load_part(project, "LMP-0004")

    assert loaded.model is None
    assert loaded.document == {"title": "Head", "supply": "made", "parameters": {"2wall": 2.4}}
    assert shape(loaded) == [
        ("record.schema", "parts/LMP-0004/part.toml", "/supply", 2, 1),
        ("record.schema", "parts/LMP-0004/part.toml", "/parameters/2wall", 5, 1),
    ]


def test_a_file_of_no_bytes_is_record_empty_and_has_no_document(project: Path) -> None:
    (project / "parts/LMP-0004/part.toml").write_bytes(b"")

    loaded = load_part(project, "LMP-0004")

    assert (loaded.document, loaded.model) == (None, None)
    assert shape(loaded) == [("record.empty", "parts/LMP-0004/part.toml", None, None, None)]


def test_a_file_of_only_a_comment_is_an_empty_document_that_lacks_what_its_contract_needs(
    project: Path,
) -> None:
    (project / "parts/LMP-0004/part.toml").write_text("# to do\n", encoding="utf-8")

    loaded = load_part(project, "LMP-0004")

    assert loaded.document == {}
    assert loaded.model is None
    assert {(each.code, each.pointer, each.line) for each in loaded.findings} == {("record.schema", "", None)}
    assert sorted(each.message.split("'")[1] for each in loaded.findings) == ["process", "supply", "title"]


def test_a_failure_inside_an_array_of_tables_names_the_table_s_line(project: Path) -> None:
    (project / "flow.toml").write_text(
        '[[stages]]\nid = "intent"\ntitle = "Intent"\nphase = "brief"\nguides = {}\noutputs = []\n\n[[stages]]\nid = "layout"\n',
        encoding="utf-8",
    )

    loaded = load.load_flow(project)

    assert loaded.model is None
    assert {(each.pointer, each.line, each.column) for each in loaded.findings} == {("/stages/1", 8, 1)}


def test_a_read_refusal_is_the_loader_s_finding_and_nothing_else(project: Path) -> None:
    loaded = load_part(project, "LMP-0009")

    assert (loaded.document, loaded.model) == (None, None)
    assert shape(loaded) == [("record.missing", "parts/LMP-0009/part.toml", None, None, None)]


def test_a_value_the_schema_accepts_and_the_model_refuses_is_a_finding_not_an_exception() -> None:
    class Stricter(BaseModel):
        title: str
        extra: int

    kind = FileKind(load.PART.schema_id, Stricter)

    loaded = judge("part.toml", 'title = "Head"\nsupply = "buy"\n', kind)

    assert loaded.model is None
    assert [(each.code, each.pointer) for each in loaded.findings] == [("record.schema", "/extra")]


INTERFACE = """[IF-012]
kind = "fit"
a = {{ occ = "ring", feature = "bore" }}
b = {{ occ = "collar", feature = "ribs" }}

[IF-012.fit]
hole = "a"

[IF-012.fit.limits]
a = {{ size_mm = 10.0, lower_mm = 0.0, upper_mm = 0.015 }}
b = {{ size_mm = 10.6, lower_mm = {lower}, upper_mm = {upper} }}
"""


def test_a_fit_side_whose_lower_deviation_exceeds_its_upper_is_refused_with_how_to_fix_it() -> None:
    """The schema can't order two fields, so the loader does: limits that are no interval would let a press fit
    explain a depth no part has. Equal deviations are an interval of one size."""
    refused = judge("interfaces.toml", INTERFACE.format(lower=1.0, upper=0.5), load.INTERFACES)
    equal = judge("interfaces.toml", INTERFACE.format(lower=0.5, upper=0.5), load.INTERFACES)

    assert (refused.model, refused.document is not None) == (None, True)
    assert [(each.code, each.pointer, each.line) for each in refused.findings] == [
        ("interface.limits_unordered", "/IF-012/fit/limits/b", 11)
    ]
    assert refused.findings[0].action is not None and "lower_mm" in refused.findings[0].action
    assert (equal.model is not None, equal.findings) == (True, ())


def test_an_empty_key_is_judged_by_the_contract_not_an_exception() -> None:
    """An object with an empty key under a ``propertyNames`` rule gets the contract's own findings, at the empty key."""
    loaded = judge("assembly.toml", '[occurrence]\n"" = 0\n', load.ASSEMBLY)

    assert loaded.model is None
    assert loaded.document == {"occurrence": {"": 0}}
    assert {(each.code, each.path, each.pointer) for each in loaded.findings} == {
        ("record.schema", "assembly.toml", "/occurrence/")
    }


def test_a_document_nested_past_the_cap_is_one_finding_and_its_keys_are_not_indexed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The index of a deep header is quadratic in its depth, and 4 MiB of ``a.a.a.`` holds over a million levels."""

    def indexed(text: str) -> Any:
        raise AssertionError("the keys of a document nested past the cap are indexed")

    monkeypatch.setattr(load, "key_positions", indexed)
    deep = "[" + ".".join(["a"] * 500) + "]\nx = 1\n"

    loaded = judge("part.toml", deep, load.PART)

    assert loaded.model is None
    assert loaded.document is not None
    assert [(each.code, each.path, each.pointer, each.line) for each in loaded.findings] == [
        ("record.schema", "part.toml", "", None)
    ]
    assert "deeper than 64 levels" in loaded.findings[0].message


def test_a_document_at_the_depth_cap_is_judged_as_any_other() -> None:
    at_the_cap = "[" + ".".join(["a"] * 63) + "]\nx = 1\n"

    loaded = judge("part.toml", at_the_cap, load.PART)

    assert loaded.model is None
    assert all("deeper" not in each.message for each in loaded.findings)
    assert {each.line for each in loaded.findings} <= {1, 2, None}


# Decisions: TOML front matter between +++ lines, then Markdown.


def test_a_decision_loads_its_front_matter_and_keeps_its_body_verbatim(project: Path) -> None:
    place(project, "DR-001-print-the-head-in-petg.md", "decisions/DR-001-print-the-head-in-petg.md")

    loaded = load_decision(project, "decisions/DR-001-print-the-head-in-petg.md")

    assert loaded.findings == ()
    assert loaded.model is not None
    assert (loaded.model.id, loaded.model.status.value, loaded.model.affects) == (
        "DR-001",
        "accepted",
        ["LMP-0004"],
    )
    assert loaded.body == "\nNot a design-v8.3 example: a decision whose front matter carries an approval.\n"


def test_a_decision_with_crlf_lines_and_an_empty_body_loads(project: Path) -> None:
    text = '+++\r\nid = "DR-002"\r\ntitle = "T"\r\nstatus = "proposed"\r\ndate = "2026-12-22"\r\n+++\r\n'
    (project / "decisions/DR-002-t.md").write_bytes(text.encode())

    loaded = load_decision(project, "decisions/DR-002-t.md")

    assert loaded.findings == ()
    assert loaded.body == ""


@pytest.mark.parametrize(
    ("text", "line", "column"),
    [
        ("# Just Markdown\n", 1, 1),
        ("---\nid: DR-001\n---\nbody\n", 1, 1),
        ('\n+++\nid = "DR-001"\n+++\n', 1, 1),
        ('+++\nid = "DR-001"\n', 1, 1),
    ],
    ids=["no-front-matter", "yaml-front-matter", "blank-line-first", "never-closed"],
)
def test_a_decision_without_toml_front_matter_is_unrepresentable_at_line_one(
    project: Path, text: str, line: int, column: int
) -> None:
    (project / "decisions/DR-003-x.md").write_text(text, encoding="utf-8")

    loaded = load_decision(project, "decisions/DR-003-x.md")

    assert (loaded.document, loaded.model, loaded.body) == (None, None, None)
    assert shape(loaded) == [("save.invalid", "decisions/DR-003-x.md", None, line, column)]


def test_a_toml_error_in_front_matter_names_the_line_in_the_file(project: Path) -> None:
    (project / "decisions/DR-004-x.md").write_text(
        '+++\nid = "DR-004"\ntitle = "T\n+++\nbody\n', encoding="utf-8"
    )

    loaded = load_decision(project, "decisions/DR-004-x.md")

    assert shape(loaded) == [("save.invalid", "decisions/DR-004-x.md", None, 3, 11)]


def test_a_front_matter_field_that_breaks_its_contract_names_the_line_in_the_file(project: Path) -> None:
    (project / "decisions/DR-005-x.md").write_text(
        '+++\nid = "DR-005"\ntitle = "T"\nstatus = "accepted"\ndate = 2026-12-22\n+++\nbody\n',
        encoding="utf-8",
    )

    loaded = load_decision(project, "decisions/DR-005-x.md")

    assert loaded.model is None
    assert loaded.body == "body\n"
    assert shape(loaded) == [("record.schema", "decisions/DR-005-x.md", "/date", 5, 1)]


def test_a_second_toml_delimiter_in_the_body_is_body(project: Path) -> None:
    (project / "decisions/DR-006-x.md").write_text(
        '+++\nid = "DR-006"\ntitle = "T"\nstatus = "proposed"\ndate = "2026-12-22"\n+++\ntext\n+++\nmore\n',
        encoding="utf-8",
    )

    loaded = load_decision(project, "decisions/DR-006-x.md")

    assert loaded.findings == ()
    assert loaded.body == "text\n+++\nmore\n"


def test_the_part_model_is_the_generated_one(project: Path) -> None:
    place(project, "part-fdm.toml", "parts/LMP-0004/part.toml")

    assert isinstance(load_part(project, "LMP-0004").model, PartFile)


def test_findings_are_contract_findings() -> None:
    loaded = judge("part.toml", "title = [", load.PART)

    assert all(isinstance(each, Finding) for each in loaded.findings)
