# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand doctor`` and ``doctor --json`` over the one ``env.doctor`` tool (spec 009, FR-019 to FR-031, FR-054,
FR-058; bead bhn-95yf).

Each test runs ``main()``, the production path: the edge, the chain and the printed output. The two cases of the
prototype's ``test_preflight.py`` that the spec ports are ``:83``, a required failure keeps its fix in the JSON and
the text, and ``:429``, the exit code and the JSON."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand.cli import main
from benchhand.cli.edge import APP_NAME, CONFIG_FILE, Edge
from benchhand_contracts import validation
from benchhand_core.middleware import findings as codes
from benchhand_core.record.migrate import MigrationStatus, migrate
from platformdirs import user_config_path

MakeEdge = Callable[..., Edge]

TEMPLATE_HW = Path(__file__).resolve().parents[3] / "reference/skills/cad-record/assets/project-template/hw"

UV_FIX = "Install uv, then run benchhand setup."
UV_SCRIPT = '#!/bin/sh\necho "uv 0.9.7 (0adb44480 2025-10-30)"\n'


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A PATH of one folder of the test's own, with no ``uv`` in it, and the working directory outside a project."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return bin_dir


def _install_uv(bin_dir: Path) -> None:
    uv = bin_dir / "uv"
    uv.write_text(UV_SCRIPT, encoding="utf-8")
    uv.chmod(0o755)


