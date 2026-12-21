# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The storage run (tools/storage_run, spec 003 quickstart scenario 11) on a small synthetic record: every step in
order, each with its expected outcome, and the stop at the first step that isn't."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from storage_run import convert as convert_module
from storage_run import run as storage_run
from storage_run.cli import main
from storage_run.collection import run_collection
from storage_run.convert import convert_prototype
from storage_run.run import WorkFolderRefused, run

LAMP_ARM_HW = Path(__file__).resolve().parents[1] / "reference" / "examples" / "lamp-arm" / "hw"
ORDER = (
    "repository",
    "setup",
    "build",
    "result-1",
    "result-2",
    "seal",
    "verify",
    "edit",
    "verify-after-edit",
    "commit",
    "clone",
    "verify-clone",
    "git-status",
)
"""The steps after the first, in the order the gate needs: a verification after the edit, of the edited record."""
VERSION = ".benchhand/sealed/versions/v1"
BINARY = f"{VERSION}/build/parts/storage-run.stl"


@pytest.fixture(autouse=True)
def _no_outer_git(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)  # a developer's own git settings must not leak in


def make_record(tmp_path: Path, storage: dict[str, str] | None = None) -> Path:
    """A current-version record: the product contract's first valid example, with `storage` as its storage
    choices, and one more file."""
    record = tmp_path / "record"
    (record / "parts").mkdir(parents=True)
    text = (files("benchhand_contracts") / "examples/record/product.examples.json").read_text()
    product = json.loads(text)["cases"][0]["valid"][0]
    product.pop("storage", None)
    if storage:
        product["storage"] = storage
    (record / "product.yaml").write_text(yaml.safe_dump(product, sort_keys=False), encoding="utf-8")
    (record / "parts" / "bracket.yaml").write_text("id: bracket\n", encoding="utf-8")
    return record


def test_every_step_runs_in_order_and_gives_its_expected_outcome(tmp_path: Path) -> None:
    result = run(make_record(tmp_path), tmp_path / "work", convert_record=False)
    found = {step.name: step.outcome for step in result.steps}

    assert [step.name for step in result.steps] == ["copy", *ORDER]
    assert [step.name for step in result.steps if not step.expected] == []
    assert result.stopped_at is None
    assert found["repository"].endswith(" on main")
    assert found["seal"].startswith("v1, ")
    assert ", 2 carried, 0 not carried, staging removed 1, " in found["seal"]
    assert found["seal"].endswith("; published as staged: yes")
    for name in ("verify", "verify-after-edit"):
        assert found[name].startswith("status ok, verdict pass, bundles [pass, pass, pass], findings none")
        assert found[name].endswith("; storage findings none")
    assert found["edit"] == "one record file changed; its sealed snapshot unchanged: True"
    assert found["commit"] == (
        "committed; git tracks 12 paths under .benchhand/: 2 of 2 record snapshot files, 7 of 7 other sealed "
        "text files, 0 of 1 generated binaries under ignored, 0 outside sealed/ and the managed files"
    )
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

    assert [step.name for step in result.steps] == ["copy", *ORDER[: ORDER.index("seal") + 1]]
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


