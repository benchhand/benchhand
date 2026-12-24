# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The planned core outputs and ``outputs_present`` over a build tree (design-v8.7 §2 Required outputs, §14 M3.2).
Ports the made-part cases of flow/test_record_reconcile.py: every output present is complete, a missing one is not."""

from __future__ import annotations

import hashlib
import io
import os
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_core.checks import outputs as outputs_module
from benchhand_core.checks.outputs import PlannedOutput, core_outputs, outputs_present
from checks_support import lamp_parts

LAMP_ROLES = [
    "step/LMP-0001.step",
    "step/LMP-0004.step",
    "step/product.step",
    "viewer/index.html",
    "viewer/product.glb",
    "report/report.json",
    "report/index.html",
    "report/report.pdf",
    "report/bom.csv",
    "env/lock.txt",
    "print/hints.json",
]


def tree(root: Path, plan: tuple[PlannedOutput, ...]) -> Path:
    for output in plan:
        target = root / output.role
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(f"bytes of {output.role}".encode())
    return root


def test_the_plan_holds_a_step_per_made_part_and_the_products_files() -> None:
    plan = core_outputs(lamp_parts())
    assert [output.role for output in plan] == LAMP_ROLES
    assert [(output.role, output.subject) for output in plan[:3]] == [
        ("step/LMP-0001.step", "LMP-0001"),
        ("step/LMP-0004.step", "LMP-0004"),
        ("step/product.step", "project"),
    ]


def test_a_build_with_every_planned_output_passes_and_records_each_sha256_and_size(tmp_path: Path) -> None:
    plan = core_outputs(lamp_parts())
    checked = outputs_present(plan, tree(tmp_path, plan))
    assert (
        checked.milestone.value,
        checked.check,
        checked.subject,
        checked.status.value,
        checked.reason,
    ) == (
        "release",
        "outputs_present",
        "project",
        "pass",
        None,
    )
    assert checked.report is not None
    first = checked.report["outputs"][0]
    assert first == {
        "role": "step/LMP-0001.step",
        "subject": "LMP-0001",
        "sha256": "e391d634d7ad01f9f8a3c8f47d679caeafb9bef230106665a8de371a3425554e",
        "size": 27,
    }


def test_a_build_whose_step_for_one_part_is_removed_fails_outputs_present_with_output_missing(
    tmp_path: Path,
) -> None:
    plan = core_outputs(lamp_parts())
    root = tree(tmp_path, plan)
    (root / "step" / "LMP-0004.step").unlink()
    checked = outputs_present(plan, root)
    assert (checked.check, checked.subject, checked.status.value, checked.reason) == (
        "outputs_present",
        "project",
        "fail",
        "output.missing",
    )
    assert checked.report == {"missing": ["step/LMP-0004.step"]}


def around_open(
    monkeypatch: pytest.MonkeyPatch, role: Path, before: Callable[[], None], after: Callable[[], None]
) -> None:
    """Runs ``before`` just before the check opens ``role`` and ``after`` just after, whichever open it calls: by
    its path, or by its name in its folder's descriptor, as the contained read opens it."""
    real = {"os": os.open, "io": io.open}

    def at_role(path: Any, kwargs: dict[str, Any]) -> bool:
        if isinstance(path, int):
            return False
        return Path(path) == role or (kwargs.get("dir_fd") is not None and path == role.name)

    def hooked(kind: str) -> Callable[..., Any]:
        def call(path: Any, *args: Any, **kwargs: Any) -> Any:
            if not at_role(path, kwargs):
                return real[kind](path, *args, **kwargs)
            before()
            try:
                return real[kind](path, *args, **kwargs)
            finally:
                after()

        return call

    monkeypatch.setattr(os, "open", hooked("os"))
    monkeypatch.setattr(io, "open", hooked("io"))


def test_a_folder_in_place_of_a_file_is_not_bytes(tmp_path: Path) -> None:
    plan = core_outputs(lamp_parts())
    root = tree(tmp_path, plan)
    (root / "env" / "lock.txt").unlink()
    (root / "env" / "lock.txt").mkdir()
    checked = outputs_present(plan, root)
    assert checked.reason == "output.missing"
    assert checked.report == {"missing": ["env/lock.txt"]}


def test_an_empty_file_is_not_bytes_though_bytes_replace_it_once_the_check_has_it_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = (PlannedOutput("report/report.pdf", "project"),)
    root = tree(tmp_path, plan)
    role = root / "report" / "report.pdf"
    role.write_bytes(b"")
    replacement = root / "report" / "report.pdf.new"
    replacement.write_bytes(b"a report written after the check opened the empty one")
    around_open(monkeypatch, role, lambda: None, lambda: os.replace(replacement, role))
    checked = outputs_present(plan, root)
    assert checked.report == {"missing": ["report/report.pdf"]}
    assert role.stat().st_size > 0


def test_a_role_replaced_after_the_check_opens_it_records_the_sha256_and_size_of_the_bytes_it_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = (PlannedOutput("env/lock.txt", "project"),)
    root = tree(tmp_path, plan)
    role = root / "env" / "lock.txt"
    read = role.read_bytes()
    replacement = root / "env" / "lock.txt.new"
    replacement.write_bytes(b"a longer replacement of the lock, swapped in atomically")

    def replaced(call: Any) -> Any:
        def once(*args: Any, **kwargs: Any) -> Any:
            if replacement.exists():
                os.replace(replacement, role)
            return call(*args, **kwargs)

        return once

    # The check has the file open when it first hashes, so the swap lands between the open and the measurement.
    swapping = SimpleNamespace(sha256=replaced(hashlib.sha256), file_digest=replaced(hashlib.file_digest))
    monkeypatch.setattr(outputs_module, "hashlib", swapping)
    checked = outputs_present(plan, root)
    assert checked.report == {
        "outputs": [
            {
                "role": "env/lock.txt",
                "subject": "project",
                "sha256": hashlib.sha256(read).hexdigest(),
                "size": len(read),
            }
        ]
    }
    assert role.read_bytes() != read


def test_a_fifo_swapped_in_after_the_role_was_a_file_is_not_bytes_though_a_file_is_back_once_it_is_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = (PlannedOutput("env/lock.txt", "project"),)
    root = tree(tmp_path, plan)
    role = root / "env" / "lock.txt"
    replacement = root / "env" / "lock.txt.new"
    writer: list[int] = []
    real_open = os.open

    def to_fifo() -> None:
        # A writer holds the FIFO while the check opens it, so an open that blocks returns rather than hangs.
        role.unlink()
        os.mkfifo(role)
        writer.append(real_open(role, os.O_RDWR | os.O_NONBLOCK))
        os.write(writer[0], b"bytes through the fifo")

    def back_to_a_file() -> None:
        os.close(writer[0])
        replacement.write_bytes(b"a lock file put back after the open")
        os.replace(replacement, role)

    around_open(monkeypatch, role, to_fifo, back_to_a_file)
    checked = outputs_present(plan, root)
    assert checked.report == {"missing": ["env/lock.txt"]}
    assert role.is_file()
