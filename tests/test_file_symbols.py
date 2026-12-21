# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""tools/anchors: how a `path#Qualified.name` pointer resolves in each kind of file, shared by the catalogue and
the specs checkers."""

from __future__ import annotations

from pathlib import Path

import pytest
from file_symbols import names_symbol

PYTHON = """\
LIMIT = 3


class Gate:
    ATTRIBUTE: int = 1

    def open(self) -> None:
        def helper() -> None: ...


class Other:
    def close(self) -> None: ...


def top() -> None: ...
"""
TYPESPEC = "model FlowEdge {\n  from: string;\n}\n\nconst flowGuideTool = #{};\n"
YAML = (
    "- id: IR-047\n- path: skills/cad-record/scripts/emit.py\n  note: x.y\n"
    "- note: the standalone documents.py spelling appears only inside this prose\n"
)


@pytest.mark.parametrize(
    ("name", "found"),
    [
        ("LIMIT", True),
        ("Gate", True),
        ("Gate.open", True),
        ("Gate.ATTRIBUTE", True),
        ("Gate.open.helper", True),
        ("top", True),
        ("Other.close", True),
        ("Gate.close", False),
        ("Other.open", False),
        ("open", False),
        ("Gate.missing", False),
        ("LIMIT.value", False),
    ],
)
def test_a_python_name_resolves_only_where_each_part_nests_in_the_one_before(
    tmp_path: Path, name: str, found: bool
) -> None:
    (tmp_path / "gate.py").write_text(PYTHON, encoding="utf-8")
    assert names_symbol(tmp_path / "gate.py", name) is found


@pytest.mark.parametrize(
    ("name", "found"),
    [("FlowEdge", True), ("flowGuideTool", True), ("Flow", False), ("Missing.", False), (".FlowEdge", False)],
)
def test_a_typespec_name_is_a_whole_word_of_the_file(tmp_path: Path, name: str, found: bool) -> None:
    (tmp_path / "flow.tsp").write_text(TYPESPEC, encoding="utf-8")
    assert names_symbol(tmp_path / "flow.tsp", name) is found


@pytest.mark.parametrize(
    ("name", "found"),
    [
        ("IR-047", True),
        ("IR-04", False),
        ("skills/cad-record/scripts/emit.py", True),
        ("scripts/emit.py", False),
        ("emit.py", False),
        ("x.y", True),
        ("x", False),
        ("documents.py", False),
    ],
)
def test_a_data_file_key_with_dots_resolves_as_one_value(tmp_path: Path, name: str, found: bool) -> None:
    (tmp_path / "map.yaml").write_text(YAML, encoding="utf-8")
    assert names_symbol(tmp_path / "map.yaml", name) is found


def test_a_json_name_is_an_entire_key_or_value(tmp_path: Path) -> None:
    (tmp_path / "map.json").write_text(
        '{"IR-047": {"path": "a/emit.py", "note": "see emit.py"}}', encoding="utf-8"
    )
    assert names_symbol(tmp_path / "map.json", "IR-047")
    assert names_symbol(tmp_path / "map.json", "a/emit.py")
    assert not names_symbol(tmp_path / "map.json", "emit.py")


def test_a_python_file_that_does_not_parse_names_nothing(tmp_path: Path) -> None:
    (tmp_path / "broken.py").write_text(
        "class Gate:\n    def open(self) -> None: ...\n  oops(\n", encoding="utf-8"
    )
    assert not names_symbol(tmp_path / "broken.py", "Gate.open")
    assert not names_symbol(tmp_path / "broken.py", "open")
