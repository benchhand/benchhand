# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build refuses a part whose source files pass the budget before any kernel is asked (bead bhn-unu8x).

A saved ``lamp-fdm`` is built by the real ``build_version`` with the in-process kernel of ``test_build_job``, whose
``asked`` records each stage it is sent. The budget's defaults are the registry's, so each test lowers them. The
plan's own cases are in ``test_part_source_budget``."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_core.kernel.source_budget import SourceBudget
from project.save_support import World, saved, world

from kernel.test_build_job import LAMP_PARTS, FakeKernel, _built

PART = "LMP-0004"


def _lib_of(project: World) -> list[Path]:
    """The files below ``lib/``, which every part's request lists."""
    return [each for each in (project.folder / "lib").rglob("*") if each.is_file()]


def _lamp_with_lib_files(tmp_path: Path, count: int, size: int) -> tuple[World, str]:
    project = world(tmp_path, lamp=True)
    for index in range(count):
        extra = project.folder / "lib" / "extra" / f"{index}.dat"
        extra.parent.mkdir(parents=True, exist_ok=True)
        extra.write_bytes(b"x" * size)
    return project, saved(project.save("the lamp, a lib/ of many files")).version


@pytest.mark.parametrize(
    ("budget", "message"),
    [
        (
            SourceBudget(max_files=2, max_bytes=1 << 30),
            "{pn} has {files:,} source files, over the 2 that kernel.source_max_files allows one part, "
            "so it isn't sent",
        ),
        (
            SourceBudget(max_files=1 << 20, max_bytes=1000),
            "{pn}'s source files are {total:,} bytes, over the 1,000 that kernel.source_max_bytes allows "
            "one part, so it isn't sent",
        ),
    ],
    ids=["files", "bytes"],
)
def test_a_part_over_the_source_budget_is_a_failed_row_and_no_kernel_is_asked_for_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, budget: SourceBudget, message: str
) -> None:
    """Five files of 400 bytes below ``lib/`` are in each part's request, beside the part's own model."""
    project, version = _lamp_with_lib_files(tmp_path, 5, 400)
    monkeypatch.setattr(SourceBudget, "default", classmethod(lambda _cls: budget))
    kernel = FakeKernel()

    done = _built(project, version, kernel)

    lib = _lib_of(project)
    own = {
        pn: [each for each in (project.folder / "parts" / pn).rglob("*") if each.is_file()]
        for pn in LAMP_PARTS
    }
    refusals = sorted(
        (each.subject, each.severity.value, each.path, each.message)
        for each in done.errors
        if each.code == "build.sources_too_large"
    )
    assert refusals == [
        (
            pn,
            "error",
            "kernel",  # the build files a refused part under its kernel stage
            f"{pn}: "
            + message.format(
                pn=pn,
                files=len(lib) + len(own[pn]) - 1,
                total=sum(each.stat().st_size for each in lib)
                + sum(each.stat().st_size for each in own[pn] if each.name != "part.toml"),
            ),
        )
        for pn in LAMP_PARTS
    ]
    assert {row["pn"]: (row["state"], row["error"]["code"]) for row in done.rows} == {
        pn: ("failed", "build.sources_too_large") for pn in LAMP_PARTS
    }
    assert kernel.asked == []
    assert done.failed
