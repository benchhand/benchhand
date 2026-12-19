# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``provider.cli`` and ``provider.cli_admin`` through spec 011's ``Chain.call`` (spec 010 B11; FR-039,
FR-052 to FR-054, FR-066; critique C3, C4; security review S4; bead bhn-mol-psm3.3).

The chain is the registry's own, over the real validation, policy, audit and provenance steps, with the two tools
bound to the one body and the provenance step asking the real ``ProviderHost``. The providers are real processes of
the core tests' ``synthetic_provider.py``, which speaks the protocol and answers ``cli/run`` as its config says; each
manifest is a real file, listed by a real ``benchhand.toml`` the real loader reads. Nothing is mocked but the places
a test must prove were never reached (a spawn, a file open)."""

from __future__ import annotations

import builtins
import hashlib
import io
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import benchhand
import benchhand_core.providers.process as process_module
import pytest
from benchhand_contracts import ProvenanceStamp
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.middleware import CallContext, ChainSlots, PlaceholderBody, Surface, ToolRegistry
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.registry import REGISTRY_FILE, REGISTRY_FOLDER
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.environments.builder import (
    BuildRequest,
    BuiltEnvironment,
    EnvironmentBuilder,
    ResolvedBuild,
)
from benchhand_core.providers.environments.key import EnvironmentKey
from benchhand_core.tools.provider_cli import provider_cli_body

SYNTHETIC = (
    Path(__file__).resolve().parents[3] / "benchhand-core" / "tests" / "fixtures" / "synthetic_provider.py"
)
FLAGS = defined_flags(Path(benchhand.__file__).parent / "flags.yaml")
DIGEST = "ab" * 32
CLI_RUN = {"hooks": [{"kind": "cli", "id": "run"}]}
"""The ``initialize`` reply keys that make the synthetic provider declare ``cli/run``."""


@pytest.fixture(autouse=True)
def private_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the user's state, cache and home folders in the test's own folder."""
    for name in ("HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "home" / name.lower()))
    for name in ("BENCHHAND_STATE_DIR", "BENCHHAND_CACHE_DIR", "BENCHHAND_PREBUILT_ENVS"):
        monkeypatch.delenv(name, raising=False)


def manifest_text(
    name: str,
    *,
    access: str = "read",
    config: dict[str, Any] | None = None,
    command: list[str] | None = None,
    environment: str = 'kind = "system"',
) -> str:
    """A manifest of one ``cli`` entry, ``probe``, whose provider is the synthetic one run with ``config``."""
    given = {"log": "/dev/null", "reply": CLI_RUN, **(config or {})}
    program = command or [sys.executable, str(SYNTHETIC), json.dumps(given)]
    return "\n".join(
        [
            f'name = "{name}"',
            'version = "1.2.3"',
            'kinds = ["cli"]',
            f"command = {json.dumps(program)}",
            "resident = false",
            "",
            "[protocol]",
            "min = 1",
            "max = 1",
            "",
            "[[hooks]]",
            'kind = "cli"',
            'id = "run"',
            "",
            "[[cli]]",
            'name = "probe"',
            'summary = "Checks the provider"',
            f'access = "{access}"',
            "",
            "[environment]",
            environment,
            "",
            "[needs]",
            "freecad = false",
            "chromium = false",
            "network = false",
            "",
        ]
    )


@dataclass
class World:
    """A project, a user folder with a ``benchhand.toml`` that lists each provider, and the host over them."""

    root: Path
    providers: dict[str, Path]

    @property
    def project(self) -> Path:
        return self.root / "project"

    @property
    def user(self) -> Path:
        return self.root / "user"

    def roots(self) -> InputRoots:
        return InputRoots(
            project=self.project,
            user_config=self.user,
            package=self.root / "builtin",
            provider=self.root / "site",
        )

    def host(self, extra: str = "", **options: Any) -> ProviderHost:
        loaded = load_config(
            ConfigPaths(
                user_file=self.user / "benchhand.toml",
                project_file=self.project / "benchhand.toml",
                home=self.root / "home",
            )
        )
        return ProviderHost(
            loaded,
            project_root=self.project,
            builtin_root=self.root / "builtin",
            roots=[self.root / "site"],
            input_roots=self.roots(),
            **options,
        )

    def context(self, call_id: str = "call-1", surface: Surface = Surface.cli) -> CallContext:
        roots = self.roots()
        return CallContext(
            project_root=roots.project,
            session_id="session",
            call_id=call_id,
            benchhand_version="0.0.0",
            surface=surface,
            user_config_root=roots.user_config,
            package_root=roots.package,
            provider_root=roots.provider,
        )


def world(root: Path, manifests: dict[str, str], settings: str = "") -> World:
    """The providers ``manifests`` (by name) listed by the user's ``benchhand.toml``, whose ``[providers]`` table
    also holds the lines of ``settings``."""
    for folder in ("project", "builtin", "site"):
        (root / folder).mkdir(exist_ok=True)
    paths: dict[str, Path] = {}
    for name, text in manifests.items():
        (root / "user" / name).mkdir(parents=True, exist_ok=True)
        paths[name] = root / "user" / name / "benchhand-provider.toml"
        paths[name].write_text(text)
    listing = json.dumps([f"{name}/benchhand-provider.toml" for name in manifests])
    (root / "user" / "benchhand.toml").write_text(f"[providers]\n{settings}\nmanifests = {listing}\n")
    return World(root, paths)


def tool_chain(host: ProviderHost, cache: Path) -> Any:
    """The registry's chain with ``provider.cli`` and ``provider.cli_admin`` bound to the one body, and the provenance
    step asking ``host`` for the providers a call used."""
    return tool_chain_over(host, cache=cache)


def tool_chain_over(host: ProviderHost, *, cache: Path | None) -> Any:
    """``tool_chain``, with the platform's cache folder (``BENCHHAND_CACHE_DIR``) when ``cache`` is None."""
    body = provider_cli_body(host, cache=cache)
    entries = json.loads((REGISTRY_FOLDER / REGISTRY_FILE).read_bytes())["tools"]
    bodies: dict[str, Any] = {
        entry["descriptor"]["name"]: PlaceholderBody(entry["descriptor"]["name"]) for entry in entries
    }
    bodies |= {"provider.cli": body, "provider.cli_admin": body}
    registry = ToolRegistry.load(bodies, defined_flags=FLAGS, enabled_flags=())
    return registry.chain(ChainSlots(providers=host))


def run(
    where: World,
    host: ProviderHost,
    *,
    tool: str = "provider.cli",
    provider: str = "probe-prov",
    args: list[str] | None = None,
) -> Any:
    chain = tool_chain(host, where.root / "cache")
    arguments = {"provider": provider, "command": "probe", "args": args or []}
    return chain.call(tool, json.dumps(arguments).encode(), where.context())


def finding_codes(envelope: Any) -> list[str]:
    return [finding.code for finding in envelope.findings]


@pytest.fixture
def hosts() -> Iterator[list[ProviderHost]]:
    """The hosts a test made, closed at its end."""
    made: list[ProviderHost] = []
    yield made
    for host in made:
        host.close()


def spawns(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """From now on, a provider process or a build tool that is spawned fails the test; returns the attempts."""
    attempts: list[str] = []

    def forbidden(*args: Any, **_kwargs: Any) -> None:
        attempts.append(str(args))
        raise AssertionError("a provider was started, built or installed")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(process_module.ProviderProcess, "__init__", forbidden)
    return attempts


# ---------------------------------------------------------------------------------------------- the call itself


def test_body_calls_cli_run_with_the_hosts_project_root_an_out_dir_in_the_cache_and_the_input(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    log = tmp_path / "requests.log"
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config={"log": str(log)})})
    host = where.host()
    hosts.append(host)
    result = run(where, host, args=["--fast", "x"])
    assert result.status is EnvelopeStatus.ok, [(f.code, f.message) for f in result.findings]
    assert result.verdict is Verdict.pass_
    requests = [json.loads(line) for line in log.read_text().splitlines()]
    (hook,) = [each for each in requests if each.get("method") == "cli/run"]
    params = hook["params"]
    assert params["projectRoot"] == str(where.project)
    assert Path(params["outDir"]).parent == tmp_path / "cache" / "cli"
    assert params["input"] == {"command": "probe", "args": ["--fast", "x"]}
    assert not Path(params["outDir"]).exists()  # the folder lives for the call only
    assert result.payload["coverage"] == {"status": "pass"}
    assert result.payload["artifacts"] == []


