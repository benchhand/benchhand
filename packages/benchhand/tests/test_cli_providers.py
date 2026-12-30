# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The rule of FR-053, which spec 009 owns because it owns the command list (bead bhn-vuf2): a provider named like a
core command is not mounted, the core command keeps the name, and doctor's manifest check for that provider carries
the refusal finding. The mount itself, its help and its dispatch are spec 010's (bhn-07u5, tests/api/test_provider_cli.py).

The providers are real manifests the real loader lists, run through the edge's real host and mount."""

from __future__ import annotations

import dataclasses
import json
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import benchhand_core.providers.process as process_module
import pytest
import typer.main
from benchhand.cli import _mounted, main
from benchhand.cli.app import CORE_COMMANDS
from benchhand.cli.edge import Edge, Host, build_edge
from benchhand_contracts.models.env.doctor_schema import CheckStatus, DoctorCheck
from benchhand_core.env.providers import NAME_RESERVED, provider_checks
from benchhand_core.middleware.step import ToolReport
from provider_world import World, manifest_text, world


@pytest.fixture
def at(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Make ``where`` the run's host: its project the working directory, its user folder the user configuration."""

    def place(where: World) -> None:
        where.project.mkdir(parents=True, exist_ok=True)
        (where.project / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n', encoding="utf-8")
        monkeypatch.chdir(where.project)
        real = Host.current
        monkeypatch.setattr(Host, "current", lambda: dataclasses.replace(real(), user_config_dir=where.user))

    return place


@pytest.fixture
def edge_of(at: Any) -> Iterator[Any]:
    """The edge over ``where``, closed when the test ends."""
    built: list[Edge] = []

    def make(where: World) -> Edge:
        at(where)
        built.append(build_edge(where.project, Host.current()))
        return built[-1]

    yield make
    for each in built:
        each.providers.close()  # type: ignore[union-attr]


def manifest_checks(edge: Edge) -> dict[str, DoctorCheck]:
    """The checks of doctor's manifest source for each provider, by id, over the edge's host and the CLI's names."""
    assert edge.providers is not None
    sources = provider_checks(edge.providers, CORE_COMMANDS)
    return {check.id: check for source in sources for check in source.run()}


def test_provider_named_like_core_command(
    tmp_path: Path, edge_of: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"doctor": manifest_text("doctor")})
    edge = edge_of(where)

    # no subcommand is mounted under the provider's name: the word stays the core command, not a provider's group
    group = typer.main.get_group(_mounted(edge))
    assert not hasattr(group.commands["doctor"], "commands")

    # the core command keeps the name: the word reaches no provider, which never starts
    attempts: list[str] = []

    def forbidden(*args: Any, **_kwargs: Any) -> None:
        attempts.append(str(args))
        raise AssertionError("a provider was started")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(process_module.ProviderProcess, "__init__", forbidden)
    code = 0
    try:
        main(["doctor", "probe"])
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    capsys.readouterr()
    assert attempts == []
    assert code != 0  # `probe` is no argument of any core command

    # doctor's manifest check of that provider carries the refusal finding
    check = manifest_checks(edge)["provider.manifest.doctor"]
    assert check.status is CheckStatus.warn
    assert [(fact.name, fact.value) for fact in check.facts or [] if fact.name == "code"] == [
        ("code", NAME_RESERVED)
    ]
    assert (
        check.fix == "rename the provider doctor in its manifest; `benchhand doctor` stays the core command"
    )


def test_doctor_shows_the_refusal_in_the_providers_manifest_check(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """T032: ``benchhand doctor`` itself, not the check source alone, carries the refusal in the manifest check of
    the provider named ``doctor``, with its explanation, its manifest's safe label and its rename action."""
    at(world(tmp_path, {"doctor": manifest_text("doctor"), "probe-prov": manifest_text("probe-prov")}))
    monkeypatch.setattr(
        process_module.ProviderProcess, "__init__", lambda *_a, **_k: pytest.fail("a provider was started")
    )

    code = 0
    try:
        main(["doctor", "--json"])
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    assert code in (0, 1)  # doctor ran and reported; a usage error would exit 2
    report = json.loads(capsys.readouterr().out)

    checks = {check["id"]: check for check in report["payload"]["checks"]}
    refused = checks["provider.manifest.doctor"]
    assert refused["status"] == "warn"
    facts = {fact["name"]: fact["value"] for fact in refused["facts"]}
    assert facts["code"] == NAME_RESERVED
    assert "core command" in facts["message"]
    assert facts["location"] and str(tmp_path) not in facts["location"]
    assert refused["fix"] == facts["action"]
    assert "rename the provider doctor" in refused["fix"]
    assert checks["provider.manifest.probe_prov"]["status"] == "pass"


@pytest.mark.parametrize(
    ("folder", "shown"),
    [
        ("home", "providers.manifests ~/bh/pinned/doctor/benchhand-provider.toml"),
        ("project", "providers.manifests pinned/doctor/benchhand-provider.toml"),
        ("elsewhere", "providers.manifests benchhand-provider.toml"),
    ],
)
def test_doctor_shows_an_absolute_pinned_manifest_by_a_safe_location(  # noqa: PLR0913 - the fixtures and the case
    tmp_path: Path,
    private_user_state: Path,
    at: Any,
    capsys: pytest.CaptureFixture[str],
    folder: str,
    shown: str,
) -> None:
    """FR-065: a legacy pinned entry may name its manifest by an absolute path; ``doctor --json`` shows that
    location project-relative under the project, ``~/…`` under the home folder and by the file's name elsewhere,
    and no absolute home or test path appears anywhere in it."""
    (private_user_state / "bh" / "user").mkdir(parents=True)
    where = world(private_user_state / "bh", {})
    base = {"home": private_user_state / "bh", "project": where.project, "elsewhere": tmp_path}[folder]
    manifest = base / "pinned" / "doctor" / "benchhand-provider.toml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(manifest_text("doctor"))
    pin = json.dumps(str(manifest))
    (where.user / "benchhand.toml").write_text(
        f'[providers]\nmanifests = [{{ path = {pin}, sha256 = "{"0" * 64}" }}]\n'
    )
    at(where)

    try:
        main(["doctor", "--json"])
    except SystemExit:
        pass
    out = capsys.readouterr().out
    checks = {check["id"]: check for check in json.loads(out)["payload"]["checks"]}
    facts = checks["provider.manifest.doctor"]["facts"]
    assert [fact["value"] for fact in facts if fact["name"] == "location"] == [shown]
    assert str(private_user_state) not in out
    assert str(tmp_path) not in out


def test_other_providers_still_mounted(tmp_path: Path, edge_of: Any) -> None:
    where = world(
        tmp_path,
        {"doctor": manifest_text("doctor"), "probe-prov": manifest_text("probe-prov")},
    )
    edge = edge_of(where)

    group = typer.main.get_group(_mounted(edge))
    assert not hasattr(group.commands["doctor"], "commands")
    assert group.commands["probe-prov"].commands["probe"].help == "Checks the provider"  # type: ignore[attr-defined]

    # the refusal is the reserved provider's alone: the other one's manifest check passes with no fix
    checks = manifest_checks(edge)
    assert checks["provider.manifest.doctor"].status is CheckStatus.warn
    assert checks["provider.manifest.probe_prov"].status is CheckStatus.pass_
    assert checks["provider.manifest.probe_prov"].fix is None


def test_a_provider_with_no_cli_entry_named_like_a_core_command_has_nothing_refused(
    tmp_path: Path, edge_of: Any
) -> None:
    text = manifest_text("config").replace(
        '[[cli]]\nname = "probe"\nsummary = "Checks the provider"\naccess = "read"\n', ""
    )
    assert "[[cli]]" not in text
    edge = edge_of(world(tmp_path, {"config": text, "version": manifest_text("version")}))

    # only a provider with cli entries has something to mount, so only that one is refused
    checks = manifest_checks(edge)
    assert checks["provider.manifest.config"].status is CheckStatus.pass_
    assert checks["provider.manifest.version"].status is CheckStatus.warn
    assert [
        fact.value for fact in checks["provider.manifest.version"].facts or [] if fact.name == "code"
    ] == [NAME_RESERVED]


def test_a_host_without_uv_refuses_a_uv_provider_with_a_finding_that_names_how_to_get_uv(
    tmp_path: Path, edge_of: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No uv on PATH: the edge's host has no environment builder, and a lease on a uv provider is refused before
    anything is built or started, with one finding whose fix says how to get uv."""
    empty = tmp_path / "bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    uv = 'kind = "uv"\nrequires-python = ">=3.12"\ndependencies = ["synthpkg"]'
    edge = edge_of(world(tmp_path, {"beta": manifest_text("beta", environment=uv)}))
    host = edge.providers
    report = ToolReport(edge.context())
    failure = host.lease("beta", report=report, inputs=host.open_inputs(report, ["beta"])).failure
    assert (failure.code, failure.message, failure.fix) == (
        "infra.provider.environment_failed",
        "beta is a uv provider and this host has no uv on PATH, so it isn't started",
        "Install uv with its official installer or your system's package manager, then start the provider again.",
    )
