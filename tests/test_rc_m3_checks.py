# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The rc.9 smoke's own assertions (tests/_rc_m3.py), run on crafted job directories, since a check that can't fail
gives false credit (M3.R review of PR #1411, P0): a build that drops a required file from its own list, or a reused
part whose bytes aren't those of the build it was made in, must fail them even when the build's `outputs_present`
says `pass`."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from _rc_m3 import PRODUCT_ROLES, Build, Project, check_outputs, check_reused_artifacts, expected_roles

FACTS = Project(
    made={"P-0001": "fdm", "P-0002": "cnc"},
    parts=["P-0001", "P-0002"],
    joints={},
    load_cases=[],
)
KEY = "a" * 64
ENTRY = f"part-cache/{KEY}"
PART_ROLES = (
    "step/P-0001.step",
    "print/P-0001.3mf",
    "print/P-0001.stl",
    "print/hints.json",
    "step/P-0002.step",
)
"""P-0002 is no FDM part: it has a STEP and no print files."""


def _bytes(role: str, tag: str) -> bytes:
    return f"{role} of {tag}".encode()


def _tree(folder: Path, producers: dict[str, str], tag: str) -> dict[str, bytes]:
    """The files of a build's job directory: every required role, and each file's producer."""
    files = {role: _bytes(role, tag) for role in (*PART_ROLES, *PRODUCT_ROLES)}
    for role, data in files.items():
        (folder / role).parent.mkdir(parents=True, exist_ok=True)
        (folder / role).write_bytes(data)
    assert set(producers) <= set(files)
    return files


def _build(root: Path, name: str, *, source: str = "built", producers: dict[str, str] | None = None) -> Build:
    """A build of `FACTS` whose receipt lists every required role. A reused P-0001 has the entry as the producer of
    its three files, and its outputs are A's bytes, as those of a build made from A's entry are."""
    folder = root / name
    folder.mkdir()
    given = producers or {}
    files = _tree(folder, given, "A")
    outputs = [
        {
            "role": role,
            "subject": "project" if role in (*PRODUCT_ROLES, "print/hints.json") else Path(role).stem,
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
            "producer": given.get(role, "kernel-cadquery"),
        }
        for role, data in files.items()
    ]
    parts: list[dict[str, Any]] = [
        {"pn": "P-0001", "source": source, "key": KEY, **({"entry": ENTRY} if source == "reused" else {})},
        {"pn": "P-0002", "source": "built"},
    ]
    receipt = {"parts": parts, "outputs": outputs}
    checks = json.dumps({"checks": [{"check": "outputs_present", "subject": "project", "status": "pass"}]})
    digests = {role: hashlib.sha256(data).hexdigest() for role, data in files.items()}
    return Build(name, "c" * 40, name, {}, folder, receipt, checks.encode(), digests)


def _reused(root: Path, name: str = "B") -> Build:
    covered = {"step/P-0001.step", "print/P-0001.3mf", "print/P-0001.stl"}
    return _build(root, name, source="reused", producers=dict.fromkeys(covered, ENTRY))


def _forget(build: Build, role: str) -> None:
    """The file `role` removed from the job directory and from the receipt and the digests, with the build's own
    `outputs_present` still `pass`."""
    (build.folder / role).unlink()
    build.receipt["outputs"] = [row for row in build.receipt["outputs"] if row["role"] != role]
    del build.files[role]
    assert build.results("outputs_present")["project"]["status"] == "pass"


def _swap(build: Build, role: str, data: bytes) -> None:
    """The file `role` replaced by `data`, with the receipt's digest and size and the folder's digest updated."""
    (build.folder / role).write_bytes(data)
    row = build.output(role)
    assert row is not None
    row["sha256"], row["size"] = hashlib.sha256(data).hexdigest(), len(data)
    build.files[role] = row["sha256"]


def test_a_build_that_lists_every_required_role_passes(tmp_path: Path) -> None:
    build = _build(tmp_path, "A")
    assert sorted(expected_roles(FACTS)) == sorted({*PART_ROLES, *PRODUCT_ROLES})
    check_outputs(FACTS, build)


@pytest.mark.parametrize("role", [*PRODUCT_ROLES, "print/hints.json", "print/P-0001.3mf", "step/P-0002.step"])
def test_a_build_missing_a_required_file_fails_though_its_outputs_present_passes(
    tmp_path: Path, role: str
) -> None:
    build = _build(tmp_path, "A")
    _forget(build, role)
    with pytest.raises(AssertionError, match="the receipt lists none of"):
        check_outputs(FACTS, build)


def test_a_listed_file_that_is_gone_or_changed_fails(tmp_path: Path) -> None:
    gone, changed = _build(tmp_path, "A"), _build(tmp_path, "B")
    (gone.folder / "viewer/product.glb").unlink()
    gone.files.pop("viewer/product.glb")
    with pytest.raises(AssertionError):
        check_outputs(FACTS, gone)
    (changed.folder / "viewer/product.glb").write_bytes(b"other bytes")
    with pytest.raises(AssertionError):
        check_outputs(FACTS, changed)


def test_a_reused_part_with_the_bytes_and_the_entry_of_its_first_build_passes(tmp_path: Path) -> None:
    check_reused_artifacts(_build(tmp_path, "A"), _reused(tmp_path))


@pytest.mark.parametrize("role", ["print/P-0001.3mf", "print/P-0001.stl", "step/P-0001.step"])
def test_a_reused_artifact_swapped_with_its_receipt_row_updated_fails(tmp_path: Path, role: str) -> None:
    later = _reused(tmp_path)
    _swap(later, role, b"another file, listed with its own digest and size")
    check_outputs(FACTS, later)  # the build's own files are consistent: only the comparison with A finds it
    with pytest.raises(AssertionError):
        check_reused_artifacts(_build(tmp_path, "A"), later)


def test_a_reused_artifact_missing_from_the_entry_or_naming_another_producer_fails(tmp_path: Path) -> None:
    first = _build(tmp_path, "A")
    other = _reused(tmp_path)
    next(row for row in other.receipt["outputs"] if row["role"] == "print/P-0001.3mf")["producer"] = (
        "kernel-build123d"
    )
    with pytest.raises(AssertionError):
        check_reused_artifacts(first, other)
    wrong_entry = _reused(tmp_path, "C")
    wrong_entry.receipt["parts"][0]["entry"] = f"part-cache/{'b' * 64}"
    with pytest.raises(AssertionError):
        check_reused_artifacts(first, wrong_entry)


def test_a_part_built_again_is_not_compared_with_the_first_build(tmp_path: Path) -> None:
    first, again = _build(tmp_path, "A"), _build(tmp_path, "C")
    _swap(again, "step/P-0001.step", b"a rebuilt part's own bytes")
    check_reused_artifacts(first, again)