def test_body_an_entry_declaring_admin_run_under_provider_cli_is_refused_and_starts_no_process(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", access="admin")})
    host = where.host()
    hosts.append(host)
    host.discover()
    attempts = spawns(monkeypatch)
    result = run(where, host)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result) == ["provider.cli_access_mismatch"]
    assert attempts == []


def test_body_a_read_entry_run_under_provider_cli_admin_is_refused_too(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", access="read")})
    host = where.host()
    hosts.append(host)
    host.discover()
    attempts = spawns(monkeypatch)
    result = run(where, host, tool="provider.cli_admin")
    assert finding_codes(result) == ["provider.cli_access_mismatch"]
    assert attempts == []


def test_body_an_admin_entry_of_a_system_provider_runs_under_provider_cli_admin(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    # The host builds no environment for a system provider, so the subcommand changes none it built (FR-039).
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", access="admin")})
    host = where.host()
    hosts.append(host)
    result = run(where, host, tool="provider.cli_admin")
    assert result.status is EnvelopeStatus.ok, [(f.code, f.message) for f in result.findings]
    assert result.verdict is Verdict.pass_


UV = 'kind = "uv"\nrequires-python = ">=3.12"\ndependencies = ["synthpkg"]'
LOCK = "--index-url https://index.test/simple\nsynthpkg==1.0.0 \\\n    --hash=sha256:" + "a" * 64 + "\n"
"""A lock of ``synthpkg``, whose key would resolve with no download: an index that is never reached."""


def locked(lock: str = LOCK) -> str:
    """The ``[environment]`` lines of a ``uv`` provider whose lock is ``lock``, in its package folder."""
    return f'{UV}\n[environment.lock]\npath = "requirements.txt"\nsha256 = "{hashlib.sha256(lock.encode()).hexdigest()}"\n'


def uv_world(root: Path, locks: dict[str, str | None], admin: str = "probe-prov") -> World:
    """The ``uv`` providers ``locks`` (by name; None for one with no lock), each with its lock in its package
    folder, and ``admin`` the one whose ``probe`` entry is ``admin``."""
    manifests = {
        name: manifest_text(
            name,
            access="admin" if name == admin else "read",
            environment=UV if lock is None else locked(lock),
        )
        for name, lock in locks.items()
    }
    where = world(root, manifests)
    for name, lock in locks.items():
        if lock is not None:
            (where.user / name / "requirements.txt").write_text(lock)
    return where


@pytest.mark.parametrize(
    "locks",
    [
        pytest.param({"probe-prov": LOCK}, id="private-with-no-peer"),
        pytest.param({"probe-prov": None}, id="unlocked"),
        pytest.param({"probe-prov": LOCK, "other-prov": LOCK}, id="shared"),
    ],
)
def test_body_an_admin_entry_of_an_environment_the_host_builds_is_refused_and_nothing_is_resolved_or_started(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch, locks: dict[str, str | None]
) -> None:
    # Environment-changing admin commands aren't supported yet (FR-039, bead bhn-oc3v9): even a locked environment
    # that no other provider shares is refused, before any key is resolved, any cache folder is made or cli/run is
    # sent.
    where = uv_world(tmp_path, locks)
    host = where.host(builder=EnvironmentBuilder("uv", tmp_path / "cache"))
    hosts.append(host)
    host.discover()
    attempts = spawns(monkeypatch)
    result = run(where, host, tool="provider.cli_admin")
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result) == ["provider.cli_admin_shared_env"]
    assert "environment-changing admin commands aren't supported yet" in result.findings[0].message
    assert "bhn-oc3v9" in result.findings[0].message
    assert attempts == []
    assert not (tmp_path / "cache").exists()
    assert stamped_providers(result) == []


OLDER_KEY = EnvironmentKey("d" * 64)
"""The key a resident process was launched in, as before a newer Python was installed."""
NEWER_KEY = EnvironmentKey("e" * 64)
"""The key a lookup of the same lock gives now, after the newer Python was installed."""


def resident_uv_world(root: Path, log: Path, lock: str = LOCK) -> World:
    """A resident, locked ``uv`` provider ``probe-prov`` run as ``python`` from its environment, whose ``probe`` entry
    is ``admin`` and whose ``status`` entry is ``read``, logging its requests to ``log``."""
    given = {"log": str(log), "reply": CLI_RUN}
    text = manifest_text(
        "probe-prov",
        access="admin",
        command=["python", str(SYNTHETIC), json.dumps(given)],
        environment=locked(lock),
    ).replace("resident = false", "resident = true")
    text += '\n[[cli]]\nname = "status"\nsummary = "Reads the provider"\naccess = "read"\n'
    root.mkdir(exist_ok=True)
    where = world(root, {"probe-prov": text})
    (where.user / "probe-prov" / "requirements.txt").write_text(lock)
    return where


def fake_environment(root: Path) -> Path:
    """A folder that passes for a built environment: its ``bin/python`` runs the tests' own interpreter."""
    folder = root / "fake-env"
    (folder / "bin").mkdir(parents=True)
    python = folder / "bin" / "python"
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    python.chmod(0o755)
    return folder


def launched_in_older_key(root: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """From now on, every launch builds ``OLDER_KEY``'s environment and every lookup gives ``NEWER_KEY``, as after a
    newer Python is installed under a process launched before it; returns each build and lookup by provider."""
    folder = fake_environment(root)
    calls: list[str] = []

    def build(_self: Any, request: BuildRequest, **_kwargs: Any) -> BuiltEnvironment:
        calls.append(f"build {request.provider}")
        return BuiltEnvironment(OLDER_KEY, folder, True)

    def resolve(_self: Any, request: BuildRequest, **_kwargs: Any) -> ResolvedBuild:
        calls.append(f"resolve {request.provider}")
        return ResolvedBuild(request, NEWER_KEY, request.lock or "", "python", ())

    monkeypatch.setattr(EnvironmentBuilder, "build", build)
    monkeypatch.setattr(EnvironmentBuilder, "resolve", resolve)
    return calls


def cli_runs(log: Path) -> list[str]:
    """The ``command`` of each ``cli/run`` the provider logging to ``log`` received."""
    requests = [json.loads(line) for line in log.read_text().splitlines()]
    return [each["params"]["input"]["command"] for each in requests if each.get("method") == "cli/run"]


def run_entry(
    chain: Any, where: World, command: str, *, tool: str = "provider.cli", call_id: str = "call-1"
) -> Any:
    """One call of ``probe-prov``'s entry ``command`` under ``tool`` through ``chain``."""
    arguments = {"provider": "probe-prov", "command": command, "args": []}
    return chain.call(tool, json.dumps(arguments).encode(), where.context(call_id))


@pytest.mark.parametrize("resident", [False, True], ids=["cold-launch", "resident-process"])
def test_body_an_admin_entry_is_refused_when_the_launch_builds_another_key_than_a_lookup_gives_now(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch, resident: bool
) -> None:
    # Delta2 P1 1: a check approved the key a lookup gave, then the lease launched the provider, or found it up, in
    # the older key's environment, and the subcommand ran there. The admin call looks no key up and leases nothing,
    # so no approved key can differ from the leased one and no cli/run is sent (FR-039; bhn-oc3v9).
    log = tmp_path / "requests.log"
    where = resident_uv_world(tmp_path, log)
    calls = launched_in_older_key(tmp_path, monkeypatch)
    host = where.host(builder=EnvironmentBuilder("uv", tmp_path / "cache"))
    hosts.append(host)
    chain = tool_chain(host, tmp_path / "cache")
    launched = []
    if resident:
        read = run_entry(chain, where, "status", call_id="call-read")
        assert read.status is EnvelopeStatus.ok, [(each.code, each.message) for each in read.findings]
        launched = ["build probe-prov"]  # the resident process runs in the older key's environment
    for attempt in ("call-admin-1", "call-admin-2"):
        refused = run_entry(chain, where, "probe", tool="provider.cli_admin", call_id=attempt)
        assert refused.status is EnvelopeStatus.error
        assert finding_codes(refused) == ["provider.cli_admin_shared_env"]
        assert stamped_providers(refused) == []
    assert calls == launched  # neither admin call looked a key up or launched anything
    assert (cli_runs(log) if resident else log.exists()) == (["status"] if resident else False)


def test_body_an_admin_entry_is_refused_while_a_host_of_another_project_keeps_the_environment_resident(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Delta2 P1 2: project B's host keeps probe-prov resident in the older key's environment, and B's lock now
    # resolves to the newer key. A check comparing B's current lookup with A's key found them different and admitted
    # A's subcommand into the environment B still uses. The cache is the user's, shared by both projects (A-3), and
    # the admin call is refused whatever B's lock resolves to now (FR-039; bhn-oc3v9).
    cache = tmp_path / "cache"
    peer_log, own_log = tmp_path / "peer.log", tmp_path / "own.log"
    peer = resident_uv_world(tmp_path / "b", peer_log, lock=LOCK.replace("1.0.0", "2.0.0"))
    own = resident_uv_world(tmp_path / "a", own_log)
    calls = launched_in_older_key(tmp_path, monkeypatch)
    peer_host = peer.host(builder=EnvironmentBuilder("uv", cache))
    own_host = own.host(builder=EnvironmentBuilder("uv", cache))
    hosts.extend([peer_host, own_host])
    assert run_entry(tool_chain(peer_host, cache), peer, "status").status is EnvelopeStatus.ok
    assert calls == ["build probe-prov"]  # B's resident process, in the older key's environment
    refused = run_entry(tool_chain(own_host, cache), own, "probe", tool="provider.cli_admin")
    assert refused.status is EnvelopeStatus.error
    assert finding_codes(refused) == ["provider.cli_admin_shared_env"]
    assert "another provider, session or project" in refused.findings[0].message
    assert calls == ["build probe-prov"]  # A looked no key up and launched nothing
    assert not own_log.exists()
    assert cli_runs(peer_log) == ["status"]


# ----------------------------------------------------------------------------------- start and transport failures


def test_body_a_provider_that_cannot_start_gives_error_with_spawn_failed_first(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    missing = manifest_text("probe-prov", command=[str(tmp_path / "no-such-program")])
    where = world(tmp_path, {"probe-prov": missing})
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result)[0] == "infra.provider.spawn_failed"
    assert result.verdict is None
    assert result.payload is None


def test_body_a_provider_that_does_not_answer_initialize_gives_error_with_timeout_first(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    hang = manifest_text("probe-prov", config={"fault": "hang"})
    where = world(tmp_path, {"probe-prov": hang}, settings="initialize_timeout_s = 1")
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result)[0] == "infra.provider.timeout"


def test_body_a_provider_that_breaks_the_protocol_gives_error_with_protocol_violation_first(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config={"fault": "stray"})})
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result)[0] == "infra.provider.protocol_violation"