def test_a_record_whose_own_gitignore_excludes_a_folder_runs_through_leaving_it_out_of_the_seal(
    tmp_path: Path,
) -> None:
    """Option A (bhn-nsrm): a file the record's own `.gitignore` excludes isn't part of the record, so the seal
    leaves it out and every step passes, the commit tracking each snapshot file it sealed."""
    record = make_record(tmp_path)
    (record / "drawings").mkdir()
    (record / "drawings" / "sheet.svg").write_text("<svg/>\n", encoding="utf-8")
    (record / ".gitignore").write_text("/drawings/\n", encoding="utf-8")

    result = run(record, tmp_path / "work", convert_record=False)

    assert result.stopped_at is None
    commit = next(step for step in result.steps if step.name == "commit")
    assert ": 3 of 3 record snapshot files, " in commit.outcome


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_an_unreadable_record_ignored_file_is_never_hashed_and_the_run_goes_through(tmp_path: Path) -> None:
    """P2 (delta3): the staged inventory leaves the record-ignored files out before it hashes, as the seal does, so
    a file below the ignored `drawings/` that can't be read blocks neither."""
    record = make_record(tmp_path)
    (record / "drawings").mkdir()
    (record / "drawings" / "sheet.svg").write_text("<svg/>\n", encoding="utf-8")
    (record / ".gitignore").write_text("/drawings/\n", encoding="utf-8")
    original = storage_run.ACTIONS["seal"]
    locked: list[Path] = []

    def lock_the_ignored_file_then_seal(state: storage_run.Run) -> storage_run.Outcome:
        locked.append(state.project / "design/drawings/sheet.svg")
        locked[0].chmod(0)
        return original(state)

    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setitem(storage_run.ACTIONS, "seal", lock_the_ignored_file_then_seal)
            result = run(record, tmp_path / "work", convert_record=False)
    finally:
        for path in locked:
            path.chmod(0o644)

    assert locked
    assert result.stopped_at is None, result.steps[-1].outcome


def _git(folder: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)


def test_a_generated_binary_tracked_under_ignored_stops_the_run_at_the_commit(tmp_path: Path) -> None:
    original = storage_run.ACTIONS["commit"]

    def track_the_binary_then_commit(state: storage_run.Run) -> storage_run.Outcome:
        _git(state.project, "add", "-f", BINARY)
        return original(state)

    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(storage_run.ACTIONS, "commit", track_the_binary_then_commit)
        result = run(make_record(tmp_path), tmp_path / "work", convert_record=False)

    assert result.stopped_at == "commit"
    assert ", 1 of 1 generated binaries under ignored, " in result.steps[-1].outcome
    assert result.steps[-1].outcome.endswith("; 1 generated binaries tracked under ignored")


def test_a_generated_binary_in_the_clone_under_ignored_fails_the_clone_verification(tmp_path: Path) -> None:
    original = storage_run.ACTIONS["clone"]

    def clone_with_the_binary(state: storage_run.Run) -> storage_run.Outcome:
        cloned = original(state)
        (state.clone / BINARY).parent.mkdir(parents=True)
        shutil.copyfile(state.project / BINARY, state.clone / BINARY)
        return cloned

    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(storage_run.ACTIONS, "clone", clone_with_the_binary)
        result = run(make_record(tmp_path), tmp_path / "work", convert_record=False)

    assert result.stopped_at == "verify-clone"
    assert result.steps[-1].outcome.startswith("status ok, verdict pass, bundles [pass, pass, pass], ")
    assert result.steps[-1].outcome.endswith("; storage findings none")


def _rewrite(path: Path, data: bytes) -> None:
    path.unlink()
    path.write_bytes(data)


def _drop_a_record_file(root: Path) -> None:
    folder = root / VERSION
    (folder / "record/parts/bracket.yaml").unlink()
    manifest = json.loads((folder / "manifest.json").read_bytes())
    del manifest["files"]["record/parts/bracket.yaml"]
    _rewrite(folder / "manifest.json", json.dumps(manifest).encode())


def _change_a_carried_result(root: Path) -> None:
    folder = root / ".benchhand/sealed/checks/v1/storage-run-a"
    changed = json.dumps({"subject": "storage-run-a", "status": "fail"}).encode()
    _rewrite(folder / "result.json", changed)
    manifest = json.loads((folder / "manifest.json").read_bytes())
    manifest["files"]["result.json"] = hashlib.sha256(changed).hexdigest()
    _rewrite(folder / "manifest.json", json.dumps(manifest).encode())


