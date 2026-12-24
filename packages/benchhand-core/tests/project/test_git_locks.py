# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The hold log of ``take_lock`` and ``release_lock`` (design-v8.7 §14 M2.8, bead bhn-v5uvu): with
``BENCHHAND_HOLD_LOG`` set, a lock's release appends one line with the two monotonic readings that bound its hold;
with it unset, nothing is written."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from benchhand_core.project.git_locks import HEAD_LOCK, INDEX_LOCK, release_lock, take_lock, token

HELD = token("proj", "01JH0000000000000000000001")


def _take_and_release(git_dir: Path, name: str) -> None:
    assert take_lock(git_dir, name, HELD) is True
    assert (git_dir / name).read_bytes() == HELD
    release_lock(git_dir, name, HELD)
    assert not (git_dir / name).exists()


def test_a_released_lock_is_logged_with_the_readings_that_bound_its_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "hold.jsonl"
    monkeypatch.setenv("BENCHHAND_HOLD_LOG", str(log))
    git_dir = tmp_path / "git"
    git_dir.mkdir()

    _take_and_release(git_dir, HEAD_LOCK)
    _take_and_release(git_dir, INDEX_LOCK)

    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [(line["lock"], sorted(line)) for line in lines] == [
        (HEAD_LOCK, ["link_ns", "lock", "unlink_ns"]),
        (INDEX_LOCK, ["link_ns", "lock", "unlink_ns"]),
    ]
    assert all(isinstance(line["link_ns"], int) and line["link_ns"] < line["unlink_ns"] for line in lines)
    assert lines[0]["unlink_ns"] <= lines[1]["link_ns"]


def test_with_no_hold_log_named_nothing_is_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BENCHHAND_HOLD_LOG", raising=False)
    git_dir = tmp_path / "git"
    git_dir.mkdir()

    _take_and_release(git_dir, HEAD_LOCK)

    assert sorted(path.name for path in tmp_path.iterdir()) == ["git"]


def test_a_hold_log_that_cannot_be_written_does_not_fail_the_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BENCHHAND_HOLD_LOG", str(tmp_path / "missing-folder" / "hold.jsonl"))
    git_dir = tmp_path / "git"
    git_dir.mkdir()

    _take_and_release(git_dir, HEAD_LOCK)

    assert sorted(path.name for path in tmp_path.iterdir()) == ["git"]
