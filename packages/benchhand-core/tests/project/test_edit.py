# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tomlkit writer edits one key and leaves the rest of the file byte-identical (design-v8.4 §1, Formats; bead
bhn-yxm1r.4, M1.4). Each case gives the file's text literally and the exact text that the edit has to give, so a
change in tomlkit's round trip fails the case rather than moving its expectation."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import pytest
import tomlkit
from benchhand_contracts import Finding
from benchhand_core.project.edit import set_key

FIXTURES = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "project"

PART = """\
# Lamp head housing: edited by hand and by benchhand
title = "Lamp head housing"   # shown in the BOM
supply = "make"
material = "petg"
process = "fdm"
mass_target_g = 60    # grams
model = "model.py"

[parameters]
wall = { value = 2.4, min = 1.6, max = 4.0 }  # mm
engraving   =   "LMP"

# Print settings
[hints.fdm]
nozzle_mm = 0.4
walls = 3
"""


def edit(text: str, *keys: str | int, value: Any) -> str:
    edited = set_key("parts/LMP-0004/part.toml", text, list(keys), value)
    assert isinstance(edited, str), edited
    return edited


def test_the_fixture_part_with_one_key_changed_differs_in_that_line_alone() -> None:
    text = (FIXTURES / "part-fdm.toml").read_text(encoding="utf-8")

    edited = edit(text, "mass_target_g", value=61)

    assert edited == text.replace("mass_target_g = 60", "mass_target_g = 61")


@pytest.mark.parametrize(
    ("keys", "value", "was", "now"),
    [
        (("mass_target_g",), 61, "mass_target_g = 60    # grams", "mass_target_g = 61    # grams"),
        (("title",), "Head", 'title = "Lamp head housing"   # shown', 'title = "Head"   # shown'),
        (("parameters", "engraving"), "ABC", 'engraving   =   "LMP"', 'engraving   =   "ABC"'),
        (
            ("parameters", "wall", "value"),
            2.6,
            "wall = { value = 2.4, min = 1.6, max = 4.0 }  # mm",
            "wall = { value = 2.6, min = 1.6, max = 4.0 }  # mm",
        ),
        (("hints", "fdm", "walls"), 4, "walls = 3", "walls = 4"),
    ],
    ids=["comment-kept", "string-and-comment", "odd-spacing", "inline-table", "nested-table"],
)
def test_an_existing_key_changes_in_place_and_every_other_byte_stays(
    keys: tuple[str, ...], value: Any, was: str, now: str
) -> None:
    assert edit(PART, *keys, value=value) == PART.replace(was, now)


def test_a_new_key_goes_at_the_end_of_its_table() -> None:
    assert edit(PART, "hints", "fdm", "infill_pct", value=25) == PART + "infill_pct = 25\n"
    assert edit(PART, "parameters", "text_size", value=8.0) == PART.replace(
        'engraving   =   "LMP"\n', 'engraving   =   "LMP"\ntext_size = 8.0\n'
    )


def test_a_new_key_stays_above_the_comment_that_belongs_to_the_next_table() -> None:
    text = "[p]\na = 1\n\n# next\n[q]\nb = 2\n"

    assert edit(text, "p", "c", value=3) == "[p]\na = 1\nc = 3\n\n# next\n[q]\nb = 2\n"


def test_a_table_the_file_lacks_is_added_at_the_end() -> None:
    assert edit(PART, "inputs", "font_path", value="font") == PART + '\n[inputs]\nfont_path = "font"\n'


def test_a_file_without_a_final_newline_and_a_crlf_file_keep_their_endings() -> None:
    assert edit("a = 1\nb = 2", "a", value=3) == "a = 3\nb = 2"
    assert edit("a = 1\r\nb = 2\r\n", "b", value=3) == "a = 1\r\nb = 3\r\n"


def test_an_index_reaches_into_an_array_of_tables() -> None:
    text = '[[load_case]]\nid = "a"\nfixed = ["f1"]\n\n[[load_case]]\nid = "b"\nfixed = ["f2"]\n'

    assert edit(text, "load_case", 1, "id", value="c") == text.replace('id = "b"', 'id = "c"')


@pytest.mark.parametrize("value", [True, 2.5, "text", [1, 2], {"x": 1}])
def test_a_value_of_each_toml_type_round_trips(value: Any) -> None:
    assert tomllib.loads(edit("a = 1\n", "a", value=value)) == {"a": value}