def _rebind(root: Path, version_sha256: str, subjects: tuple[str, ...]) -> None:
    for subject in subjects:
        path = root / f".benchhand/sealed/checks/v1/{subject}/manifest.json"
        manifest = json.loads(path.read_bytes())
        manifest["version_manifest_sha256"] = version_sha256
        _rewrite(path, json.dumps(manifest).encode())


def _drop_the_carried_list(root: Path) -> None:
    """The version manifest without `carried`, each check still bound to its new digest."""
    path = root / VERSION / "manifest.json"
    manifest = json.loads(path.read_bytes())
    del manifest["carried"]
    data = json.dumps(manifest).encode()
    _rewrite(path, data)
    _rebind(root, hashlib.sha256(data).hexdigest(), ("storage-run-a", "storage-run-b"))


def _bind_a_check_to_another_digest(root: Path) -> None:
    _rebind(root, "0" * 64, ("storage-run-b",))


@pytest.mark.parametrize(
    ("damage", "difference"),
    [
        (_drop_a_record_file, "the version manifest differs from the staged inventory on 1 paths"),
        (
            _change_a_carried_result,
            "checks/storage-run-a differs from its staged result: 1 listed and 1 published",
        ),
        (_drop_the_carried_list, "the version manifest's carried list differs from the staged results"),
        (_bind_a_check_to_another_digest, "checks/storage-run-b is bound to another version manifest"),
    ],
)
def test_a_seal_that_publishes_other_than_what_was_staged_stops_the_run_at_the_seal(
    tmp_path: Path, damage: Callable[[Path], None], difference: str
) -> None:
    original = storage_run.seal

    def seal_then_damage(layout: storage_run.ProjectLayout) -> object:
        outcome = original(layout)
        damage(layout.root)
        return outcome

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(storage_run, "seal", seal_then_damage)
        result = run(make_record(tmp_path), tmp_path / "work", convert_record=False)

    assert result.stopped_at == "seal"
    assert f"; published as staged: {difference}" in result.steps[-1].outcome


def _verify_with(
    change: Callable[[storage_run.Envelope], storage_run.Envelope], call: str
) -> Callable[..., object]:
    original = storage_run._verify

    def verify(root: Path, call_id: str) -> tuple[storage_run.Envelope, float]:
        shown, seconds = original(root, call_id)
        return (change(shown) if call_id == call else shown), seconds

    return verify


def _version_bundle_passes(shown: storage_run.Envelope) -> storage_run.Envelope:
    payload = dict(shown.payload or {})
    payload["bundles"] = [{**bundle, "verdict": "pass"} for bundle in payload["bundles"]]
    return shown.model_copy(update={"payload": payload})


def _absent_finding_dropped(shown: storage_run.Envelope) -> storage_run.Envelope:
    payload = {**(shown.payload or {}), "findings": []}
    return shown.model_copy(update={"payload": payload, "findings": []})


@pytest.mark.parametrize(
    ("change", "difference"),
    [
        (
            _version_bundle_passes,
            "the envelope's bundles or their verdicts differ from the storage service's",
        ),
        (_absent_finding_dropped, "the envelope's findings differ from the storage service's"),
    ],
)
def test_a_clone_verification_whose_envelope_disagrees_with_the_storage_service_stops_the_run(
    tmp_path: Path, change: Callable[[storage_run.Envelope], storage_run.Envelope], difference: str
) -> None:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(storage_run, "_verify", _verify_with(change, "verify-clone"))
        result = run(make_record(tmp_path), tmp_path / "work", convert_record=False)

    assert result.stopped_at == "verify-clone"
    assert result.steps[-1].outcome.startswith("status ok, verdict not_assessed, ")
    assert result.steps[-1].outcome.endswith(f"; {difference}")


def make_large_record(tmp_path: Path) -> Path:
    """A record whose verification's provenance stamp is over the result bound, so the chain cuts the reply."""
    record = make_record(tmp_path)
    (record / "notes").mkdir()
    for number in range(150):
        (record / "notes" / f"note-{number:03d}.txt").write_text(f"{number}\n", encoding="utf-8")
    return record