# --------------------------------------------------------------------------------------------- results and verdicts


def test_body_a_failing_result_gives_verdict_fail(tmp_path: Path, hosts: list[ProviderHost]) -> None:
    config = {"result": {"coverage": {"status": "fail", "reason": "the probe failed"}}}
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config=config)})
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert result.status is EnvelopeStatus.ok
    assert result.verdict is Verdict.fail
    assert result.payload["coverage"] == {"status": "fail", "reason": "the probe failed"}


def test_body_an_unknown_result_gives_verdict_unknown_with_no_infra_finding_first(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    config = {"result": {"coverage": {"status": "unknown", "reason": "no probe ran"}}}
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config=config)})
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert result.status is EnvelopeStatus.ok
    assert result.verdict is Verdict.unknown
    assert not any(code.startswith("infra.") for code in finding_codes(result)[:1])


def test_body_a_providers_own_error_keeps_the_unknown_verdict_and_is_no_infrastructure_failure(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    error = {
        "code": -32007,
        "message": "FreeCAD is missing",
        "data": {"code": "external-missing", "fix": "install it"},
    }
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config={"hook_error": error})})
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert result.status is EnvelopeStatus.ok
    assert result.verdict is Verdict.unknown
    assert finding_codes(result) == ["provider.external_missing"]