def _run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = 0
    try:
        main(args)
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _checks(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {check["id"]: check for check in report["checks"]}


def _write_user(text: str) -> Path:
    folder = user_config_path(APP_NAME)
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / CONFIG_FILE
    file.write_text(text, encoding="utf-8")
    return file


def test_a_required_failure_keeps_its_fix_in_json_and_text(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Ports ``test_preflight.py:83`` (FR-021): a failed required check carries its fix in both outputs."""
    code, out, _err = _run(["doctor", "--json"], capsys)
    uv = _checks(json.loads(out)["payload"])["uv"]
    assert (code, uv["status"], uv["required"], uv["fix"]) == (1, "fail", True, UV_FIX)

    code, out, _err = _run(["doctor"], capsys)
    assert code == 1
    assert f"fail uv (required): uv\n  fix: {UV_FIX}\n" in out


def test_the_exit_code_and_json_of_a_failed_required_check(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Ports ``test_preflight.py:429``: the command exits 1, and stdout holds the one envelope whose verdict is the
    report's status; the status line is on stderr."""
    code, out, err = _run(["doctor", "--json"], capsys)
    envelope = json.loads(out)
    assert code == 1
    assert (envelope["status"], envelope["verdict"], envelope["payload"]["status"]) == ("ok", "fail", "fail")
    assert err == "doctor: fail\n"


def test_a_required_check_that_is_unknown_exits_1(machine: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """FR-022, FR-030: with uv and the configuration passing, the owners that aren't installed leave the required
    checks ``unknown``, so the report is ``unknown`` and the command never passes."""
    _install_uv(machine)
    code, out, err = _run(["doctor", "--json"], capsys)
    envelope = json.loads(out)
    checks = _checks(envelope["payload"])
    assert (checks["uv"]["status"], checks["config"]["status"]) == ("pass", "pass")
    assert (checks["chromium"]["status"], checks["chromium"]["required"]) == ("unknown", True)
    assert (code, envelope["verdict"], envelope["payload"]["status"]) == (1, "unknown", "unknown")
    assert err == "doctor: unknown\n"


def test_the_text_prints_each_check_with_its_reason_facts_and_fix(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _install_uv(machine)
    code, out, err = _run(["doctor"], capsys)
    assert code == 1
    assert "pass uv (required): uv\n  version: 0.9.7\n" in out
    assert (
        "unknown chromium (required): Chromium\n"
        "  reason: The render provider isn't installed.\n"
        "  fix: Upgrade benchhand to a version with the render provider.\n"
    ) in out
    assert "unknown viewer.threejs (optional): Viewer three.js cache\n" in out
    assert (
        "skip fea.solver (required): FEA solver\n  reason: No project is open, so no profile enables FEA.\n"
        in out
    )
    assert out.splitlines()[-1].startswith("unknown: the required checks only, in ")
    assert err == "doctor: unknown\n"


def test_allow_unsupported_is_the_tools_argument(
    machine: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    given: list[bytes] = []
    original = Edge.call

    def spy(self: Edge, tool_name: str, raw_arguments: bytes) -> Any:
        given.append(raw_arguments)
        return original(self, tool_name, raw_arguments)

    monkeypatch.setattr(Edge, "call", spy)
    _run(["doctor", "--json"], capsys)
    _run(["doctor", "--json", "--allow-unsupported"], capsys)
    assert [json.loads(raw) for raw in given] == [{"allow_unsupported": False}, {"allow_unsupported": True}]


def test_doctor_reports_spec28_freecad_check(
    machine: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-028, FR-035: ``benchhand doctor`` runs spec 28's FreeCAD lookup, not the owner placeholder. With no FreeCAD
    on the test's PATH or under its home, the optional check warns with the setup fix, and the report's status stays
    that of the required checks."""
    for name in ("FREECADCMD", "BENCHHAND_FREECAD_ROOT"):
        monkeypatch.delenv(name, raising=False)
    _install_uv(machine)
    code, out, _err = _run(["doctor", "--json"], capsys)
    report = json.loads(out)["payload"]
    freecad = _checks(report)["freecad"]
    assert (freecad["status"], freecad["required"], freecad["owner"]) == ("warn", False, "freecad-runtime")
    assert freecad["fix"] == "Run benchhand setup to download a supported FreeCAD."
    assert "No supported FreeCAD was found" in freecad["reason"]
    assert (code, report["status"], report["results_unknown"]) == (1, "unknown", False)


def test_a_limit_the_files_set_out_of_range_is_a_failed_config_check_not_a_refusal(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Lead ruling (A), FR-073: every other command is refused for the value, but ``doctor`` goes on and reports it,
    never quoting the value."""
    _write_user("[chain]\nmax_arguments_bytes = 987654321\n")
    code, out, _err = _run(["doctor", "--json"], capsys)
    config = _checks(json.loads(out)["payload"])["config"]
    assert (code, config["status"], config["required"]) == (1, "fail", True)
    assert "987654321" not in out
    facts = {fact["name"]: fact["value"] for fact in config["facts"]}
    assert facts["code"] == "settings.limit_out_of_range"
    _code, other, err = _run(["version"], capsys)
    assert other == "" and "settings.limit_out_of_range" in err


def test_an_unreadable_config_file_is_a_failed_config_check(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_user("[chain\nbroken")
    code, out, _err = _run(["doctor", "--json"], capsys)
    config = _checks(json.loads(out)["payload"])["config"]
    assert (code, config["status"]) == (1, "fail")
    assert config["fix"]


ENVELOPE_SCHEMA = "https://benchhand.github.io/benchhand/contracts/envelope/envelope.schema.json"


def test_each_check_that_isnt_pass_or_skip_is_a_finding_and_the_envelope_validates(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-009, FR-021 (bhn-xl9n): with no uv, a failed required check is an error finding, and each optional or
    unknown check is a warning, in the check's order after the errors; the envelope validates against its schema
    and a skipped check has no finding."""
    _write_user("[chain\nbroken")
    code, out, _err = _run(["doctor", "--json"], capsys)
    envelope = json.loads(out)
    assert code == 1
    assert validation.violations(ENVELOPE_SCHEMA, envelope) == []
    checks = _checks(envelope["payload"])
    assert (checks["fea.solver"]["status"], checks["freecad"]["status"]) == ("skip", "warn")
    summary = [(f["code"], f["severity"], f["subject"]) for f in envelope["findings"]]
    assert summary == [
        ("doctor.uv.fail", "error", "uv"),
        ("doctor.config.fail", "error", "config"),
        ("doctor.chromium.unknown", "warning", "chromium"),
        ("doctor.viewer.threejs.unknown", "warning", "viewer.threejs"),
        ("doctor.freecad.warn", "warning", "freecad"),
    ]
    uv = envelope["findings"][0]
    assert uv["action"] == UV_FIX
    assert envelope["guidance"].startswith('The first finding blocks: doctor.uv.fail on "uv"')
    assert not any(f["code"] == "doctor.fea.solver.skip" for f in envelope["findings"])


def test_an_optional_failed_check_is_a_warning_and_a_skipped_one_has_no_finding(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _install_uv(machine)
    code, out, _err = _run(["doctor", "--json"], capsys)
    envelope = json.loads(out)
    assert code == 1
    by_code = {f["code"]: f for f in envelope["findings"]}
    assert "doctor.uv.pass" not in by_code
    assert by_code["doctor.freecad.warn"]["severity"] == "warning"
    assert by_code["doctor.freecad.warn"]["action"] == "Run benchhand setup to download a supported FreeCAD."
    assert by_code["doctor.chromium.unknown"]["severity"] == "warning"


def test_a_finding_about_the_users_config_shows_the_home_folder_as_a_tilde(
    machine: Path, capsys: pytest.CaptureFixture[str], private_user_state: Path
) -> None:
    """FR-065: the user's benchhand.toml is outside the project, so the finding names it in ``host_path`` with ``~``
    in place of the home folder, with the line and column of the break."""
    file = _write_user("[chain\nbroken")
    code, out, _err = _run(["doctor", "--json"], capsys)
    envelope = json.loads(out)
    assert code == 1
    assert validation.violations(ENVELOPE_SCHEMA, envelope) == []
    config = next(f for f in envelope["findings"] if f["code"] == "doctor.config.fail")
    expected = "~/" + file.relative_to(private_user_state).as_posix()
    assert config["host_path"] == expected
    assert config["line"] >= 1 and config["column"] >= 1
    assert "path" not in config
    assert str(private_user_state) not in out


def _converted_template(root: Path) -> Path:
    """Write the project template's record, migrated to this release's record version, to ``root``/design."""
    scratch = root.parent / "scratch"
    shutil.copytree(TEMPLATE_HW, scratch / "hw")
    result = migrate(scratch)
    assert result.status in (MigrationStatus.ready, MigrationStatus.current), result.refusals
    design = root / "design"
    shutil.copytree(scratch / "hw", design)
    for change in result.changes:
        (design / Path(change.path).relative_to("hw")).write_bytes(change.after.encode("utf-8"))
    return design


def _project(root: Path, profile: dict[str, Any] | None = None) -> Path:
    """A project whose design/ is the template's converted record, with ``profile`` as its ``flow.profile``."""
    design = _converted_template(root)
    if profile is not None:
        product = yaml.safe_load((design / "product.yaml").read_text(encoding="utf-8"))
        product["flow"]["profile"] = profile
        (design / "product.yaml").write_text(yaml.safe_dump(product), encoding="utf-8")
    return root


FEA_OFF_PROFILE = {
    "stack_up": "auto",
    "critique": "light",
    "motion": "auto",
    "storage_results_in_git": False,
    "processes": {
        "fdm": {
            "orientation": "propose",
            "supports": "allowed",
            "overhang_deg": "calibrated",
            "bridge_mm": "calibrated",
            "min_wall_mm": "calibrated",
            "min_feature_mm": "calibrated",
            "warp": "calibrated",
            "cosmetic_faces": False,
            "print_in_place": False,
            "pip_clearance_mm": {"xy": "calibrated", "z": "calibrated"},
        }
    },
    "fea": {"enabled": False},
}


def test_doctor_stamp_inputs(
    tmp_path: Path, machine: Path, make_edge: MakeEdge, user_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-058: the stamp lists ``benchhand.toml`` under ``user-config`` and, in a project call, the project's
    ``design/product.yaml`` (which holds the profile that gates FEA) under the project root, each with the digest of
    the bytes read. The FEA check read the same product: its profile turns FEA off."""
    user = b"[chain]\nmax_arguments_depth = 10\n"
    (user_config_dir / CONFIG_FILE).write_bytes(user)
    project = _project(tmp_path / "project", FEA_OFF_PROFILE)
    product = (project / "design" / "product.yaml").read_bytes()
    monkeypatch.chdir(project)

    envelope = make_edge(["doctor"]).call("env.doctor", b"{}")
    stamped = envelope.provenance
    assert stamped is not None
    assert [item.model_dump(mode="json", exclude_none=True) for item in stamped.inputs] == [
        {"path": "design/product.yaml", "sha256": hashlib.sha256(product).hexdigest()},
        {"root": "user-config", "path": CONFIG_FILE, "sha256": hashlib.sha256(user).hexdigest()},
    ]
    assert envelope.payload is not None
    fea = _checks(envelope.payload)["fea.solver"]
    assert (fea["status"], fea["reason"]) == ("skip", "The project's profile doesn't enable FEA.")

    monkeypatch.chdir(tmp_path / "work")
    outside = make_edge(["doctor"]).call("env.doctor", b"{}").provenance
    assert outside is not None
    assert [item.path for item in outside.inputs] == [CONFIG_FILE]


def test_doctor_reads_product_yaml_under_the_record_yaml_limit(
    tmp_path: Path,
    machine: Path,
    user_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``record.yaml_max_bytes`` bounds the FEA check's read of product.yaml, as it bounds every record read: with
    the limit under the file's size, the check reports the limit finding."""
    project = _project(tmp_path / "project", FEA_OFF_PROFILE)
    monkeypatch.chdir(project)
    size = (project / "design" / "product.yaml").stat().st_size
    assert size > 1024
    code, out, _err = _run(["doctor", "--json", "--limit", "record.yaml_max_bytes=1024"], capsys)
    fea = _checks(json.loads(out)["payload"])["fea.solver"]
    facts = {fact["name"]: fact["value"] for fact in fea["facts"]}
    assert (fea["status"], facts["code"], facts["path"]) == (
        "fail",
        "record.too_large",
        "design/product.yaml",
    )
    _code, out, _err = _run(["doctor", "--json"], capsys)
    assert _checks(json.loads(out)["payload"])["fea.solver"]["status"] == "skip"


def test_doctor_over_budget_refused(make_edge: MakeEdge, machine: Path) -> None:
    """Spec 011's argument budget refuses the call before the body runs, with its finding."""
    edge = make_edge(["doctor", "--limit", "chain.max_arguments_bytes=200"])
    padded = json.dumps({"allow_unsupported": False, "pad": "x" * 300}).encode()
    envelope = edge.call("env.doctor", padded)
    assert envelope.status.value == "error"
    assert envelope.findings[0].code == codes.VALIDATION_ARGUMENTS_TOO_LARGE
    assert envelope.payload is None
