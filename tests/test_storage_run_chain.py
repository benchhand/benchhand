# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The storage run's `--through-chain` flag (tools/storage_run, spec 003 Phase 3 review gate, bead bhn-mol-9jv.5) on a
small synthetic record: `version.parts` and `version.seal` through the shipped registry and chain, the seal in the call
and as a job, each envelope judged by its structure: status, finding codes, schema validity, job and what the
sealed folders hold."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_core.middleware import StageCheckUnavailable
from storage_run import chain, cli
from storage_run.cli import main, resolve_record, summary
from storage_run.run import ChainCall, Run, Step, run
from test_storage_run import LAMP_ARM_HW, make_record

STEPS = (
    "repository",
    "setup",
    "parts-unsealed",
    "build",
    "result-1",
    "result-2",
    "seal-shipped",
    "seal-call",
    "parts-v1",
    "build-2",
    "seal-job",
    "parts-v2",
)


@pytest.fixture(autouse=True)
def _no_outer_git(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)


def record_with_a_part(tmp_path: Path) -> Path:
    record = make_record(tmp_path)
    (record / "parts" / "TST-0001").mkdir()
    (record / "parts" / "TST-0001" / "part.yaml").write_text("pn: TST-0001\n", encoding="utf-8")
    return record


@pytest.fixture(scope="module")
def chained(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Run]:
    base = tmp_path_factory.mktemp("chained")
    yield run(record_with_a_part(base), base / "work", convert_record=False, steps=chain.chain_steps())


# A whole project through the gate tools: outside the PR tier (`pytest -m gate_run`).
GATE_RUN = pytest.mark.gate_run


def calls(result: Run) -> dict[str, ChainCall]:
    return {call.step: call for call in result.calls}


@GATE_RUN
def test_every_chain_step_runs_in_order_and_gives_its_expected_outcome(chained: Run) -> None:
    assert [step.name for step in chained.steps] == ["copy", *STEPS]
    assert [step.name for step in chained.steps if not step.expected] == []
    assert chained.stopped_at is None


@GATE_RUN
def test_each_call_is_a_structured_envelope_that_validates_against_its_bundled_output_schema(
    chained: Run,
) -> None:
    found = [(call.step, call.tool, call.status, call.finding_codes) for call in chained.calls]

    assert found == [
        ("parts-unsealed", "version.parts", "error", ("version.not_sealed",)),
        ("seal-shipped", "version.seal", "refused", ("chain.policy.stage_unknown",)),
        ("seal-call", "version.seal", "ok", ()),
        ("parts-v1", "version.parts", "ok", ()),
        ("seal-job-start", "version.seal", "pending", ()),
        ("seal-job-result", "version.seal", "ok", ()),
        ("parts-v2", "version.parts", "ok", ()),
    ]
    assert all(call.valid for call in chained.calls)


@GATE_RUN
def test_the_seal_in_the_call_has_no_job_and_the_seal_job_starts_one_that_ends_with_its_own_result(
    chained: Run,
) -> None:
    by_step = calls(chained)

    assert by_step["seal-call"].job_id is None
    assert by_step["seal-job-start"].job_id is not None
    assert by_step["seal-job-result"].job_id is None
    outcome = {step.name: step.outcome for step in chained.steps}
    assert "job kind version/seal" in outcome["seal-job"]
    assert "version v2; completion entries 1" in outcome["seal-job"]


@GATE_RUN
def test_the_parts_calls_list_the_record_s_part_and_leave_the_record_and_sealed_folders_as_they_were(
    chained: Run,
) -> None:
    outcome = {step.name: step.outcome for step in chained.steps}

    for step, version in (("parts-v1", "v1"), ("parts-v2", "v2")):
        assert f"version {version}, 1 parts, record and sealed folders byte-identical: True" in outcome[step]
    folders = (chained.project / ".benchhand/sealed/versions").iterdir()
    sealed = sorted(path.name for path in folders if path.is_dir())
    assert sealed == ["v1", "v2"]


@GATE_RUN
def test_the_seal_the_shipped_stage_check_refuses_leaves_nothing_sealed(chained: Run) -> None:
    refused = next(step for step in chained.steps if step.name == "seal-shipped")

    assert refused.outcome.endswith("nothing sealed: True")
    assert "status refused" in refused.outcome


