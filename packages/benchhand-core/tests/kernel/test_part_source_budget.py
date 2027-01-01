# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's ``sources`` are bounded by files, by bytes and by a kernel worker's frame (bead bhn-unu8x).

The plan is made from a copy of ``lamp-fdm`` with the sha256 of each of its files as ``saved``. A part over a
budget is refused alone, before anything is sent, with ``build.sources_too_large`` naming the part, its total and the
limit; a part at the budget is sent whole."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any

from benchhand_core.kernel.part_plan import PartStages, StagedFile, part_stages
from benchhand_core.kernel.source_budget import SourceBudget
from git_support import LAMP_FDM

PART = "LMP-0001"
FONT = "assets/fonts/base-engraving.ttf"
FOLDER = f"parts/{PART}"
SHA = "0" * 64
BIG = 1 << 30
FRAME = 1 << 20
"""A kernel worker's frame, 1 MiB, which no provider limit raises."""
REQUEST_BYTES = FRAME - 4096
"""What a part's request may be of it: the frame less 4,096 bytes for the op, the part number and the folder."""


def _staged(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A copy of the lamp as a job stages it, and the sha256 of each of its files by its path."""
    source = tmp_path / "source"
    shutil.copytree(LAMP_FDM, source)
    saved = {
        str(path.relative_to(source)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(source.rglob("*"))
        if path.is_file()
    }
    return source, saved


def _plan(tmp_path: Path, source: Path, saved: dict[str, str], budget: SourceBudget) -> PartStages:
    font = source / FONT
    inputs = {"font": StagedFile(font, hashlib.sha256(font.read_bytes()).hexdigest())}
    return part_stages(source, inputs, tmp_path / "out", saved=saved, budget=budget)


def _sent(stages: PartStages) -> dict[str, dict[str, Any]]:
    return {
        part.pn: part.model_dump(mode="json", by_alias=True, exclude_none=True)
        for stage in stages.stages.values()
        for part in stage.parts
    }


def _refused(stages: PartStages) -> list[tuple[str, str, str, str | None]]:
    return [(each.code, each.severity.value, each.message, each.subject) for each in stages.findings]


def _files_of(saved: dict[str, str], pn: str) -> list[str]:
    return [
        path
        for path in saved
        if path.startswith((f"parts/{pn}/", "lib/")) and path != f"parts/{pn}/part.toml"
    ]


def _add(source: Path, saved: dict[str, str], path: str, data: bytes) -> None:
    (source / path).parent.mkdir(parents=True, exist_ok=True)
    (source / path).write_bytes(data)
    saved[path] = hashlib.sha256(data).hexdigest()


def _modelled(tmp_path: Path, source: Path, saved: dict[str, str]) -> set[str]:
    """The parts the lamp sends when nothing is over a budget: those with a model."""
    return set(_sent(_plan(tmp_path / "all", source, saved, SourceBudget(max_files=BIG, max_bytes=BIG))))


def test_a_part_over_the_file_budget_is_refused_alone_and_nothing_of_it_is_sent(tmp_path: Path) -> None:
    source, saved = _staged(tmp_path)
    sent = _modelled(tmp_path, source, saved)
    limit = max(len(_files_of(saved, pn)) for pn in sent)
    for index in range(limit + 1 - len(_files_of(saved, PART))):
        _add(source, saved, f"{FOLDER}/extra/{index}.dat", b"x")
    assert len(_files_of(saved, PART)) == limit + 1

    stages = _plan(tmp_path, source, saved, SourceBudget(max_files=limit, max_bytes=BIG))

    assert _refused(stages) == [
        (
            "build.sources_too_large",
            "error",
            f"{PART} has {limit + 1:,} source files, over the {limit:,} that kernel.source_max_files allows one "
            "part, so it isn't sent",
            PART,
        )
    ]
    assert PART not in _sent(stages)
    assert set(_sent(stages)) == sent - {PART}


def test_a_part_at_the_file_budget_is_sent_whole(tmp_path: Path) -> None:
    source, saved = _staged(tmp_path)
    count = len(_files_of(saved, PART))

    stages = _plan(tmp_path, source, saved, SourceBudget(max_files=count, max_bytes=BIG))

    assert stages.findings == ()
    assert sorted(_sent(stages)[PART]["sources"]["files"]) == sorted(_files_of(saved, PART))


def test_a_part_over_the_byte_budget_is_refused_alone_and_nothing_of_it_is_sent(tmp_path: Path) -> None:
    source, saved = _staged(tmp_path)
    sent = _modelled(tmp_path, source, saved)
    _add(source, saved, f"{FOLDER}/extra/big.dat", b"x" * 100_000)
    total = sum((source / path).stat().st_size for path in _files_of(saved, PART))

    stages = _plan(tmp_path, source, saved, SourceBudget(max_files=BIG, max_bytes=total - 1))

    assert _refused(stages) == [
        (
            "build.sources_too_large",
            "error",
            f"{PART}'s source files are {total:,} bytes, over the {total - 1:,} that kernel.source_max_bytes "
            "allows one part, so it isn't sent",
            PART,
        )
    ]
    assert PART not in _sent(stages)
    assert set(_sent(stages)) == sent - {PART}


def test_a_part_at_the_byte_budget_is_sent_whole(tmp_path: Path) -> None:
    source, saved = _staged(tmp_path)
    _add(source, saved, f"{FOLDER}/extra/big.dat", b"x" * 100_000)
    total = sum((source / path).stat().st_size for path in _files_of(saved, PART))

    stages = _plan(tmp_path, source, saved, SourceBudget(max_files=BIG, max_bytes=total))

    assert stages.findings == ()
    assert PART in _sent(stages)


def test_the_files_of_lib_count_toward_each_part_s_bytes(tmp_path: Path) -> None:
    source, saved = _staged(tmp_path)
    sent = _modelled(tmp_path, source, saved)
    _add(source, saved, "lib/shade.py", b"y" * 5_000)
    only_lib = sum(
        (source / path).stat().st_size for path in _files_of(saved, PART) if path.startswith("lib/")
    )

    stages = _plan(tmp_path, source, saved, SourceBudget(max_files=BIG, max_bytes=only_lib - 1))

    assert {each.subject for each in stages.findings} == sent
    assert {each.code for each in stages.findings} == {"build.sources_too_large"}
    assert _sent(stages) == {}


def _pad(saved: dict[str, str], index: int, length: int) -> None:
    """A source file the staged tree needn't hold, whose path is ``length`` characters long."""
    stem = f"{FOLDER}/pad/{index:05d}-"
    saved[stem + "x" * (length - len(stem))] = SHA


def _request_bytes(stages: PartStages) -> int:
    return len(json.dumps(_sent(stages)[PART], separators=(",", ":")).encode("utf-8"))


def _plan_padded(tmp_path: Path, extra: int) -> tuple[PartStages, dict[str, str]]:
    """The lamp with long-pathed files added to ``PART`` until its request is ``extra`` bytes short of the worker
    frame's budget, ``extra`` of them in one last file. Few files and no bytes: only the frame can refuse it."""
    source, saved = _staged(tmp_path)
    first = _plan(tmp_path, source, saved, SourceBudget(max_files=BIG, max_bytes=BIG))
    entry = 70  # the quotes, colon and comma of an entry, and its 64-character sha256
    free = REQUEST_BYTES - _request_bytes(first) - extra
    count, rest = divmod(free, 1000 + entry)
    for index in range(count):
        _pad(saved, index, 1000)
    last = rest - entry
    assert len(f"{FOLDER}/pad/{count:05d}-") < last <= 1024, last
    _pad(saved, count, last)
    return _plan(tmp_path, source, saved, SourceBudget(max_files=BIG, max_bytes=BIG)), saved


def test_a_request_at_the_worker_frame_s_budget_is_sent(tmp_path: Path) -> None:
    stages, saved = _plan_padded(tmp_path, 0)

    assert stages.findings == ()
    assert _request_bytes(stages) == REQUEST_BYTES
    assert len(_sent(stages)[PART]["sources"]["files"]) == len(_files_of(saved, PART))


def test_a_request_a_byte_over_the_worker_frame_s_budget_is_refused_and_not_sent(tmp_path: Path) -> None:
    stages, _ = _plan_padded(tmp_path, -1)

    assert [(code, severity, subject) for code, severity, _, subject in _refused(stages)] == [
        ("build.sources_too_large", "error", PART)
    ]
    message = _refused(stages)[0][2]
    assert re.fullmatch(
        rf"{PART}'s request is {REQUEST_BYTES + 1:,} bytes, over the {REQUEST_BYTES:,} that one "
        "kernel worker frame holds, so it isn't sent",
        message,
    )
    assert PART not in _sent(stages)


def test_a_request_of_one_mebibyte_is_refused_and_not_sent(tmp_path: Path) -> None:
    """The frame's own size is past the budget, and the planner reads no provider limit to raise it."""
    stages, _ = _plan_padded(tmp_path, REQUEST_BYTES - FRAME)  # a request of FRAME bytes

    assert [(code, severity, subject) for code, severity, _, subject in _refused(stages)] == [
        ("build.sources_too_large", "error", PART)
    ]
    assert f"{PART}'s request is {FRAME:,} bytes" in _refused(stages)[0][2]
    assert PART not in _sent(stages)
