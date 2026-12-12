# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`benchhand record migrate`: the dry run prints the diff and writes nothing; --apply writes behind a
preimage backup; --undo BACKUP puts the files back. All of it sits behind the record-migration flag; with the
flag off the command refuses with feature.disabled."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from benchhand import flags
from benchhand.cli import cli_app as app
from benchhand.cli import main
from benchhand.cli.edge import Edge
from openfeature.provider.in_memory_provider import InMemoryFlag, InMemoryProvider
from typer.testing import CliRunner, Result

LAMP_ARM_HW = Path(__file__).resolve().parents[3] / "reference" / "examples" / "lamp-arm" / "hw"


def _tree(hw: Path) -> dict[str, bytes]:
    return {
        path.relative_to(hw).as_posix(): path.read_bytes() for path in sorted(hw.rglob("*")) if path.is_file()
    }


Invoke = Callable[..., Result]
MakeEdge = Callable[..., Edge]


@pytest.fixture
def invoke(make_edge: MakeEdge) -> Invoke:
    """Run the CLI with the record-migration flag at the variant ``record_migration``, decided by the edge
    through OpenFeature's in-memory provider."""

    def run(args: list[str], *, record_migration: str = "on") -> Result:
        flag = InMemoryFlag(record_migration, {"on": True, "off": False})
        edge = make_edge(args, provider=lambda: InMemoryProvider({flags.RECORD_MIGRATION.key: flag}))
        return CliRunner().invoke(app, args, obj=edge)

    return run


def test_record_migrate_with_a_relative_hw_path_prints_the_plan_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, invoke: Invoke
) -> None:
    """Migrate is deprecated (spec 003, FR-002): the dry run still prints the plan, and changes no byte."""
    shutil.copytree(LAMP_ARM_HW, tmp_path / "hw")
    monkeypatch.chdir(tmp_path)
    before = _tree(tmp_path)
    dry = invoke(["record", "migrate", "hw"])
    assert dry.exit_code == 0, dry.output
    assert "-record_version: 2\n+record_version: 3\n" in dry.output
    assert dry.output.endswith("ready: 10 files\n")
    assert _tree(tmp_path) == before


@pytest.mark.parametrize(
    "args",
    [["--apply", "hw"], ["--apply", "--resume", "hw"], ["--resume", "hw"], ["--undo", "backup"]],
    ids=["apply", "apply-resume", "resume", "undo"],
)
def test_every_write_form_of_record_migrate_refuses_as_deprecated_and_changes_no_byte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, invoke: Invoke, args: list[str]
) -> None:
    """--apply, --apply --resume, --resume alone and --undo each refuse with migrate.deprecated and exit 1, with
    the flag on, and leave every byte of the project as it was (spec 003, FR-002)."""
    shutil.copytree(LAMP_ARM_HW, tmp_path / "hw")
    (tmp_path / "design").mkdir()
    monkeypatch.chdir(tmp_path)
    before = _tree(tmp_path)
    refused = invoke(["record", "migrate", *args])
    assert refused.exit_code == 1, refused.output
    codes = [line.split()[1] for line in refused.output.splitlines() if line.startswith("error ")]
    assert codes == ["migrate.deprecated"], refused.output
    assert _tree(tmp_path) == before


def test_record_migrate_exits_1_on_a_refusal_and_2_on_bad_arguments(tmp_path: Path, invoke: Invoke) -> None:
    hw = tmp_path / "hw"
    hw.mkdir()
    (hw / "product.yaml").write_text("record_version: 9\n")
    result = invoke(["record", "migrate", str(hw)])
    assert result.exit_code == 1
    assert "error record.version_unsupported hw/product.yaml#/record_version" in result.output
    assert invoke(["record", "migrate", "--undo", str(tmp_path), str(hw)]).exit_code == 2
    assert invoke(["record", "migrate"]).exit_code == 2


@pytest.mark.parametrize(
    "args",
    [["--apply"], ["--apply", "--resume"], []],
    ids=["apply", "resume", "dry-run"],
)
def test_record_migrate_with_the_flag_off_refuses_with_feature_disabled_and_writes_nothing(
    tmp_path: Path, args: list[str], invoke: Invoke
) -> None:
    shutil.copytree(LAMP_ARM_HW, tmp_path / "hw")
    before = _tree(tmp_path / "hw")
    result = invoke(["record", "migrate", *args, str(tmp_path / "hw")], record_migration="off")
    assert result.exit_code == 1
    assert result.output.startswith(
        "error feature.disabled record-migration: benchhand record migrate is not offered in this release"
    )
    assert f'defaultVariant to "on" in {flags.FLAGS_FILE}' in result.output
    assert _tree(tmp_path / "hw") == before
    assert not (tmp_path / ".benchhand").exists()


def test_record_migrate_undo_with_the_flag_off_refuses_with_feature_disabled(
    tmp_path: Path, invoke: Invoke
) -> None:
    result = invoke(["record", "migrate", "--undo", str(tmp_path)], record_migration="off")
    assert result.exit_code == 1
    assert "error feature.disabled record-migration" in result.output


@pytest.mark.usefixtures("user_config_dir")
def test_record_migrate_refuses_with_the_shipped_flags_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No injected decision: main() decides from benchhand/flags.yaml, where the flag is off."""
    shutil.copytree(LAMP_ARM_HW, tmp_path / "hw")
    with pytest.raises(SystemExit) as exited:
        main(["record", "migrate", str(tmp_path / "hw")])
    assert exited.value.code == 1
    result = capsys.readouterr()
    assert "error feature.disabled record-migration" in result.out


def test_record_migrate_help_marks_it_experimental_behind_the_flag() -> None:
    listing = CliRunner().invoke(app, ["record", "--help"])
    assert "migrate" in listing.output and "Experimental" in listing.output
    help_text = CliRunner().invoke(app, ["record", "migrate", "--help"])
    assert help_text.exit_code == 0
    assert "record-migration feature flag" in " ".join(help_text.output.split())
