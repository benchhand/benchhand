# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel limits of the call's project reach a build's request (bead bhn-04j49). ``part_stages`` is called with
no budget and no workers by the build job, which this bead leaves alone, so what it takes must be the limits in force
for the call that started the job, which the job's thread keeps (``contextvars.copy_context``)."""

from __future__ import annotations

import contextvars
import hashlib
import shutil
import threading
from pathlib import Path

from benchhand_core.config import in_force
from benchhand_core.config.limits import resolve_limits
from benchhand_core.kernel.part_plan import StagedFile, part_stages
from benchhand_core.kernel.source_budget import SourceBudget
from git_support import LAMP_FDM

TOO_LARGE = "build.sources_too_large"
FONT = "assets/fonts/base-engraving.ttf"
BIG = 1 << 30


def _staged(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A copy of the lamp as a job stages it, and the sha256 of each of its files by its path."""
    source = tmp_path / "source"
    shutil.copytree(LAMP_FDM, source)
    saved = {
        str(path.relative_to(source)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(source.rglob("*"))
        if path.is_file()
    }
    for index in range(3):  # a part with more source files than the budget the test sets
        extra = f"parts/LMP-0001/extra-{index}.txt"
        (source / extra).write_text(str(index), encoding="utf-8")
        saved[extra] = hashlib.sha256(str(index).encode()).hexdigest()
    return source, saved


def _inputs(source: Path) -> dict[str, StagedFile]:
    font = source / FONT
    return {"font": StagedFile(font, hashlib.sha256(font.read_bytes()).hexdigest())}


def _plan(tmp_path: Path, source: Path, saved: dict[str, str], budget: SourceBudget):  # noqa: ANN202
    font = source / FONT
    inputs = {"font": StagedFile(font, hashlib.sha256(font.read_bytes()).hexdigest())}
    return part_stages(source, inputs, tmp_path / "out", saved=saved, budget=budget)


def test_a_source_budget_in_force_refuses_a_part_over_it_and_none_outside_it(tmp_path: Path) -> None:
    source, saved = _staged(tmp_path)
    limits = resolve_limits([], {"kernel.source_max_files": 2})

    with in_force.in_force(limits):
        inside = part_stages(source, _inputs(source), tmp_path / "in", saved=saved, make_folders=False)
    outside = part_stages(source, _inputs(source), tmp_path / "out", saved=saved, make_folders=False)

    assert TOO_LARGE in [each.code for each in inside.findings]
    assert TOO_LARGE not in [each.code for each in outside.findings]
    assert outside.stages


def test_a_budget_given_to_part_stages_wins_over_the_one_in_force(tmp_path: Path) -> None:
    source, saved = _staged(tmp_path)
    limits = resolve_limits([], {"kernel.source_max_files": 2})

    with in_force.in_force(limits):
        found = _plan(tmp_path, source, saved, SourceBudget(max_files=BIG, max_bytes=BIG))

    assert TOO_LARGE not in [each.code for each in found.findings]


def test_the_budget_default_is_the_limits_in_force(tmp_path: Path) -> None:
    limits = resolve_limits([], {"kernel.source_max_files": 7, "kernel.source_max_bytes": 9})

    with in_force.in_force(limits):
        held = SourceBudget.default()

    assert (held.max_files, held.max_bytes) == (7, 9)
    assert SourceBudget.default() == SourceBudget(4096, 268435456)


def test_the_workers_of_a_stage_are_kernel_build_workers_in_force(tmp_path: Path) -> None:
    source, saved = _staged(tmp_path)
    limits = resolve_limits([], {"kernel.build_workers": 3})

    with in_force.in_force(limits):
        inside = part_stages(source, _inputs(source), tmp_path / "in", saved=saved, make_folders=False)
    outside = part_stages(source, _inputs(source), tmp_path / "out", saved=saved, make_folders=False)
    explicit = part_stages(
        source, _inputs(source), tmp_path / "x", saved=saved, make_folders=False, workers=2
    )

    assert {stage.workers for stage in inside.stages.values()} == {3}
    assert {stage.workers for stage in outside.stages.values()} == {4}
    assert {stage.workers for stage in explicit.stages.values()} == {2}


def test_a_thread_started_from_the_calls_context_keeps_its_limits(tmp_path: Path) -> None:
    """A build job runs on a thread that began from ``copy_context()`` in the call's body, as ``model.build`` does."""
    limits = resolve_limits([], {"kernel.source_max_files": 5})
    held: list[int] = []

    with in_force.in_force(limits):
        context = contextvars.copy_context()
    thread = threading.Thread(target=lambda: held.append(context.run(SourceBudget.default).max_files))
    thread.start()
    thread.join()

    assert held == [5]
