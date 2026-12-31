# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The test-only ``cad-app`` provider against spec 010's conformance kit, with a stand-in ``freecadcmd`` (spec 015,
FR-056, FR-068).

``task provider-conformance -- --manifest providers/freecad/tests/cad_app/freecad-test.toml`` runs the same kit,
and finds ``freecadcmd`` on ``PATH`` as this test puts it there.

The listed-artifact case runs through the kit, which offers the ``artifacts`` feature and checks that the call
wrote nothing outside ``outDir`` and nothing there it didn't list, and then hands the provider's answer to the
host's own verification, ``calls.outcome_of``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.providers.calls import outcome_of
from benchhand_core.providers.connection import HookRequest
from benchhand_provider.conformance import Timers, load_manifest
from benchhand_provider.conformance.cases import CASES, Kit
from benchhand_provider.conformance.session import provider_environment
from freecad_stand_in import TEST_MANIFEST, WAIT, assert_gone, make_stand_in
from provider_conformance.cli import run_provider
from wait_support import wait_until

# The kit's own cases, with short cancel and exit timers. The shutdown timer stays the kit's default, the 5 s the
# host gives a provider: the runner ends a job with SIGTERM, a 2 s grace (job_guard.GRACE_SECONDS) and then SIGKILL,
# so a stop that hits the grace takes longer than the 2 s this once had, and a loaded CI shard's stall in the
# job's stop or its scratch folder's removal did too (bhn-xiurn). The timer is a deadline: a run that passes
# doesn't wait for it.
FAST_TIMERS = Timers(cancel_grace=1.0, exit=2.0)


@pytest.fixture
def stand_in_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    stand_in = make_stand_in(tmp_path / "freecad")
    monkeypatch.setenv("PATH", f"{stand_in.freecadcmd.parent}:{os.environ['PATH']}")
    monkeypatch.delenv("FREECADCMD", raising=False)
    return stand_in.freecadcmd


def kit_over(freecadcmd: Path, folder: Path, inputs: dict[str, Any]) -> Kit:
    """The kit over the test manifest, run under the stand-in ``freecadcmd``, with its scratch in ``folder``."""
    manifest = load_manifest(TEST_MANIFEST)
    kit = Kit(
        command=[str(freecadcmd), *manifest["command"][1:]],
        scratch=folder.resolve(),
        env=provider_environment([]),
        manifest=manifest,
        inputs=inputs,
    )
    kit.scratch.mkdir()
    return kit


@pytest.mark.usefixtures("stand_in_on_path")
@pytest.mark.parametrize("case", [each.name for each in CASES])
def test_provider_conformance_passes_against_the_test_manifest(case: str) -> None:
    """One kit case per test, each starting its own providers: the whole kit in one test took 40 s on an idle host
    and over the 120 s test timeout under load, so it failed in some orders and not others. The slowest case takes
    about 8 s idle. A PR must catch a case the job runner fails: this is the only run of the kit against spec 015's
    job runner."""
    name, status, report = run_provider(TEST_MANIFEST, FAST_TIMERS, [case])

    assert name == "freecad-test"
    assert status == 0, report
    assert "1 passed, 0 failed, 0 incomplete, 0 not applicable" in report


def test_result_with_listed_artifact_passes_host_verification(stand_in_on_path: Path, tmp_path: Path) -> None:
    """The job writes ``drawing.pdf`` in ``outDir`` and lists it; its spec and result live in the call's scratch
    folder, which is gone when the call is answered, so ``outDir`` holds only the listed file (FR-068)."""
    kit = kit_over(stand_in_on_path, tmp_path / "kit", {"cad-app/drawing": {"call": {"mode": "artifact"}}})
    with kit.ready() as (session, _):
        params = kit.hook_params(session, "cad-app/drawing")
        reply = kit.checked_call(session, "cad-app/drawing", params)
        result = reply.message["result"]
        out_dir = Path(params["outDir"])
        scratch = Path(result["output"]["scratch"])
        listed = sorted(path.name for path in out_dir.iterdir())
        scratch_left = scratch.exists()

    outcome = outcome_of(result, HookRequest("cad-app", "drawing", dict(params)))

    assert outcome.coverage == "pass", outcome.reason
    assert [(each.name, each.data) for each in outcome.artifacts] == [
        ("drawing.pdf", b"%PDF-1.7 a test drawing\n")
    ]
    assert listed == ["drawing.pdf"]
    assert not scratch.is_relative_to(out_dir)
    assert result["output"]["cwd"] == str(scratch)
    assert scratch_left is False


@pytest.mark.parametrize("ending", ["end of input", "exit"])
def test_the_host_going_away_mid_job_ends_the_job_and_leaves_no_scratch_folder(
    stand_in_on_path: Path, tmp_path: Path, ending: str
) -> None:
    """The kit's ``crash`` and ``exit-in-flight`` cases, with the job surely started: the provider exits within the
    exit timer, its job is gone, and nothing of the call's scratch folder is left in its ``TMPDIR``, which the
    kit's write check sees when the session ends (FR-047, FR-068; spec 010 FR-022)."""
    kit = kit_over(stand_in_on_path, tmp_path / "kit", {"cad-app/drawing": {"slow": {"mode": "slow"}}})
    with kit.ready() as (session, _):
        params = kit.hook_params(session, "cad-app/drawing", "slow")
        session.request("cad-app/drawing", params)
        note = Path(params["outDir"]) / "pid.txt"
        wait_until(note.exists, WAIT, what="the job to start")
        if ending == "exit":
            session.notify("exit")
        else:
            session.close_stdin()
        session.drain_to_eof(kit.timers.exit, f"{ending} with a job running")
        left = sorted(path.name for path in session.tmp_dir.iterdir())

    assert left == []
    assert_gone([int(note.read_text())])