def test_a_cut_reply_is_judged_by_its_status_and_verdict_and_the_storage_service(tmp_path: Path) -> None:
    result = run(make_large_record(tmp_path), tmp_path / "work", convert_record=False)
    found = {step.name: step.outcome for step in result.steps}

    assert result.stopped_at is None
    assert found["verify-clone"].startswith(
        "status ok, verdict not_assessed, bundles [], findings chain.provenance.stamp_saved, chain.result.over_bound"
    )
    assert found["verify-clone"].endswith("; storage findings version.bytes_absent info in - x1")


def _cut_verdict_passes(shown: storage_run.Envelope) -> storage_run.Envelope:
    assert shown.truncated is not None
    return shown.model_copy(update={"verdict": storage_run.Verdict.pass_})


def _cut_payload_shows_a_changed_file(shown: storage_run.Envelope) -> storage_run.Envelope:
    assert shown.truncated is not None
    changed = {"code": "version.file_changed", "severity": "error", "path": f"{VERSION}/manifest.json"}
    return shown.model_copy(update={"payload": {**(shown.payload or {}), "findings": [changed]}})


@pytest.mark.parametrize(
    ("change", "difference"),
    [
        (_cut_verdict_passes, "the cut envelope's status or verdict differs from the storage service's"),
        (
            _cut_payload_shows_a_changed_file,
            "the cut envelope's payload shows a finding the storage service doesn't give",
        ),
    ],
)
def test_a_cut_reply_that_disagrees_with_the_storage_service_stops_the_run(
    tmp_path: Path, change: Callable[[storage_run.Envelope], storage_run.Envelope], difference: str
) -> None:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(storage_run, "_verify", _verify_with(change, "verify-clone"))
        result = run(make_large_record(tmp_path), tmp_path / "work", convert_record=False)

    assert result.stopped_at == "verify-clone"
    assert result.steps[-1].outcome.endswith(f"; {difference}")


def test_a_staged_result_the_seal_cannot_carry_stops_the_run_at_the_result(tmp_path: Path) -> None:
    original = storage_run.write_staged_result

    def not_carried(*args: Any, **kwargs: Any) -> object:
        return dataclasses.replace(original(*args, **kwargs), carried=False)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(storage_run, "write_staged_result", not_carried)
        result = run(make_record(tmp_path), tmp_path / "work", convert_record=False)

    assert result.stopped_at == "result-1"
    assert (
        result.steps[-1].outcome
        == "staged checks/storage-run-a, carried in the database: False, findings none"
    )


def test_a_record_with_its_own_main_line_runs_every_step_on_that_branch(tmp_path: Path) -> None:
    result = run(make_record(tmp_path, {"main_line": "trunk"}), tmp_path / "work", convert_record=False)

    assert result.stopped_at is None
    assert result.steps[1].outcome.endswith(" on the record's main line")
    branch = subprocess.run(
        ["git", "-C", str(result.project), "symbolic-ref", "--short", "HEAD"], check=True, capture_output=True
    )
    assert branch.stdout.decode().strip() == "trunk"


@pytest.mark.parametrize("choice", ["lfs", "git"])
def test_a_record_under_another_storage_choice_than_ignored_stops_at_setup_and_exits_1(
    tmp_path: Path, choice: str, capsys: pytest.CaptureFixture[str]
) -> None:
    record = make_record(tmp_path, {"sealed_binaries": choice})

    code = main(["--record-copy", str(record), "--work", str(tmp_path / "work")])

    printed = capsys.readouterr().out.splitlines()
    assert code == 1
    assert printed[3].startswith("setup: UNEXPECTED in ")
    assert printed[3].endswith(
        f": storage_run checks only the ignored storage choice; the record sets {choice}"
    )
    assert printed[4] == "stopped at setup: its outcome is not the expected one"
    assert not (tmp_path / "work" / "project" / ".benchhand").exists()


