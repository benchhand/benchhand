# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The test selection of a pull request (tools/ci/affected.py): what a changed file runs."""

from __future__ import annotations

from pathlib import Path

import affected
import pytest


def test_a_change_to_a_layer_runs_that_layer_and_every_consumer_of_it() -> None:
    full, paths, _ = affected.select(["packages/benchhand-core/src/benchhand_core/x.py"])

    assert not full
    assert paths == [
        "packages/benchhand-core/tests",
        "packages/benchhand/tests",
        "providers/freecad/tests",
        "tests",
        "tools/eval/tests",
    ]


def test_a_change_to_the_sdk_runs_the_core_tests_that_exercise_it() -> None:
    _, paths, _ = affected.select(["packages/benchhand-sdk/src/benchhand_sdk/x.py"])

    assert "packages/benchhand-core/tests" in paths


def test_a_changed_or_renamed_test_runs_its_directory_never_the_file() -> None:
    _, paths, _ = affected.select(
        ["packages/benchhand/tests/test_cli_project.py", "packages/benchhand/tests/test_old_name.py"]
    )

    assert "packages/benchhand/tests" in paths
    assert not any(path.endswith(".py") for path in paths)


@pytest.mark.parametrize(
    "path",
    [
        "uv.lock",
        ".github/workflows/ci.yml",
        "contracts/main.tsp",
        "packages/benchhand-contracts/src/x.py",
        "packages/benchhand-core/tests/conftest.py",
        "tests/fixtures/flow/hybrid/flow.yaml",
        "tests/heavy-tests.txt",
        "tools/gen/x.py",
        "a-directory-nobody-listed/x.py",
    ],
)
def test_a_shared_or_unlisted_path_runs_everything(path: str) -> None:
    full, paths, _ = affected.select(["docs/a.md", path])

    assert full
    assert paths == []


def test_a_documentation_or_root_test_change_runs_only_the_tests_that_always_run() -> None:
    _, paths, _ = affected.select(["docs/a.md", "README.md", "tests/test_x.py"])

    assert paths == ["tests", "tools/eval/tests"]


def test_a_path_that_is_not_utf8_does_not_stop_the_selection(tmp_path: Path) -> None:
    changed = tmp_path / "changed"
    changed.write_bytes(b"docs/\xff.md\0uv.lock\0")

    assert affected.main(["--changed", str(changed), "--durations", str(tmp_path / "none")]) == 0


def test_a_small_selection_takes_fewer_shards_and_the_most_is_six() -> None:
    durations = {"tests/test_a.py::t": 1000.0, "packages/benchhand-core/tests/test_b.py::t": 9000.0}

    assert affected.splits_for(["tests"], durations) == 2
    assert affected.splits_for(["packages/benchhand-core/tests"], durations) == 6
    assert affected.splits_for(["docs"], durations) == 1
