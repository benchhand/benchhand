# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand providers [--all]`` through the chain (beads bhn-sdf1k, bhn-3ed7c): the structured output, ``--json``,
lists the providers the project selects, or every provider with ``--all``, each with its state and its subcommands,
and starts no provider. The providers are real manifests the real loader lists, run through the edge's real host."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import benchhand_core.providers.process as process_module
import pytest
from benchhand.cli import main
from benchhand.cli.edge import Host
from benchhand_contracts import violations
from benchhand_contracts.schema_ids import contract_id
from provider_world import World, manifest_text, world

LISTING = contract_id("provider/listing.schema.json") + "#/$defs/ProviderListing"


def providers_json(capsys: pytest.CaptureFixture[str], *words: str) -> tuple[int, dict[str, Any]]:
    """The exit code and the envelope of ``benchhand providers --json`` with ``words``."""
    code = 0
    try:
        main(["providers", "--json", *words])
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    return code, json.loads(capsys.readouterr().out)


def at(where: World, monkeypatch: pytest.MonkeyPatch, select: str = "") -> None:
    """Make ``where`` the run's host: its project the working directory, its user folder the user configuration."""
    where.project.mkdir(parents=True, exist_ok=True)
    (where.project / "benchhand.toml").write_text(f'[project]\ntitle = "Lamp"\n[providers]\n{select}\n')
    monkeypatch.chdir(where.project)
    real = Host.current
    monkeypatch.setattr(Host, "current", lambda: dataclasses.replace(real(), user_config_dir=where.user))
    monkeypatch.setattr(
        process_module.ProviderProcess, "__init__", lambda *_a, **_k: pytest.fail("a provider was started")
    )


def by_name(envelope: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {each["name"]: each for each in envelope["payload"]["providers"]}


def test_the_selected_providers_are_listed_with_their_state_and_commands_and_none_starts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    at(
        world(tmp_path, {"alpha": manifest_text("alpha"), "beta": manifest_text("beta")}),
        monkeypatch,
        'select = ["alpha"]',
    )
    code, envelope = providers_json(capsys)

    assert (code, envelope["status"]) == (0, "ok")
    assert violations(LISTING, envelope["payload"]) == []
    assert envelope["payload"]["all"] is False
    (alpha,) = envelope["payload"]["providers"]
    assert (alpha["name"], alpha["selected"], alpha["source"], alpha["version"]) == (
        "alpha",
        True,
        "settings",
        "1.2.3",
    )
    assert alpha["kinds"] == ["cli"]
    assert alpha["commands"] == [{"name": "probe", "access": "read", "summary": "Checks the provider"}]
    # a provider that runs a program from PATH can't be looked at without starting it: unknown, with why
    assert alpha["state"] == "unknown"
    assert "PATH" in alpha["reason"]
    assert "benchhand alpha probe" in alpha["fix"]


def test_all_lists_the_providers_the_project_doesnt_select_too_and_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    at(
        world(tmp_path, {"alpha": manifest_text("alpha"), "beta": manifest_text("beta")}),
        monkeypatch,
        'select = ["alpha"]',
    )
    code, envelope = providers_json(capsys, "--all")
    found = by_name(envelope)

    assert code == 0
    assert violations(LISTING, envelope["payload"]) == []
    assert envelope["payload"]["all"] is True
    assert (found["alpha"]["selected"], found["beta"]["selected"]) == (True, False)
    assert not any(each["selected"] for name, each in found.items() if name not in {"alpha", "beta"})
    assert found["beta"]["state"] == "unknown"
    assert "doesn't select it" in found["beta"]["reason"]


def test_outside_a_project_the_command_refuses_with_the_project_finding(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    code, envelope = providers_json(capsys)

    assert (code, envelope["status"]) == (1, "refused")
    assert envelope["findings"][0]["code"] == "cli.project_required"


def test_every_provider_benchhand_ships_has_a_probe_that_the_listing_names(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-sdf1k: the listing of the real providers, the built-in ones and the kernels that the entry points
    register, names a ``probe`` subcommand for each, and no provider is left with none."""
    (tmp_path / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n')
    monkeypatch.chdir(tmp_path)
    code, envelope = providers_json(capsys, "--all")
    found = by_name(envelope)

    assert code == 0
    assert violations(LISTING, envelope["payload"]) == []
    assert {"freecad", "solver-calculix", "dynamics-mujoco", "sheet-flatmat", "topopt-scikit"} <= set(found)
    assert {"kernel-build123d", "kernel-cadquery"} <= set(found)
    assert {
        name: [command["name"] for command in each["commands"]] for name, each in found.items()
    } == dict.fromkeys(found, ["probe"])
    assert {each["state"] for each in found.values()} <= {"ready", "missing", "unknown"}


def test_a_state_that_isnt_ready_always_says_why(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n')
    monkeypatch.chdir(tmp_path)
    _code, envelope = providers_json(capsys, "--all")

    assert all(each.get("reason") for each in envelope["payload"]["providers"] if each["state"] != "ready")
    assert all("reason" not in each for each in envelope["payload"]["providers"] if each["state"] == "ready")