def test_a_prototype_record_without_the_convert_flag_stops_at_setup(tmp_path: Path) -> None:
    shutil.copytree(LAMP_ARM_HW, tmp_path / "hw")

    result = run(tmp_path / "hw", tmp_path / "work", convert_record=False)

    assert [step.name for step in result.steps] == ["copy", "repository", "setup"]
    assert result.steps[-1].outcome == "refused: record.version_unsupported"


def test_a_prototype_record_with_the_convert_flag_runs_every_step(tmp_path: Path) -> None:
    shutil.copytree(LAMP_ARM_HW, tmp_path / "hw")

    result = run(tmp_path / "hw", tmp_path / "work", convert_record=True)

    assert [step.name for step in result.steps] == ["convert", *ORDER]
    assert result.stopped_at is None
    assert result.steps[0].outcome.startswith("migrate ready, ")
    assert result.conversion_refused == ""


def _refused_prototype(tmp_path: Path) -> Path:
    hw = tmp_path / "hw"
    shutil.copytree(LAMP_ARM_HW, hw)
    product = hw / "product.yaml"
    product.write_text(product.read_text().replace("record_version: 2\n", "record_version: 7\n", 1))
    return hw


def test_a_prototype_record_that_migrate_refuses_is_written_only_when_the_caller_opts_in(
    tmp_path: Path,
) -> None:
    hw = _refused_prototype(tmp_path)

    refused = convert_prototype(hw, tmp_path / "plain")
    written = convert_prototype(hw, tmp_path / "opted-in", write_refused=True)

    assert (refused.status.value, written.status.value) == ("refused", "refused")
    assert not (tmp_path / "plain").exists()
    assert (tmp_path / "opted-in" / "design" / "product.yaml").is_file()


def test_the_convert_flag_converts_a_record_under_a_migrate_refusal_and_says_so(tmp_path: Path) -> None:
    result = run(_refused_prototype(tmp_path), tmp_path / "work", convert_record=True)

    assert result.steps[0].name == "convert"
    assert result.steps[0].outcome.startswith("migrate refused, ")
    assert result.conversion_refused.startswith("record.version_unsupported ")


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
    assert len([line for line in printed if ": ok in " in line]) == 1 + len(ORDER)
    assert f"all {1 + len(ORDER)} steps gave the expected outcome" in printed


def _tree(root: Path) -> list[tuple[str, int]]:
    """Every path under `root`, with the modification time of each, to see that a call touched nothing."""
    return sorted((str(path), path.stat().st_mtime_ns) for path in [root, *root.rglob("*")])


@pytest.mark.parametrize("runner", [run, run_collection])
def test_a_work_folder_inside_the_record_copy_is_refused_before_anything_is_written(
    tmp_path: Path, runner: Callable[..., Any]
) -> None:
    record = make_record(tmp_path)
    before = _tree(tmp_path)

    with pytest.raises(WorkFolderRefused, match="lies inside the record copy"):
        runner(record, record / "work" / "deeper", convert_record=False)

    assert _tree(tmp_path) == before
    assert not (record / "work").exists()


def test_the_convert_step_keeps_its_scratch_copy_under_the_work_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    shutil.copytree(LAMP_ARM_HW, tmp_path / "hw")
    work = (tmp_path / "work").resolve()
    scratches: list[Path] = []
    real_migrate = convert_module.migrate

    def spy(proto: Path) -> Any:
        scratches.append(proto.resolve())
        return real_migrate(proto)

    monkeypatch.setattr(convert_module, "migrate", spy)

    result = run(tmp_path / "hw", work, convert_record=True)

    assert result.steps[0].name == "convert"
    assert len(scratches) == 1
    assert work in scratches[0].parents
    assert not scratches[0].exists()
