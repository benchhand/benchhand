# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Each value the record or the config takes, that a build output holds to a fixed length, is refused where the
file loads, and not at build (bead ``bhn-lryp0``, ``bhn-dgnlw``, ``bhn-t79h8``, ``bhn-6xr6s``, ``bhn-vj7aq``;
``docs/phases/limits-audit.md``). Every case edits a copy of the lamp-fdm fixture and runs the ``schema`` save check,
the check a save, ``record.edit`` and the record's load all judge a file by, at the limit, where it passes, and one
past it, where it fails and names the field."""

from __future__ import annotations

import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult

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


def _input_name(root: Path, size: int) -> None:
    edit(root, PART, "[hints.fdm]\n", f'[inputs]\np{"q" * (size - 1)} = "font"\n\n[hints.fdm]\n')


CASES: dict[str, tuple[Edit, int, str]] = {
    # name: (edit, the limit, the pointer prefix the finding is at)
    "subassembly id": (_rename(ASSEMBLY, "[subassembly.base_sub]", "[subassembly.{}]"), 64, "/subassembly"),
    "occurrence id": (_rename(ASSEMBLY, "[occurrence.base]", "[occurrence.{}]"), 64, "/occurrence"),
    "joint id": (_rename(ASSEMBLY, "[joint.j-003]", "[joint.{}]"), 64, "/joint"),
    "subassembly title": (_title, 200, "/subassembly/base_sub/title"),
    "material id of a part": (_rename(PART, 'material = "petg"', 'material = "{}"'), 128, "/material"),
    "material id of materials.toml": (_material_key, 128, ""),
    "parameter count": (_extra_parameters, 1000, "/parameters"),
    "parameter vector": (_parameter_vector, 1000, "/parameters/pivot_origin"),
    "parameter name": (_parameter_name, 128, "/parameters"),
    "input count": (_inputs, 64, "/inputs"),
    "input name": (_input_name, 128, "/inputs"),
}


def _schema(tmp_path: Path, name: str, size: int) -> CheckResult:
    root = orderable_lamp(tmp_path)
    CASES[name][0](root, size)
    return save_checks(root)["schema"]


@pytest.mark.parametrize("name", CASES)
def test_a_value_at_the_limit_passes_the_schema_check(tmp_path: Path, name: str) -> None:
    _, limit, _ = CASES[name]

    result = _schema(tmp_path, name, limit)

    assert (result.status.value, result.reason) == ("pass", None)


@pytest.mark.parametrize("name", CASES)
def test_a_value_one_past_the_limit_fails_the_schema_check_at_its_field(tmp_path: Path, name: str) -> None:
    _, limit, pointer = CASES[name]

    result = _schema(tmp_path, name, limit + 1)

    assert (result.status.value, result.reason) == ("fail", "record.schema")
    found = (result.report or {})["findings"]
    assert found, "a refusal with no finding"
    assert all(each["pointer"].startswith(pointer) for each in found)
    assert all(each["message"].endswith(("/maxLength)", "/maxItems)", "/maxProperties)")) for each in found)


@pytest.mark.parametrize(("size", "outcome"), [(64, "pass"), (65, "fail")])
def test_a_machine_id_of_64_characters_passes_and_one_of_65_is_refused_where_the_config_loads(
    tmp_path: Path, size: int, outcome: str
) -> None:
    """``benchhand.toml`` ``[machines]`` names the machine a process uses; a print plate is named by it, and a plate's
    name holds a machine id of 64. The refusal is the config's, with its line and the limit."""
    root = orderable_lamp(tmp_path)
    edit(root, "benchhand.toml", 'fdm = "h2d"', f'fdm = "{_ident(size)}"')

    result = save_checks(root)["schema"]

    assert result.status.value == outcome
    if outcome == "fail":
        assert result.reason == "settings.invalid_value"
        [refused] = (result.report or {})["findings"]
        assert refused["pointer"] == "/machines/fdm"
        assert refused["message"].endswith("machines.fdm must be at most this many characters long: 64")
