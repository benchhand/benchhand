# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A project TOML file with a key nested past the cap is refused before ``tomllib`` reads it (bead bhn-b1x5j).

``tomllib`` keeps a tuple of every prefix of each dotted key until it finishes, so distinct deeply dotted keys cost
memory that grows with the square of their depth, and the 4 MiB cap on size doesn't bound it. A key of 65 parts
shows the refusal as well as a 900-part one, so no test builds a large fixture: each one makes the parser fail the
test if it is reached."""

from __future__ import annotations

import pytest
from benchhand_contracts import Finding
from benchhand_core.project import load, toml
from benchhand_core.project.load import judge
from benchhand_core.project.toml import parse_toml

CAP = 64


def dotted(parts: int) -> str:
    return ".".join(["a"] * parts)


@pytest.fixture
def parser_unreached(monkeypatch: pytest.MonkeyPatch) -> None:
    def reached(text: str) -> dict[str, object]:
        raise AssertionError("the parser read a key nested past the cap")

    monkeypatch.setattr(toml.tomllib, "loads", reached)


def shape(found: dict[str, object] | Finding) -> tuple[str, str, int | None, int | None, str]:
    assert isinstance(found, Finding)
    return (found.code, found.path or "", found.line, found.column, found.message)


@pytest.mark.usefixtures("parser_unreached")
def test_a_dotted_key_past_the_cap_is_refused_at_its_line_before_the_parser_runs() -> None:
    text = f"x = 1\n  {dotted(CAP + 1)} = 2\n"

    refused = parse_toml("part.toml", text)

    assert shape(refused) == (
        "save.invalid",
        "part.toml",
        2,
        3,
        "part.toml has a key nested deeper than 64 levels, so it isn't read",
    )


@pytest.mark.usefixtures("parser_unreached")
def test_a_distinct_key_per_line_past_the_cap_is_refused_at_the_first() -> None:
    text = "".join(f"k{index}.{dotted(CAP)} = 1\n" for index in range(3))

    refused = parse_toml("part.toml", text)

    assert shape(refused)[2:4] == (1, 1)


def test_a_dotted_key_at_the_cap_is_parsed() -> None:
    parsed = parse_toml("part.toml", f"{dotted(CAP)} = 1\n")

    assert isinstance(parsed, dict)
    node: object = parsed
    for _ in range(CAP - 1):
        assert isinstance(node, dict)
        node = node["a"]
    assert node == {"a": 1}


@pytest.mark.usefixtures("parser_unreached")
def test_a_key_under_a_header_counts_the_header_parts_too() -> None:
    text = f"[{dotted(40)}]\nx = 1\n{dotted(25)} = 2\n"

    refused = parse_toml("part.toml", text)

    assert shape(refused)[2:4] == (3, 1)


def test_a_key_under_a_header_at_the_cap_together_is_parsed() -> None:
    parsed = parse_toml("part.toml", f"[{dotted(40)}]\nx = 1\n{dotted(24)} = 2\n")

    assert isinstance(parsed, dict)


def test_a_deep_header_alone_is_left_to_the_depth_check_after_the_parse() -> None:
    parsed = parse_toml("part.toml", f"[{dotted(CAP + 10)}]\n")

    assert isinstance(parsed, dict)


def test_a_quoted_key_with_dots_is_one_part() -> None:
    parsed = parse_toml("part.toml", f'"{dotted(CAP + 10)}".b = 1\n')

    assert parsed == {dotted(CAP + 10): {"b": 1}}


@pytest.mark.usefixtures("parser_unreached")
def test_the_refusal_names_the_line_in_the_file_of_a_decisions_front_matter() -> None:
    refused = parse_toml("decisions/D-1.md", f"{dotted(CAP + 1)} = 1\n", line_offset=1)

    assert shape(refused)[2:4] == (2, 1)


@pytest.mark.usefixtures("parser_unreached")
def test_a_loader_refuses_the_file_with_that_one_finding_and_no_document() -> None:
    loaded = judge("part.toml", f"{dotted(CAP + 1)} = 1\n", load.PART)

    assert loaded.document is None
    assert loaded.model is None
    assert [(each.code, each.path, each.line, each.column) for each in loaded.findings] == [
        ("save.invalid", "part.toml", 1, 1)
    ]
