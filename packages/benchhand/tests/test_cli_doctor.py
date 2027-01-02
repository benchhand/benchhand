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
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from importlib import metadata
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli import doctor as doctor_module
from benchhand.cli import main
from benchhand.cli.edge import APP_NAME, CONFIG_FILE, Edge
from benchhand_contracts import validation
from benchhand_contracts.envelope import ENVELOPE_SCHEMA_ID
from benchhand_core.env import doctor as doctor_service
from benchhand_core.freecad import host as freecad_host
from benchhand_core.freecad.host import Host
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.providers import builtin as builtin_providers
from benchhand_core.providers import discovery as discovery_module
from benchhand_core.providers.host import ProviderHost
from platformdirs import user_config_path
from provider_world import manifest_text
from repo_support import CHECKOUT
from wait_support import wait_until

MakeEdge = Callable[..., Edge]

TEMPLATE_HW = CHECKOUT / "reference/skills/cad-record/assets/project-template/hw"
CORE_TESTS = CHECKOUT / "packages" / "benchhand-core" / "tests"

UV_FIX = "Install uv with its official installer or your system's package manager, then run benchhand setup."
UV_SCRIPT = '#!/bin/sh\necho "uv 0.9.7 (0adb44480 2025-10-30)"\n'


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A PATH of one folder of the test's own, with no ``uv`` in it, and the working directory outside a project. The
    lookup's system folder for ``FreeCAD.app`` is an empty one of ``tmp_path``, so no ``/Applications/FreeCAD.app`` of
    a Mac the test runs on is found."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setattr(freecad_host, "_MACOS_APPLICATIONS", (tmp_path / "Applications",))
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


