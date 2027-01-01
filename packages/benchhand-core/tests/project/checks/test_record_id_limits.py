# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Each value the record or the config takes, that a build output holds to a fixed length, is read as it is and
refused where it is written or used (beads ``bhn-lryp0``, ``bhn-dgnlw``, ``bhn-t79h8``, ``bhn-6xr6s``,
``bhn-vj7aq``; ``docs/phases/limits-audit.md``). Every case edits a copy of the lamp-fdm fixture and runs the
``schema`` save check at the limit, where it passes, and one past it, where it fails with ``record.over_limit``
naming the field, the limit and the size. The record still loads in both, so the project opens and ``record.edit``
can fix it."""

from __future__ import annotations

import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_core.project.checks.loaded import load_project

from .support import edit, orderable_lamp, save_checks

ASSEMBLY = "assembly.toml"
PART = "parts/LMP-0004/part.toml"
BASE_TITLE = 'title = "Base subassembly (base plate and pivot boss, its bushing)"'
POINT = "pivot_origin = [360.0, 0.0, 40.0]"
MATERIALS = "materials.toml"

Edit = Callable[[Path, int], None]
"""Edits the copy of the lamp so that the value under test is ``size`` long (characters, entries or numbers)."""


def _ident(size: int) -> str:
    """An id of ``size`` characters that starts with a letter, as every id pattern needs."""
    return "a" + "x" * (size - 1)


def _rename(relative: str, old: str, new: str) -> Edit:
    """Replace ``old`` with ``new``, whose ``{}`` is an id of ``size`` characters."""

    def apply(root: Path, size: int) -> None:
        edit(root, relative, old, new.format(_ident(size)))

    return apply


def _title(root: Path, size: int) -> None:
    edit(root, ASSEMBLY, BASE_TITLE, f'title = "{"t" * size}"')


def _material_key(root: Path, size: int) -> None:
    """Name the material of ``materials.toml`` by an id of ``size`` characters, in both of its tables."""
    edit(root, MATERIALS, "[petg]\n", f"[{_ident(size)}]\n")
    edit(root, MATERIALS, "[petg.fdm]\n", f"[{_ident(size)}.fdm]\n")


def _extra_parameters(root: Path, size: int) -> None:
    """Make ``[parameters]`` hold ``size`` entries."""
    held = len(tomllib.loads((root / PART).read_text(encoding="utf-8"))["parameters"])
    fill = "".join(f"extra_{index} = 1.0\n" for index in range(size - held))
    edit(root, PART, "[parameters]\n", "[parameters]\n" + fill)


def _parameter_vector(root: Path, size: int) -> None:
    edit(root, PART, POINT, f"pivot_origin = [{', '.join(['1.0'] * size)}]")


def _parameter_name(root: Path, size: int) -> None:
    edit(root, PART, POINT, f"p{'q' * (size - 1)} = 1.0\n{POINT}")


def _inputs(root: Path, size: int) -> None:
    """Bind ``size`` model parameters to the one input the part already names; the part starts with none."""
    fill = "".join(f'bound_{index} = "font"\n' for index in range(size))
    edit(root, PART, "[hints.fdm]\n", f"[inputs]\n{fill}\n[hints.fdm]\n")


def _machine(root: Path, size: int) -> None:
    """Select the machine of the ``fdm`` process by an id of ``size`` characters in ``benchhand.toml``."""
    edit(root, "benchhand.toml", 'fdm = "h2d"', f'fdm = "{_ident(size)}"')


def _input_name(root: Path, size: int) -> None:
    edit(root, PART, "[hints.fdm]\n", f'[inputs]\np{"q" * (size - 1)} = "font"\n\n[hints.fdm]\n')


CASES: dict[str, tuple[Edit, int, str, str, str]] = {
    # name: (edit, the limit, the pointer prefix of the finding, the field it names, the unit it counts)
    "subassembly id": (
        _rename(ASSEMBLY, "[subassembly.base_sub]", "[subassembly.{}]"),
        64,
        "/subassembly",
        "subassembly id",
        "characters",
    ),
    "occurrence id": (
        _rename(ASSEMBLY, "[occurrence.base]", "[occurrence.{}]"),
        64,
        "/occurrence",
        "occurrence id",
        "characters",
    ),
    "joint id": (_rename(ASSEMBLY, "[joint.j-003]", "[joint.{}]"), 64, "/joint", "joint id", "characters"),
    "subassembly title": (_title, 200, "/subassembly/base_sub/title", "subassembly title", "characters"),
    "material id of a part": (
        _rename(PART, 'material = "petg"', 'material = "{}"'),
        128,
        "/material",
        "material id",
        "characters",
    ),
    "material id of materials.toml": (_material_key, 128, "/", "material id", "characters"),
    "parameter count": (_extra_parameters, 1000, "/parameters", "count of parameters", "entries"),
    "parameter vector": (
        _parameter_vector,
        1000,
        "/parameters/pivot_origin",
        "vector parameter",
        "numbers",
    ),
    "parameter name": (_parameter_name, 128, "/parameters/p", "parameter name", "characters"),
    "input count": (_inputs, 64, "/inputs", "count of inputs", "entries"),
    "input name": (_input_name, 128, "/inputs/p", "input's model parameter", "characters"),
    "machine id": (_machine, 64, "/machines/fdm", "machine id", "characters"),
}


def _schema(tmp_path: Path, name: str, size: int) -> CheckResult:
    root = orderable_lamp(tmp_path)
    CASES[name][0](root, size)
    return save_checks(root)["schema"]


@pytest.mark.parametrize("name", CASES)
def test_a_value_at_the_limit_passes_the_schema_check(tmp_path: Path, name: str) -> None:
    _, limit, *_ = CASES[name]

    result = _schema(tmp_path, name, limit)

    assert (result.status.value, result.reason) == ("pass", None)


@pytest.mark.parametrize("name", CASES)
def test_a_value_one_past_the_limit_fails_the_schema_check_naming_the_field_the_limit_and_the_size(
    tmp_path: Path, name: str
) -> None:
    _, limit, prefix, field, unit = CASES[name]

    result = _schema(tmp_path, name, limit + 1)

    assert (result.status.value, result.reason) == ("fail", "record.over_limit")
    found = (result.report or {})["findings"]
    assert found, "a refusal with no finding"
    assert {each["code"] for each in found} == {"record.over_limit"}
    assert all(each["pointer"].startswith(prefix) for each in found)
    assert all(f"the {field}" in each["message"] for each in found)
    assert all(
        f"has {limit + 1} {unit}, and at most {limit} can be written" in each["message"] for each in found
    )


@pytest.mark.parametrize("name", CASES)
def test_a_value_past_the_limit_is_still_read_so_the_project_opens_and_can_be_fixed(
    tmp_path: Path, name: str
) -> None:
    """The contracts hold no bound: a record saved with a longer value than a build output holds loads whole, with no
    finding of its own at the load, so the only refusal is the check that names it (and ``record.edit`` can fix it)."""
    root = orderable_lamp(tmp_path)
    CASES[name][0](root, CASES[name][1] + 1)

    loaded = load_project(root)

    assert [each.findings for each in loaded.files() if each.findings] == []
    assert loaded.assembly.model is not None
    assert all(part.model is not None for part in loaded.parts.values())
    assert loaded.settings.model is not None


def test_a_project_of_many_long_names_gives_a_bounded_list_of_findings(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    long = "".join(f"p{index:04d}{'q' * 200} = 1.0\n" for index in range(100))
    edit(root, PART, POINT, f"{long}{POINT}")

    found = (save_checks(root)["schema"].report or {})["findings"]

    assert len(found) == 20


def test_a_key_past_256_characters_is_named_by_its_table_and_not_echoed_in_the_pointer(
    tmp_path: Path,
) -> None:
    root = orderable_lamp(tmp_path)
    edit(root, ASSEMBLY, "[joint.j-003]", f"[joint.j{'x' * 256}]")

    found = (save_checks(root)["schema"].report or {})["findings"]

    assert [(each["code"], each["pointer"]) for each in found] == [("record.over_limit", "/joint")]
    assert "has 257 characters" in found[0]["message"]
    assert "x" * 100 not in found[0]["message"]