@pytest.mark.parametrize(
    ("text", "keys", "value"),
    [
        ('a = "x"\n', ("a", "b"), 1),
        ("a = 1\n", ("a", 0), 1),
        ("[[t]]\nx = 1\n", ("t", 3, "x"), 1),
        ("[[t]]\nx = 1\n", ("t", "x"), 1),
        ("a = 1\n", (), 1),
        ("a = 1\n", ("a",), None),
        ("a = [\n", ("a",), 1),
    ],
    ids=[
        "scalar-as-table",
        "index-into-scalar",
        "index-past-the-end",
        "key-into-array",
        "no-key",
        "null",
        "bad-toml",
    ],
)
def test_an_edit_that_would_not_be_representable_is_save_invalid_and_names_the_file(
    text: str, keys: tuple[str | int, ...], value: Any
) -> None:
    refusal = set_key("parts/LMP-0004/part.toml", text, list(keys), value)

    assert isinstance(refusal, Finding)
    assert (refusal.code, refusal.path) == ("save.invalid", "parts/LMP-0004/part.toml")


def test_a_file_that_does_not_parse_gives_its_parse_position() -> None:
    refusal = set_key("part.toml", "a = 1\nb = [\n", ["a"], 2)

    assert isinstance(refusal, Finding)
    assert (refusal.code, refusal.line, refusal.column) == ("save.invalid", 2, 6)


COMMENTED_CRLF_PART = (
    'title = "Lamp head housing"  # shown in the BOM\r\n'
    "mass_target_g = +60  # grams\r\n"
    "\r\n"
    "[parameters]\r\n"
    "wall = 2.4  # mm\r\n"
    'engraving = "LMP"\r\n'
    "\r\n"
    "[hints.fdm]\r\n"
    "walls = 3\r\n"
)


def test_a_mapping_replaces_a_commented_value_in_place_and_every_other_byte_stays() -> None:
    """The ``{value, min}`` form of a parameter is the one-key edit that tomlkit turned into a table moved past its
    siblings, with its trailing comment dropped."""
    edited = edit(COMMENTED_CRLF_PART, "parameters", "wall", value={"value": 2.4, "min": 1.6})

    assert edited == COMMENTED_CRLF_PART.replace("wall = 2.4  # mm", "wall = {value = 2.4, min = 1.6}  # mm")
    assert tomllib.loads(edited)["parameters"]["wall"] == {"value": 2.4, "min": 1.6}


def test_a_mapping_with_a_list_and_a_nested_mapping_stays_on_its_line() -> None:
    edited = edit("a = 1  # one\nb = 2\n", "a", value={"x": [{"y": 1}], "z": {"w": [1, 2]}})

    assert edited == "a = {x = [{y = 1}], z = {w = [1, 2]}}  # one\nb = 2\n"


def test_a_mapping_for_a_key_of_an_inline_table_stays_inline() -> None:
    assert edit("p = {a = 1, b = 2}  # c\n", "p", "a", value={"x": 1}) == "p = {a = {x = 1}, b = 2}  # c\n"


def test_a_mapping_for_a_key_the_table_lacks_is_a_table_of_its_own() -> None:
    assert edit("[p]\na = 1\n", "p", "q", value={"x": 1}) == "[p]\na = 1\n\n[p.q]\nx = 1\n"


def test_an_edit_to_the_value_a_key_holds_returns_the_text_as_it_was() -> None:
    assert edit(COMMENTED_CRLF_PART, "mass_target_g", value=60) is COMMENTED_CRLF_PART
    assert edit(COMMENTED_CRLF_PART, "parameters", "engraving", value="LMP") is COMMENTED_CRLF_PART
    inline = "p = {a = 1, b = [1, 2]}\n"
    assert edit(inline, "p", value={"b": [1, 2], "a": 1}) is inline


@pytest.mark.parametrize(("held", "value"), [("1", True), ("1", 1.0), ("1.0", 1), ("[1]", [True])])
def test_an_edit_to_a_value_of_another_type_is_not_a_no_op(held: str, value: Any) -> None:
    edited = edit(f"a = {held}\n", "a", value=value)

    assert edited != f"a = {held}\n"
    assert tomllib.loads(edited) == {"a": value}
    assert type(tomllib.loads(edited)["a"]) is type(value)


