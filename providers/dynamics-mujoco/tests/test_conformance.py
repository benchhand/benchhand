# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider against the conformance kit, its manifest, its lock and its notice.

``call`` and ``outside`` run the pendulum for 0.05 s; ``slow`` runs it for an hour of the case, over a minute of
wall time, so the live ``cancel``, ``timeout`` and ``shutdown-in-flight`` cases reach it in flight. Every drift is
``pass``: a measurement that the host judges, so no input is outside the hook's coverage."""

from __future__ import annotations

import hashlib
import importlib.metadata
import tomllib

from benchhand_provider.conformance import load_manifest, run_conformance
from conftest import COMMAND, FOLDER, MANIFEST, pendulum
from lock import LOCK, exported_lock

INPUTS = {
    "cli/run": {
        "call": {"command": "probe", "args": []},
        "expect": {"coverage": "pass"},
        "outside": {"command": "probe", "args": ["--words"]},
    },
    "dynamics/hold": {
        "call": pendulum(),
        "outside": pendulum(),
        "slow": pendulum(friction_nm=1.5, duration_s=3600.0),
    },
}

APPLICABLE_CASES = [
    "call",
    "cancel",
    "cancel-examples",
    "timeout",
    "shutdown-in-flight",
    "hook-examples",
    "schema-refusals",
    "request-examples",
    "initialize-examples",
    "request-ids",
    "framing-recoverable",
    "framing-fatal",
    "message-limits",
    "before-initialize",
    "version-range",
    "initialize",
    "features",
    "unknown-method",
    "concurrent",
    "crash",
    "exit-in-flight",
    "shutdown",
]


def test_the_provider_passes_every_case_of_the_kit() -> None:
    report = run_conformance(COMMAND, manifest=load_manifest(MANIFEST), inputs=INPUTS, only=APPLICABLE_CASES)
    statuses = {case.name: (case.status, case.detail) for case in report.results if case.status != "pass"}
    assert statuses == {"concurrent": ("not-applicable", "maxInFlight is 1")}
    assert report.exit_code == 0


def test_the_manifest_declares_dynamics_hold_with_a_uv_environment_and_a_lock() -> None:
    manifest = load_manifest(MANIFEST)
    assert manifest["hooks"] == [{"kind": "dynamics", "id": "hold"}, {"kind": "cli", "id": "run"}]
    assert [entry["name"] for entry in manifest["cli"]] == ["probe"]
    assert manifest["environment"]["kind"] == "uv"
    assert manifest["environment"]["lock"]["path"] == "requirements.txt"


def test_the_manifest_ships_a_lock_whose_digest_matches_its_bytes() -> None:
    digest = load_manifest(MANIFEST)["environment"]["lock"]["sha256"]
    assert digest == hashlib.sha256(LOCK.read_bytes()).hexdigest()


def test_the_lock_is_what_uv_export_writes_from_uv_lock_now() -> None:
    assert LOCK.read_text(encoding="utf-8") == exported_lock()


def test_the_lock_holds_no_viewer() -> None:
    lock = LOCK.read_text(encoding="utf-8")
    assert "\nglfw==" not in lock
    assert "\nmujoco==" not in lock


def test_the_installed_distribution_carries_the_notice_naming_mujoco_s_licence_and_version() -> None:
    distribution = importlib.metadata.distribution("benchhand-dynamics-mujoco")
    notice = distribution.read_text("licenses/NOTICE")
    pinned = importlib.metadata.version("mujoco-core")

    assert notice is not None
    assert f"mujoco-core {pinned}" in notice
    assert "Apache License, Version 2.0 (Apache-2.0)" in notice
    assert notice == (FOLDER / "NOTICE").read_text(encoding="utf-8")


def test_the_provider_s_version_is_the_manifest_s_and_the_project_s() -> None:
    project = tomllib.loads((FOLDER / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    from benchhand_dynamics_mujoco.provider import VERSION

    assert VERSION == load_manifest(MANIFEST)["version"] == project