# --------------------------------------------------------------------------------------------------- the stamp


def stamp_of(result: Any) -> dict[str, Any]:
    """The result's stamp as the contract has it, checked against the published schema."""
    return ProvenanceStamp.model_validate(result.provenance).to_wire()


def stamped_providers(result: Any) -> list[dict[str, Any]]:
    return stamp_of(result)["providers"]


def test_body_the_stamp_lists_the_provider_with_its_manifest_name_version_and_code_digest(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    reply = {**CLI_RUN, "provider": {"name": "reply-name", "version": "9.9.9", "codeDigest": DIGEST}}
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config={"reply": reply})})
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert stamped_providers(result) == [{"name": "probe-prov", "version": "1.2.3", "code_sha256": DIGEST}]


def test_body_a_provider_that_reports_no_code_digest_is_stamped_with_no_digest(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert stamped_providers(result) == [{"name": "probe-prov", "version": "1.2.3"}]


def test_body_a_call_that_started_the_provider_says_so_in_its_warm_report(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    host = where.host()
    hosts.append(host)
    first = run(where, host)
    assert (first.warm, first.warm_reason) == (False, "the probe-prov provider started cold")


# ------------------------------------------------------------------------------- the files of the call (FR-066)


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reported(result: Any) -> list[tuple[str | None, str]]:
    return sorted(((entry.get("root"), entry["path"]) for entry in stamp_of(result)["inputs"]), key=str)


def test_body_opens_every_file_the_host_read_through_the_step_interface_and_never_opens_one_itself(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    (where.project / "benchhand.toml").write_text("[providers]\nselect = []\n")
    host = where.host()
    hosts.append(host)
    host.discover()
    manifest_sha = sha256_of(where.providers["probe-prov"])
    watched = {where.user / "benchhand.toml", where.project / "benchhand.toml", where.providers["probe-prov"]}
    blocked = {str(path) for path in watched} | {str(path.resolve()) for path in watched}
    attempts: list[str] = []

    def guarded(real: Any) -> Any:
        def wrapper(file: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(file, (str, Path)) and str(file) in blocked:
                attempts.append(str(file))
                raise AssertionError(f"{file} was opened by the host")
            return real(file, *args, **kwargs)

        return wrapper

    monkeypatch.setattr(builtins, "open", guarded(builtins.open))
    monkeypatch.setattr(io, "open", guarded(io.open))
    result = run(where, host)
    assert result.status is EnvelopeStatus.ok, [(f.code, f.message) for f in result.findings]
    assert attempts == []
    assert reported(result) == sorted(
        [
            (None, "benchhand.toml"),
            ("user-config", "benchhand.toml"),
            ("user-config", "probe-prov/benchhand-provider.toml"),
        ],
        key=str,
    )
    stamped = {(entry.get("root"), entry["path"]): entry["sha256"] for entry in stamp_of(result)["inputs"]}
    assert stamped[("user-config", "probe-prov/benchhand-provider.toml")] == manifest_sha


def test_body_a_manifest_changed_after_discovery_is_refused_before_negotiation_and_the_stamp_lists_the_files_read(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "requests.log"
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config={"log": str(log)})})
    host = where.host()
    hosts.append(host)
    host.discover()
    manifest = where.providers["probe-prov"]
    manifest.write_text(manifest.read_text().replace('version = "1.2.3"', 'version = "1.2.4"'))
    attempts = spawns(monkeypatch)
    result = run(where, host)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result)[0] == "infra.provider.manifest_changed"
    assert attempts == []  # no process, so no initialize was sent and nothing was built
    assert not log.exists()
    assert reported(result) == [
        ("user-config", "benchhand.toml"),
        ("user-config", "probe-prov/benchhand-provider.toml"),
    ]
    assert stamped_providers(result) == []


def test_body_the_lock_of_a_uv_provider_is_reported_as_a_tool_input_when_its_environment_is_missing(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    environment = f'{UV}\n[environment.lock]\npath = "locks/requirements.txt"\nsha256 = "{"0" * 64}"\n'
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", environment=environment)})
    (tmp_path / "user" / "probe-prov" / "locks").mkdir()
    (tmp_path / "user" / "probe-prov" / "locks" / "requirements.txt").write_text("# the lock\n")
    host = where.host(builder=EnvironmentBuilder("uv", tmp_path / "cache"))
    hosts.append(host)
    attempts = spawns(monkeypatch)
    result = run(where, host)
    # The lock's bytes don't match the manifest's sha256, so the start stops before any uv command: it was opened
    # through the step interface all the same, and the stamp names the bytes it read.
    assert finding_codes(result)[0] == "infra.provider.environment_failed"
    assert attempts == []
    assert ("user-config", "probe-prov/locks/requirements.txt") in reported(result)


def test_body_a_settings_link_switched_to_another_file_after_discovery_is_refused_before_any_start(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    settings = where.user / "benchhand.toml"
    (where.user / "full.toml").write_text(settings.read_text())
    (where.user / "none.toml").write_text(
        settings.read_text().replace("[providers]\n", "[providers]\nselect = []\n")
    )
    settings.unlink()
    settings.symlink_to("full.toml")
    host = where.host()
    hosts.append(host)
    assert [each.name for each in host.discover().providers] == ["probe-prov"]
    settings.unlink()
    settings.symlink_to("none.toml")  # the profile that selects no provider
    attempts = spawns(monkeypatch)
    result = run(where, host)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result) == ["infra.provider.manifest_changed"]
    assert "a benchhand.toml" in result.findings[0].message
    assert attempts == []


def test_body_a_passed_over_candidate_whose_folder_cannot_be_searched_refuses_the_call_with_a_typed_finding(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A built-in folder with no manifest is a candidate discovery passed over; once its folder can't be searched,
    # the call can't show no manifest appeared there.
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    candidate = tmp_path / "builtin" / "empty"
    candidate.mkdir()
    host = where.host()
    hosts.append(host)
    host.discover()
    attempts = spawns(monkeypatch)
    candidate.chmod(0)
    try:
        result = run(where, host)
    finally:
        candidate.chmod(0o700)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result) == ["infra.provider.manifest_changed"]
    assert "can't be checked" in result.findings[0].message
    assert attempts == []


# ------------------------------------------------------------------------------------------------ the out folder


def test_body_a_cli_folder_that_is_a_link_out_of_the_cache_is_refused_before_the_provider_starts(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "cli").symlink_to(elsewhere)
    host = where.host()
    hosts.append(host)
    host.discover()
    attempts = spawns(monkeypatch)
    result = run(where, host)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result) == ["infra.provider.out_dir_refused"]
    assert attempts == []
    assert list(elsewhere.iterdir()) == []


def test_body_a_cache_folder_inside_the_project_is_refused_before_the_provider_starts(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(where.project / ".cache"))
    host = where.host()
    hosts.append(host)
    host.discover()
    attempts = spawns(monkeypatch)
    chain = tool_chain_over(host, cache=None)
    arguments = {"provider": "probe-prov", "command": "probe", "args": []}
    result = chain.call("provider.cli", json.dumps(arguments).encode(), where.context())
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result) == ["infra.provider.out_dir_refused"]
    assert attempts == []
    assert not (where.project / ".cache" / "cli").exists()


