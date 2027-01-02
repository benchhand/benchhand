# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build refuses a record value that no build output holds before it asks any part, and names the field, the limit
and the size (beads ``bhn-lryp0``, ``bhn-t79h8``, ``bhn-6xr6s``, ``bhn-vj7aq``). The record reads the value, so the
project opens and saves: only the save's ``schema`` check and the build name it. A part's own request fields
(``bhn-dgnlw``) are refused part by part, and the others still build (``project/test_job.py``)."""

from __future__ import annotations

from pathlib import Path

import pytest
from project.save_support import saved, saving_failed_checks, world

from kernel.test_build_job import FakeKernel, _built, _refused_before_dispatch

ASSEMBLY = "assembly.toml"
BASE_TITLE = 'title = "Base subassembly (base plate and pivot boss, its bushing)"'

CASES = {
    "joint id": (ASSEMBLY, "[joint.j-003]", "[joint.j" + "x" * 64 + "]", "the joint id", "has 65 characters"),
    "subassembly title": (ASSEMBLY, BASE_TITLE, f'title = "{"t" * 201}"', "the subassembly title", "has 201"),
    "part material id": (
        "parts/LMP-0004/part.toml",
        'material = "petg"',
        f'material = "{"m" * 129}"',
        "the material id",
        "has 129 characters",
    ),
    "machine id": (
        "benchhand.toml",
        'fdm = "h2d"',
        f'fdm = "{"m" * 65}"',
        "the machine id",
        "has 65 characters",
    ),
}


@pytest.mark.parametrize("name", CASES)
def test_a_version_holding_a_value_past_what_a_build_output_holds_is_refused_before_any_part_is_asked(
    tmp_path: Path, name: str
) -> None:
    relative, old, new, field, size = CASES[name]
    project = world(tmp_path, lamp=True)
    file = project.folder / relative
    assert file.read_text().count(old) == 1
    file.write_text(file.read_text().replace(old, new))
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        version = saved(project.save("the lamp, a value past what the build holds")).version

    stopped = _refused_before_dispatch(project, version, FakeKernel())

    assert (stopped.code, stopped.path) == ("build.request_invalid", relative)
    assert field in stopped.message
    assert size in stopped.message
    assert "can be written" in stopped.message


def test_a_version_of_values_at_the_limits_builds(tmp_path: Path) -> None:
    project = world(tmp_path, lamp=True)
    assembly = project.folder / ASSEMBLY
    assembly.write_text(
        assembly.read_text()
        .replace("[joint.j-003]", "[joint.j" + "x" * 63 + "]")
        .replace(BASE_TITLE, f'title = "{"t" * 200}"')
    )
    version = saved(project.save("the lamp, values at the limits")).version

    done = _built(project, version)

    assert done.errors == ()
    assert done.rows
    assert all(row["state"] == "built" for row in done.rows)
