# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`ProviderHost.inspect`: source kinds, hooks, findings, authorization, availability and warm-up state, and what inspecting leaves running (FR-053)."""

from __future__ import annotations

import dataclasses
import os
import sys
import threading
from pathlib import Path
from typing import Any

import benchhand_core.providers.discovery as discovery_module
import pytest
from benchhand_core.providers.discovery import Source
from benchhand_core.providers.environments.builder import (
    BuildRequest,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
    ResolvedBuild,
)
from benchhand_core.providers.environments.warmer import EnvironmentWarmer
from job_support import running, wait_until

from api.host_support import call_lease

from .support import (
    ECHO_PROVIDER,
    PROJECT_ONLY,
    UV,
    WAIT_SECONDS,
    group_gone,
    host_of,
    install_synthetic_providers,
    listed,
    record_opens,
    settings_text,
    write_manifest,
)


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_inspect_of_every_installed_synthetic_provider_starts_no_process_and_runs_no_build_or_download(
    tmp_path: Path, site: Path
) -> None:
    user = install_synthetic_providers(tmp_path, site)
    warmer = EnvironmentWarmer(EnvironmentBuilder("uv", tmp_path / "cache"), lambda _provider: None)
    host = host_of(tmp_path, site, user, PROJECT_ONLY, warmer=warmer)
    inspection = host.inspect()
    host.close()
    assert [(entry.name, entry.source, entry.authorization) for entry in inspection.providers] == [
        ("alpha", Source.BUILTIN, "runnable"),
        ("beta", Source.SETTINGS, "runnable"),
        ("gamma", Source.ENTRY_POINT, "runnable"),
        ("delta", Source.SETTINGS, "unselected"),
    ]
    assert not (tmp_path / "cache").exists()


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_inspect_reports_source_kinds_hooks_needs_cli_findings_authorization_and_availability(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(
        tmp_path / "builtin" / "alpha", "alpha", hooks=(("solver", "solve"),), cli=("go", "go", "list")
    )
    write_manifest(tmp_path / "user" / "beta", "beta", environment=UV, needs=("network",))
    write_manifest(tmp_path / "user" / "delta", "delta", hooks=(("renderer", "image"),), needs=("freecad",))
    user = settings_text(("beta/benchhand-provider.toml", "delta/benchhand-provider.toml"), ("alpha", "beta"))
    inspection = host_of(tmp_path, site, user).inspect()
    reported = [
        (
            entry.name,
            entry.version,
            entry.source,
            entry.label,
            entry.authorization,
            entry.kinds,
            entry.hooks,
            entry.needs.model_dump(),
            [item.name for item in entry.cli],
            [(finding.code, finding.severity.value, finding.action) for finding in entry.findings],
            entry.environment.availability,
        )
        for entry in inspection.providers
    ]
    assert reported == [
        (
            "alpha",
            "1.0.0",
            Source.BUILTIN,
            "built-in alpha",
            "runnable",
            ("cli", "solver"),
            ("solver/solve", "cli/run", "cli/run", "cli/run"),
            {"freecad": False, "chromium": False, "network": False},
            ["list"],
            [("provider.cli_name_taken", "error", "give each cli entry of the manifest its own name")],
            "unavailable",
        ),
        (
            "beta",
            "1.0.0",
            Source.SETTINGS,
            "providers.manifests beta/benchhand-provider.toml",
            "runnable",
            ("solver",),
            ("solver/solve",),
            {"freecad": False, "chromium": False, "network": True},
            [],
            [],
            "unavailable",
        ),
        (
            "delta",
            "1.0.0",
            Source.SETTINGS,
            "providers.manifests delta/benchhand-provider.toml",
            "unselected",
            ("renderer",),
            ("renderer/image",),
            {"freecad": True, "chromium": False, "network": False},
            [],
            [
                (
                    "provider.unselected",
                    "info",
                    "add delta to providers.select in the project's benchhand.toml",
                )
            ],
            "unavailable",
        ),
    ]
    assert [(finding.code, finding.subject) for finding in inspection.findings] == [
        ("provider.cli_name_taken", "alpha")
    ]


@dataclasses.dataclass
class HeldBuilder(EnvironmentBuilder):
    """A builder whose resolution holds until ``gate`` opens or the warmer cancels it, and then stops."""

    gate: threading.Event = dataclasses.field(default_factory=threading.Event)
    entered: threading.Event = dataclasses.field(default_factory=threading.Event)

    def resolve(
        self,
        request: BuildRequest,
        *,
        progress: Any = None,
        cancel: threading.Event | None = None,
        install_python: bool = False,
    ) -> ResolvedBuild:
        self.entered.set()
        while not self.gate.wait(0.05) and not (cancel is not None and cancel.is_set()):
            pass
        raise EnvironmentBuildFailure("the build was stopped", state="stopped")


def test_inspect_reports_each_warm_up_state_with_its_progress_apart_from_availability(
    tmp_path: Path, site: Path
) -> None:
    for name in ("alpha", "beta", "gamma", "delta"):
        write_manifest(tmp_path / "user" / name, name, environment=UV)
    user = settings_text(
        tuple(f"{name}/benchhand-provider.toml" for name in ("alpha", "beta", "gamma", "delta"))
    )
    stopped = EnvironmentBuildFailure("the build ran out of time", state="stopped")
    failed = EnvironmentBuildFailure("uv pip sync failed", state="finished")

    def request_of(provider: discovery_module.DiscoveredProvider) -> BuildRequest | None:
        if provider.name == "beta":
            raise stopped
        if provider.name == "gamma":
            raise failed
        return BuildRequest(provider.name, ">=3.12", ("synthpkg",)) if provider.name == "alpha" else None

    builder = HeldBuilder("uv", tmp_path / "cache")
    warmer = EnvironmentWarmer(builder, request_of)
    host = host_of(tmp_path, site, user, warmer=warmer)
    try:
        warmer.start(host.discover())
        assert builder.entered.wait(WAIT_SECONDS)

        def states() -> list[tuple[str, str, str | None, str, str | None]]:
            return [
                (
                    entry.name,
                    entry.environment.warm_up,
                    entry.environment.progress,
                    entry.environment.availability,
                    None if entry.environment.failure is None else entry.environment.failure.message,
                )
                for entry in host.inspect().providers
            ]

        expected = [
            ("alpha", "running", "resolving", "unavailable", None),
            ("beta", "stopped", None, "unavailable", "the build ran out of time"),
            ("gamma", "finished", None, "unavailable", "uv pip sync failed"),
            ("delta", "missing", None, "unavailable", None),
        ]
        assert wait_until(lambda: states() == expected), states()
    finally:
        builder.gate.set()
        host.close()


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_inspect_lists_each_unauthorized_location_with_its_reason_and_fix_and_opens_no_file_there(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    evil = write_manifest(tmp_path / "project" / "evil", "evil")
    outside = write_manifest(tmp_path / "outside", "outside")
    write_manifest(tmp_path / "user" / "ok", "ok")
    user = listed("ok/benchhand-provider.toml", "../outside/benchhand-provider.toml")
    host = host_of(tmp_path, site, user, PROJECT_ONLY)
    opened = record_opens(monkeypatch)
    inspection = host.inspect()
    monkeypatch.undo()
    assert [entry.name for entry in inspection.providers] == ["ok"]
    assert [
        (item.location.location, item.location.display, item.location.reason.value, item.fix)
        for item in inspection.unauthorized
    ] == [
        (
            "../outside/benchhand-provider.toml",
            "<user-config>/benchhand.toml",
            "outside-root",
            "correct the location in providers.manifests of the user's benchhand.toml",
        ),
        (
            "evil/benchhand-provider.toml",
            "benchhand.toml",
            "project-only",
            "add the location to providers.manifests in the user's benchhand.toml",
        ),
    ]
    assert any(path.endswith("ok/benchhand-provider.toml") for path in opened)
    unread = {str(evil.resolve()), str(outside.resolve())}
    assert [path for path in opened if os.path.realpath(path) in unread] == []


@pytest.mark.parametrize("resident", [True, False], ids=["resident", "non-resident"])
def test_inspect_then_host_close_leaves_no_provider_process_running(
    tmp_path: Path, site: Path, pids: Any, resident: bool
) -> None:
    write_manifest(
        tmp_path / "user" / "echo",
        "echo",
        hooks=(),
        cli=("probe",),
        command=(sys.executable, str(ECHO_PROVIDER)),
        resident=resident,
    )
    host = host_of(tmp_path, site, listed("echo/benchhand-provider.toml"))
    try:
        assert [entry.name for entry in host.inspect().providers] == ["echo"]
        lease = call_lease(host, "echo")
        out = tmp_path / "project" / "out"
        params = {
            "projectRoot": str(tmp_path / "project"),
            "outDir": str(out),
            "input": {"command": "probe", "args": []},
        }
        outcome = lease.call("cli/run", params).result(WAIT_SECONDS)
        assert outcome.coverage == "pass", outcome.failure
        assert lease.identity is not None
        supervisor = lease.identity.pid
        pids.known.append(supervisor)
        if resident:
            lease.release()
        assert running(supervisor)
        assert not group_gone(supervisor)
    finally:
        host.close()
    assert wait_until(lambda: not running(supervisor), WAIT_SECONDS)
    assert wait_until(lambda: group_gone(supervisor), WAIT_SECONDS)
    after = host.lease("echo")
    assert after.failure is not None
    assert after.failure.code == "infra.provider.exited"


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_inspect_lists_both_manifests_a_name_collision_refused_with_their_hooks_and_the_collision(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(tmp_path / "user" / "one", "twin", hooks=(("solver", "solve"),))
    write_manifest(tmp_path / "user" / "two", "twin", hooks=(("renderer", "image"),))
    user = listed("one/benchhand-provider.toml", "two/benchhand-provider.toml")
    inspection = host_of(tmp_path, site, user).inspect()
    assert [
        (
            entry.name,
            entry.label,
            entry.authorization,
            entry.hooks,
            entry.environment.warm_up,
            entry.environment.availability,
            [(finding.code, finding.severity.value) for finding in entry.findings],
        )
        for entry in inspection.providers
    ] == [
        (
            "twin",
            "providers.manifests one/benchhand-provider.toml",
            "refused",
            ("solver/solve",),
            "missing",
            "unavailable",
            [("provider.name_collision", "error")],
        ),
        (
            "twin",
            "providers.manifests two/benchhand-provider.toml",
            "refused",
            ("renderer/image",),
            "missing",
            "unavailable",
            [("provider.name_collision", "error")],
        ),
    ]


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_inspect_gives_a_collision_loser_only_the_shared_finding_and_not_the_winners_cli_finding(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(tmp_path / "builtin" / "twin", "twin", cli=("go", "go"))
    write_manifest(tmp_path / "user" / "twin", "twin", hooks=(("renderer", "image"),))
    inspection = host_of(tmp_path, site, listed("twin/benchhand-provider.toml")).inspect()
    assert [
        (
            entry.label,
            entry.authorization,
            [(finding.code, finding.severity.value) for finding in entry.findings],
        )
        for entry in inspection.providers
    ] == [
        (
            "built-in twin",
            "runnable",
            [("provider.cli_name_taken", "error"), ("provider.name_collision", "warning")],
        ),
        (
            "providers.manifests twin/benchhand-provider.toml",
            "refused",
            [("provider.name_collision", "warning")],
        ),
    ]
