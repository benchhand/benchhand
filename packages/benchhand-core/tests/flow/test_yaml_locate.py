# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How the YAML locator reads a file that gives a mapping key twice (bhn-tw6t2, mutmut "no tests").

`unique_keys_data` builds the data of a composed file without any value of a repeated key, refusing a key that is not
text with its line; `YamlLocator.readings` then gives one document per repeated value, so a checker reads every
way the file can be taken. Each case composes real YAML text through `compose`, as the flow loader does.
"""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_core.gateflow.locate import Location, YamlLocator, compose, unique_keys_data
from benchhand_core.record.formats import FormatError


def read(text: str) -> tuple[Any, YamlLocator]:
    """The data of `text` without its repeated keys, and the locator of its nodes."""
    root = compose(text)
    return unique_keys_data(root), YamlLocator(text, root)


def readings_of(text: str) -> list[Any]:
    data, locator = read(text)
    return locator.readings(data)


def test_a_key_that_is_not_text_is_refused_with_its_line() -> None:
    root = compose("name: ok\nother: fine\n3: not text\n")

    with pytest.raises(FormatError, match=r"line 3\b"):
        unique_keys_data(root)


@pytest.mark.parametrize("key", ["true", "1.5", "null", "[a, b]"])
def test_every_kind_of_key_that_is_not_text_is_refused(key: str) -> None:
    root = compose(f"first: 1\n? {key}\n: value\n")

    with pytest.raises(FormatError, match=r"line 2\b"):
        unique_keys_data(root)


def test_a_key_that_is_not_text_in_a_nested_mapping_is_refused_with_its_own_line() -> None:
    root = compose("outer:\n  inner:\n    7: seven\n")

    with pytest.raises(FormatError, match=r"line 3\b"):
        unique_keys_data(root)


def test_an_empty_document_has_no_data() -> None:
    assert unique_keys_data(compose("")) is None
    assert unique_keys_data(None) is None


def test_a_mapping_without_repeats_reads_whole() -> None:
    data, _ = read("a: 1\nb:\n  - x\n  - y: 2\n")

    assert data == {"a": 1, "b": ["x", {"y": 2}]}


def test_a_repeated_key_leaves_every_one_of_its_values_out_of_the_main_reading() -> None:
    data, _ = read("a: 1\nb: 2\na: 3\nc: 4\n")

    assert data == {"b": 2, "c": 4}


def test_a_key_given_three_times_is_left_out_whole_and_the_others_stay() -> None:
    data, _ = read("a: 1\na: 2\na: 3\nb: 4\n")

    assert data == {"b": 4}


def test_a_repeated_key_in_a_nested_mapping_or_a_list_item_leaves_out_only_that_key() -> None:
    data, _ = read("outer:\n  keep: 1\n  drop: 2\n  drop: 3\nitems:\n  - x: 1\n    x: 2\n    y: 3\n")

    assert data == {"outer": {"keep": 1}, "items": [{"y": 3}]}


def test_a_merge_key_is_flattened_before_repeats_are_counted() -> None:
    data, _ = read("base: &base\n  x: 1\nuse:\n  <<: *base\n  y: 2\n")

    assert data["use"] == {"x": 1, "y": 2}


def test_the_same_key_in_two_different_mappings_is_not_a_repeat() -> None:
    data, locator = read("one:\n  a: 1\ntwo:\n  a: 2\n")

    assert data == {"one": {"a": 1}, "two": {"a": 2}}
    assert locator.duplicates == ()
    assert locator.readings(data) == []


def test_a_file_with_no_repeated_key_has_no_extra_reading() -> None:
    assert readings_of("a: 1\nb: 2\n") == []


def test_a_repeated_key_gives_one_reading_per_value_in_file_order() -> None:
    assert readings_of("a: 1\nb: 2\na: 3\n") == [{"b": 2, "a": 1}, {"b": 2, "a": 3}]


def test_readings_do_not_change_the_main_reading() -> None:
    data, locator = read("a: 1\nb: 2\na: 3\n")

    locator.readings(data)

    assert data == {"b": 2}


def test_a_key_with_fewer_values_keeps_its_last_in_the_later_readings() -> None:
    found = readings_of("a: 1\na: 2\na: 3\nb: 10\nb: 20\n")

    assert found == [{"a": 1, "b": 10}, {"a": 2, "b": 20}, {"a": 3, "b": 20}]


@pytest.mark.xfail(
    strict=True,
    reason="bhn-tw6t2 finding: a repeated key inside a repeated key is set into the other value's reading "
    "(the second `a` reads {z: 7, x: 2}, a document the file can't be read as); the fix is the lead's",
)
def test_a_repeat_inside_a_repeated_value_stays_in_its_own_reading() -> None:
    found = readings_of("a:\n  x: 1\n  x: 2\n  y: 5\na:\n  z: 7\n")

    assert found == [{"a": {"y": 5, "x": 1}}, {"a": {"z": 7}}]


def test_a_repeat_inside_a_list_item_is_set_into_the_item() -> None:
    found = readings_of("items:\n  - x: 1\n    x: 2\n    y: 3\n")

    assert found == [{"items": [{"y": 3, "x": 1}]}, {"items": [{"y": 3, "x": 2}]}]


def test_a_repeat_whose_container_a_reading_replaced_is_silently_left_out_of_that_reading() -> None:
    """The second `a` is a scalar and holds no `x`: setting the first `a`'s repeated `x` into it has no place to go."""
    found = readings_of("a:\n  x: 1\n  x: 2\na: 5\n")

    assert found == [{"a": {"x": 1}}, {"a": 5}]


def test_a_repeat_whose_list_item_is_gone_from_a_reading_is_silently_left_out() -> None:
    found = readings_of("a:\n  - x: 1\n    x: 2\na: []\n")

    assert found == [{"a": [{"x": 1}]}, {"a": []}]


def test_the_duplicates_name_each_repeat_with_its_pointer_and_place_in_file_order() -> None:
    _, locator = read("a: 1\nouter:\n  b: 1\n  b: 2\na: 2\n")

    assert [(found.pointer, found.location) for found in locator.duplicates] == [
        ("/outer/b", Location(4, 3)),
        ("/a", Location(5, 1)),
    ]


def test_a_duplicate_pointer_escapes_slash_and_tilde() -> None:
    _, locator = read("'a/b~c': 1\n'a/b~c': 2\n")

    assert [found.pointer for found in locator.duplicates] == ["/a~1b~0c"]
