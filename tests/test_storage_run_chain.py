# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The storage run's `--through-chain` flag (tools/storage_run, spec 003 Phase 3 review gate, bead bhn-mol-9jv.5) on a
small synthetic record: `version.parts` through the shipped registry and chain, on the unsealed project and on each
version the storage seal publishes, each envelope judged by its structure: status, finding codes, schema validity and
what the sealed folders hold. The `version.seal` tool's cases went with the tool (design-v8.7 §14, M5.7b)."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from storage_run import chain, cli
from storage_run.cli import main, resolve_record
from storage_run.run import ChainCall, Run, Step, run
from test_storage_run import LAMP_ARM_HW, make_record

STEPS = (
    "repository",
    "setup",
    "parts-unsealed",
    "build",
    "result-1",
    "result-2",
    "seal-1",
    "parts-v1",
    "build-2",
    "seal-2",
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
        ("parts-v1", "version.parts", "ok", ()),
        ("parts-v2", "version.parts", "ok", ()),
    ]
    assert all(call.valid for call in chained.calls)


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


def call(step: str, status: str = "ok") -> ChainCall:
    return ChainCall(
        step=step, tool="version.parts", status=status, verdict=None, finding_codes=(), valid=True
    )


def test_the_cli_run_that_stops_at_the_unsealed_parts_call_exits_1_and_names_the_step(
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
