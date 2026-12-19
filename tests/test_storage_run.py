# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The storage run (tools/storage_run, spec 003 quickstart scenario 11) on a small synthetic record: every step in
order, each with its expected outcome, and the stop at the first step that isn't."""

from __future__ import annotations

import json
import shutil
from importlib.resources import files
from pathlib import Path

import pytest
import yaml
from storage_run import run as storage_run
from storage_run.cli import main
from storage_run.run import STEPS, run

LAMP_ARM_HW = Path(__file__).resolve().parents[1] / "reference" / "examples" / "lamp-arm" / "hw"


@pytest.fixture(autouse=True)
def _no_outer_git(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)  # a developer's own git settings must not leak in


def make_record(tmp_path: Path) -> Path:
    """A current-version record: the product contract's first valid example and one more file."""
    record = tmp_path / "record"
    (record / "parts").mkdir(parents=True)
    text = (files("benchhand_contracts") / "examples/record/product.examples.json").read_text()
    product = json.loads(text)["cases"][0]["valid"][0]
    product.pop("storage", None)
    (record / "product.yaml").write_text(yaml.safe_dump(product, sort_keys=False), encoding="utf-8")
    (record / "parts" / "bracket.yaml").write_text("id: bracket\n", encoding="utf-8")
    return record


def test_every_step_runs_in_order_and_gives_its_expected_outcome(tmp_path: Path) -> None:
    result = run(make_record(tmp_path), tmp_path / "work", convert_record=False)
    found = {step.name: step.outcome for step in result.steps}

    assert [step.name for step in result.steps] == ["copy", *STEPS]
    assert [step.name for step in result.steps if not step.expected] == []
    assert result.stopped_at is None
    assert found["seal"].startswith("v1, ")
    assert ", 2 carried, 0 not carried, staging removed 1, " in found["seal"]
    for name in ("verify", "verify-after-edit"):
        assert found[name].startswith("status ok, verdict pass, bundles [pass, pass, pass], findings none")
        assert found[name].endswith("; storage findings none")
    assert found["edit"] == "one record file changed; its sealed snapshot unchanged: True"
    assert "0 of 1 generated binaries, 0 outside sealed/" in found["commit"]
    assert found["verify-clone"].startswith(
        "status ok, verdict not_assessed, bundles [not_assessed, pass, pass], findings version.bytes_absent"
    )
    assert found["verify-clone"].endswith("; storage findings version.bytes_absent info in - x1")
    assert found["git-status"] == "original: 0 entries; clone: 0 entries"
    assert (tmp_path / "record" / "parts" / "bracket.yaml").read_text(encoding="utf-8") == "id: bracket\n"


def test_a_seal_that_carries_one_result_instead_of_two_stops_the_run_at_the_seal(tmp_path: Path) -> None:
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(storage_run.ACTIONS, "result-2", lambda _state: (True, "not written"))
        result = run(make_record(tmp_path), tmp_path / "work", convert_record=False)

    assert [step.name for step in result.steps] == ["copy", *STEPS[: STEPS.index("seal") + 1]]
    assert result.stopped_at == "seal"
    assert ", 1 carried, " in result.steps[-1].outcome


def test_a_verify_that_does_not_pass_stops_the_run(tmp_path: Path) -> None:
    record = make_record(tmp_path)
    work = tmp_path / "work"
    original = storage_run.ACTIONS["verify"]

    def corrupt_then_verify(state: storage_run.Run) -> storage_run.Outcome:
        sealed = state.project / ".benchhand/sealed/versions/v1/record/parts/bracket.yaml"
        sealed.write_text("id: changed\n", encoding="utf-8")
        return original(state)

    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(storage_run.ACTIONS, "verify", corrupt_then_verify)
        result = run(record, work, convert_record=False)

    assert result.stopped_at == "verify"
    assert "version.file_changed" in result.steps[-1].outcome
    assert "verdict fail" in result.steps[-1].outcome


def test_a_record_whose_own_gitignore_hides_snapshot_files_fails_the_clone_verification(
    tmp_path: Path,
) -> None:
    record = make_record(tmp_path)
    (record / "drawings").mkdir()
    (record / "drawings" / "sheet.svg").write_text("<svg/>\n", encoding="utf-8")
    (record / ".gitignore").write_text("/drawings/\n", encoding="utf-8")

    result = run(record, tmp_path / "work", convert_record=False)

    assert result.stopped_at == "verify-clone"
    assert result.steps[-1].outcome.endswith(
        "; storage findings version.bytes_absent info in - x1, version.file_missing error in drawings x1"
    )


def test_a_prototype_record_without_the_convert_flag_stops_at_setup(tmp_path: Path) -> None:
    shutil.copytree(LAMP_ARM_HW, tmp_path / "hw")

    result = run(tmp_path / "hw", tmp_path / "work", convert_record=False)

    assert [step.name for step in result.steps] == ["copy", "repository", "setup"]
    assert result.steps[-1].outcome == "refused: record.version_unsupported"


def test_a_prototype_record_with_the_convert_flag_runs_every_step(tmp_path: Path) -> None:
    shutil.copytree(LAMP_ARM_HW, tmp_path / "hw")

    result = run(tmp_path / "hw", tmp_path / "work", convert_record=True)

    assert [step.name for step in result.steps] == ["convert", *STEPS]
    assert result.stopped_at is None
    assert result.steps[0].outcome.startswith("migrate ready, ")
    assert result.conversion_refused == ""


def test_the_cli_prints_each_step_and_exits_1_at_an_unexpected_outcome(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shutil.copytree(LAMP_ARM_HW, tmp_path / "hw")

    code = main(["--record-copy", str(tmp_path / "hw"), "--work", str(tmp_path / "work")])

    printed = capsys.readouterr().out.splitlines()
    assert code == 1
    assert [line.split(":")[0] for line in printed[1:4]] == ["copy", "repository", "setup"]
    assert printed[3].startswith("setup: UNEXPECTED in ")
    assert printed[4] == "stopped at setup: its outcome is not the expected one"


def test_the_cli_exits_0_when_every_step_gives_its_expected_outcome(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["--record-copy", str(make_record(tmp_path)), "--work", str(tmp_path / "work")])

    printed = capsys.readouterr().out.splitlines()
    assert code == 0
    assert len([line for line in printed if ": ok in " in line]) == 1 + len(STEPS)
    assert f"all {1 + len(STEPS)} steps gave the expected outcome" in printed
