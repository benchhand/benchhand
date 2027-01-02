# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand providers [--all]`` through the chain (beads bhn-sdf1k, bhn-3ed7c): the structured output, ``--json``,
lists the providers the project selects, or every provider with ``--all``, each with its state and its subcommands,
and starts no provider. The providers are real manifests the real loader lists, run through the edge's real host."""

from __future__ import annotations

import dataclasses
import json
import socket
import subprocess
import tomllib
from importlib import metadata
from pathlib import Path
from typing import Any

import benchhand_core.providers.builtin as builtin_package
import benchhand_core.providers.process as process_module
import pytest
from benchhand.cli import main
from benchhand.cli.edge import Host
from benchhand_contracts import violations
from benchhand_contracts.schema_ids import contract_id
from benchhand_core.providers.discovery import ENTRY_POINT_GROUP, MANIFEST_FILE, _registered_manifest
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


def declared_probes() -> dict[str, str]:
    """Each provider benchhand ships, from its declaration, with the access of its ``probe`` entry: the built-in
    manifests of ``benchhand_core.providers.builtin`` and the manifests of the ``benchhand.providers`` entry points,
    read as discovery reads them, without importing a provider."""
    builtin = Path(builtin_package.__file__).parent
    manifests = sorted(builtin.glob(f"*/{MANIFEST_FILE}"))
    manifests += [
        found
        for point in metadata.entry_points(group=ENTRY_POINT_GROUP)
        if (found := _registered_manifest(point))
    ]
    declared: dict[str, str] = {}
    for manifest in manifests:
        data = tomllib.loads(manifest.read_text(encoding="utf-8"))
        probes = [each for each in data.get("cli", []) if each.get("name") == "probe"]
        declared[data["name"]] = probes[0].get("access", "read") if probes else "none"
    return declared


def test_every_provider_benchhand_ships_declares_a_read_only_probe_that_the_listing_names(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-sdf1k: the inventory comes from the shipped declarations, not a list kept here. It holds the
    built-in providers and the kernels the entry points register, each declares a read-only ``probe``, and the
    listing names each of them with that command."""
    declared = declared_probes()
    (tmp_path / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n')
    monkeypatch.chdir(tmp_path)
    code, envelope = providers_json(capsys, "--all")
    found = by_name(envelope)

    assert code == 0
    assert violations(LISTING, envelope["payload"]) == []
    assert {"freecad", "kernel-build123d"} <= set(
        declared
    )  # a built-in and an entry point: the inventory isn't empty
    assert declared == dict.fromkeys(declared, "read")
    assert set(declared) <= set(found)
    assert all(
        {"name": "probe", "access": "read"}.items()
        <= next(c for c in found[name]["commands"] if c["name"] == "probe").items()
        for name in declared
    )


def tripwires(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Record every program the run starts, and fail any socket it opens."""
    started: list[list[str]] = []
    real = subprocess.Popen.__init__

    def record(self: subprocess.Popen[bytes], args: Any, *rest: Any, **named: Any) -> None:
        started.append([str(each) for each in (args if isinstance(args, list | tuple) else [args])])
        real(self, args, *rest, **named)

    monkeypatch.setattr(subprocess.Popen, "__init__", record)
    monkeypatch.setattr(
        socket.socket, "connect", lambda *_a, **_k: pytest.fail("the listing opened a socket")
    )
    return started


def test_warmed_and_external_providers_are_never_ready_and_the_listing_runs_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1816 review r1, P1 and P2: a cache that holds the marker of an environment whose pinned file is gone, and
    CalculiX with neither gmsh nor ccx on PATH or in a managed install, both list ``unknown`` with the reason, and
    the listing runs no program (no uv, Python or freecadcmd), opens no socket and makes no cache folder."""
    cache = tmp_path / "cache"
    folder = cache / "envs" / ("ab" * 32)
    (folder / "files").mkdir(parents=True)
    (folder / "benchhand-environment.json").write_text(
        json.dumps({"key": "ab" * 32})
    )  # its pinned file is gone
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(cache))
    monkeypatch.setenv("BENCHHAND_FREECAD_ROOT", str(tmp_path / "no-installs"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    (tmp_path / "benchhand.toml").write_text(
        '[project]\ntitle = "Lamp"\n[providers]\nselect = ["solver-calculix", "dynamics-mujoco", "sheet-flatmat"]\n'
    )
    monkeypatch.chdir(tmp_path)
    started = tripwires(monkeypatch)
    code, envelope = providers_json(capsys)
    found = by_name(envelope)

    assert code == 0
    assert violations(LISTING, envelope["payload"]) == []
    assert set(found) == {"solver-calculix", "dynamics-mujoco", "sheet-flatmat"}
    assert {name: each["state"] for name, each in found.items()} == dict.fromkeys(found, "unknown")
    assert all("neither Python nor uv" in each["reason"] for each in found.values())
    assert all(f"benchhand {name} probe" in each["fix"] for name, each in found.items())
    ran = [words for words in started if Path(words[0]).name not in {"git"}]
    assert ran == []
    assert sorted(path.name for path in cache.iterdir()) == ["envs"]
    assert [path.name for path in (cache / "envs").iterdir()] == ["ab" * 32]


def test_a_provider_named_like_a_core_command_is_listed_as_not_mounted_and_says_why(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1816 review r1, P2: the listing tells the commands a provider declares from those the CLI mounts. A
    provider named ``providers`` or ``completion`` keeps its declared ``probe``, and the listing says it isn't
    reachable and why, instead of naming an invocation that runs the core command."""
    at(
        world(tmp_path, {"providers": manifest_text("providers"), "alpha": manifest_text("alpha")}),
        monkeypatch,
        'select = ["providers", "alpha"]',
    )
    code, envelope = providers_json(capsys)
    found = by_name(envelope)

    assert code == 0
    assert violations(LISTING, envelope["payload"]) == []
    assert [each["name"] for each in found["providers"]["commands"]] == ["probe"]
    assert found["providers"]["mounted"] is False
    assert "core command" in found["providers"]["unmounted"]
    assert (found["alpha"]["mounted"], "unmounted" in found["alpha"]) == (True, False)


def test_no_provider_is_ever_listed_ready_and_every_state_says_why(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n')
    monkeypatch.chdir(tmp_path)
    _code, envelope = providers_json(capsys, "--all")

    assert envelope["payload"]["providers"]
    assert {each["state"] for each in envelope["payload"]["providers"]} <= {"missing", "unknown"}
    assert all(each["reason"] for each in envelope["payload"]["providers"])