def test_a_host_with_uv_and_no_project_passes_and_exits_0(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-022: with uv and the configuration passing and no project, no required check is unknown: the Chromium
    placeholder that left the report ``unknown`` on every host is gone (design-v8.7 §13; bhn-ph5oq, F4), and the
    viewer's bundle ships in the package."""
    _install_uv(machine)
    code, out, err = _run(["doctor", "--json"], capsys)
    envelope = json.loads(out)
    checks = _checks(envelope["payload"])
    assert (checks["uv"]["status"], checks["config"]["status"]) == ("pass", "pass")
    assert "chromium" not in checks
    assert (checks["viewer.threejs"]["status"], checks["viewer.threejs"]["required"]) == ("pass", False)
    assert (code, envelope["verdict"], envelope["payload"]["status"]) == (0, "pass", "pass")
    assert err == "doctor: pass\n"


def _text_block(check: dict[str, Any]) -> str:
    """The block the text layout gives a check of the envelope: its heading, then each labelled field on a line."""
    kind = "required" if check["required"] else "optional"
    lines = [f"{check['status']} {check['id']} ({kind}): {check['title']}"]
    if check.get("reason"):
        lines.append(f"  reason: {check['reason']}")
    lines.extend(f"  {fact['name']}: {fact['value']}" for fact in check.get("facts", []))
    if check.get("fix"):
        lines.append(f"  fix: {check['fix']}")
    return "\n".join(lines)


def test_the_text_shows_the_same_checks_statuses_and_fixes_as_the_json(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-026: ``doctor`` and ``doctor --json`` give one report. Every check of the envelope is a block of the text,
    whole and in order, with its status, reason, labelled facts and labelled fix. The text layout itself is no
    contract beyond those labels; the checks named below are pinned apart from the envelope, so a check that
    vanishes from both outputs, or a fact or a label renamed in both, still fails."""
    _install_uv(machine)
    _code, out, _err = _run(["doctor", "--json"], capsys)
    checks = json.loads(out)["payload"]["checks"]
    code, text, err = _run(["doctor"], capsys)
    assert code == 0
    assert err == "doctor: pass\n"

    blocks = [
        match.group(0)
        for match in re.finditer(
            r"^(?:pass|fail|warn|skip) \S+ \((?:required|optional)\): .*(?:\n {2}.*)*", text, re.M
        )
    ]
    assert blocks == [_text_block(check) for check in checks]

    assert "pass uv (required): uv\n  version: 0.9.7\n" in text
    assert (
        "skip fea.solver (optional): FEA solver\n  reason: The doctor doesn't assess the FEA solver, and no "
        "project is open, so no profile enables FEA: a pass doesn't say a strength simulation can run.\n"
        in text
    )
    assert "  fix: Run benchhand setup to download a supported FreeCAD.\n" in text
    by_id = _checks({"checks": checks})
    assert (by_id["uv"]["status"], by_id["uv"]["facts"]) == ("pass", [{"name": "version", "value": "0.9.7"}])
    assert (by_id["fea.solver"]["status"], by_id["fea.solver"]["required"]) == ("skip", False)
    assert by_id["freecad"]["fix"] == "Run benchhand setup to download a supported FreeCAD."
    assert "Upgrade benchhand" not in text


def _how_they_ended(checks: Sequence[dict[str, Any]]) -> str:
    counted = Counter(check["status"] for check in checks)
    return ", ".join(f"{number} {status}" for status, number in counted.items()) or "none"


def test_the_summary_line_counts_the_required_and_the_optional_checks_of_the_report(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Bead bhn-prt1e: the last line gave the status with "the required checks only", as if no optional check had
    run. It now counts how every check of the report ended, required and optional apart, so it is the report's own.

    A text line on purpose: FR-022 says the report must state that its status covers the required checks, and the
    envelope holds no such sentence, so the wording of this one line is the behaviour."""
    _install_uv(machine)
    _code, out, _err = _run(["doctor", "--json"], capsys)
    checks = json.loads(out)["payload"]["checks"]
    assert any(
        not check["required"] and check["status"] == "warn" for check in checks
    )  # an optional warn ran

    _code, text, _err = _run(["doctor"], capsys)

    required = _how_they_ended([check for check in checks if check["required"]])
    optional = _how_they_ended([check for check in checks if not check["required"]])
    last = text.splitlines()[-1]
    assert re.fullmatch(
        rf"pass: required checks \({re.escape(required)}\); optional checks \({re.escape(optional)}\), "
        r"which don't change it; in \d+ ms, benchhand \S+",
        last,
    ), last


def test_a_check_that_is_not_pass_or_skip_is_printed_once_in_the_text_and_is_a_finding_in_the_json(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Bead bhn-prt1e: the FreeCAD warning printed twice, as a finding line and as the check's block. The text keeps
    the block; the envelope keeps the one finding, so ``--json`` and the exit code are as before. The text half is a
    count of what the text prints (FR-009, one line per finding), so it reads the text."""
    _install_uv(machine)
    _code, out, _err = _run(["doctor", "--json"], capsys)
    envelope = json.loads(out)
    warned = [finding for finding in envelope["findings"] if finding["code"] == "doctor.freecad.warn"]
    [check] = [check for check in envelope["payload"]["checks"] if check["id"] == "freecad"]
    assert (len(warned), check["status"]) == (1, "warn")

    _code, text, _err = _run(["doctor"], capsys)

    assert text.count(check["reason"]) == 1
    assert not any(line.startswith(("warning ", "error ")) for line in text.splitlines())


def test_a_failed_required_check_is_printed_once_in_the_text_and_still_exits_1(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The table holds the failed check's reason and fix, so its finding isn't printed apart; the exit stays 1."""
    code, text, _err = _run(["doctor"], capsys)  # no uv on the machine's PATH
    assert code == 1
    assert text.count(UV_FIX) == 1


def test_the_config_check_says_so_when_no_benchhand_toml_was_read(
    machine: Path, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Bead bhn-prt1e: outside a project, with no user file, the check passed as if it had read a benchhand.toml.
    Having none is valid there, so it passes and gives that as its reason. With a project's file it has no reason."""
    _install_uv(machine)
    _code, out, _err = _run(["doctor", "--json"], capsys)
    [bare] = [check for check in json.loads(out)["payload"]["checks"] if check["id"] == "config"]
    assert bare["status"] == "pass"
    assert bare["reason"] == "No benchhand.toml file was read, which is valid."

    project = _project(tmp_path / "project")
    _code, out, _err = _run(["doctor", "--json", "--project", str(project)], capsys)
    [read] = [check for check in json.loads(out)["payload"]["checks"] if check["id"] == "config"]
    assert (read["status"], read.get("reason")) == ("pass", None)


def test_the_config_check_with_a_limit_flag_and_no_file_says_only_that_no_file_was_read(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """PR #1681 review, P0: a fileless run with a non-default ``--limit`` has no file to read, which is valid, but its
    reason said every setting was a default, beside the limit fact that says otherwise."""
    _install_uv(machine)

    _code, out, _err = _run(["doctor", "--json", "--limit", "chain.max_arguments_bytes=4096"], capsys)

    [config] = [check for check in json.loads(out)["payload"]["checks"] if check["id"] == "config"]
    assert config["status"] == "pass"
    assert config["reason"] == "No benchhand.toml file was read, which is valid."
    assert "default" not in config["reason"]
    assert {fact["name"]: fact["value"] for fact in config["facts"]} == {
        "chain.max_arguments_bytes": "4096 (cli)"
    }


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


def test_doctor_reads_the_managed_freecad_root_of_the_tests_own_data_folder(private_user_state: Path) -> None:
    """``XDG_DATA_HOME``, which the run's environment points into the test's own folder, names the managed root
    on Linux too (FR-014), so ``doctor`` doesn't find a FreeCAD installed on the host (bead bhn-2w2vg)."""
    assert Host.current().managed_root == private_user_state / "xdg_data_home" / "benchhand" / "freecad"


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
    assert (code, report["status"], report["results_unknown"]) == (0, "pass", False)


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
    assert validation.violations(ENVELOPE_SCHEMA_ID, envelope) == []
    checks = _checks(envelope["payload"])
    assert (checks["fea.solver"]["status"], checks["freecad"]["status"]) == ("skip", "warn")
    firing = [check for check in envelope["payload"]["checks"] if check["status"] not in ("pass", "skip")]
    severity = {"error": 0, "warning": 1}
    # One finding for each check that isn't pass or skip, an error for a failed required check and a warning for any
    # other, the errors first and then the checks' order: derived from the report, so a check that lands needs no edit.
    expected = sorted(
        (
            (check["id"], "error" if check["status"] == "fail" and check["required"] else "warning")
            for check in firing
        ),
        key=lambda item: severity[item[1]],
    )
    summary = [(f["subject"], f["severity"]) for f in envelope["findings"] if f["code"].startswith("doctor.")]
    assert summary == expected
    lead = envelope["findings"][0]
    assert (lead["code"], lead["severity"], lead["subject"]) == ("doctor.uv.fail", "error", "uv")
    config = next(f for f in envelope["findings"] if f["subject"] == "config")
    assert (config["code"], config["severity"]) == ("doctor.config.fail", "error")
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
    assert code == 0  # FreeCAD is optional, so its warning leaves the report passing
    by_code = {f["code"]: f for f in envelope["findings"]}
    assert "doctor.uv.pass" not in by_code
    assert by_code["doctor.freecad.warn"]["severity"] == "warning"
    assert by_code["doctor.freecad.warn"]["action"] == "Run benchhand setup to download a supported FreeCAD."


def test_a_finding_about_the_users_config_shows_the_home_folder_as_a_tilde(
    machine: Path, capsys: pytest.CaptureFixture[str], private_user_state: Path
) -> None:
    """FR-065: the user's benchhand.toml is outside the project, so the finding names it in ``host_path`` with ``~``
    in place of the home folder, with the line and column of the break."""
    file = _write_user("[chain\nbroken")
    code, out, _err = _run(["doctor", "--json"], capsys)
    envelope = json.loads(out)
    assert code == 1
    assert validation.violations(ENVELOPE_SCHEMA_ID, envelope) == []
    config = next(f for f in envelope["findings"] if f["code"] == "doctor.config.fail")
    expected = "~/" + file.relative_to(private_user_state).as_posix()
    assert config["host_path"] == expected
    assert config["line"] >= 1 and config["column"] >= 1
    assert "path" not in config
    assert str(private_user_state) not in out

    _code, text, _err = _run(["doctor"], capsys)

    located = [line for line in text.splitlines() if line.startswith("error doctor.config.fail")]
    assert len(located) == 1  # the table has no place for the location, so the finding line keeps it
    assert f"{config['host_path']}:{config['line']}:{config['column']}" in located[0]


def _project(root: Path) -> Path:
    """A project folder its ``benchhand.toml`` marks (design-v8.7 §1)."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n', encoding="utf-8")
    return root


def _tree(root: Path) -> dict[str, bytes]:
    """Every file and folder under ``root`` by relative path: a file with its bytes, a folder (its path ends in
    ``/``) with no bytes."""
    return {
        path.relative_to(root).as_posix() + ("" if path.is_file() else "/"): path.read_bytes()
        if path.is_file()
        else b""
        for path in root.rglob("*")
    }


def test_plain_doctor_leaves_the_home_and_project_unchanged_apart_from_its_audit_entry(
    tmp_path: Path,
    machine: Path,
    private_user_state: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SC-003 (amended 2026-12-20, owner decision on #731): the temporary ``HOME`` and project, folders as well as
    files, are the same before and after, but for the call's one audit entry, and the call starts only the fixed
    local probe, ``uv --version``. No sandbox: the processes are the ones the call itself starts."""
    _install_uv(machine)
    project = _project(tmp_path / "project")
    audit_folder = project / ".benchhand" / "logs" / "audit"
    audit_folder.mkdir(parents=True)
    monkeypatch.chdir(project)
    home_before, project_before = _tree(private_user_state), _tree(project)
    started: list[list[str]] = []
    real_popen = subprocess.Popen

    def recording_popen(args: Sequence[str], *rest: Any, **kwargs: Any) -> Any:
        started.append([str(arg) for arg in args])
        return real_popen(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", recording_popen)

    code, _out, _err = _run(["doctor"], capsys)

    assert code == 1
    assert started == [[str(machine / "uv"), "--version"]]
    home_after, project_after = _tree(private_user_state), _tree(project)
    changed = {
        f"{where}/{name}"
        for where, before, after in (
            ("home", home_before, home_after),
            ("project", project_before, project_after),
        )
        for name in before.keys() | after.keys()
        if before.get(name) != after.get(name)
    }
    [audit] = changed
    assert re.fullmatch(r"project/\.benchhand/logs/audit/\d{4}-\d{2}-\d{2}\.jsonl", audit)
    entries = [
        json.loads(line) for line in (project / audit.removeprefix("project/")).read_text().splitlines()
    ]
    assert [entry["tool"] for entry in entries] == ["env.doctor"]


def _manifests(tmp_path: Path, user_config_dir: Path, version: str = "1.2.3") -> tuple[Path, Path]:
    """Two provider manifests: ``installed`` in the edge's site folder, a package a test registers as a distribution
    to put it under the ``provider`` root, and ``listed`` beside the user's file, which its ``benchhand.toml`` lists
    by a relative path."""
    installed = tmp_path / "site" / "installed" / "benchhand-provider.toml"
    listed = user_config_dir / "listed" / "benchhand-provider.toml"
    for file in (installed, listed):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(manifest_text(file.parent.name).replace('"1.2.3"', f'"{version}"'), encoding="utf-8")
    return installed, listed


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_doctor_stamp_inputs(
    tmp_path: Path, machine: Path, make_edge: MakeEdge, user_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-058: the stamp lists ``benchhand.toml`` under ``user-config`` and each provider manifest the provider
    checks read under the root the host places it in (an installed one under ``provider``), each with the digest of
    the bytes read, and the project's own ``benchhand.toml``, which marks it. The FEA check reads no project file: the
    old layout's product record went in M5.7 slice (f2)."""
    installed, listed = _manifests(tmp_path, user_config_dir)
    # only a provider package that a distribution of the site registers is under the ``provider`` root (FR-046): a
    # manifest merely pinned by an absolute path in the site folder lies under no root
    info = tmp_path / "site" / "installed_dist-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: installed-dist\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text("[benchhand.providers]\ninstalled-dist = installed:main\n")
    (info / "RECORD").write_text("installed/__init__.py,,\ninstalled/benchhand-provider.toml,,\n")
    monkeypatch.syspath_prepend(str(tmp_path / "site"))
    user = (
        b'[chain]\nmax_arguments_depth = 10\n\n[providers]\nmanifests = ["listed/benchhand-provider.toml"]\n'
    )
    (user_config_dir / CONFIG_FILE).write_bytes(user)
    project = _project(tmp_path / "project")
    # the built-in providers ship with the package, so their manifests are provider check's input as well, one per
    # shipped provider, in the order discovery reads them
    shipped = {
        name: (Path(builtin_providers.__file__).parent / name / "benchhand-provider.toml").read_bytes()
        for name in sorted(builtin_providers.SHIPPED)
    }
    monkeypatch.chdir(project)

    edge = make_edge(["doctor"], provider_dirs=(tmp_path / "site",))
    envelope = edge.call("env.doctor", b"{}")
    assert edge.providers is not None
    edge.providers.close()
    stamped = envelope.provenance
    assert stamped is not None
    assert [item.model_dump(mode="json", exclude_none=True) for item in stamped.inputs] == [
        {"path": "benchhand.toml", "sha256": _sha((project / "benchhand.toml").read_bytes())},
        *(
            {
                "root": "package",
                "path": f"providers/builtin/{name}/benchhand-provider.toml",
                "sha256": _sha(manifest),
            }
            for name, manifest in shipped.items()
        ),
        {
            "root": "provider",
            "path": "installed/benchhand-provider.toml",
            "sha256": _sha(installed.read_bytes()),
        },
        {"root": "user-config", "path": CONFIG_FILE, "sha256": _sha(user)},
        {
            "root": "user-config",
            "path": "listed/benchhand-provider.toml",
            "sha256": _sha(listed.read_bytes()),
        },
    ]
    assert envelope.payload is not None
    checks = _checks(envelope.payload)
    assert (checks["fea.solver"]["status"], checks["fea.solver"]["reason"]) == (
        "skip",
        "The doctor doesn't assess the FEA solver: the project's files have no FEA setting yet, so a pass doesn't "
        "say a strength simulation can run.",
    )
    assert checks["provider.manifest.installed"]["status"] == "pass"
    assert checks["provider.manifest.listed"]["status"] == "pass"

    monkeypatch.chdir(tmp_path / "work")
    outside = make_edge(["doctor"], provider_dirs=(tmp_path / "site",)).call("env.doctor", b"{}").provenance
    assert outside is not None
    assert [item.path for item in outside.inputs] == [CONFIG_FILE]


def test_doctor_stamp_changes_with_a_manifests_version(
    tmp_path: Path, machine: Path, make_edge: MakeEdge, user_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-058: a manifest whose version changes changes the doctor's report, so it changes the stamp's inputs too:
    the manifest's entry carries the new bytes' digest."""
    (user_config_dir / CONFIG_FILE).write_text(
        '[providers]\nmanifests = ["listed/benchhand-provider.toml"]\n'
    )
    monkeypatch.chdir(_project(tmp_path / "project"))

    def doctor() -> tuple[dict[str, Any], list[dict[str, str]]]:
        edge = make_edge(["doctor"])
        envelope = edge.call("env.doctor", b"{}")
        assert edge.providers is not None and envelope.payload is not None and envelope.provenance is not None
        edge.providers.close()
        facts = {
            fact["name"]: fact["value"]
            for fact in _checks(envelope.payload)["provider.manifest.listed"]["facts"]
        }
        return facts, [item.model_dump(mode="json", exclude_none=True) for item in envelope.provenance.inputs]

    _installed, listed = _manifests(tmp_path, user_config_dir, "1.2.3")
    before_facts, before = doctor()
    before_digest = _sha(listed.read_bytes())
    _manifests(tmp_path, user_config_dir, "1.2.4")
    after_facts, after = doctor()

    assert (before_facts["version"], after_facts["version"]) == ("1.2.3", "1.2.4")
    entry = {"root": "user-config", "path": "listed/benchhand-provider.toml"}
    assert {**entry, "sha256": before_digest} in before
    assert {**entry, "sha256": _sha(listed.read_bytes())} in after
    assert before != after


def test_a_second_doctor_call_after_a_manifest_changed_checks_and_stamps_the_new_manifest(
    tmp_path: Path, machine: Path, make_edge: MakeEdge, user_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-058, bead bhn-krsec: after a listed manifest's version changed, a second doctor call on the same edge loads
    the changed manifest again and validates it, so its provider check passes on the new bytes and the stamp
    credits the new manifest's digest, never the old one's."""
    (user_config_dir / CONFIG_FILE).write_text(
        '[providers]\nmanifests = ["listed/benchhand-provider.toml"]\n'
    )
    monkeypatch.chdir(_project(tmp_path / "project"))
    _manifests(tmp_path, user_config_dir, "1.2.3")
    edge = make_edge(["doctor"])
    assert edge.providers is not None
    try:
        first = edge.call("env.doctor", b"{}")
        _manifests(tmp_path, user_config_dir, "1.2.4")
        second = edge.call("env.doctor", b"{}")
    finally:
        edge.providers.close()

    manifest = user_config_dir / "listed" / "benchhand-provider.toml"
    assert first.provenance is not None
    assert second.provenance is not None
    digests = {item.path: item.sha256 for item in second.provenance.inputs}
    assert digests["listed/benchhand-provider.toml"] == _sha(manifest.read_bytes())
    assert second.payload is not None
    assert _checks(second.payload)["provider.manifest.listed"]["status"] == "pass"


def test_a_doctor_call_after_a_provider_was_listed_checks_that_provider(
    tmp_path: Path, machine: Path, make_edge: MakeEdge, user_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1771 review r1 (P1): the doctor takes a settings change before it chooses its checks, so a provider the
    user's file lists after the host discovered its providers gets its checks in the next call. The old code chose
    the checks from the discovery before the change and left the new provider out.

    Over 1 s: two doctor calls through the edge. PR-justified: the one run of the doctor's choice of checks after a
    live reload, and the nightly run is too late for a doctor that leaves a listed provider unchecked."""
    (user_config_dir / CONFIG_FILE).write_text(
        '[providers]\nmanifests = ["listed/benchhand-provider.toml"]\n'
    )
    monkeypatch.chdir(_project(tmp_path / "project"))
    _manifests(tmp_path, user_config_dir)
    second = user_config_dir / "second" / "benchhand-provider.toml"
    second.parent.mkdir(parents=True)
    second.write_text(manifest_text("second"), encoding="utf-8")
    edge = make_edge(["doctor"])
    assert edge.providers is not None
    try:
        first = edge.call("env.doctor", b"{}")
        (user_config_dir / CONFIG_FILE).write_text(
            '[providers]\nmanifests = ["listed/benchhand-provider.toml", "second/benchhand-provider.toml"]\n'
        )
        again = edge.call("env.doctor", b"{}")
    finally:
        edge.providers.close()

    assert first.payload is not None and again.payload is not None
    assert "provider.manifest.second" not in _checks(first.payload)
    assert _checks(again.payload)["provider.manifest.second"]["status"] == "pass"


def test_a_manifest_edited_after_the_doctors_checks_is_never_stamped_as_checked(
    tmp_path: Path, machine: Path, make_edge: MakeEdge, user_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1771 review r1 (P1): a valid manifest edit that lands after the doctor's checks ran and before it stamps
    the call is taken by the host, but the checks judged the earlier bytes: the check reads ``unknown``, a change is
    pending, and the call is left unstamped (bead bhn-6esof). The old code stamped the new manifest's digest, which no
    check judged. The edit is made at the
    end of the checks, so no timing decides it."""
    (user_config_dir / CONFIG_FILE).write_text(
        '[providers]\nmanifests = ["listed/benchhand-provider.toml"]\n'
    )
    monkeypatch.chdir(_project(tmp_path / "project"))
    _installed, listed = _manifests(tmp_path, user_config_dir)
    checked = _sha(listed.read_bytes())
    real_run = doctor_service.DoctorService.run

    def run_then_edit(self: Any) -> Any:
        report = real_run(self)
        _manifests(tmp_path, user_config_dir, "1.2.4")
        return report

    monkeypatch.setattr(doctor_service.DoctorService, "run", run_then_edit)
    edge = make_edge(["doctor"])
    assert edge.providers is not None
    try:
        envelope = edge.call("env.doctor", b"{}")
    finally:
        edge.providers.close()

    edited = _sha(listed.read_bytes())
    assert edited != checked
    assert envelope.payload is not None
    check = _checks(envelope.payload)["provider.manifest.listed"]
    facts = {f["name"]: f["value"] for f in check["facts"]}
    assert check["status"] == "unknown"  # the checks judged the earlier bytes, which the edit superseded
    assert facts["code"] == "infra.provider.manifest_changed"
    assert envelope.provenance is None  # the old code stamped the edited digest


def test_a_collision_message_names_no_losing_absolute_pin(
    tmp_path: Path,
    machine: Path,
    user_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """FR-065: a built-in provider wins over a user-listed one of the same name, pinned by an absolute path under
    the home folder. The collision's message names the kinds of the sources, and ``doctor --json`` holds no part of
    the home folder's path anywhere."""
    home = Path.home()  # the test's own, set by ``private_user_state``
    builtin = tmp_path / "builtin"
    (builtin / "dup").mkdir(parents=True)
    (builtin / "dup" / "benchhand-provider.toml").write_text(manifest_text("dup"), encoding="utf-8")
    monkeypatch.setattr(builtin_providers, "__file__", str(builtin / "__init__.py"))
    pinned = home / "pins" / "dup" / "benchhand-provider.toml"
    pinned.parent.mkdir(parents=True)
    pinned.write_text(manifest_text("dup"), encoding="utf-8")
    pin = json.dumps(str(pinned))
    (user_config_dir / CONFIG_FILE).write_text(
        f'[providers]\nmanifests = [{{ path = {pin}, sha256 = "{"0" * 64}" }}]\n', encoding="utf-8"
    )
    monkeypatch.chdir(_project(tmp_path / "project"))

    _code, out, _err = _run(["doctor", "--json"], capsys)

    check = _checks(json.loads(out)["payload"])["provider.manifest.dup"]
    facts = {fact["name"]: fact["value"] for fact in check["facts"]}
    assert (check["status"], facts["source"], facts["code"]) == ("warn", "builtin", "provider.name_collision")
    assert facts["message"] == (
        "the provider name dup is used by more than one source (built-in, user-listed): "
        "the built-in one is used and the others are refused"
    )
    assert str(home) not in out
    assert str(home.resolve()) not in out


def test_doctor_over_budget_refused(make_edge: MakeEdge, machine: Path) -> None:
    """Spec 011's argument budget refuses the call before the body runs, with its finding."""
    edge = make_edge(["doctor", "--limit", "chain.max_arguments_bytes=200"])
    padded = json.dumps({"allow_unsupported": False, "pad": "x" * 300}).encode()
    envelope = edge.call("env.doctor", padded)
    assert envelope.status.value == "error"
    assert envelope.findings[0].code == codes.VALIDATION_ARGUMENTS_TOO_LARGE
    assert envelope.payload is None


# --- doctor --warm (spec 009, FR-024, FR-058, FR-070; bead bhn-mol-rk7c.1) ---------------------------------------

GATED_FAILING_UV = (
    '#!/bin/sh\nif [ "$1" = "--version" ]; then echo "uv 0.9.7"; exit 0; fi\n'
    'if [ "$1 $2" = "python list" ]; then echo "[]"; exit 0; fi\n'  # the range check's list: none, so uv decides
    'read -r _ < "$UV_GATE"\necho "no index" >&2\nexit 1\n'
)
"""A ``uv`` whose build fails, but only once the test writes a line to the fifo ``UV_GATE`` names."""
PROVIDER = """name = "alpha"
version = "1.0.0"
kinds = ["solver"]
command = ["python", "provider.py"]

[protocol]
min = 1
max = 1

[[hooks]]
kind = "solver"
id = "solve"

[environment]
kind = "uv"
requires-python = ">=3.12"
dependencies = ["synthpkg"]

[needs]
freecad = false
chromium = false
network = false
"""


@pytest.fixture
def no_built_ins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A project with no built-in or installed provider, so a warm-up builds only the environments the test
    declares."""
    empty = tmp_path / "no-built-ins"
    empty.mkdir()
    monkeypatch.setattr(builtin_providers, "__file__", str(empty / "__init__.py"))
    real = metadata.entry_points

    def entry_points(**selection: Any) -> metadata.EntryPoints:
        if selection.get("group") == discovery_module.ENTRY_POINT_GROUP:
            return metadata.EntryPoints(())
        return real(**selection)

    monkeypatch.setattr(discovery_module.metadata, "entry_points", entry_points)


def _audit_tools(project: Path) -> list[str]:
    """The tool of each audit entry the project holds, in the order written."""
    lines = [
        line
        for file in sorted((project / AUDIT_PATH).glob("*.jsonl"))
        for line in file.read_text(encoding="utf-8").splitlines()
    ]
    return [json.loads(line)["tool"] for line in lines]


def _code_and_severity(findings: list[dict[str, Any]]) -> Counter[tuple[str, str]]:
    """The findings as a multiset of (code, severity): the order of findings and what each one says of a file or
    a fix is not what a run is compared by."""
    return Counter((item["code"], item["severity"]) for item in findings)


def _warm_run(
    args: list[str], capsys: pytest.CaptureFixture[str]
) -> tuple[int, dict[str, Any], dict[str, Any], str]:
    """The exit code, the one envelope that stdout holds (parsed whole, as a caller parses it), the ``env.warm``
    envelope that stderr holds on a line of its own, and the rest of stderr."""
    code, out, err = _run(args, capsys)
    lines = err.splitlines()
    warm = [line for line in lines if line.startswith("{")]
    assert len(warm) == 1, err
    return (
        code,
        json.loads(out),
        json.loads(warm[0]),
        "".join(f"{line}\n" for line in lines if line != warm[0]),
    )


@pytest.mark.usefixtures("no_built_ins")
def test_doctor_warm_audit(
    tmp_path: Path,
    machine: Path,
    user_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """FR-070: ``doctor --warm`` is two chained calls, ``env.doctor`` and ``env.warm``, and each writes one audit
    entry. With the audit folder unwritable each call differs from the run with the log writable by one finding,
    ``chain.audit.not_written`` as a warning, and nothing else: it holds the same findings (however many the
    doctor makes of its checks, by code and severity) and the same status, verdict and payload."""
    _install_uv(machine)
    project = _project(tmp_path / "project")
    monkeypatch.chdir(project)

    code, doctor, warm, _err = _warm_run(["doctor", "--warm", "--json"], capsys)
    assert _audit_tools(project) == ["env.doctor", "env.warm"]
    written = [doctor, warm]
    assert [each["status"] for each in written] == ["ok", "ok"]

    shutil.rmtree(project / AUDIT_PATH)
    (project / AUDIT_PATH).write_text("not a folder", encoding="utf-8")
    refused_code, refused_doctor, refused_warm, _err = _warm_run(["doctor", "--warm", "--json"], capsys)
    refused = [refused_doctor, refused_warm]

    assert refused_code == code
    for kept, plain in zip(refused, written, strict=True):
        assert _code_and_severity(kept["findings"]) == _code_and_severity(
            [*plain["findings"], {"code": codes.AUDIT_NOT_WRITTEN, "severity": "warning"}]
        )
        assert (kept["status"], kept.get("verdict")) == (plain["status"], plain.get("verdict"))
    assert refused[0]["payload"]["checks"] == written[0]["payload"]["checks"]
    assert refused[1]["payload"] == written[1]["payload"] == {"environments": []}


def test_plain_doctor_writes_one_audit_entry_and_never_calls_warm(
    tmp_path: Path,
    machine: Path,
    user_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _install_uv(machine)
    project = _project(tmp_path / "project")
    monkeypatch.chdir(project)

    _run(["doctor", "--json"], capsys)

    assert _audit_tools(project) == ["env.doctor"]


@pytest.mark.usefixtures("no_built_ins")
def test_doctor_warm_json_stdout_is_one_document_the_doctors(
    tmp_path: Path,
    machine: Path,
    user_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """FR-008: with ``--json`` stdout parses as one document, the doctor's envelope; the ``env.warm`` envelope, the
    two times and each environment's state are on stderr."""
    _install_uv(machine)
    project = _project(tmp_path / "project")
    monkeypatch.chdir(project)

    code, out, err = _run(["doctor", "--warm", "--json"], capsys)

    assert json.loads(out)["payload"]["benchhand_version"]  # the whole of stdout, not a line of it
    assert out.count("\n") == 1
    assert [json.loads(line)["payload"] for line in err.splitlines() if line.startswith("{")] == [
        {"environments": []}
    ]
    assert re.search(r"^warm-up first response: \d+ ms$", err, re.MULTILINE)
    assert code == 0  # no environment to build, and every required check passes or is skipped


def test_doctor_warm_outside_a_project_refuses_with_one_envelope(
    machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-011, FR-008: outside a project nothing runs and stdout is the one ``refused`` envelope, with
    ``--json``; the text is the two lines of the refusal."""
    code, out, err = _run(["doctor", "--warm", "--json"], capsys)
    envelope = json.loads(out)
    assert (code, envelope["status"], envelope["findings"][0]["code"]) == (
        1,
        "refused",
        "cli.project_required",
    )
    assert "--project" in envelope["findings"][0]["action"]
    assert err == ""

    code, out, _err = _run(["doctor", "--warm"], capsys)
    assert code == 1
    assert out.startswith("error cli.project_required --project: the working directory is not a project")
    assert "--project DIR" in out


@pytest.mark.usefixtures("no_built_ins")
def test_doctor_warm_reports_the_first_response_and_the_completion_apart_and_exits_1_on_a_failed_build(
    tmp_path: Path,
    machine: Path,
    user_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The gate of spec 010 (SC-006) needs the two times apart: the call returns once the warm-up runs, and the
    command then waits for the warm-up and says when it ended. A build that failed is shown and exits 1. The fake
    ``uv`` fails only once the first response is printed, so that response always shows the build running."""
    gate = tmp_path / "uv-gate"
    os.mkfifo(gate)
    # Held read-write, so neither end's open blocks, and a line written before the fake uv opens it still waits.
    held = os.open(gate, os.O_RDWR)
    monkeypatch.setenv("UV_GATE", str(gate))
    uv = machine / "uv"
    uv.write_text(GATED_FAILING_UV, encoding="utf-8")
    uv.chmod(0o755)
    (user_config_dir / "alpha").mkdir()
    (user_config_dir / "alpha" / "benchhand-provider.toml").write_text(PROVIDER, encoding="utf-8")
    (user_config_dir / CONFIG_FILE).write_text(
        '[providers]\nmanifests = ["alpha/benchhand-provider.toml"]\nselect = ["alpha"]\n', encoding="utf-8"
    )
    project = _project(tmp_path / "project")
    monkeypatch.chdir(project)
    wait_warm = ProviderHost.wait_warm

    def release_after_the_first_response(host: ProviderHost, timeout: float) -> bool:
        os.write(held, b"go\n")
        return wait_warm(host, timeout)

    monkeypatch.setattr(ProviderHost, "wait_warm", release_after_the_first_response)

    try:
        code, out, _err = _run(["doctor", "--warm"], capsys)
    finally:
        os.close(held)

    lines = out.splitlines()
    assert code == 1
    # The running build's progress, once it has one, follows its state.
    assert re.search(r"^alpha: running(: .+)?$", out, re.MULTILINE)
    assert re.search(r"^warm-up first response: \d+ ms$", out, re.MULTILINE)
    assert re.search(r"^warm-up completion: \d+ ms$", out, re.MULTILINE)
    assert out.index("warm-up first response") < out.index("warm-up completion")
    assert any(line.startswith("  alpha: finished, unavailable (") for line in lines)


HANGING_UV = """#!{python}
import os, sys, time
if sys.argv[1:] == ["--version"]:
    print("uv 0.9.7")
    sys.exit(0)
with open(os.environ["HANGING_UV_PIDS"], "a") as pids:
    pids.write(f"{{os.getpid()}}\\n")
time.sleep(300)
"""


@pytest.mark.usefixtures("no_built_ins")
def test_doctor_warm_that_isnt_done_in_time_says_so_exits_1_and_ends_the_build(
    tmp_path: Path,
    machine: Path,
    user_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """FR-024: the wait for the warm-up is the command's, bounded by ``WAIT_SECONDS``. A build still running at its
    end isn't left behind: the exit closes the host, and the tool the build ran is gone."""
    pids = tmp_path / "pids"
    monkeypatch.setenv("HANGING_UV_PIDS", str(pids))
    uv = machine / "uv"
    uv.write_text(HANGING_UV.format(python=sys.executable), encoding="utf-8")
    uv.chmod(0o755)
    (user_config_dir / "alpha").mkdir()
    (user_config_dir / "alpha" / "benchhand-provider.toml").write_text(PROVIDER, encoding="utf-8")
    (user_config_dir / CONFIG_FILE).write_text(
        '[providers]\nmanifests = ["alpha/benchhand-provider.toml"]\nselect = ["alpha"]\n', encoding="utf-8"
    )
    monkeypatch.chdir(_project(tmp_path / "project"))
    monkeypatch.setattr(doctor_module, "WAIT_SECONDS", 0.5)
    wait_warm = ProviderHost.wait_warm

    def wait_after_the_build_started(host: ProviderHost, timeout: float) -> bool:
        # The deadline starts once the fake uv has written its pid, so the test never races the child's startup.
        # The 60 s is a ceiling for a build that never starts, not a budget: a started build ends the poll at once.
        wait_until(
            lambda: pids.is_file() and pids.read_text(encoding="utf-8").endswith("\n"),
            60,
            what="the fake uv to start",
        )
        return wait_warm(host, timeout)

    monkeypatch.setattr(ProviderHost, "wait_warm", wait_after_the_build_started)

    code, out, _err = _run(["doctor", "--warm"], capsys)

    assert code == 1
    assert "warm-up completion: not within 0.5 s" in out
    started = [int(line) for line in pids.read_text(encoding="utf-8").split()]
    assert started
    for pid in started:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


FREECAD_ENVIRONMENTS = {
    "files": '[[environment.files]]\nname = "addon.zip"\nurl = "https://files.test/addon.zip"\nsha256 = "'
    + "a" * 64
    + '"',
    "lock": '[environment.lock]\npath = "requirements.txt"\nsha256 = "' + "b" * 64 + '"',
}


@pytest.mark.usefixtures("no_built_ins")
@pytest.mark.parametrize("pinned", ["files", "lock"])
def test_doctor_warm_names_a_freecad_environment_it_didnt_build_and_fails(
    pinned: str,
    machine: Path,
    user_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A ``freecad`` provider's environment is built when the provider starts, so the warm-up builds none for it. The
    warm phase doesn't credit it: it names the environment ``not_run`` with its reason and exits 1, whether the
    manifest pins files or names a lock. The plain doctor's own exit is made 0 here, so the 1 is the warm phase's
    (the whole command otherwise exits 1 on the plain doctor's unknown required checks)."""
    _install_uv(machine)
    text = manifest_text("gamma").replace(
        'kind = "system"', f'kind = "freecad"\n\n{FREECAD_ENVIRONMENTS[pinned]}'
    )
    (user_config_dir / "gamma").mkdir()
    (user_config_dir / "gamma" / "benchhand-provider.toml").write_text(text, encoding="utf-8")
    (user_config_dir / CONFIG_FILE).write_text(
        '[providers]\nmanifests = ["gamma/benchhand-provider.toml"]\nselect = ["gamma"]\n', encoding="utf-8"
    )
    monkeypatch.chdir(_project(machine.parent / "project"))
    printed = doctor_module.print_envelope

    def plain_passes(envelope: Any, **options: Any) -> int:
        code = printed(envelope, **options)
        return 0 if options["command"] == "doctor" else code

    monkeypatch.setattr(doctor_module, "print_envelope", plain_passes)

    code, out, _err = _run(["doctor", "--warm"], capsys)

    assert code == 1
    assert "  gamma: not_run (the warm-up builds no freecad environment" in out
    assert "gamma: finished" not in out


FAILING_UV = (
    '#!/bin/sh\nif [ "$1" = "--version" ]; then echo "uv 0.9.7"; exit 0; fi\necho "no index" >&2\nexit 1\n'
)
"""A ``uv`` whose every build fails at once: enough to show which command starts a build."""


def test_the_command_an_unbuilt_environments_fix_names_builds_that_environment(
    tmp_path: Path,
    machine: Path,
    user_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """bhn-ph5oq F1: the doctor's fix for an environment no warm-up has built names a command, and running that
    command starts the build of that environment. The fix names ``benchhand setup`` second, which plans that build
    for review since bhn-vlrmb."""
    uv = machine / "uv"
    uv.write_text(FAILING_UV, encoding="utf-8")
    uv.chmod(0o755)
    (user_config_dir / "alpha").mkdir()
    (user_config_dir / "alpha" / "benchhand-provider.toml").write_text(PROVIDER, encoding="utf-8")
    (user_config_dir / CONFIG_FILE).write_text(
        '[providers]\nmanifests = ["alpha/benchhand-provider.toml"]\nselect = ["alpha"]\n', encoding="utf-8"
    )
    monkeypatch.chdir(_project(tmp_path / "project"))

    _code, out, _err = _run(["doctor", "--json"], capsys)
    fix = _checks(json.loads(out)["payload"])["provider.environment.alpha"]["fix"]
    named = re.match(r"Run benchhand ([a-z][a-z -]*[a-z])\b", fix)
    assert named is not None, fix

    _code, ran, _err = _run(named.group(1).split(), capsys)

    assert re.search(r"^\s*alpha: (running|finished)", ran, re.MULTILINE), ran
