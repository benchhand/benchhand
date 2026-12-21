# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The test selection of a pull request (tools/ci/affected.py): what a changed file runs."""

from __future__ import annotations

import affected
import pytest


def test_a_change_to_a_layer_runs_that_layer_and_every_layer_above_it() -> None:
    full, paths, _ = affected.select(["packages/benchhand-provider/src/benchhand_provider/x.py"])

    assert not full
    assert paths == [
        "packages/benchhand-core/tests",
        "packages/benchhand-provider/tests",
        "packages/benchhand/tests",
        "tests",
        "tools/eval/tests",
    ]


def test_a_changed_test_file_runs_itself_and_a_changed_helper_runs_its_package() -> None:
    _, own, _ = affected.select(["packages/benchhand-core/tests/flow/test_a.py"])
    _, helper, _ = affected.select(["packages/benchhand-core/tests/flow/helpers.py"])

    assert "packages/benchhand-core/tests/flow/test_a.py" in own
    assert "packages/benchhand-core/tests" not in own
    assert "packages/benchhand-core/tests" in helper


def test_a_test_path_with_a_space_or_shell_character_runs_its_package_directory() -> None:
    _, paths, _ = affected.select(["packages/benchhand-core/tests/test_$(x).py"])

    assert "packages/benchhand-core/tests" in paths
    assert not any("$" in path for path in paths)


@pytest.mark.parametrize(
    "path", ["uv.lock", ".github/workflows/ci.yml", "contracts/main.tsp", "tests/conftest.py"]
)
def test_a_shared_input_runs_everything(path: str) -> None:
    full, paths, _ = affected.select(["docs/a.md", path])

    assert full
    assert paths == []


def test_a_small_selection_takes_fewer_shards_and_the_most_is_six() -> None:
    durations = {"tests/test_a.py::t": 1000.0, "packages/benchhand-core/tests/test_b.py::t": 9000.0}

    assert affected.splits_for(["tests"], durations) == 2
    assert affected.splits_for(["packages/benchhand-core/tests"], durations) == 6
    assert affected.splits_for(["docs"], durations) == 1
