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
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli import main
from benchhand.cli.edge import APP_NAME, CONFIG_FILE, Edge
from benchhand_core.middleware import findings as codes
from platformdirs import user_config_path

MakeEdge = Callable[..., Edge]

UV_FIX = "Install uv, then run benchhand setup."
UV_SCRIPT = '#!/bin/sh\necho "uv 0.9.7 (0adb44480 2025-10-30)"\n'
RECORD_SCHEMA = "record.schema"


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
    assert envelope["findings"] == []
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


def _project(root: Path) -> Path:
    (root / "design").mkdir(parents=True)
    return root


def test_doctor_stamp_inputs(
    tmp_path: Path, machine: Path, make_edge: MakeEdge, user_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-058: the stamp lists ``benchhand.toml`` under ``user-config`` and, in a project call, the project's
    ``design/product.yaml`` (which holds the profile that gates FEA) under the project root, each with the digest of
    the bytes read."""
    user = b"[chain]\nmax_arguments_depth = 10\n"
    product = b"record_version: 3\n"
    (user_config_dir / CONFIG_FILE).write_bytes(user)
    project = _project(tmp_path / "project")
    (project / "design" / "product.yaml").write_bytes(product)
    monkeypatch.chdir(project)

    stamped = make_edge(["doctor"]).call("env.doctor", b"{}").provenance
    assert stamped is not None
    assert [item.model_dump(mode="json", exclude_none=True) for item in stamped.inputs] == [
        {"path": "design/product.yaml", "sha256": hashlib.sha256(product).hexdigest()},
        {"root": "user-config", "path": CONFIG_FILE, "sha256": hashlib.sha256(user).hexdigest()},
    ]

    monkeypatch.chdir(tmp_path / "work")
    outside = make_edge(["doctor"]).call("env.doctor", b"{}").provenance
    assert outside is not None
    assert [item.path for item in outside.inputs] == [CONFIG_FILE]


def test_doctor_over_budget_refused(make_edge: MakeEdge, machine: Path) -> None:
    """Spec 011's argument budget refuses the call before the body runs, with its finding."""
    edge = make_edge(["doctor", "--limit", "chain.max_arguments_bytes=200"])
    padded = json.dumps({"allow_unsupported": False, "pad": "x" * 300}).encode()
    envelope = edge.call("env.doctor", padded)
    assert envelope.status.value == "error"
    assert envelope.findings[0].code == codes.VALIDATION_ARGUMENTS_TOO_LARGE
    assert envelope.payload is None