def test_a_mapping_replaces_a_whole_element_of_an_array_of_tables_as_a_table() -> None:
    """tomlkit takes an element of an array of tables only as a table, so an inline table there is refused."""
    text = '[[load_case]]\nid = "a"\nfixed = ["f1"]\n\n[[load_case]]\nid = "b"\n'

    edited = edit(text, "load_case", 0, value={"id": "z", "fixed": ["f9"]})

    assert edited == '[[load_case]]\nid = "z"\nfixed = ["f9"]\n\n[[load_case]]\nid = "b"\n'


def test_replacing_an_element_keeps_the_comment_and_blank_line_that_belong_to_the_next() -> None:
    """tomlkit stores the comment above ``[[load_case]]`` in the body of the element before it."""
    text = '[[load_case]]\nid = "a"\nfixed = ["f1"]\n\n# Setup for b\n[[load_case]]\nid = "b"\n'

    edited = edit(text, "load_case", 0, value={"id": "z", "fixed": ["f9"]})

    assert edited == '[[load_case]]\nid = "z"\nfixed = ["f9"]\n\n# Setup for b\n[[load_case]]\nid = "b"\n'


def test_replacing_a_table_keeps_the_comment_above_the_next_table() -> None:
    text = "[a]\nx = 1\n\n# Setup for b\n[b]\ny = 2\n"

    assert edit(text, "a", value={"z": 3}) == "[a]\nz = 3\n\n# Setup for b\n[b]\ny = 2\n"


@pytest.mark.parametrize(
    ("text", "keys"),
    [('a = "x"\n', ("a", 0)), ("a = 3\n", ("a", 0)), ("a = [1]\n", ("a", "k")), ("[t]\nk = 1\n", ("t", 0))],
    ids=["string-by-index", "int-by-index", "array-by-key", "table-by-index"],
)
def test_a_step_of_the_wrong_kind_is_save_invalid_even_when_the_value_matches(
    text: str, keys: tuple[str | int, ...]
) -> None:
    """``"x"[0]`` is ``"x"`` in Python: the path is checked before the edit is called a no-op."""
    held = {("a", 0): "x", ("a", "k"): 1, ("t", 0): 1}.get(keys, 3)
    refusal = set_key("part.toml", text, list(keys), held)

    assert isinstance(refusal, Finding)
    assert (refusal.code, refusal.path) == ("save.invalid", "part.toml")


def test_an_edit_whose_text_does_not_parse_again_is_save_invalid() -> None:
    """A value whose indent holds a newline is valid as a member of a table with a header, and broken inline."""
    member = tomlkit.item(2)
    member.trivia.indent = "\n"

    refusal = set_key("part.toml", "a = 1\n", ["a"], {"x": member})

    assert isinstance(refusal, Finding)
    assert (refusal.code, refusal.path) == ("save.invalid", "part.toml")
    assert "isn't valid TOML" in refusal.message


def nested(levels: int) -> dict[str, Any]:
    """A mapping ``levels`` deep, built without recursion."""
    value: dict[str, Any] = {}
    for _ in range(levels):
        value = {"k": value}
    return value


@pytest.mark.parametrize("levels", [100, 100_000])
def test_a_value_nested_past_the_cap_is_save_invalid_not_a_recursion_error(levels: int) -> None:
    refusal = set_key("part.toml", "a = 1\n", ["a"], nested(levels))

    assert isinstance(refusal, Finding)
    assert (refusal.code, refusal.path) == ("save.invalid", "part.toml")
    assert "deeper than 64 levels" in refusal.message


def test_a_value_that_holds_itself_is_save_invalid() -> None:
    loop: dict[str, Any] = {}
    loop["k"] = loop

    assert isinstance(set_key("part.toml", "a = 1\n", ["a"], loop), Finding)


def test_a_value_at_the_cap_is_written() -> None:
    assert isinstance(edit("a = 1\n", "a", value=nested(62)), str)


def test_a_path_and_a_value_that_together_pass_the_cap_are_refused() -> None:
    refusal = set_key("part.toml", "a = 1\n", ["a", *["k"] * 40], nested(30))

    assert isinstance(refusal, Finding)
    assert refusal.code == "save.invalid"
