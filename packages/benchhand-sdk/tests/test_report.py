# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The report hook (spec 016, FR-013; bead bhn-i7m): ``report(...)`` keeps a part's values for its record, bounded as
the record's contract bounds them, and ``reset()`` clears them between parts. It loads no kernel."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from typing import Any

import pytest
from benchhand_sdk.report import collected, report, reset
from hypothesis import example, given, settings
from hypothesis import strategies as st

NAME_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789_"
"""What a report name holds after its first letter."""


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    reset()
    yield
    reset()


def test_a_reported_value_is_collected_under_its_name() -> None:
    report(width=3.0)

    assert collected() == {"width": 3.0}


def test_each_kind_of_value_the_record_holds_is_kept_as_given() -> None:
    report(width=3.0, count=4, ok=True, finish="anodised", holes=[12.0, 24, 36.5], pair=(1.0, 2.0))

    assert collected() == {
        "width": 3.0,
        "count": 4,
        "ok": True,
        "finish": "anodised",
        "holes": [12.0, 24, 36.5],
        "pair": [1.0, 2.0],
    }


def test_a_later_call_replaces_a_name_and_keeps_the_others() -> None:
    report(width=3.0, depth=1.0)
    report(width=4.0)

    assert collected() == {"width": 4.0, "depth": 1.0}


def test_a_list_the_model_changes_after_reporting_it_keeps_the_reported_values() -> None:
    holes = [12.0, 24.0]
    report(holes=holes)
    holes.clear()
    holes.append(-1.0)

    assert collected() == {"holes": [12.0, 24.0]}


def test_a_list_collected_gives_is_a_copy_of_the_kept_one() -> None:
    report(holes=[12.0, 24.0])
    collected()["holes"].append(36.0)

    assert collected() == {"holes": [12.0, 24.0]}


def test_reset_forgets_every_value_and_collected_gives_a_copy() -> None:
    report(width=3.0)
    copy = collected()
    copy["extra"] = 1.0

    assert collected() == {"width": 3.0}
    reset()
    assert collected() == {}


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"Width": 1.0}, "report name 'Width' isn't a lower-case name"),
        ({"1st": 1.0}, "report name '1st' isn't a lower-case name"),
        ({"a" * 65: 1.0}, "isn't a lower-case name of at most 64 characters"),
        ({"width": float("nan")}, "report value 'width' must be a finite number"),
        ({"width": float("inf")}, "report value 'width' must be a finite number"),
        ({"width": None}, "report value 'width' must be a finite number"),
        ({"width": {"a": 1}}, "report value 'width' must be a finite number"),
        ({"width": [1.0, "two"]}, "report value 'width' must be a finite number"),
        ({"width": list(range(65))}, "report value 'width' must be a finite number"),
        ({"note": "x" * 1001}, "report value 'note' is a string of 1001 characters, over 1000"),
    ],
)
def test_a_name_or_value_the_record_cannot_hold_is_refused_and_nothing_of_the_call_is_kept(
    values: dict[str, Any], message: str
) -> None:
    report(kept=1.0)

    with pytest.raises(ValueError, match=message):
        report(ok=2.0, **values)

    assert collected() == {"kept": 1.0}


@settings(max_examples=60, deadline=None, derandomize=True, database=None)
@given(
    name=st.integers(min_value=1, max_value=128).flatmap(
        lambda size: st.text(NAME_CHARS, min_size=size - 1, max_size=size - 1).map(lambda rest: "n" + rest)
    )
)
@example(name="n" * 64)
@example(name="n" * 65)
def test_a_name_of_at_most_64_characters_is_kept_and_a_longer_one_is_refused(name: str) -> None:
    reset()

    if len(name) <= 64:
        report(**{name: 1.0})
        assert collected() == {name: 1.0}
    else:
        with pytest.raises(ValueError, match="at most 64 characters"):
            report(**{name: 1.0})
        assert collected() == {}


@pytest.mark.parametrize(
    "value",
    ["x" * 1000, [1.0] * 64],
    ids=["1000-characters", "64-numbers"],
)
def test_a_value_at_its_bound_is_kept(value: Any) -> None:
    report(at_bound=value)

    assert collected() == {"at_bound": value}


def test_a_report_of_more_than_64_names_is_refused() -> None:
    report(**{f"n{index}": 1.0 for index in range(64)})

    with pytest.raises(ValueError, match="at most 64 names"):
        report(extra=1.0)

    assert len(collected()) == 64


def test_a_report_past_102400_bytes_of_json_is_refused() -> None:
    for index in range(20):
        report(**{f"text{index}": "é" * 1000})
    before = collected()

    with pytest.raises(ValueError, match=r"would pass 102,400 bytes"):
        for index in range(20, 64):
            report(**{f"text{index}": "é" * 1000})

    assert (
        len(json.dumps(collected(), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())
        <= 102_400
    )
    assert set(before) <= set(collected())


def test_the_module_loads_no_kernel() -> None:
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, benchhand_sdk.report; print(sorted({'OCP', 'cadquery', 'build123d'} & set(sys.modules)))",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert (done.returncode, done.stdout.strip()) == (0, "[]"), done.stderr