def call_with_cache(where: World, host: ProviderHost, cache: Path) -> Any:
    arguments = {"provider": "probe-prov", "command": "probe", "args": []}
    return tool_chain(host, cache).call("provider.cli", json.dumps(arguments).encode(), where.context())


def test_body_a_cache_spelled_through_a_missing_project_folder_is_made_where_it_resolves_and_nothing_in_the_project(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    host = where.host()
    hosts.append(host)
    result = call_with_cache(where, host, where.project / "build" / ".." / ".." / "bench-cache")
    assert result.status is EnvelopeStatus.ok, [(f.code, f.message) for f in result.findings]
    assert (tmp_path / "bench-cache" / "cli").is_dir()
    assert not (where.project / "build").exists()


def test_body_a_cache_whose_folder_is_the_project_by_identity_is_refused_whatever_its_spelling(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    # On a case-insensitive volume, Project and project are one folder: the stat of the variant gives the project's
    # device and inode, which is what this test makes it give on any file system.
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    variant = tmp_path / "Project"
    variant.mkdir(exist_ok=True)  # on a case-insensitive volume it is the project's folder already
    host = where.host()
    hosts.append(host)
    host.discover()
    real_stat, same = os.stat, os.stat(where.project)

    def stat(path: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(path, (str, os.PathLike)) and os.fspath(path) == str(variant):
            return same
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    attempts = spawns(monkeypatch)
    result = call_with_cache(where, host, variant / ".cache")
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result) == ["infra.provider.out_dir_refused"]
    assert attempts == []
    assert not (variant / ".cache").exists()


@pytest.mark.parametrize("ending", ["result", "hook-error"])
def test_body_an_out_folder_the_host_cannot_remove_is_reported_after_the_calls_own_findings(
    tmp_path: Path, hosts: list[ProviderHost], ending: str
) -> None:
    # The provider leaves a folder it took the write bit off, so the empty folder inside it can't be removed.
    setup = [
        {"op": "mkdir", "path": "@out/kept/inner"},
        {"op": "chmod", "path": "@out/kept", "mode": 0o500},
    ]
    error = {
        "code": -32007,
        "message": "FreeCAD is missing",
        "data": {"code": "external-missing", "fix": "install it"},
    }
    config: dict[str, Any] = {"setup": setup, **({"hook_error": error} if ending == "hook-error" else {})}
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config=config)})
    host = where.host()
    hosts.append(host)
    try:
        result = run(where, host)
        left = [path for path in (tmp_path / "cache" / "cli").rglob("kept")]
    finally:
        for folder in (tmp_path / "cache" / "cli").rglob("kept"):
            os.chmod(folder, 0o700)
    codes = finding_codes(result)
    assert result.status is EnvelopeStatus.ok, [(f.code, f.message) for f in result.findings]
    if ending == "result":
        assert (result.verdict, codes) == (Verdict.pass_, ["provider.cli_out_dir_kept"])
    else:
        assert (result.verdict, codes) == (
            Verdict.unknown,
            ["provider.external_missing", "provider.cli_out_dir_kept"],
        )
    assert result.findings[-1].severity.value == "warning"
    assert len(left) == 1