@GATE_RUN
def test_a_stage_check_that_refuses_the_stand_in_stops_the_run_at_the_seal_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Refusing:
        def check(self, context: Any, stage_gate_class: Any) -> Any:
            return StageCheckUnavailable().check(context, stage_gate_class)

    monkeypatch.setattr(chain, "AllowStageCheck", Refusing)

    record = record_with_a_part(tmp_path)

    result = run(record, tmp_path / "work", convert_record=False, steps=chain.chain_steps())

    assert result.stopped_at == "seal-call"
    assert [(call.step, call.status) for call in result.calls][-1] == ("seal-call", "refused")


def test_a_project_folder_with_a_prototype_hw_is_read_as_that_record_and_converted_with_the_flag(
    tmp_path: Path,
) -> None:
    shutil.copytree(LAMP_ARM_HW, tmp_path / "record" / "hw")

    assert resolve_record(tmp_path / "record", through_chain=True, convert=False) == (
        tmp_path / "record" / "hw",
        True,
    )
    assert resolve_record(tmp_path / "record", through_chain=False, convert=False) == (
        tmp_path / "record",
        False,
    )
    assert resolve_record(make_record(tmp_path), through_chain=True, convert=False)[1] is False


@GATE_RUN
def test_the_cli_prints_each_call_and_exits_0_when_every_step_gives_its_expected_outcome(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    record = record_with_a_part(tmp_path)

    code = main(["--record-copy", str(record), "--work", str(tmp_path / "work"), "--through-chain"])

    printed = capsys.readouterr().out.splitlines()
    assert code == 0
    assert f"all {1 + len(STEPS)} steps gave the expected outcome" in printed
    expected = (
        "parts-unsealed: version.parts status error, verdict None, findings version.not_sealed, valid True"
    )
    assert expected in printed
    assert any(line.startswith("seal-job-start: version.seal status pending, ") for line in printed)


def call(step: str, status: str = "ok") -> ChainCall:
    return ChainCall(
        step=step, tool="version.seal", status=status, verdict=None, finding_codes=(), valid=True
    )


STAND_IN_LINE = "stand-in stage check"


def test_the_summary_names_the_stand_in_only_when_a_call_ran_under_it() -> None:
    no_call = Run(Path("record"), Path("work"), convert=False)
    refused_run = Run(Path("record"), Path("work"), convert=False, calls=[call("seal-shipped", "refused")])
    sealed_run = Run(
        Path("record"), Path("work"), convert=False, calls=[call("seal-shipped"), call("seal-call")]
    )

    assert STAND_IN_LINE not in summary(no_call)
    assert STAND_IN_LINE not in summary(refused_run)
    assert STAND_IN_LINE in summary(sealed_run)


def test_the_cli_run_that_stops_at_the_unsealed_parts_call_reports_no_stand_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stopped = Run(
        tmp_path,
        tmp_path / "work",
        convert=False,
        steps=[Step("parts-unsealed", expected=False, outcome="unexpected", seconds=0.0)],
        calls=[call("parts-unsealed", "error")],
    )
    monkeypatch.setattr(cli, "run", lambda *args, **kwargs: stopped)

    code = main(["--record-copy", str(tmp_path), "--work", str(tmp_path / "work"), "--through-chain"])

    printed = capsys.readouterr().out
    assert code == 1
    assert "stopped at parts-unsealed" in printed
    assert STAND_IN_LINE not in printed


def test_a_refused_job_result_lookup_is_not_reported_as_a_kept_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = SimpleNamespace(job_id="job-1", kind="version/seal")
    started = SimpleNamespace(job=job, to_wire=lambda: {})

    class Service:
        def __enter__(self) -> Service:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    pending = call("seal-job-start", "pending")
    monkeypatch.setattr(chain, "JobService", lambda *args, **kwargs: Service())
    monkeypatch.setattr(chain, "_call", lambda *args, **kwargs: (started, 0.0))
    monkeypatch.setattr(chain, "_record", lambda *args, **kwargs: pending)
    monkeypatch.setattr(chain, "_ended", lambda *args: True)
    monkeypatch.setattr(chain, "job_result", lambda *args: SimpleNamespace(status="refused"))

    expected, outcome = chain.seal_job(Run(tmp_path, tmp_path / "work", convert=False))

    assert expected is False
    assert "result kept: False" in outcome
