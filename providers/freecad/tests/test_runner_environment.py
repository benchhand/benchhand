# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job runner and the provider bind to the selected ``freecad`` environment (spec 015, FR-023, FR-033, FR-069;
bead bhn-3wrxi, PR #758 round 1).

Each test starts the test-only ``cad-app`` provider through spec 010's host, as ``test_runner_host.py`` does, in an
environment that the test selects: the folder ``BENCHHAND_FREECAD_TEST_ENVIRONMENT`` names when the provider starts.
Two environments hold a module of one name with different content, so a job that imported from the wrong one shows it.
"""

from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from benchhand_cad_app_freecad import runner
from benchhand_cad_app_freecad.runner import run_job
from benchhand_contracts.models.provider.protocol_schema import HookParamsBase
from benchhand_provider import Context, RequestCancelled
from freecad_stand_in import (
    ENVIRONMENT_VARIABLE,
    WAIT,
    World,
    host_over,
    make_environment,
    make_stand_in,
    private_state,  # noqa: F401 - an autouse fixture
)

JOB = Path(__file__).resolve().parent / "cad_app" / "cad_app_job.py"


@pytest.fixture
def worlds() -> Iterator[list[World]]:
    made: list[World] = []
    yield made
    for world in made:
        world.host.close()


def imports_under(
    root: Path, worlds: list[World], environment: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    """The output of one ``imports`` job of a provider started with ``environment`` selected."""
    monkeypatch.setenv(ENVIRONMENT_VARIABLE, str(environment))
    world = host_over(root, make_stand_in(root / "freecad"))
    worlds.append(world)
    out_dir = world.out_dir()
    outcome = world.lease().call("cad-app/drawing", world.params(out_dir, mode="imports")).result(WAIT)
    assert outcome.coverage == "pass", outcome.reason
    assert outcome.result is not None
    return outcome.result["output"]


def tree(folder: Path) -> dict[str, str]:
    """Every path under ``folder`` with a digest of its bytes, or its link target, or ``folder``."""
    found: dict[str, str] = {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            what = f"link {path.readlink()}"
        elif path.is_dir():
            what = "folder"
        else:
            what = hashlib.sha256(path.read_bytes()).hexdigest()
        found[path.relative_to(folder).as_posix()] = what
    return found


def test_the_job_imports_only_from_the_selected_environment(
    tmp_path: Path, worlds: list[World], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two environments, each with its own ``env_marker`` in ``site/`` and ``addon_marker`` in ``Mod/Marker/``: a
    provider started with one selected imports that one's modules, never the other's (FR-023)."""
    first = make_environment(tmp_path / "first-env", "first")
    second = make_environment(tmp_path / "second-env", "second")

    one = imports_under(tmp_path / "one", worlds, first, monkeypatch)
    two = imports_under(tmp_path / "two", worlds, second, monkeypatch)

    assert one["site"] == {"who": "first", "file": str(first / "site" / "env_marker.py")}
    assert one["addon"]["who"] == "first"
    assert two["site"] == {"who": "second", "file": str(second / "site" / "env_marker.py")}
    assert two["addon"]["who"] == "second"
    assert two["addon"]["file"].endswith("/data/Mod/Marker/addon_marker.py")  # through the job's own Mod link


def test_a_job_writes_no_bytecode_into_the_environment(
    tmp_path: Path, worlds: list[World], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-069: the job sets ``PYTHONDONTWRITEBYTECODE``, so importing from the shared ``site/`` and the linked
    ``Mod/`` leaves the environment byte for byte as it was."""
    environment = make_environment(tmp_path / "env", "bytes")
    before = tree(environment)

    output = imports_under(tmp_path / "world", worlds, environment, monkeypatch)

    assert output["site"]["who"] == "bytes"
    assert output["dont_write_bytecode"] is True
    assert list(environment.rglob("__pycache__")) == []
    assert tree(environment) == before


class _Cancelling:
    """A call's context that is cancelled while the runner cleans up: ``cancel()`` is called by the test."""

    def __init__(self) -> None:
        self.cancelled = False

    def wait_cancelled(self, _seconds: float) -> bool:
        return self.cancelled

    def raise_if_cancelled(self) -> None:
        if self.cancelled:
            raise RequestCancelled()


def test_a_cancel_that_comes_during_the_cleanup_still_cancels_the_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The runner stops waiting for a cancel once it has the result; the cancel that arrives while it stops the job
    and removes the scratch folder is still honoured, after the cleanup."""
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.setenv("FREECADCMD", str(make_stand_in(tmp_path / "freecad").freecadcmd))
    context = _Cancelling()
    finish = runner._JOBS.finish

    def finish_then_cancel(job: runner._Job) -> None:
        finish(job)
        context.cancelled = True

    monkeypatch.setattr(runner._JOBS, "finish", finish_then_cancel)
    params = HookParamsBase.model_validate(
        {"projectRoot": str(tmp_path), "outDir": str(tmp_path / "out"), "input": {}}
    )

    with pytest.raises(RequestCancelled):
        run_job("cad-app/drawing", JOB, params, cast(Context, context), make_environment(tmp_path / "env"))

    assert list(temp.iterdir()) == []  # the cleanup ran before the cancel was raised
